"""Independent host-side verification of native MSL V2 artifacts against the plan.

Pure Python, no bpy. The plan is recompiled from the exact approved scene bytes;
nothing reported by the renderer is trusted as an expectation. Three artifact
views are compared with the plan: the renderer's own evidence, an independent
read-back of ``scene.blend`` made by a second Blender process, and the exported
``scene.glb`` decoded here. A pass is local qualification evidence only. It is
never Gate 5/6 acceptance, hosted qualification or release approval.
"""
import hashlib
import json
import math
import os
import stat
import struct
from pathlib import Path

from ..asset_intelligence import mesh_convert
from ..msl_v2 import verify_v2
from ..msl_v2.compile_plan import compile_scene

VERIFICATION_SCHEMA = 'musitu.blender.native-verification.v2'
EXPECTED_FILES = ('preview.png', 'scene.blend', 'scene.glb')
# Measured tessellation of the fixed primitive handlers on Blender 4.5.17 LTS.
NATIVE_TRIANGLES = {'box.v1': 12, 'cylinder.v1': 124, 'sphere.v1': 960, 'plane.v1': 2, 'torus.v1': 768}
EMISSIVE_STRENGTH = 'KHR_materials_emissive_strength'
WORLD_GREY = 0.05
TOLERANCE = 1e-4
LIMIT = 64 * 1024 * 1024


class NativeMismatch(ValueError):
    """An artifact disagrees with the approved plan. Stable code, no payload bytes."""

    def __init__(self, code, detail=''):
        super().__init__(code + (': ' + detail[:160] if detail else ''))
        self.code = code


def require(ok, code, detail=''):
    if not ok:
        raise NativeMismatch(code, detail)


def near(a, b, tol=TOLERANCE):
    return (type(a) in (int, float) and type(b) in (int, float) and math.isfinite(a) and math.isfinite(b)
            and abs(a - b) <= tol * max(1.0, abs(a), abs(b)))


def near_vec(a, b, tol=TOLERANCE):
    return type(a) in (list, tuple) and len(a) == len(b) and all(near(x, y, tol) for x, y in zip(a, b))


def _unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


# ---- expectations derived only from the plan --------------------------------

def _half_extents(op):
    kind = op['op']
    if kind in ('box.v1', 'cylinder.v1', 'sphere.v1'):
        return [d / 2 for d in op['dimensions_m']]
    if kind == 'plane.v1':
        return [op['dimensions_m'][0] / 2, op['dimensions_m'][1] / 2, 0.0]
    outer = op['major_radius_m'] + op['minor_radius_m']
    return [outer, outer, op['minor_radius_m']]


def tessellated_volume(kind, op):
    """Exact volume of the fixed tessellation each handler creates; None for the open plane.

    A solid swept by N planar wedges around an axis has volume N*sin(2*pi/N) times the
    first moment of its half profile about that axis.
    """
    if kind == 'box.v1':
        dx, dy, dz = op['dimensions_m']
        return dx * dy * dz
    if kind == 'cylinder.v1':
        dx, dy, dz = op['dimensions_m']
        return 16 * math.sin(2 * math.pi / 32) * (dx / 2) * (dy / 2) * dz
    if kind == 'sphere.v1':
        dx, dy, dz = op['dimensions_m']
        moment = 0.0
        for k in range(16):
            r0, z0 = 0.5 * math.sin(k * math.pi / 16), 0.5 * math.cos(k * math.pi / 16)
            r1, z1 = 0.5 * math.sin((k + 1) * math.pi / 16), 0.5 * math.cos((k + 1) * math.pi / 16)
            moment += (z0 - z1) * (r0 * r0 + r0 * r1 + r1 * r1) / 6
        return 32 * math.sin(2 * math.pi / 32) * moment * dx * dy * dz
    if kind == 'torus.v1':
        major, minor = op['major_radius_m'], op['minor_radius_m']
        return 32 * math.sin(2 * math.pi / 32) * major * 6 * minor * minor * math.sin(2 * math.pi / 12)
    return None


GENUS = {'box.v1': 0, 'cylinder.v1': 0, 'sphere.v1': 0, 'torus.v1': 1}


def track_value(track, tick):
    """MSL track semantics: LINEAR between keys, STEP holds, constant after the last key."""
    keys = track['keys']
    previous = keys[0]
    for key in keys:
        if key['tick'] == tick:
            return list(key['value'])
        if key['tick'] > tick:
            if track['interpolation'] == 'STEP':
                return list(previous['value'])
            span = key['tick'] - previous['tick']
            weight = (tick - previous['tick']) / span
            return [a + (b - a) * weight for a, b in zip(previous['value'], key['value'])]
        previous = key
    return list(previous['value'])


def expectations(plan, bound=None):
    """Every native object the fixed handlers must create for this plan, keyed by MSL id."""
    nodes = {}
    for op in plan['operations']:
        base = {'parent': op['parent'], 'location': list(op['translation_m']),
                'rotation_xyzw': list(op['rotation_xyzw']), 'scale': list(op['scale'])}
        if op['op'] in ('group.v1', 'grid_instances.v1'):
            nodes[op['id']] = {**base, 'type': 'EMPTY'}
        else:
            nodes[op['id']] = {**base, 'type': 'MESH', 'op': op['op'], 'material': op['material'],
                               'half': _half_extents(op), 'triangles': NATIVE_TRIANGLES[op['op']],
                               'volume': tessellated_volume(op['op'], op), 'mesh_owner': op['id']}
    # Mesh bindings: a bound box placeholder is expected to carry the bound mesh instead of a cube.
    extra = 0
    for name, facts in sorted((bound or {}).items()):
        require(name in nodes and nodes[name].get('op') == 'box.v1', 'MESH_BINDING_NODE', name)
        nodes[name].update(triangles=facts['triangles'], half=list(facts['half']), volume=facts['volume'], genus=facts['genus'],
                           bound_geometry=facts['geometry_sha256'])
    for op in plan['operations']:
        if op['op'] != 'grid_instances.v1':
            continue
        for instance in op['instances']:
            prototype = nodes[instance['prototype']]
            nodes[instance['id']] = {'parent': op['id'], 'location': list(instance['translation_m']),
                                     'rotation_xyzw': list(instance['rotation_xyzw']), 'scale': list(instance['scale']),
                                     'type': 'MESH', 'op': prototype['op'], 'material': prototype['material'],
                                     'half': prototype['half'], 'triangles': prototype['triangles'],
                                     'volume': prototype['volume'], 'mesh_owner': instance['prototype']}
    for node in nodes.values():        # grid instances of a bound prototype share its mesh, so also its bound facts
        owner = node.get('mesh_owner')
        if owner in (bound or {}) and node is not nodes[owner]:
            node.update(genus=nodes[owner]['genus'], bound_geometry=nodes[owner]['bound_geometry'])
    tracks = {}
    for track in plan['tracks']:
        tracks.setdefault(track['target'], {})[track['property']] = track
        first = list(track['keys'][0]['value'])
        nodes[track['target']]['location' if track['property'] == 'translation_m' else 'scale'] = first
    meshes = [n for n in nodes.values() if n['type'] == 'MESH']
    return {
        'nodes': nodes, 'tracks': tracks,
        'lights': {l['id']: l for l in plan['lights']}, 'cameras': {c['id']: c for c in plan['cameras']},
        'materials': {m['id']: m for m in plan['materials']},
        'used_materials': sorted({n['material'] for n in meshes}),
        'mesh_objects': len(meshes), 'unique_meshes': len({n['mesh_owner'] for n in meshes}),
        'triangles': sum(n['triangles'] for n in meshes),
        'bound_extra_triangles': sum(n['triangles'] - NATIVE_TRIANGLES['box.v1'] for n in meshes if n['mesh_owner'] in (bound or {})),
        'object_count': len(nodes) + len(plan['lights']) + len(plan['cameras']),
    }


def native_rate(plan):
    """(fps, fps_base) the approved backend must store; see entry.Blender4517Backend.begin."""
    num, den = plan['fps']['num'], plan['fps']['den']
    return (num // den, 1) if num % den == 0 else (num, den)


def fractional_animated(plan):
    """Outside the native profile: the pinned glTF exporter mis-times such animation."""
    return bool(plan['tracks']) and plan['fps']['num'] % plan['fps']['den'] != 0


# ---- renderer evidence -------------------------------------------------------

def check_evidence(plan, scene_file_sha256, evidence, profile, bound=None, binding_sha256=None):
    expected = expectations(plan, bound)
    require(type(evidence) is dict and evidence.get('mesh_binding_sha256') == binding_sha256, 'EVIDENCE_MESH_BINDING')
    require(type(evidence) is dict and evidence.get('schema') == 'musitu.blender.scene-evidence.v2'
            and evidence.get('result') == 'PASS', 'EVIDENCE_RESULT')
    require(evidence.get('input_sha256') == scene_file_sha256 and evidence.get('plan_sha256') == plan['plan_sha256']
            and evidence.get('scene_sha256') == plan['scene_sha256'] and evidence.get('scene_id') == plan['scene_id'],
            'EVIDENCE_BINDING')
    blender = evidence.get('blender') or {}
    pinned = profile['blender']
    require(blender.get('version') == pinned['version'] and blender.get('build_hash') == pinned['build_hash'],
            'EVIDENCE_BLENDER_VERSION')
    require(blender.get('background') is True and blender.get('factory_startup') is True
            and blender.get('autoexec') is False, 'EVIDENCE_BLENDER_MODE')
    require(evidence.get('network_interfaces') == ['lo'], 'EVIDENCE_NETWORK_NOT_ISOLATED')
    allowed = set(profile['environment']) | set(profile['environment_keys_set_by_blender']) | {'HOME', 'TMPDIR'}
    require(type(evidence.get('environment_keys')) is list and set(evidence['environment_keys']) <= allowed,
            'EVIDENCE_ENVIRONMENT_NOT_SANITIZED')
    require(evidence.get('estimate') == plan['estimate'], 'EVIDENCE_ESTIMATE')
    measured = evidence.get('measured') or {}
    require(measured.get('mesh_objects') == expected['mesh_objects'] == plan['estimate']['instances'],
            'EVIDENCE_MESH_OBJECTS')
    require(measured.get('unique_mesh_datablocks') == expected['unique_meshes'] == plan['estimate']['unique_meshes'],
            'EVIDENCE_UNIQUE_MESHES')
    require(measured.get('evaluated_triangles') == expected['triangles']
            <= plan['estimate']['triangles'] + expected['bound_extra_triangles'], 'EVIDENCE_TRIANGLES')
    require(measured.get('text_datablocks') == 0, 'EVIDENCE_TEXT_DATABLOCKS')
    fps, fps_base = native_rate(plan)
    require(not fractional_animated(plan), 'NATIVE_FRACTIONAL_FPS_ANIMATION_UNSUPPORTED')
    require(measured.get('frame_range') == [1, plan['end_tick']] and type(measured.get('fps')) is list
            and measured['fps'][0] == fps and near(measured['fps'][1], fps_base), 'EVIDENCE_TIMELINE')
    require(measured.get('triangles_by_id') == {k: v['triangles'] for k, v in expected['nodes'].items() if v['type'] == 'MESH'},
            'EVIDENCE_TRIANGLES_BY_ID')
    render = evidence.get('render') or {}
    want = profile['render']
    require(render.get('engine') == want['engine'] and render.get('device') == profile['device']
            and render.get('samples') == want['samples'] and render.get('resolution') == want['resolution']
            and render.get('file_format') == want['file_format'] and render.get('color_mode') == want['color_mode']
            and render.get('color_depth') == want['color_depth'] and render.get('threads_mode') == 'FIXED'
            and render.get('threads') == profile['threads'] and render.get('film_transparent') is False,
            'EVIDENCE_RENDER_PROFILE')
    return {'native_triangles': measured['evaluated_triangles'],
            'estimated_triangles': plan['estimate']['triangles'] + expected['bound_extra_triangles'],
            'mesh_objects': measured['mesh_objects'], 'unique_meshes': measured['unique_mesh_datablocks'],
            'seconds': evidence.get('seconds'), 'render': render}


# ---- independent .blend read-back -------------------------------------------

def _rotation_matches(wxyz, xyzw):
    want = [xyzw[3], xyzw[0], xyzw[1], xyzw[2]]
    return near_vec(wxyz, want) or near_vec(wxyz, [-v for v in want])


def check_reopen(plan, reopen, blend_sha256, profile, bound=None):
    expected = expectations(plan, bound)
    require(type(reopen) is dict and reopen.get('schema') == 'musitu.blender.reopen.v2', 'REOPEN_SCHEMA')
    require(reopen.get('blend_sha256') == blend_sha256, 'REOPEN_FILE_BINDING')
    blender = reopen.get('blender') or {}
    require(blender.get('version') == profile['blender']['version'] and blender.get('background') is True
            and blender.get('factory_startup') is True and blender.get('scripts_auto_execute') is False,
            'REOPEN_BLENDER_MODE')
    require(reopen.get('network_interfaces') == ['lo'], 'REOPEN_NETWORK_NOT_ISOLATED')
    scene = reopen.get('scene') or {}
    require(scene.get('msl_plan_sha256') == plan['plan_sha256'], 'REOPEN_PLAN_BINDING')
    fps, fps_base = native_rate(plan)
    require(scene.get('frame_start') == 1 and scene.get('frame_end') == plan['end_tick']
            and scene.get('fps') == fps and near(scene.get('fps_base'), fps_base), 'REOPEN_TIMELINE')
    require(scene.get('camera') == plan['shots'][0]['camera'], 'REOPEN_ACTIVE_CAMERA')
    require(scene.get('unit_system') == 'METRIC' and near(scene.get('unit_scale'), 1.0), 'REOPEN_UNITS')
    require(scene.get('world_use_nodes') is False and near_vec(scene.get('world_color'), [WORLD_GREY] * 3), 'REOPEN_WORLD')
    render = reopen.get('render') or {}
    want = profile['render']
    require(render.get('engine') == want['engine'] and render.get('device') == profile['device']
            and render.get('samples') == want['samples'] and render.get('resolution') == want['resolution']
            and render.get('threads_mode') == 'FIXED' and render.get('threads') == profile['threads']
            and render.get('file_format') == want['file_format'], 'REOPEN_RENDER_PROFILE')
    counts = reopen.get('counts') or {}
    animated = len(expected['tracks'])
    require(counts.get('texts') == 0 and counts.get('libraries') == 0 and counts.get('images') == 0
            and counts.get('node_groups') == 0, 'REOPEN_FOREIGN_DATA')
    require(counts.get('scenes') == 1 and counts.get('worlds') == 1
            and counts.get('objects') == counts.get('scene_objects') == expected['object_count']
            and counts.get('meshes') == expected['unique_meshes'] and counts.get('actions') == animated
            and counts.get('cameras') == len(expected['cameras']) and counts.get('lights') == len(expected['lights'])
            and counts.get('materials') == len(expected['used_materials']), 'REOPEN_COUNTS', json.dumps(counts, sort_keys=True))

    objects = reopen.get('objects')
    require(type(objects) is list and len(objects) == expected['object_count'], 'REOPEN_OBJECT_COUNT')
    seen = {}
    for obj in objects:
        key = obj.get('msl_id')
        require(type(key) is str and key not in seen and obj.get('name') == key, 'REOPEN_OBJECT_IDENTITY', str(key))
        require(obj.get('library') is False and obj.get('modifiers') == 0 and obj.get('constraints') == 0
                and obj.get('hide_render') is False, 'REOPEN_OBJECT_FLAGS', key)
        seen[key] = obj
    require(set(seen) == set(expected['nodes']) | set(expected['lights']) | set(expected['cameras']),
            'REOPEN_OBJECT_SET')

    mesh_data = {}
    for key, want_node in expected['nodes'].items():
        obj = seen[key]
        require(obj['type'] == want_node['type'] and obj.get('parent') == want_node['parent'], 'REOPEN_HIERARCHY', key)
        require(near_vec(obj.get('location'), want_node['location']) and near_vec(obj.get('scale'), want_node['scale'])
                and obj.get('rotation_mode') == 'QUATERNION'
                and _rotation_matches(obj.get('rotation_quaternion'), want_node['rotation_xyzw']), 'REOPEN_TRANSFORM', key)
        if want_node['type'] == 'MESH':
            mesh = obj.get('mesh') or {}
            half = want_node['half']
            require(mesh.get('triangles') == want_node['triangles'], 'REOPEN_TRIANGLES', key)
            require(near_vec(mesh.get('bounds_max'), half) and near_vec(mesh.get('bounds_min'), [-h for h in half]),
                    'REOPEN_DIMENSIONS', key)
            require(mesh.get('materials') == [want_node['material']], 'REOPEN_MATERIAL_ASSIGNMENT', key)
            mesh_data.setdefault(want_node['mesh_owner'], set()).add(obj.get('data'))
            users = sum(1 for n in expected['nodes'].values() if n['type'] == 'MESH' and n['mesh_owner'] == want_node['mesh_owner'])
            require(mesh.get('users') == users, 'REOPEN_LINKED_MESH_USERS', key)
        else:
            require('mesh' not in obj and obj.get('data') is None, 'REOPEN_EMPTY', key)
        wanted_tracks = expected['tracks'].get(key)
        if wanted_tracks is None:
            require('animation' not in obj, 'REOPEN_UNEXPECTED_ANIMATION', key)
            continue
        animation = obj.get('animation') or {}
        require(animation.get('drivers') == 0 and animation.get('nla_tracks') == 0, 'REOPEN_ANIMATION_EXTRAS', key)
        curves = animation.get('fcurves')
        require(type(curves) is list and len(curves) == 3 * len(wanted_tracks), 'REOPEN_FCURVE_COUNT', key)
        for prop, track in wanted_tracks.items():
            path = 'location' if prop == 'translation_m' else 'scale'
            mode = 'CONSTANT' if track['interpolation'] == 'STEP' else 'LINEAR'
            for index in range(3):
                found = [c for c in curves if c.get('data_path') == path and c.get('index') == index]
                require(len(found) == 1 and found[0].get('extrapolation') == 'CONSTANT' and found[0].get('modifiers') == 0,
                        'REOPEN_FCURVE', key)
                keys = found[0].get('keys')
                require(type(keys) is list and len(keys) == len(track['keys']), 'REOPEN_KEY_COUNT', key)
                for got, want_key in zip(keys, track['keys']):
                    require(near(got[0], want_key['frame']) and near(got[1], want_key['value'][index]) and got[2] == mode,
                            'REOPEN_KEYFRAME', key)
    # Linked instancing: one datablock per source primitive, shared by its grid copies.
    require(all(len(names) == 1 for names in mesh_data.values())
            and len({next(iter(names)) for names in mesh_data.values()}) == expected['unique_meshes'],
            'REOPEN_MESH_SHARING')

    for key, light in expected['lights'].items():
        obj = seen[key]
        data = obj.get('light') or {}
        require(obj['type'] == 'LIGHT' and obj.get('parent') is None and near_vec(obj.get('location'), light['location_m'])
                and near(data.get('energy'), light['power_w']) and near_vec(data.get('color'), light['color']),
                'REOPEN_LIGHT', key)
        if light['op'] == 'area.v1':
            direction = _unit([t - l for t, l in zip(light['target_m'], light['location_m'])])
            require(data.get('type') == 'AREA' and data.get('shape') == 'DISK' and near(data.get('size'), light['size_m'])
                    and near_vec(obj.get('world_minus_z'), direction, 1e-3), 'REOPEN_AREA_LIGHT', key)
        else:
            require(data.get('type') == 'POINT', 'REOPEN_POINT_LIGHT', key)
    for key, camera in expected['cameras'].items():
        obj = seen[key]
        data = obj.get('camera') or {}
        direction = _unit([t - l for t, l in zip(camera['target_m'], camera['location_m'])])
        require(obj['type'] == 'CAMERA' and obj.get('parent') is None and near_vec(obj.get('location'), camera['location_m'])
                and near_vec(obj.get('world_minus_z'), direction, 1e-3)
                and near(data.get('clip_start'), 0.01) and near(data.get('clip_end'), 20000), 'REOPEN_CAMERA', key)
        if camera['op'] == 'perspective.v1':
            require(data.get('type') == 'PERSP' and near(data.get('lens'), camera['lens_mm']), 'REOPEN_CAMERA_LENS', key)
        else:
            require(data.get('type') == 'ORTHO' and near(data.get('ortho_scale'), camera['ortho_scale_m']),
                    'REOPEN_CAMERA_LENS', key)

    markers = reopen.get('markers')
    require(markers == [{'name': s['id'], 'frame': s['start_tick'] + 1, 'camera': s['camera']} for s in plan['shots']],
            'REOPEN_SHOT_MARKERS')
    materials = {m.get('name'): m for m in reopen.get('materials') or []}
    require(sorted(materials) == expected['used_materials'], 'REOPEN_MATERIAL_SET')
    for name in expected['used_materials']:
        got = materials[name]
        want_material = expected['materials'][name]
        principled = got.get('principled') or {}
        require(got.get('use_nodes') is True and got.get('links') == 1
                and got.get('node_types') == ['ShaderNodeBsdfPrincipled', 'ShaderNodeOutputMaterial']
                and principled.get('linked_inputs') == [], 'REOPEN_MATERIAL_GRAPH', name)
        require(near_vec(principled.get('base_color'), want_material['base_color'])
                and near(principled.get('metallic'), want_material['metallic'])
                and near(principled.get('roughness'), want_material['roughness'])
                and near_vec(principled.get('emission_color'), want_material['emission_color'])
                and near(principled.get('emission_strength'), want_material['emission_strength']),
                'REOPEN_MATERIAL_VALUES', name)
    return {'objects': len(objects), 'mesh_objects': expected['mesh_objects'], 'unique_meshes': expected['unique_meshes'],
            'materials': len(materials), 'animated_objects': animated, 'markers': len(markers)}


# ---- exported GLB ------------------------------------------------------------

def _glb_parts(glb):
    require(type(glb) is bytes and 28 <= len(glb) <= LIMIT, 'GLB_SIZE')
    magic, version, total = struct.unpack_from('<4sII', glb, 0)
    require(magic == b'glTF' and version == 2 and total == len(glb), 'GLB_HEADER')
    size, kind = struct.unpack_from('<II', glb, 12)
    require(kind == 0x4E4F534A and 0 < size <= 2 * 1024 * 1024 and size % 4 == 0 and 28 + size <= len(glb), 'GLB_JSON_CHUNK')

    def pairs(items):
        out = {}
        for key, value in items:
            require(key not in out, 'GLB_DUPLICATE_KEY')
            out[key] = value
        return out

    def constant(_):
        raise NativeMismatch('GLB_NONFINITE')

    try:
        document = json.loads(glb[20:20 + size].decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeError, RecursionError, json.JSONDecodeError):
        raise NativeMismatch('GLB_JSON') from None
    require(type(document) is dict, 'GLB_JSON')
    return document, glb[20 + size:]


def qualify_glb_extensions(glb):
    """Admit exactly one reviewed exporter extension, then hand a stripped view to the base verifier.

    The official Blender glTF exporter writes ``KHR_materials_emissive_strength``
    for emission strength above one. It is a single bounded scalar per material.
    Nothing else is admitted: the stripped document goes to the unchanged
    ``msl_v2.verify_v2.glb_check``, which still rejects every other extension.
    """
    document, tail = _glb_parts(glb)
    strengths = {}
    used = document.get('extensionsUsed')
    if used is not None or any(type(m) is dict and 'extensions' in m for m in document.get('materials') or []):
        require(used == [EMISSIVE_STRENGTH] and 'extensionsRequired' not in document, 'GLB_EXTENSION_NOT_QUALIFIED')
        materials = document.get('materials')
        require(type(materials) is list, 'GLB_EXTENSION_NOT_QUALIFIED')
        for index, material in enumerate(materials):
            require(type(material) is dict, 'GLB_MATERIAL')
            if 'extensions' not in material:
                continue
            extension = material['extensions']
            require(type(extension) is dict and set(extension) == {EMISSIVE_STRENGTH}
                    and type(extension[EMISSIVE_STRENGTH]) is dict
                    and set(extension[EMISSIVE_STRENGTH]) == {'emissiveStrength'}, 'GLB_EXTENSION_NOT_QUALIFIED')
            value = extension[EMISSIVE_STRENGTH]['emissiveStrength']
            require(type(value) in (int, float) and math.isfinite(value) and 0 < value <= 10, 'GLB_EMISSIVE_STRENGTH')
            strengths[index] = float(value)
            del material['extensions']
        require(strengths, 'GLB_EXTENSION_NOT_QUALIFIED')
        del document['extensionsUsed']
    text = json.dumps(document, separators=(',', ':'), allow_nan=False).encode('utf-8')
    text += b' ' * (-len(text) % 4)
    normalized = struct.pack('<4sII', b'glTF', 2, 20 + len(text) + len(tail)) + struct.pack('<II', len(text), 0x4E4F534A) + text + tail
    return normalized, strengths


def _to_gltf_vector(v):
    return [v[0], v[2], -v[1]]


_COMPONENT = {5121: ('B', 1), 5123: ('H', 2), 5125: ('I', 4), 5126: ('f', 4)}
_WIDTH = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}


def _rows(document, binary, index, component_types, kind):
    accessor = document['accessors'][index]
    view = document['bufferViews'][accessor['bufferView']]
    require(accessor['componentType'] in component_types and accessor['type'] == kind and 'byteStride' not in view
            and not accessor.get('normalized', False), 'GLB_GEOMETRY_ACCESSOR')
    code, size = _COMPONENT[accessor['componentType']]
    width = _WIDTH[kind]
    offset = view.get('byteOffset', 0) + accessor.get('byteOffset', 0)
    require(offset + accessor['count'] * width * size <= len(binary), 'GLB_GEOMETRY_ACCESSOR')
    flat = struct.unpack_from('<%d%s' % (accessor['count'] * width, code), binary, offset)
    return flat if width == 1 else [flat[i:i + width] for i in range(0, len(flat), width)]


def _mesh_record(document, binary, mesh_index):
    """Decode one exported mesh into the canonical Studio mesh (order-independent identity)."""
    primitive = document['meshes'][mesh_index]['primitives'][0]
    attributes = primitive['attributes']
    require(set(attributes) <= {'POSITION', 'NORMAL', 'TEXCOORD_0'}, 'GLB_GEOMETRY_ATTRIBUTES')
    positions = _rows(document, binary, attributes['POSITION'], (5126,), 'VEC3')
    normals = _rows(document, binary, attributes['NORMAL'], (5126,), 'VEC3') if 'NORMAL' in attributes else None
    uvs = _rows(document, binary, attributes['TEXCOORD_0'], (5126,), 'VEC2') if 'TEXCOORD_0' in attributes else None
    indices = list(_rows(document, binary, primitive['indices'], (5121, 5123, 5125), 'SCALAR'))
    try:
        return mesh_convert.canonical_mesh(positions, indices, normals, uvs, source_sha256='0' * 64)
    except mesh_convert.MeshRejected as rejected:
        raise NativeMismatch('GLB_GEOMETRY', rejected.code) from None


def _check_geometry(key, want, record):
    topology = record['topology']
    require(record['triangle_count'] == want['triangles'], 'GLB_GEOMETRY_TRIANGLES', key)
    require(topology['components'] == 1 and topology['oriented'] and topology['nonmanifold_edges'] == 0
            and topology['coincident_faces'] == 0 and topology['opposed_face_pairs'] == 0, 'GLB_GEOMETRY_TOPOLOGY', key)
    if want['op'] == 'plane.v1':
        require(topology['boundary_edges'] == 4 and not topology['closed'], 'GLB_GEOMETRY_TOPOLOGY', key)
        hx, hy, _ = want['half']
        require(near(topology['surface_area_m2'], 4 * hx * hy), 'GLB_GEOMETRY_AREA', key)
    else:
        require(topology['watertight'] and topology['genus'] == want.get('genus', GENUS[want['op']])
                and topology['orientation'] == 'outward', 'GLB_GEOMETRY_TOPOLOGY', key)
        require(near(topology['signed_volume_m3'], want['volume'], 2e-4), 'GLB_GEOMETRY_VOLUME', key)
    hx, hy, hz = want['half']
    require(near_vec(record['bounds_m']['max'], [hx, hy, hz], 1e-4) and near_vec(record['bounds_m']['min'], [-hx, -hy, -hz], 1e-4),
            'GLB_GEOMETRY_BOUNDS', key)
    if record['normals'] is not None:
        require(record['normal_report']['follow_winding'], 'GLB_GEOMETRY_NORMALS', key)
    if 'bound_geometry' in want:
        # A bound mesh must be the bound arrays themselves, not merely something with the same counts and volume.
        from ..asset_intelligence import mesh_binding
        triangles = [record['indices'][i:i + 3] for i in range(0, len(record['indices']), 3)]
        require(mesh_binding.geometry_digest(record['positions'], triangles) == want['bound_geometry'], 'GLB_GEOMETRY_BOUND_ARRAYS', key)


def check_glb(plan, glb, bound=None):
    expected = expectations(plan, bound)
    normalized, strengths = qualify_glb_extensions(glb)
    try:
        structural = verify_v2.glb_check(normalized)
    except NativeMismatch:
        raise
    except ValueError as exc:
        raise NativeMismatch('GLB_STRUCTURE', str(exc)) from None
    document, tail = _glb_parts(normalized)
    binary = tail[8:]
    accessors = document['accessors']
    views = document['bufferViews']

    def read(index, components):
        accessor = accessors[index]
        view = views[accessor['bufferView']]
        require('byteStride' not in view and accessor['componentType'] == 5126, 'GLB_ANIMATION_ACCESSOR')
        offset = view.get('byteOffset', 0) + accessor.get('byteOffset', 0)
        flat = struct.unpack_from('<%df' % (accessor['count'] * components), binary, offset)
        return [list(flat[i:i + components]) for i in range(0, len(flat), components)]

    nodes = document['nodes']
    names = [n.get('name') for n in nodes]
    require(len(set(names)) == len(names) and set(names) == set(expected['nodes']), 'GLB_NODE_SET')
    index_of = {name: i for i, name in enumerate(names)}
    parent_of = {}
    for i, node in enumerate(nodes):
        for child in node.get('children', []):
            parent_of[names[child]] = names[i]
    require(all(parent_of.get(key) == want['parent'] for key, want in expected['nodes'].items()), 'GLB_HIERARCHY')
    scenes = document.get('scenes')
    require(type(scenes) is list and len(scenes) == 1 and document.get('scene', 0) == 0
            and sorted(scenes[0].get('nodes', [])) == sorted(index_of[k] for k, w in expected['nodes'].items() if w['parent'] is None),
            'GLB_SCENE_ROOTS')

    materials = document.get('materials') or []
    material_names = [m.get('name') for m in materials]
    require(sorted(material_names) == expected['used_materials'], 'GLB_MATERIAL_SET')
    for index, material in enumerate(materials):
        want = expected['materials'][material['name']]
        pbr = material.get('pbrMetallicRoughness') or {}
        base = pbr.get('baseColorFactor', [1, 1, 1, 1])
        require(type(base) is list and len(base) == 4 and near_vec(base[:3], want['base_color']) and near(base[3], 1)
                and near(pbr.get('metallicFactor', 1), want['metallic'])
                and near(pbr.get('roughnessFactor', 1), want['roughness']), 'GLB_MATERIAL_VALUES', material['name'])
        factor = material.get('emissiveFactor', [0, 0, 0])
        strength = strengths.get(index, 1.0)
        require(type(factor) is list and near_vec([f * strength for f in factor],
                                                  [c * want['emission_strength'] for c in want['emission_color']]),
                'GLB_EMISSION', material['name'])
        require(not {'normalTexture', 'occlusionTexture', 'emissiveTexture'} & set(material)
                and not {'baseColorTexture', 'metallicRoughnessTexture'} & set(pbr), 'GLB_UNEXPECTED_TEXTURE')
    require(not document.get('images') and not document.get('textures') and not document.get('samplers')
            and not document.get('skins') and not document.get('cameras'), 'GLB_UNEXPECTED_CONTENT')

    meshes = document['meshes']
    mesh_of_owner = {}
    triangles = 0
    for key, want in expected['nodes'].items():
        node = nodes[index_of[key]]
        translation = node.get('translation', [0, 0, 0])
        scale = node.get('scale', [1, 1, 1])
        rotation = node.get('rotation', [0, 0, 0, 1])
        qx, qy, qz, qw = want['rotation_xyzw']
        want_rotation = [qx, qz, -qy, qw]
        require('matrix' not in node and near_vec(translation, _to_gltf_vector(want['location']))
                and near_vec(scale, [want['scale'][0], want['scale'][2], want['scale'][1]])
                and (near_vec(rotation, want_rotation) or near_vec(rotation, [-v for v in want_rotation])),
                'GLB_TRANSFORM', key)
        if want['type'] != 'MESH':
            require('mesh' not in node, 'GLB_EMPTY_HAS_MESH', key)
            continue
        require(type(node.get('mesh')) is int, 'GLB_MESH_MISSING', key)
        mesh_of_owner.setdefault(want['mesh_owner'], set()).add(node['mesh'])
        primitives = meshes[node['mesh']]['primitives']
        require(len(primitives) == 1 and 'indices' in primitives[0] and 'targets' not in primitives[0], 'GLB_PRIMITIVE', key)
        primitive = primitives[0]
        require(accessors[primitive['indices']]['count'] == 3 * want['triangles'], 'GLB_TRIANGLES', key)
        triangles += want['triangles']
        position = accessors[primitive['attributes']['POSITION']]
        hx, hy, hz = want['half']
        require(near_vec(position.get('max'), [hx, hz, hy]) and near_vec(position.get('min'), [-hx, -hz, -hy]),
                'GLB_DIMENSIONS', key)
        require(type(primitive.get('material')) is int and material_names[primitive['material']] == want['material'],
                'GLB_MATERIAL_ASSIGNMENT', key)
    require(all(len(v) == 1 for v in mesh_of_owner.values())
            and len({next(iter(v)) for v in mesh_of_owner.values()}) == len(meshes) == expected['unique_meshes'],
            'GLB_MESH_SHARING')
    # Real geometry, decoded here: topology, orientation, exact tessellated volume and bounds.
    geometry = {}
    for owner, used in mesh_of_owner.items():
        mesh_index = next(iter(used))
        geometry[mesh_index] = _mesh_record(document, binary, mesh_index)
        _check_geometry(owner, expected['nodes'][owner], geometry[mesh_index])

    fps = plan['fps']['num'] / plan['fps']['den']
    verified_samples = 0
    covered = set()
    channels_seen = []
    for animation in document.get('animations') or []:
        samplers = animation['samplers']
        for channel in animation['channels']:
            target = channel['target']
            name = names[target['node']]
            prop = {'translation': 'translation_m', 'scale': 'scale'}.get(target['path'])
            track = expected['tracks'].get(name, {}).get(prop)
            require(track is not None and (name, prop) not in covered, 'GLB_UNEXPECTED_ANIMATION', str(name))
            covered.add((name, prop))
            sampler = samplers[channel['sampler']]
            times = read(sampler['input'], 1)
            values = read(sampler['output'], 3)
            channels_seen.append({'node': name, 'path': target['path'], 'times': times, 'values': values})
            require(len(times) == len(values) >= 1, 'GLB_ANIMATION_SAMPLES', name)
            ticks = set()
            for (time,), value in zip(times, values):
                frame = time * fps
                require(abs(frame - round(frame)) <= 1e-3 and 1 <= round(frame) <= plan['end_tick'], 'GLB_ANIMATION_TIME', name)
                tick = round(frame) - 1
                want_value = track_value(track, tick)
                want_gltf = _to_gltf_vector(want_value) if prop == 'translation_m' else [want_value[0], want_value[2], want_value[1]]
                require(near_vec(value, want_gltf, 1e-3), 'GLB_ANIMATION_VALUE', name)
                ticks.add(tick)
                verified_samples += 1
            require({track['keys'][0]['tick'], track['keys'][-1]['tick']} <= ticks, 'GLB_ANIMATION_RANGE', name)
    for name, tracks in expected['tracks'].items():
        for prop, track in tracks.items():
            constant = all(k['value'] == track['keys'][0]['value'] for k in track['keys'])
            require((name, prop) in covered or constant, 'GLB_ANIMATION_MISSING', name)
    # The exporter's triangle ORDER is not stable between runs for some meshes, so file
    # bytes are not a reproducible identity. This digest covers the scene graph, the
    # canonical (order-independent) geometry, materials and every animation sample.
    semantic = {
        'nodes': sorted(({'name': names[i], 'translation': node.get('translation', [0, 0, 0]),
                          'rotation': node.get('rotation', [0, 0, 0, 1]), 'scale': node.get('scale', [1, 1, 1]),
                          'mesh': None if 'mesh' not in node else geometry[node['mesh']]['mesh_sha256'],
                          'material': None if 'mesh' not in node else material_names[meshes[node['mesh']]['primitives'][0]['material']],
                          'children': sorted(names[c] for c in node.get('children', []))}
                         for i, node in enumerate(nodes)), key=lambda item: item['name']),
        'materials': sorted(({**material, 'emissive_strength': strengths.get(i, 1.0)} for i, material in enumerate(materials)),
                            key=lambda item: item['name']),
        'animations': sorted(channels_seen, key=lambda item: (item['node'], item['path'])),
    }
    semantic_sha256 = hashlib.sha256(json.dumps(semantic, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    return {**structural, 'verified_nodes': len(nodes), 'verified_triangles': triangles, 'shared_meshes': len(meshes),
            'verified_animation_samples': verified_samples, 'animated_channels': len(covered),
            'qualified_extensions': [EMISSIVE_STRENGTH] if strengths else [],
            'geometry': {names_by_mesh: {'mesh_sha256': record['mesh_sha256'], 'watertight': record['topology']['watertight'],
                                         'signed_volume_m3': record['topology']['signed_volume_m3'],
                                         'triangles': record['triangle_count']}
                         for names_by_mesh, record in sorted((owner, geometry[next(iter(used))]) for owner, used in mesh_of_owner.items())},
            'semantic_sha256': semantic_sha256}


# ---- files -------------------------------------------------------------------

def read_artifacts(directory):
    """Exact regular-file set, no symlinks or hard links, bounded total size."""
    path = Path(directory)
    require(not path.is_symlink() and path.is_dir(), 'ARTIFACT_DIRECTORY')
    require(sorted(p.name for p in path.iterdir()) == list(EXPECTED_FILES), 'ARTIFACT_SET')
    out = {}
    total = 0
    for name in EXPECTED_FILES:
        try:
            fd = os.open(path / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            raise NativeMismatch('ARTIFACT_FILE', name) from None
        with os.fdopen(fd, 'rb') as handle:
            info = os.fstat(handle.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= LIMIT - total,
                    'ARTIFACT_FILE', name)
            data = handle.read(info.st_size + 1)
            require(len(data) == info.st_size, 'ARTIFACT_FILE', name)
        total += len(data)
        out[name] = data
    return out


def verify_run(run_directory, scene_bytes, profile, binding=None):
    """Verify one finished native run directory. Raises NativeMismatch on the first disagreement.

    ``binding`` is the mesh-binding document the run was authorized with (or None). It is recomputed
    from its own arrays here; nothing it claims is trusted.
    """
    run = Path(run_directory)
    plan = compile_scene(scene_bytes)
    bound, binding_sha256 = None, None
    if binding is not None:
        from ..asset_intelligence import mesh_binding
        try:
            bound, _ = mesh_binding.check(scene_bytes, binding)
        except mesh_binding.BindingRejected as rejected:
            raise NativeMismatch('MESH_BINDING_INVALID', rejected.code) from None
        binding_sha256 = binding['binding_sha256']
    scene_sha = hashlib.sha256(scene_bytes).hexdigest()
    files = read_artifacts(run / 'artifacts')
    digests = {name: {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in files.items()}

    def load(name):
        target = run / name
        require(not target.is_symlink() and target.is_file() and target.stat().st_size <= 8 * 1024 * 1024, 'REPORT_FILE', name)
        try:
            return json.loads(target.read_text())
        except (UnicodeError, json.JSONDecodeError):
            raise NativeMismatch('REPORT_JSON', name) from None

    evidence = load('evidence.json')
    require(evidence.get('files') == digests, 'EVIDENCE_FILE_DIGESTS')
    checks = {'evidence': check_evidence(plan, scene_sha, evidence, profile, bound, binding_sha256)}
    require(len(files['scene.blend']) >= 12 and files['scene.blend'][:7] == b'BLENDER', 'BLEND_MAGIC')
    try:
        checks['png'] = verify_v2.png_check(files['preview.png'])
    except ValueError as exc:
        raise NativeMismatch('PNG_STRUCTURE', str(exc)) from None
    checks['glb'] = check_glb(plan, files['scene.glb'], bound)
    checks['reopen'] = check_reopen(plan, load('reopen.json'), digests['scene.blend']['sha256'], profile, bound)
    if bound:
        checks['mesh_binding'] = {'binding_sha256': binding_sha256,
                                  'bound_nodes': {name: facts['mesh_sha256'] for name, facts in sorted(bound.items())}}
    return {'schema': VERIFICATION_SCHEMA, 'result': 'PASS', 'scene_id': plan['scene_id'], 'scene_file_sha256': scene_sha,
            'plan_sha256': plan['plan_sha256'], 'artifacts': digests, 'checks': checks,
            'native_render_verified': True, 'qualification': 'LOCAL_NATIVE_RENDER_VERIFIED',
            'gate5_accepted': False, 'gate6_accepted': False, 'commercial_release': 'NO_GO'}
