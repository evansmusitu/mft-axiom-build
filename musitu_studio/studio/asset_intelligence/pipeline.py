"""One explicit Studio production flow, offline and non-dispatching.

    MIX intent (free-only planning hold, no model call)
      -> untrusted typed proposal (asset-proposal.v1 / v2 or scene-proposal.v2)
      -> deterministic asset resolution in the tenant library
      -> provenance and licence qualification (asset manifest)
      -> canonical MSL validation, resource estimate and compilation
      -> DRAFT: approval required, never executable
      -> independent approval (outside this module)
      -> existing Gate 5/6 ledger reservation through ``gates56.msl_connector``
      -> artifact verification of a separately authorized native run

Every stage appends a record to a hash-chained trace, so the path from intent
to verified artifact can be audited and any edited stage is detectable. This
module adds no transport, dispatch, worker or approval authority of its own:
it only sequences existing contracts. Gate 5 and Gate 6 stay OPEN.
"""
import hashlib
import re

from . import production, production_v2
from .registry import require, sha, valid_id
from ..msl_v2.compile_plan import compile_scene
from ..msl_v2.normalize import canonical, digest
from ..msl_v2.parse import parse_scene
from ..msl_v2.proposal import review_proposal

MATERIAL_ID = re.compile(r'M_[0-9a-f]{40}')

DRAFT = 'musitu.studio.production-draft.v1'
TRACE = 'musitu.studio.pipeline-trace.v1'
MANIFEST = 'musitu.studio.asset-manifest.v1'
QUALIFIED = ('OFFLINE_FIXTURE_ONLY', 'OFFLINE_RECIPE_QUALIFIED')


def _extend(trace, stage, **facts):
    record = {'stage': stage, 'previous': trace[-1]['stage_sha256'] if trace else None, **facts}
    record['stage_sha256'] = digest(record)
    return trace + [record]


def verify_trace(trace):
    """Recompute the chain; raises ValueError if any stage was edited, removed or reordered."""
    require(type(trace) is list and trace, 'trace shape')
    previous = None
    for record in trace:
        require(type(record) is dict and record.get('previous') == previous, 'trace chain broken')
        body = {k: v for k, v in record.items() if k != 'stage_sha256'}
        require(record.get('stage_sha256') == digest(body), 'trace stage altered')
        previous = record['stage_sha256']
    return previous


def asset_manifest(library, asset_ids, mesh_binding_sha256=None):
    """Provenance and licence facts of every asset a plan depends on, re-read from the tenant library."""
    require(type(asset_ids) is list and len(asset_ids) <= 128 and all(valid_id(a) for a in asset_ids), 'asset ids')
    entries = []
    for asset_id in sorted(set(asset_ids)):
        record = library.get(asset_id)
        status = library.status(asset_id)
        require(status in QUALIFIED and record['commercial_approved'] is False, 'asset not qualified')
        library.resolve_recipe(asset_id)   # full closure re-validation; raises if anything was revoked or altered
        entries.append({'asset_id': asset_id, 'kind': record['kind'], 'status': status, 'license_id': record['license_id'],
                        'license_sha256': record['license_sha256'], 'content_sha256': record['content_sha256'],
                        'source': record['source'], 'dependencies': record['dependencies']})
    manifest = {'schema': MANIFEST, 'assets': entries, 'commercial_approved': False}
    if mesh_binding_sha256 is not None:
        # What the owner approves is the (plan, manifest) pair, so bound geometry is part of the manifest.
        manifest['mesh_binding_sha256'] = mesh_binding_sha256
    return manifest, digest(manifest)


def draft(library, proposal, *, base_scene, mix_job, occupied=(), mesh_assets=None):
    """Turn one untrusted proposal into a reviewed, non-executable production draft."""
    require(type(proposal) is bytes and type(base_scene) is bytes, 'bytes required')
    base_digest = sha(base_scene)
    intent = {'division': mix_job.division, 'input_tokens_ceiling': mix_job.input_tokens_ceiling,
              'output_tokens_ceiling': mix_job.output_tokens_ceiling, 'model_invoked': False}
    trace = _extend([], 'mix_intent', **intent)
    schema = parse_scene(proposal).get('schema')
    trace = _extend(trace, 'proposal', schema=schema, proposal_sha256=sha(proposal), base_revision_digest=base_digest)
    if schema == production_v2.SCHEMA:
        review = production_v2.compile_request_v2(library, proposal, base_scene=base_scene,
                                                  expected_base_revision=base_digest, occupied=occupied)
        scene, plan, assets = review['scene_bytes'], review['plan'], review['asset_ids']
        placement = review['placement']
    elif schema == 'musitu.studio.asset-proposal.v1':
        review = production.compile_request(library, proposal, base_scene=base_scene, expected_base_revision=base_digest)
        scene, plan, assets, placement = review['scene_bytes'], review['plan'], review['asset_ids'], None
    elif schema == 'musitu.studio.scene-proposal.v2':
        base_id = parse_scene(base_scene)['scene_id']
        reviewed = review_proposal(proposal, expected_base_revision=base_digest, expected_scene_id=base_id)
        scene = canonical(parse_scene(proposal)['scene'])
        plan = compile_scene(scene)
        require(plan['plan_sha256'] == reviewed['plan_sha256'], 'MSL plan mismatch')
        assets, placement = [], None
    else:
        raise ValueError('unsupported proposal schema')
    assets = list(assets) + [a for a in _scene_material_assets(library, plan) if a not in assets]
    binding = None
    if mesh_assets is not None:
        # Optional executable meshes: {box placeholder node: curated mesh recipe asset}.
        from . import mesh_binding
        try:
            bound = mesh_binding.bind_assets(library, scene, mesh_assets)
        except mesh_binding.BindingRejected as rejected:
            raise ValueError('mesh binding: ' + rejected.code) from None
        binding = bound['binding']
        mesh_assets = bound['asset_ids']
        assets += [a for a in sorted(set(mesh_assets.values())) if a not in assets]
    trace = _extend(trace, 'asset_selection', asset_ids=assets)
    manifest, manifest_sha256 = asset_manifest(library, assets, binding['binding_sha256'] if binding else None)
    trace = _extend(trace, 'asset_qualification', asset_manifest_sha256=manifest_sha256,
                    licences=sorted({entry['license_id'] for entry in manifest['assets']}))
    if binding is not None:
        trace = _extend(trace, 'mesh_binding', binding_sha256=binding['binding_sha256'],
                        nodes={item['node']: item['mesh_sha256'] for item in binding['nodes']},
                        assets=mesh_assets, estimated_triangles=binding['estimated_triangles'])
    require(compile_scene(scene) == plan and plan['execution_authorized'] is False, 'MSL plan mismatch')
    trace = _extend(trace, 'msl_compile', scene_sha256=sha(scene), plan_sha256=plan['plan_sha256'], estimate=plan['estimate'])
    record = {'schema': DRAFT, 'scene_bytes': scene, 'scene_sha256': sha(scene), 'scene_id': plan['scene_id'],
              'plan_sha256': plan['plan_sha256'], 'estimate': plan['estimate'], 'asset_manifest': manifest,
              'asset_manifest_sha256': manifest_sha256, 'placement': placement, 'trace': trace,
              'approval_required': True, 'execution_authorized': False, 'commercial_approved': False}
    if binding is not None:
        record['mesh_binding'] = binding
        record['mesh_assets'] = mesh_assets
    return record


def _checked(draft_record):
    require(type(draft_record) is dict and draft_record.get('schema') == DRAFT, 'draft shape')
    verify_trace(draft_record['trace'])
    scene = draft_record['scene_bytes']
    plan = compile_scene(scene)
    compiled = _stage(draft_record, 'msl_compile')
    require(sha(scene) == draft_record['scene_sha256'] == compiled['scene_sha256']
            and plan['plan_sha256'] == draft_record['plan_sha256'] == compiled['plan_sha256']
            and digest(draft_record['asset_manifest']) == draft_record['asset_manifest_sha256'], 'draft altered')
    # The manifest is bound to the trace: it must be the one that was qualified, for exactly the selected assets.
    selected, qualified = _stage(draft_record, 'asset_selection'), _stage(draft_record, 'asset_qualification')
    require(type(selected.get('asset_ids')) is list
            and qualified.get('asset_manifest_sha256') == draft_record['asset_manifest_sha256']
            and [entry['asset_id'] for entry in draft_record['asset_manifest']['assets']] == sorted(set(selected['asset_ids'])),
            'draft altered')
    # Mesh bindings: declared in the draft, in the trace and in the approved manifest, or nowhere.
    binding = draft_record.get('mesh_binding')
    stages = [r for r in draft_record['trace'] if r.get('stage') == 'mesh_binding']
    require(len(stages) == (0 if binding is None else 1), 'draft altered')
    declared = draft_record['asset_manifest'].get('mesh_binding_sha256')
    if binding is None:
        require(declared is None, 'draft altered')
    else:
        from . import mesh_binding
        try:
            mesh_binding.check(scene, binding)
        except mesh_binding.BindingRejected:
            raise ValueError('draft altered') from None
        stage = stages[0]
        require(stage.get('binding_sha256') == binding['binding_sha256'] == declared, 'draft altered')
        # The audit trail states the same nodes, mesh identities, estimate and source assets as the binding,
        # and every source asset is one of the qualified, selected assets.
        sources = stage.get('assets')
        require(stage.get('nodes') == {item['node']: item['mesh_sha256'] for item in binding['nodes']}
                and stage.get('estimated_triangles') == binding['estimated_triangles']
                and type(sources) is dict and sorted(sources) == sorted(item['node'] for item in binding['nodes'])
                and all(type(a) is str and a in selected['asset_ids'] for a in sources.values())
                and draft_record.get('mesh_assets') == sources, 'draft altered')
    return plan


def _stage(draft_record, name):
    found = [r for r in draft_record['trace'] if r.get('stage') == name]
    require(len(found) == 1, 'draft altered')
    return found[0]


def _scene_material_assets(library, plan):
    """Library assets behind the asset-derived material ids of a scene (``M_`` + 40 hex digits of the asset id).

    A proposal names only its own assets, but its scene also carries the materials of the base
    revision. Those are qualified again here, so a material revoked since stays out.
    """
    wanted = {m['id'][2:] for m in plan['materials'] if MATERIAL_ID.fullmatch(m['id'])}
    if not wanted or not hasattr(library, 'asset_ids'):
        return []
    found = {}
    for asset_id in library.asset_ids():
        if asset_id[:40] in wanted:
            require(asset_id[:40] not in found, 'ambiguous scene material')
            found[asset_id[:40]] = asset_id
    return sorted(found.values())


def admit(library, connector, draft_record, *, principal, tenant, studio_project, submission_key, mix_job, demand,
          max_cost_cents=None, credit_units=None):
    """Bind an approved draft to a zero-cost planning hold and, if amounts are given, to a ledger reservation.

    The asset manifest is recomputed from the library first: an asset revoked
    or altered since the draft closes admission. Approval, identity, the
    zero-payable veto, the resource profile and every financial control are
    enforced by the connector and the unchanged ledger, not here.
    """
    _checked(draft_record)
    binding = draft_record.get('mesh_binding')
    if binding is not None:
        # The geometry that would execute must be exactly what the qualified assets yield today.
        from . import mesh_binding
        try:
            derived = mesh_binding.bind_assets(library, draft_record['scene_bytes'], draft_record['mesh_assets'])['binding']
        except mesh_binding.BindingRejected as rejected:
            raise ValueError('mesh binding: ' + rejected.code) from None
        require(derived == binding, 'mesh binding does not derive from the qualified assets')
    _, current = asset_manifest(library, list(_stage(draft_record, 'asset_selection')['asset_ids']),
                                binding['binding_sha256'] if binding else None)
    require(current == draft_record['asset_manifest_sha256'], 'asset manifest changed since the draft')
    planned = connector.prepare_plan(principal=principal, tenant=tenant, studio_project=studio_project,
                                     submission_key=submission_key, scene_bytes=draft_record['scene_bytes'],
                                     expected_scene_sha256=draft_record['scene_sha256'],
                                     expected_plan_sha256=draft_record['plan_sha256'],
                                     asset_manifest_sha256=draft_record['asset_manifest_sha256'], mix_job=mix_job, demand=demand)
    trace = _extend(draft_record['trace'], 'mix_hold', state=planned['state'], model=planned['model'],
                    tokens_held=planned['tokens_held'], cost_held_microusd=planned['cost_held_microusd'],
                    dispatch_authorized=False)
    result = {'schema': 'musitu.studio.production-admission.v1', 'planning': planned, 'reservation': None,
              'dispatch_authorized': False, 'execution_authorized': False}
    if max_cost_cents is not None or credit_units is not None:
        queued = connector.queue_plan(principal=principal, tenant=tenant, studio_project=studio_project,
                                      submission_key=submission_key, scene_bytes=draft_record['scene_bytes'],
                                      expected_scene_sha256=draft_record['scene_sha256'], max_cost_cents=max_cost_cents,
                                      credit_units=credit_units)
        result['reservation'] = queued
        trace = _extend(trace, 'g56_reservation', job_id=queued['id'], state=queued['state'], device=queued['device'],
                        reserved_cents=queued['reserved_cents'], payload_contract=queued['payload_contract'],
                        dispatch_authorized=False)
    result['trace'] = trace
    return result


def bind_native_evidence(draft_record, receipt, *, run_directory=None, trace=None):
    """Tie a separately authorized native run to this exact draft. Qualification evidence only."""
    from ..msl_native import verify, worker
    _checked(draft_record)
    require(type(receipt) is dict and receipt.get('schema') == worker.RECEIPT_SCHEMA and receipt.get('state') == 'VERIFIED'
            and receipt.get('native_render_verified') is True, 'native receipt not verified')
    require(receipt.get('scene_file_sha256') == draft_record['scene_sha256']
            and receipt.get('plan_sha256') == draft_record['plan_sha256'], 'native receipt is for another plan')
    require(receipt.get('execution_mode') == 'CPU_ONLY' and receipt.get('gate5_accepted') is False
            and receipt.get('gate6_accepted') is False, 'native receipt scope')
    # A run with mesh bindings built other geometry than the plain plan although scene and plan digests are
    # the same, so the receipt must have executed exactly the binding this draft declares (or none).
    binding = draft_record.get('mesh_binding')
    require(receipt.get('mesh_binding_sha256') == (binding['binding_sha256'] if binding else None),
            'native receipt executed another mesh binding than the draft declares')
    verification = receipt.get('verification')
    if run_directory is not None:
        try:
            recomputed = verify.verify_run(run_directory, draft_record['scene_bytes'], worker.load_profile(), binding=binding)
        except verify.NativeMismatch as mismatch:
            raise ValueError('native artifacts failed re-verification: ' + mismatch.code) from None
        require(recomputed == verification, 'native receipt does not match its artifacts')
    record = {'schema': 'musitu.studio.artifact-verification.v1', 'scene_sha256': draft_record['scene_sha256'],
              'plan_sha256': draft_record['plan_sha256'], 'artifacts': receipt['artifacts'],
              'qualification': receipt['qualification'], 'reverified_from_files': run_directory is not None,
              'blender': receipt['blender'], 'gate5_accepted': False, 'gate6_accepted': False,
              'independent_approvals': '0/12', 'commercial_release': 'NO_GO'}
    chain = _extend(trace if trace is not None else draft_record['trace'], 'artifact_verification',
                    qualification=record['qualification'],
                    artifact_sha256={name: item['sha256'] for name, item in sorted(receipt['artifacts'].items())},
                    gate5_accepted=False, gate6_accepted=False)
    record['trace'] = chain
    record['trace_sha256'] = verify_trace(chain)
    return record


def trace_document(trace):
    """Self-describing export of a trace for storage or review."""
    return {'schema': TRACE, 'stages': trace, 'head_sha256': verify_trace(trace),
            'stage_names': [record['stage'] for record in trace]}
