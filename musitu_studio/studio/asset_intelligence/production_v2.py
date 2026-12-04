"""asset-proposal.v2: hierarchical generators composed into the existing MSL V2 grammar.

Offline composition only, like ``production.compile_request`` (v1, unchanged
and still supported). An untrusted typed request names a qualified generator
recipe, a closed parameter object and one material asset per role. Fixed
reviewed handlers expand it into MSL V2 nodes appended to a trusted base scene.
The existing MSL compiler validates the result and stays the only authority;
the outcome is a draft that needs approval and cannot be executed.

No request field can select a tenant, path, device, provider, cost, network or
executable. Resource budgets are derived from the MSL limits and the base
scene, never from the request.
"""
from . import generators
from .generators.core import LODS, MAX_SEED, Builder, GeneratorRejected, material_ident, overlap
from .registry import require, sha, valid_id
from ..msl_v2.compile_plan import compile_scene
from ..msl_v2.normalize import canonical
from ..msl_v2.parse import parse_scene
from ..msl_v2.proposal import review_proposal
from ..msl_v2.registry import ID, MAT, check

SCHEMA = 'musitu.studio.asset-proposal.v2'
REVIEW = 'musitu.studio.asset-review.v2'
FIELDS = {'schema', 'base_revision_digest', 'generator_asset', 'instance_id', 'seed', 'lod', 'origin_mm',
          'yaw_quarter_turns', 'scale_permille', 'params', 'materials'}
LIMITS = {'nodes': 64, 'instances': 128, 'triangles': 100000, 'materials': 16}
PRINCIPLED = set(MAT['required']) - {'id', 'op'}
LAYERS = ('terrain', 'water', 'ground', 'structure', 'air', 'orbit')


def _principled(library, asset_id):
    """Resolve a material asset to the exact MSL principled.v1 fields plus a loss report."""
    data = library.resolve_recipe(asset_id, kind='material')
    if set(data) == PRINCIPLED:
        return dict(data), None
    try:
        from . import materials
    except ImportError:
        raise ValueError('semantic material recipes are not enabled') from None
    compiled = materials.compile_recipe(data)
    return compiled['principled'], compiled['report']


def footprint(module, params, origin_mm, yaw_quarter_turns, scale_permille=1000):
    """World-space axis-aligned ground rectangle [x0, y0, x1, y1] in millimetres."""
    width, depth = (-(-side * scale_permille // 1000) for side in module.footprint_mm(params))
    if yaw_quarter_turns % 2:
        width, depth = depth, width
    return [origin_mm[0] - width // 2, origin_mm[1] - depth // 2, origin_mm[0] + (width + 1) // 2, origin_mm[1] + (depth + 1) // 2]


def _rects_overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _occupancy(entries):
    require(type(entries) in (list, tuple) and len(entries) <= 256, 'occupancy shape')
    out = []
    for entry in entries:
        require(type(entry) is dict and set(entry) == {'instance_id', 'layer', 'rect_mm'} and entry['layer'] in LAYERS
                and type(entry['rect_mm']) is list and len(entry['rect_mm']) == 4
                and all(type(v) is int for v in entry['rect_mm'])
                and entry['rect_mm'][0] < entry['rect_mm'][2] and entry['rect_mm'][1] < entry['rect_mm'][3], 'occupancy shape')
        check(entry['instance_id'], ID)
        out.append(entry)
    return out


def compile_request_v2(library, raw, *, base_scene, expected_base_revision, occupied=()):
    """Expand one asset-proposal.v2 against a trusted base scene and return a review draft.

    ``occupied`` is trusted placement state from the world layer: footprints of
    instances already placed. A new footprint may not overlap one in the same layer.
    """
    require(hasattr(library, 'resolve_recipe'), 'asset library required')
    req = parse_scene(raw)
    require(set(req) == FIELDS and req['schema'] == SCHEMA, 'request shape')
    require(valid_id(expected_base_revision) and req['base_revision_digest'] == expected_base_revision, 'stale proposal')
    require(type(base_scene) is bytes and sha(base_scene) == expected_base_revision, 'base bytes mismatch')
    base = parse_scene(base_scene)
    base_plan = compile_scene(base_scene)  # the existing validator is canonical
    check(req['instance_id'], ID)
    require(type(req['seed']) is int and 0 <= req['seed'] <= MAX_SEED, 'seed')
    require(type(req['lod']) is str and req['lod'] in LODS, 'LOD')
    require(type(req['yaw_quarter_turns']) is int and 0 <= req['yaw_quarter_turns'] <= 3, 'yaw')
    require(type(req['scale_permille']) is int and 1 <= req['scale_permille'] <= 10000, 'placement scale')
    origin = req['origin_mm']
    require(type(origin) is list and len(origin) == 3 and all(type(v) is int and abs(v) <= 1_000_000 for v in origin),
            'origin')
    occupied = _occupancy(occupied)

    require(valid_id(req['generator_asset']), 'generator asset id')
    recipe = generators.validate_recipe(library.resolve_recipe(req['generator_asset'], kind='generator'))
    module = generators.GENERATORS[recipe['op']]
    try:
        params = module.check(req['params'])
    except GeneratorRejected as rejected:
        raise ValueError('generator parameters: ' + rejected.code) from None

    roles = req['materials']
    require(type(roles) is dict and set(roles) == set(module.ROLES) and all(valid_id(v) for v in roles.values()),
            'material roles')
    existing = {m['id']: m for m in base['materials']}
    bound = {}
    reports = {}
    added = []
    for role in module.ROLES:
        asset = roles[role]
        fields, report = _principled(library, asset)
        entry = {'id': material_ident(asset), 'op': 'principled.v1', **fields}
        check(entry, MAT)
        if entry['id'] in existing:
            require(canonical(existing[entry['id']]) == canonical(entry), 'material identity conflict')
        elif entry['id'] not in {m['id'] for m in added}:
            added.append(entry)
        bound[role] = entry['id']
        if report:
            reports[role] = report
    require(len(base['materials']) + len(added) <= LIMITS['materials'], 'material budget')

    used = base_plan['estimate']
    budget = {'nodes': LIMITS['nodes'] - used['source_nodes'], 'instances': LIMITS['instances'] - used['instances'],
              'triangles': LIMITS['triangles'] - used['triangles']}
    build = Builder(instance_id=req['instance_id'], seed=req['seed'], lod=req['lod'], materials=bound,
                    origin_mm=tuple(origin), yaw_quarter_turns=req['yaw_quarter_turns'],
                    scale_permille=req['scale_permille'], budget=budget)
    try:
        stats = module.generate(build, params)
    except GeneratorRejected as rejected:
        raise ValueError('generator: ' + rejected.code) from None

    taken = {base['scene_id']} | {item['id'] for key in ('nodes', 'materials', 'lights', 'cameras', 'shots') for item in base[key]}
    require(not taken & {node['id'] for node in build.nodes}, 'instance already present')

    rect = footprint(module, params, origin, req['yaw_quarter_turns'], req['scale_permille'])
    solid = build.bounds(('solid',))
    # A generator must stay inside the footprint it declares; otherwise occupancy would lie.
    require(solid[0][0] * 1000 >= rect[0] - 1 and solid[0][1] * 1000 >= rect[1] - 1
            and solid[1][0] * 1000 <= rect[2] + 1 and solid[1][1] * 1000 <= rect[3] + 1, 'generator exceeded its footprint')
    for other in occupied:
        require(other['layer'] != module.LAYER or not _rects_overlap(rect, other['rect_mm']), 'placement collision')

    base['materials'].extend(added)
    base['nodes'].extend(build.nodes)
    scene = canonical(base)
    plan = compile_scene(scene)
    proposal = canonical({'schema': 'musitu.studio.scene-proposal.v2', 'base_revision_digest': expected_base_revision, 'scene': base})
    review = review_proposal(proposal, expected_base_revision=expected_base_revision, expected_scene_id=base['scene_id'])
    require(review['plan_sha256'] == plan['plan_sha256'], 'MSL plan mismatch')
    world = build.bounds()
    return {
        'schema': REVIEW, 'base_revision_digest': expected_base_revision, 'request_sha256': sha(raw),
        'generator': recipe['op'], 'asset_ids': [req['generator_asset']] + [roles[role] for role in module.ROLES],
        'scene_bytes': scene, 'plan': plan, 'msl_review': review,
        'placement': {'instance_id': req['instance_id'], 'layer': module.LAYER, 'rect_mm': rect,
                      'yaw_quarter_turns': req['yaw_quarter_turns'], 'scale_permille': req['scale_permille'],
                      'bounds_m': [list(world[0]), list(world[1])]},
        'cost': dict(build.cost), 'budget': budget, 'stats': stats,
        'parts': [{'role': p['role'], 'id': p['id'], 'op': p['op'], 'class': p['class']} for p in build.parts],
        'material_reports': reports,
        'approval_required': True, 'execution_authorized': False, 'commercial_approved': False,
    }


def solid_overlaps(build):
    """Pairs of distinct solid parts of one instance whose boxes intersect (for generator tests)."""
    boxes = build.solid_boxes()
    return [(a[0], b[0]) for i, a in enumerate(boxes) for b in boxes[i + 1:] if overlap(a[1], b[1])]
