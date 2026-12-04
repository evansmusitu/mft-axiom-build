"""Studio-only untrusted MIX handoff. No provider call, mutation or admission.
A trusted caller must supply the currently authorized revision digest and ID.
The result remains a draft requiring review; it cannot be sent to any worker.
"""
import re,hashlib
from .parse import parse_scene
from .normalize import canonical
from .compile_plan import compile_scene

def review_proposal(raw, *, expected_base_revision, expected_scene_id):
 if type(expected_base_revision) is not str or not re.fullmatch('[0-9a-f]{64}',expected_base_revision):raise ValueError('trusted revision digest required')
 if type(expected_scene_id) is not str or not re.fullmatch('[A-Za-z][A-Za-z0-9_-]{0,47}',expected_scene_id):raise ValueError('trusted scene identity required')
 d=parse_scene(raw)
 if set(d)!={'schema','base_revision_digest','scene'} or d['schema']!='musitu.studio.scene-proposal.v2' or d['base_revision_digest']!=expected_base_revision or type(d['scene']) is not dict:raise ValueError('proposal shape or stale revision')
 if d['scene'].get('scene_id')!=expected_scene_id:raise ValueError('scene identity mismatch')
 p=compile_scene(canonical(d['scene']))
 return {'schema':'musitu.studio.proposal-review.v2','proposal_sha256':hashlib.sha256(raw).hexdigest(),'base_revision_digest':expected_base_revision,'scene_sha256':p['scene_sha256'],'plan_sha256':p['plan_sha256'],'approval_required':True,'execution_authorized':False,'estimate':p['estimate']}
