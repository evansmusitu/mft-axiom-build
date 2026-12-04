"""Deterministic presentation stage: a base MSL V2 scene that frames given bounds.

Cinematography for previews and benchmarks using only existing MSL operations:
one camera aimed at the subject, a large emissive softbox panel overhead (MSL
light power is capped at 5 kW, far too little for district-scale subjects, so
the key light is an emissive surface), optional local lights and one shot.
The result is an ordinary scene that the canonical compiler validates; nothing
here widens a limit or authorizes execution.
"""
import math

from .registry import require
from ..msl_v2.compile_plan import compile_scene
from ..msl_v2.normalize import canonical
from ..msl_v2.registry import ID, check

ASPECT = 320 / 200
SENSOR_MM = 36.0
# Camera direction presets: (azimuth degrees from +X towards +Y, elevation degrees above the horizon).
VIEWS = {'reveal': (-52, 24), 'hero': (-38, 12), 'high': (-45, 42), 'front': (-90, 16), 'plan': (-90, 89)}


def _mm(value):
    out = round(value, 3)
    return int(out) if out == int(out) else out


def frame(bounds_m, *, view='reveal', lens_mm=35, fill=0.92):
    """Camera location and target that fit a bounding box, rounded to millimetres."""
    require(view in VIEWS and type(lens_mm) is int and 10 <= lens_mm <= 200, 'stage view')
    lo, hi = bounds_m
    require(all(h > l for l, h in zip(lo, hi)), 'stage bounds')
    centre = [(l + h) / 2 for l, h in zip(lo, hi)]
    azimuth, elevation = (math.radians(a) for a in VIEWS[view])
    direction = (math.cos(elevation) * math.cos(azimuth), math.cos(elevation) * math.sin(azimuth), math.sin(elevation))
    # Orthonormal camera basis, then the distance at which every corner is inside the frustum.
    right = (-math.sin(azimuth), math.cos(azimuth), 0.0)
    up = (-math.sin(elevation) * math.cos(azimuth), -math.sin(elevation) * math.sin(azimuth), math.cos(elevation))
    tan_h = SENSOR_MM / 2 / lens_mm
    tan_v = tan_h / ASPECT
    distance = 0.0
    for corner in ((x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])):
        offset = [c - m for c, m in zip(corner, centre)]
        along = sum(o * d for o, d in zip(offset, direction))
        across = abs(sum(o * r for o, r in zip(offset, right)))
        above = abs(sum(o * u for o, u in zip(offset, up)))
        distance = max(distance, along + across / (tan_h * fill), along + above / (tan_v * fill))
    location = [_mm(c + d * distance) for c, d in zip(centre, direction)]
    target = [_mm(c) for c in centre]
    require(all(abs(v) <= 1000 for v in location), 'stage camera outside the scene range; use a smaller presentation scale')
    return {'location_m': location, 'target_m': target, 'distance_m': _mm(distance)}


def build(scene_id, seed, bounds_m, *, view='reveal', lens_mm=35, softbox_strength=3, key_light=True,
          fps=24, end_tick=8, floor=True):
    """Return canonical bytes of a valid base scene presenting ``bounds_m``."""
    check(scene_id, ID)
    require(type(seed) is int and 0 <= seed <= 2 ** 32 - 1, 'stage seed')
    require(type(softbox_strength) in (int, float) and 0 < softbox_strength <= 10, 'stage softbox')
    require(type(fps) is int and 1 <= fps <= 60 and type(end_tick) is int and 1 <= end_tick <= 24, 'stage timeline')
    lo, hi = bounds_m
    camera = frame(bounds_m, view=view, lens_mm=lens_mm)
    centre = camera['target_m']
    radius = max(1.0, math.dist(lo, hi) / 2)
    require(radius <= 700, 'stage subject too large; use a smaller presentation scale')
    span = min(1000.0, max(4.0, 3.2 * radius))
    panel_dim = min(100.0, span)
    panel_scale = max(1.0, span / panel_dim)
    # The panel must be above both the subject and the camera, or a high view would look through it.
    panel_height = max(hi[2] + 1.4 * radius, camera['location_m'][2] + 0.25 * radius)
    require(panel_height <= 990, 'stage softbox outside the scene range; use a smaller presentation scale')
    panel_z = _mm(panel_height)
    identity = [0, 0, 0, 1]
    materials = [
        {'id': 'stage_softbox_light', 'op': 'principled.v1', 'base_color': [0, 0, 0], 'metallic': 0, 'roughness': 1,
         'emission_color': [0.82, 0.9, 1], 'emission_strength': softbox_strength},
    ]
    nodes = [
        {'id': 'stage_softbox', 'op': 'plane.v1', 'parent': None, 'translation_m': [centre[0], centre[1], panel_z],
         'rotation_xyzw': identity, 'scale': [_mm(panel_scale), _mm(panel_scale), 1],
         'dimensions_m': [_mm(panel_dim), _mm(panel_dim)], 'material': 'stage_softbox_light'},
    ]
    if floor:
        floor_span = min(1000.0, max(8.0, 6 * radius))
        floor_dim = min(100.0, floor_span)
        floor_scale = max(1.0, floor_span / floor_dim)
        materials.append({'id': 'stage_floor_matte', 'op': 'principled.v1', 'base_color': [0.035, 0.04, 0.05],
                          'metallic': 0, 'roughness': 0.85, 'emission_color': [0, 0, 0], 'emission_strength': 0})
        nodes.append({'id': 'stage_floor', 'op': 'plane.v1', 'parent': None,
                      'translation_m': [centre[0], centre[1], _mm(lo[2] - 0.02)], 'rotation_xyzw': identity,
                      'scale': [_mm(floor_scale), _mm(floor_scale), 1], 'dimensions_m': [_mm(floor_dim), _mm(floor_dim)],
                      'material': 'stage_floor_matte'})
    lights = []
    if key_light:
        # Local accent only: 5 kW is the MSL cap, so it matters for subjects up to a few tens of metres.
        offset = [-0.9 * radius, -1.3 * radius, 1.6 * radius]
        location = [_mm(max(-1000.0, min(1000.0, c + o))) for c, o in zip(centre, offset)]
        distance = math.dist(location, centre)
        lights.append({'id': 'stage_key', 'op': 'area.v1', 'location_m': location, 'target_m': centre,
                       'power_w': _mm(min(5000.0, max(50.0, 14 * distance * distance))),
                       'size_m': _mm(min(100.0, max(0.5, 0.8 * radius))), 'color': [1, 0.93, 0.84]})
    scene = {
        'schema': 'musitu.blender.scene.v2', 'version': '2.0.0', 'scene_id': scene_id, 'seed': seed,
        'fps': {'num': fps, 'den': 1}, 'end_tick': end_tick, 'materials': materials, 'nodes': nodes, 'lights': lights,
        'cameras': [{'id': 'stage_camera', 'op': 'perspective.v1', 'location_m': camera['location_m'],
                     'target_m': camera['target_m'], 'lens_mm': lens_mm}],
        'tracks': [], 'shots': [{'id': 'stage_shot', 'camera': 'stage_camera', 'start_tick': 0, 'end_tick': end_tick}],
        'output_requests': ['blend', 'glb', 'preview_png'],
    }
    raw = canonical(scene)
    compile_scene(raw)
    return raw
