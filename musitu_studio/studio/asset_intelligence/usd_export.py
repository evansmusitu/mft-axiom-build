"""One-way OpenUSD projection of a compiled MSL V2 plan (interchange, not a scene language).

MUSITU Scene Language stays the only scene language and the only compiler input.
This module derives USD text (``usda``) from raw, validated MSL scene bytes so a
world can be opened by other tools. It never reads USD, never references another
file (no sublayers, references, payloads or asset paths), and its loss report
names everything the projection does not carry. Equivalence is NOT claimed.

Layout (fixed scopes, so a node id can never collide with one of them):

    /MSL/Materials/<material>      UsdPreviewSurface network
    /MSL/Prototypes/<geometry id>  class prim holding the shared gprim ``geom``
    /MSL/Nodes/<group>/.../<id>    one Xform per node and per evaluated instance
    /MSL/Lights/<id>, /MSL/Cameras/<id>

Every geometry node and every grid instance is an instanceable Xform inheriting
its prototype class, so the USD prototype count equals the MSL unique-mesh count.
"""
import math
import re

from .registry import sha
from ..msl_v2.compile_plan import compile_scene
from ..msl_v2.registry import GEOMETRY

PROFILE = 'musitu.studio.usd-projection.v1'
ORACLE = 'musitu.studio.usd-oracle.v1'
IDENT = re.compile(r'[A-Za-z_][A-Za-z0-9_]*\Z')
TORUS_MAJOR, TORUS_MINOR = 32, 12            # the native Blender tessellation of torus.v1
SENSOR_MM = 36                               # Blender's default sensor width used by the trusted backend
RESOLUTION = (320, 200)
CLIP = (0.01, 20000)
TOLERANCE = 2e-5
LOSS = (
    'cylinder.v1 and sphere.v1 are analytic USD gprims; a consumer chooses the tessellation (native Blender uses 32 segments)',
    'principled.v1 is projected to UsdPreviewSurface; emissiveColor = emission_color * emission_strength is not photometrically qualified',
    'light power in watts has no qualified USD intensity mapping; inputs:intensity is 1 and musitu:power_w carries the source value',
    'STEP tracks are baked per frame; USD interpolates linearly between time samples at sub-frame times',
    'shots, the seed and the fixed world background are layer metadata only',
    'render settings (engine, samples, colour management) are not carried',
)


class UsdRejected(ValueError):
    def __init__(self, code, detail=''):
        self.code = code
        super().__init__(code + (': ' + detail if detail else ''))


def require(ok, code, detail=''):
    if not ok:
        raise UsdRejected(code, detail)


def num(value):
    value = float(value)
    require(math.isfinite(value), 'USD_NON_FINITE')
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


def vec(values):
    return '(' + ', '.join(num(v) for v in values) + ')'


def ident(value):
    require(isinstance(value, str) and IDENT.match(value) is not None, 'USD_IDENTIFIER')
    return value


def look_basis(location, target):
    """Rows x, y, z of an orientation whose -Z looks at the target with +Y as close to world +Z as possible."""
    forward = [t - l for t, l in zip(target, location)]
    length = math.sqrt(sum(v * v for v in forward))
    require(length > 1e-9, 'USD_DEGENERATE_AIM')
    z = [-v / length for v in forward]
    x = [-z[1], z[0], 0.0]                   # cross((0, 0, 1), z)
    size = math.sqrt(x[0] * x[0] + x[1] * x[1])
    x = [1.0, 0.0, 0.0] if size < 1e-9 else [x[0] / size, x[1] / size, 0.0]
    y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]]
    return [[round(v, 12) + 0.0 for v in row] for row in (x, y, z)]


def aim_matrix(location, target):
    x, y, z = look_basis(location, target)
    rows = [x + [0], y + [0], z + [0], list(location) + [1]]
    return '( ' + ', '.join(vec(row) for row in rows) + ' )'


def torus_points(major, minor):
    points = []
    for i in range(TORUS_MAJOR):
        phi = 2 * math.pi * i / TORUS_MAJOR
        for j in range(TORUS_MINOR):
            theta = 2 * math.pi * j / TORUS_MINOR
            ring = major + minor * math.cos(theta)
            points.append([round(ring * math.cos(phi), 9) + 0.0, round(ring * math.sin(phi), 9) + 0.0,
                           round(minor * math.sin(theta), 9) + 0.0])
    return points


def torus_faces():
    faces = []
    for i in range(TORUS_MAJOR):
        for j in range(TORUS_MINOR):
            a, b = i * TORUS_MINOR + j, ((i + 1) % TORUS_MAJOR) * TORUS_MINOR + j
            c, d = ((i + 1) % TORUS_MAJOR) * TORUS_MINOR + (j + 1) % TORUS_MINOR, i * TORUS_MINOR + (j + 1) % TORUS_MINOR
            faces.append((a, b, c, d))
    return faces


def half_extent(node):
    if node['op'] == 'torus.v1':
        outer = node['major_radius_m'] + node['minor_radius_m']
        return [outer, outer, node['minor_radius_m']]
    dims = list(node['dimensions_m']) + ([0] if node['op'] == 'plane.v1' else [])
    return [d / 2 for d in dims]


def _gprim(node, pad):
    half = half_extent(node)
    extent = '%sfloat3[] extent = [%s, %s]' % (pad, vec([-h for h in half]), vec(half))
    scale = ['%sdouble3 xformOp:scale = %s' % (pad, vec(node['dimensions_m'])) if node['op'] in ('box.v1', 'cylinder.v1', 'sphere.v1') else None,
             '%suniform token[] xformOpOrder = ["xformOp:scale"]' % pad if node['op'] in ('box.v1', 'cylinder.v1', 'sphere.v1') else None]
    unit = '%sfloat3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]' % pad
    if node['op'] == 'box.v1':
        return 'Cube', [unit, '%sdouble size = 1' % pad] + scale
    if node['op'] == 'cylinder.v1':
        return 'Cylinder', ['%suniform token axis = "Z"' % pad, unit, '%sdouble height = 1' % pad, '%sdouble radius = 0.5' % pad] + scale
    if node['op'] == 'sphere.v1':
        return 'Sphere', [unit, '%sdouble radius = 0.5' % pad] + scale
    if node['op'] == 'plane.v1':
        x, y = half[0], half[1]
        points, faces = [[-x, -y, 0], [x, -y, 0], [x, y, 0], [-x, y, 0]], [(0, 1, 2, 3)]
    else:
        require(node['op'] == 'torus.v1', 'USD_OPERATION')
        points, faces = torus_points(node['major_radius_m'], node['minor_radius_m']), torus_faces()
    return 'Mesh', ['%suniform bool doubleSided = 1' % pad, extent,
                    '%sint[] faceVertexCounts = [%s]' % (pad, ', '.join('4' for _ in faces)),
                    '%sint[] faceVertexIndices = [%s]' % (pad, ', '.join(str(i) for face in faces for i in face)),
                    '%spoint3f[] points = [%s]' % (pad, ', '.join(vec(p) for p in points)),
                    '%suniform token subdivisionScheme = "none"' % pad]


def track_value(track, frame):
    """Value of one MSL track at an integer frame (first key is frame 1): held outside the keys."""
    keys = track['keys']
    if frame <= keys[0]['frame']:
        return list(keys[0]['value'])
    for before, after in zip(keys, keys[1:]):
        if frame < after['frame']:
            if track['interpolation'] == 'STEP':
                return list(before['value'])
            t = (frame - before['frame']) / (after['frame'] - before['frame'])
            return [a + (b - a) * t for a, b in zip(before['value'], after['value'])]
    return list(keys[-1]['value'])


def _samples(track):
    keys = track['keys']
    if track['interpolation'] == 'STEP':
        frames = range(keys[0]['frame'], keys[-1]['frame'] + 1)
    else:
        frames = [k['frame'] for k in keys]
    return [(frame, track_value(track, frame)) for frame in frames]


def _xform(lines, pad, node, tracks):
    by_property = {t['property']: t for t in tracks}
    translation = by_property['translation_m']['keys'][0]['value'] if 'translation_m' in by_property else node['translation_m']
    scale = by_property['scale']['keys'][0]['value'] if 'scale' in by_property else node['scale']
    x, y, z, w = node['rotation_xyzw']
    lines.append('%squatd xformOp:orient = (%s, %s, %s, %s)' % (pad, num(w), num(x), num(y), num(z)))
    lines.append('%sdouble3 xformOp:scale = %s' % (pad, vec(scale)))
    if 'scale' in by_property:
        lines.append('%sdouble3 xformOp:scale.timeSamples = { %s }' % (pad, ', '.join('%d: %s' % (f, vec(v)) for f, v in _samples(by_property['scale']))))
    lines.append('%sdouble3 xformOp:translate = %s' % (pad, vec(translation)))
    if 'translation_m' in by_property:
        lines.append('%sdouble3 xformOp:translate.timeSamples = { %s }' % (pad, ', '.join('%d: %s' % (f, vec(v)) for f, v in _samples(by_property['translation_m']))))
    lines.append('%suniform token[] xformOpOrder = ["xformOp:translate", "xformOp:orient", "xformOp:scale"]' % pad)


def export_usda(scene_bytes):
    """Project raw MSL V2 scene bytes to deterministic USD text. Returns {'usda': str, 'report': dict}."""
    plan = compile_scene(scene_bytes)
    for group in ('materials', 'operations', 'lights', 'cameras'):
        for item in plan[group]:
            ident(item['id'])
    nodes = {n['id']: n for n in plan['operations']}
    children, tracks = {}, {}
    for node in plan['operations']:
        children.setdefault(node['parent'], []).append(node)
    for track in plan['tracks']:
        tracks.setdefault(track['target'], []).append(track)
    rate = plan['fps']['num'] / plan['fps']['den']
    out = ['#usda 1.0', '(', '    customLayerData = {',
           '        string musitu_plan_sha256 = "%s"' % plan['plan_sha256'],
           '        string musitu_profile = "%s"' % PROFILE,
           '        string musitu_scene_id = "%s"' % ident(plan['scene_id']),
           '        string musitu_scene_sha256 = "%s"' % plan['scene_sha256'],
           '        int64 musitu_seed = %d' % plan['seed']]
    for index, shot in enumerate(plan['shots']):
        out.append('        string musitu_shot_%d = "%s %s %d %d"' % (index, ident(shot['id']), ident(shot['camera']), shot['start_tick'], shot['end_tick']))
    out += ['        double musitu_world_grey = 0.05', '    }', '    defaultPrim = "MSL"',
            '    doc = "One-way projection of a MUSITU Scene Language V2 plan. Derived data, not a source of truth. NOT RELEASE."',
            '    endTimeCode = %d' % plan['end_tick'], '    framesPerSecond = %s' % num(rate), '    metersPerUnit = 1',
            '    startTimeCode = 1', '    timeCodesPerSecond = %s' % num(rate), '    upAxis = "Z"', ')', '',
            'def Xform "MSL" (', '    kind = "assembly"', ')', '{', '    def Scope "Materials"', '    {']
    for material in plan['materials']:
        path = '/MSL/Materials/' + material['id']
        emissive = [c * material['emission_strength'] for c in material['emission_color']]
        out += ['        def Material "%s"' % material['id'], '        {',
                '            custom double musitu:emission_strength = %s' % num(material['emission_strength']),
                '            token outputs:surface.connect = <%s/surface.outputs:surface>' % path,
                '            def Shader "surface"', '            {', '                uniform token info:id = "UsdPreviewSurface"',
                '                color3f inputs:diffuseColor = %s' % vec(material['base_color']),
                '                color3f inputs:emissiveColor = %s' % vec(emissive),
                '                float inputs:metallic = %s' % num(material['metallic']),
                '                float inputs:roughness = %s' % num(material['roughness']),
                '                int inputs:useSpecularWorkflow = 0', '                token outputs:surface', '            }', '        }']
    out += ['    }', '    def Scope "Prototypes"', '    {']
    geometry = [n for n in plan['operations'] if n['op'] in GEOMETRY]
    for node in geometry:
        kind, body = _gprim(node, '                ')
        out += ['        class Xform "%s"' % node['id'], '        {', '            def %s "geom"' % kind, '            {']
        out += [line for line in body if line] + ['            }', '        }']
    out += ['    }', '    def Xform "Nodes"', '    {']
    instances = 0

    def emit(node, depth):
        nonlocal instances
        pad = '    ' * depth
        is_geometry = node['op'] in GEOMETRY
        if is_geometry:
            out.append('%sdef Xform "%s" (' % (pad, node['id']))
            out.extend(['%s    prepend inherits = </MSL/Prototypes/%s>' % (pad, node.get('prototype', node['id'])),
                        '%s    instanceable = true' % pad, '%s)' % pad])
        else:
            out.append('%sdef Xform "%s"' % (pad, node['id']))
        out.append(pad + '{')
        if is_geometry:
            out.append('%s    rel material:binding = </MSL/Materials/%s>' % (pad, node['material']))
        _xform(out, pad + '    ', node, tracks.get(node['id'], []))
        for instance in node.get('instances', []):
            prototype = nodes[instance['prototype']]
            instances += 1
            emit({'id': ident(instance['id']), 'op': prototype['op'], 'prototype': prototype['id'], 'material': prototype['material'],
                  'translation_m': instance['translation_m'], 'rotation_xyzw': instance['rotation_xyzw'], 'scale': instance['scale']}, depth + 1)
        for child in children.get(node['id'], []):
            emit(child, depth + 1)
        out.append(pad + '}')

    for root in children.get(None, []):
        emit(root, 2)
    out += ['    }', '    def Scope "Lights"', '    {']
    for light in plan['lights']:
        area = light['op'] == 'area.v1'
        out += ['        def %s "%s"' % ('DiskLight' if area else 'SphereLight', light['id']), '        {',
                '            color3f inputs:color = %s' % vec(light['color']), '            float inputs:intensity = 1',
                '            float inputs:radius = %s' % num(light['size_m'] / 2 if area else 0),
                '            custom double musitu:power_w = %s' % num(light['power_w'])]
        if area:
            out.append('            matrix4d xformOp:transform = %s' % aim_matrix(light['location_m'], light['target_m']))
            out.append('            uniform token[] xformOpOrder = ["xformOp:transform"]')
        else:
            out += ['            bool treatAsPoint = 1', '            double3 xformOp:translate = %s' % vec(light['location_m']),
                    '            uniform token[] xformOpOrder = ["xformOp:translate"]']
        out.append('        }')
    out += ['    }', '    def Scope "Cameras"', '    {']
    for camera in plan['cameras']:
        perspective = camera['op'] == 'perspective.v1'
        width = SENSOR_MM if perspective else camera['ortho_scale_m'] * 10
        out += ['        def Camera "%s"' % camera['id'], '        {', '            float2 clippingRange = %s' % vec(CLIP),
                '            float focalLength = %s' % num(camera['lens_mm'] if perspective else 50),
                '            float horizontalAperture = %s' % num(width),
                '            token projection = "%s"' % ('perspective' if perspective else 'orthographic'),
                '            float verticalAperture = %s' % num(width * RESOLUTION[1] / RESOLUTION[0]),
                '            matrix4d xformOp:transform = %s' % aim_matrix(camera['location_m'], camera['target_m']),
                '            uniform token[] xformOpOrder = ["xformOp:transform"]', '        }']
    out += ['    }', '}', '']
    text = '\n'.join(out)
    require('@' not in text, 'USD_ASSET_PATH')          # no asset path can ever be authored
    report = {'profile': PROFILE, 'scene_id': plan['scene_id'], 'scene_sha256': plan['scene_sha256'], 'plan_sha256': plan['plan_sha256'],
              'usda_sha256': sha(text.encode()), 'bytes': len(text.encode()),
              'prims': {'materials': len(plan['materials']), 'prototypes': len(geometry), 'nodes': len(plan['operations']),
                        'instances': instances, 'lights': len(plan['lights']), 'cameras': len(plan['cameras'])},
              'external_references': 0, 'loss': list(LOSS), 'equivalence': 'NOT_CLAIMED', 'round_trip': 'NOT_SUPPORTED',
              'source_of_truth': 'musitu.blender.scene.v2', 'execution_authorized': False, 'commercial_approved': False}
    return {'usda': text, 'report': report}


# ---- independent expectations, for checking what a real OpenUSD library says about the text ----

def _compose(parent, node):
    """World 3x4 matrix (rows) = parent o translate o rotate o scale."""
    x, y, z, w = node['rotation_xyzw']
    rotation = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    local = [[rotation[r][c] * node['scale'][c] for c in range(3)] + [node['translation_m'][r]] for r in range(3)]
    if parent is None:
        return local
    return [[sum(parent[r][k] * local[k][c] for k in range(3)) + (parent[r][3] if c == 3 else 0) for c in range(4)] for r in range(3)]


def world_matrices(plan):
    """World matrix of every node and evaluated instance at the rest state (first key of every track)."""
    rest = {}
    for track in plan['tracks']:
        rest.setdefault(track['target'], {})['translation_m' if track['property'] == 'translation_m' else 'scale'] = track['keys'][0]['value']
    world = {}
    for node in plan['operations']:
        world[node['id']] = _compose(world.get(node['parent']), {**node, **rest.get(node['id'], {})})
    for node in plan['operations']:
        for instance in node.get('instances', []):
            world[instance['id']] = _compose(world[node['id']], instance)
    return world


def check_oracle(scene_bytes, oracle):
    """Compare what an OpenUSD library reported about the exported text with the MSL plan.

    Raises only UsdRejected, whatever the report contains.
    """
    try:
        return _check_oracle(scene_bytes, oracle)
    except UsdRejected:
        raise
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError):
        raise UsdRejected('USD_ORACLE_SHAPE') from None


def _check_oracle(scene_bytes, oracle):
    plan = compile_scene(scene_bytes)
    exported = export_usda(scene_bytes)
    require(oracle.get('schema') == ORACLE and oracle.get('imported') is True, 'USD_ORACLE_IMPORT')
    require(oracle.get('usda_sha256') == exported['report']['usda_sha256'], 'USD_ORACLE_INPUT')
    require(oracle['up_axis'] == 'Z' and oracle['meters_per_unit'] == 1 and oracle['default_prim'] == '/MSL', 'USD_ORACLE_STAGE')
    rate = plan['fps']['num'] / plan['fps']['den']
    require(abs(oracle['fps'] - rate) < 1e-9 and oracle['time_codes'] == [1, plan['end_tick']], 'USD_ORACLE_TIME')
    require(oracle['external_references'] == [] and oracle['sublayers'] == [], 'USD_ORACLE_EXTERNAL')
    prims = {p['path']: p for p in oracle['prims']}
    world = world_matrices(plan)
    nodes = {n['id']: n for n in plan['operations']}
    paths = {}
    for node in plan['operations']:
        paths[node['id']] = (paths[node['parent']] if node['parent'] else '/MSL/Nodes') + '/' + node['id']
        for instance in node.get('instances', []):
            paths[instance['id']] = paths[node['id']] + '/' + instance['id']
    unique = set()
    for name, matrix in world.items():
        prim = prims.get(paths[name])
        require(prim is not None and prim['type'] == 'Xform', 'USD_ORACLE_NODE_MISSING', name)
        require(all(abs(prim['world_matrix'][r][c] - matrix[r][c]) <= TOLERANCE * max(1, abs(matrix[r][c])) for r in range(3) for c in range(4)),
                'USD_ORACLE_TRANSFORM', name)
        source = nodes.get(name)
        owner = source if source is not None else next(nodes[i['prototype']] for n in plan['operations'] for i in n.get('instances', []) if i['id'] == name)
        if owner['op'] in GEOMETRY:
            unique.add(owner['id'])
            require(prim['instance'] is True and prim.get('material') == '/MSL/Materials/' + owner['material'], 'USD_ORACLE_BINDING', name)
            half = half_extent(owner)
            corners = [[sum(matrix[r][c] * (sx, sy, sz)[c] for c in range(3)) + matrix[r][3] for r in range(3)]
                       for sx in (-half[0], half[0]) for sy in (-half[1], half[1]) for sz in (-half[2], half[2])]
            low, high = [min(c[a] for c in corners) for a in range(3)], [max(c[a] for c in corners) for a in range(3)]
            require(all(abs(a - b) <= 1e-4 * max(1, abs(b)) for a, b in zip(prim['world_bounds'][0] + prim['world_bounds'][1], low + high)),
                    'USD_ORACLE_BOUNDS', name)
        else:
            require(prim['instance'] is False, 'USD_ORACLE_GROUP', name)
    require(oracle['prototype_count'] == len(unique), 'USD_ORACLE_PROTOTYPES')
    expected_nodes = {p for p in prims if p.startswith('/MSL/Nodes/')}
    require(expected_nodes == set(paths.values()), 'USD_ORACLE_NODE_SET')
    # The whole stage is exactly what the projection authors: no prim may appear anywhere else either.
    everything = ({'/MSL', '/MSL/Materials', '/MSL/Prototypes', '/MSL/Nodes', '/MSL/Lights', '/MSL/Cameras'}
                  | set(paths.values())
                  | {'/MSL/Materials/' + m['id'] for m in plan['materials']}
                  | {'/MSL/Materials/%s/surface' % m['id'] for m in plan['materials']}
                  | {'/MSL/Lights/' + l['id'] for l in plan['lights']} | {'/MSL/Cameras/' + c['id'] for c in plan['cameras']})
    require(set(prims) == everything and len(oracle['prims']) == len(prims), 'USD_ORACLE_PRIM_SET')
    require(set(oracle['shaders']) == {'/MSL/Materials/%s/surface' % m['id'] for m in plan['materials']}, 'USD_ORACLE_PRIM_SET')
    for track in plan['tracks']:
        prim = prims[paths[track['target']]]
        attribute = 'xformOp:translate' if track['property'] == 'translation_m' else 'xformOp:scale'
        samples = {int(t): v for t, v in prim.get('time_samples', {}).get(attribute, [])}
        require(samples, 'USD_ORACLE_TRACK_MISSING', track['target'])
        for frame, value in prim['evaluated'][attribute]:
            want = track_value(track, int(frame))
            require(len(value) == 3 and all(abs(a - b) <= TOLERANCE for a, b in zip(value, want)), 'USD_ORACLE_TRACK_VALUE', track['target'])
        require(len(prim['evaluated'][attribute]) == plan['end_tick'], 'USD_ORACLE_TRACK_RANGE', track['target'])
        # The authored samples themselves, not only what they evaluate to.
        authored = _samples(track)
        require(sorted(samples) == [frame for frame, _ in authored], 'USD_ORACLE_TRACK_SAMPLES', track['target'])
        for frame, want in authored:
            require(len(samples[frame]) == 3 and all(abs(a - b) <= TOLERANCE for a, b in zip(samples[frame], want)),
                    'USD_ORACLE_TRACK_SAMPLES', track['target'])
    for group, scope, kinds in (('lights', 'Lights', {'area.v1': 'DiskLight', 'point.v1': 'SphereLight'}),
                                ('cameras', 'Cameras', {'perspective.v1': 'Camera', 'ortho.v1': 'Camera'})):
        for item in plan[group]:
            prim = prims.get('/MSL/%s/%s' % (scope, item['id']))
            require(prim is not None and prim['type'] == kinds[item['op']], 'USD_ORACLE_RIG_MISSING', item['id'])
            require(all(abs(a - b) <= TOLERANCE * max(1, abs(b)) for a, b in zip(prim['world_translation'], item['location_m'])), 'USD_ORACLE_RIG_PLACE', item['id'])
            if 'target_m' in item:
                aim = [t - l for t, l in zip(item['target_m'], item['location_m'])]
                size = math.sqrt(sum(v * v for v in aim))
                require(all(abs(a - b / size) <= 1e-5 for a, b in zip(prim['world_minus_z'], aim)), 'USD_ORACLE_RIG_AIM', item['id'])
    for material in plan['materials']:
        shader = oracle['shaders'].get('/MSL/Materials/%s/surface' % material['id'])
        require(shader is not None and shader['id'] == 'UsdPreviewSurface', 'USD_ORACLE_MATERIAL', material['id'])
        inputs = shader['inputs']
        emissive = [c * material['emission_strength'] for c in material['emission_color']]
        require(set(inputs) == {'diffuseColor', 'emissiveColor', 'metallic', 'roughness', 'useSpecularWorkflow'}
                and len(inputs['diffuseColor']) == 3 and len(inputs['emissiveColor']) == 3
                and all(abs(a - b) <= 1e-6 for a, b in zip(inputs['diffuseColor'], material['base_color']))
                and all(abs(a - b) <= 1e-5 * max(1, abs(b)) for a, b in zip(inputs['emissiveColor'], emissive))
                and abs(inputs['metallic'] - material['metallic']) <= 1e-6
                and abs(inputs['roughness'] - material['roughness']) <= 1e-6
                and type(inputs['useSpecularWorkflow']) is int and inputs['useSpecularWorkflow'] == 0,
                'USD_ORACLE_MATERIAL_VALUE', material['id'])
    return {'profile': PROFILE, 'oracle': ORACLE, 'usd_version': oracle['usd_version'], 'usda_sha256': exported['report']['usda_sha256'],
            'plan_sha256': plan['plan_sha256'], 'nodes_checked': len(world), 'prototypes': len(unique), 'tracks_checked': len(plan['tracks']),
            'status': 'USD_PROJECTION_STRUCTURALLY_VERIFIED', 'equivalence': 'NOT_CLAIMED'}
