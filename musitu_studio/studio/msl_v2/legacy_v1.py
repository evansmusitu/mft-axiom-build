"""Offline read-only routing. Existing V1 execution/validation never modified.
V1 data is not silently converted to V2 or accepted as render authorization.
"""
from .parse import parse_scene
from .compile_plan import compile_scene
from ..job_schema import SCHEMA as V1, validate_job

def inspect_contract(raw):
 # V1 callers retain their original loader and worker; this seam is inspection only.
 s=parse_scene(raw)
 if s.get('schema')==V1:
  validate_job(s);return {'schema':V1,'route':'existing-v1-only','execution_authorized':False}
 if s.get('schema')=='musitu.blender.scene.v2':return compile_scene(raw)
 raise ValueError('unsupported contract')
