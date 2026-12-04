"""Offline tests for bounded GLB -> canonical mesh conversion. Synthetic geometry only."""
import copy
import hashlib
import json
import math
import random
import struct
import unittest

from musitu_studio.studio.asset_intelligence import mesh_convert as mc
from musitu_studio.studio.asset_intelligence.glb_preflight import inspect_glb
from musitu_studio.studio.msl_v21.assets import sanitize_glb


def f32(x):
    return struct.unpack('<f', struct.pack('<f', x))[0]


def build_glb(positions, indices, normals=None, uvs=None, *, index_format='H', mutate=None, raw_json=None,
              tail=b'', asset=None, gap=0):
    """Assemble a GLB in the accepted profile; ``mutate(document)`` edits the JSON first."""
    positions = [tuple(f32(v) for v in p) for p in positions]
    blocks = [('POSITION', struct.pack('<%df' % (3 * len(positions)), *[v for p in positions for v in p]), 'VEC3', len(positions))]
    if normals is not None:
        blocks.append(('NORMAL', struct.pack('<%df' % (3 * len(normals)), *[v for n in normals for v in n]), 'VEC3', len(normals)))
    if uvs is not None:
        blocks.append(('TEXCOORD_0', struct.pack('<%df' % (2 * len(uvs)), *[v for t in uvs for v in t]), 'VEC2', len(uvs)))
    index_bytes = struct.pack('<%d%s' % (len(indices), index_format), *indices)
    views = []
    accessors = []
    attributes = {}
    offset = 0
    for slot, (name, data, kind, count) in enumerate(blocks):
        views.append({'buffer': 0, 'byteOffset': offset, 'byteLength': len(data), 'target': 34962})
        accessor = {'bufferView': slot, 'componentType': 5126, 'count': count, 'type': kind}
        if name == 'POSITION':
            columns = list(zip(*positions))
            accessor['min'] = [min(c) for c in columns]
            accessor['max'] = [max(c) for c in columns]
        accessors.append(accessor)
        attributes[name] = slot
        offset += len(data)
    views.append({'buffer': 0, 'byteOffset': offset + gap, 'byteLength': len(index_bytes), 'target': 34963})
    accessors.append({'bufferView': len(blocks), 'componentType': 5123 if index_format == 'H' else 5125,
                      'count': len(indices), 'type': 'SCALAR'})
    length = offset + gap + len(index_bytes)
    binary = b''.join(b[1] for b in blocks) + b'\0' * gap + index_bytes + b'\0' * (-length % 4) + tail
    document = {'asset': asset or {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0]}], 'nodes': [{'mesh': 0}],
                'meshes': [{'primitives': [{'attributes': attributes, 'indices': len(blocks)}]}],
                'buffers': [{'byteLength': length}], 'bufferViews': views, 'accessors': accessors}
    if mutate:
        mutate(document)
    text = raw_json if raw_json is not None else json.dumps(document, separators=(',', ':')).encode()
    text += b' ' * (-len(text) % 4)
    return (struct.pack('<4sII', b'glTF', 2, 28 + len(text) + len(binary)) + struct.pack('<II', len(text), 0x4E4F534A)
            + text + struct.pack('<II', len(binary), 0x004E4942) + binary)


TRIANGLE = ([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [0, 1, 2])
# Unit right tetrahedron, outward winding, in glTF space.
TETRA_P = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
TETRA_I = [0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3]


def cube(size=2.0):
    """24-vertex cube with per-face normals and UVs (attribute seams on every edge)."""
    h = size / 2
    faces = [((1, 0, 0), (0, 1, 0), (0, 0, 1)), ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
             ((0, 1, 0), (0, 0, 1), (1, 0, 0)), ((0, -1, 0), (1, 0, 0), (0, 0, 1)),
             ((0, 0, 1), (1, 0, 0), (0, 1, 0)), ((0, 0, -1), (0, 1, 0), (1, 0, 0))]
    positions, normals, uvs, indices = [], [], [], []
    for n, u, v in faces:
        base = len(positions)
        for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            positions.append(tuple(h * (n[i] + su * u[i] + sv * v[i]) for i in range(3)))
            normals.append(tuple(float(x) for x in n))
            uvs.append(((su + 1) / 2, (sv + 1) / 2))
        indices += [base, base + 1, base + 2, base, base + 2, base + 3]
    return positions, indices, normals, uvs


def torus(major=8, minor=5, R=2.0, r=0.5):
    positions, indices = [], []
    for i in range(major):
        a = 2 * math.pi * i / major
        for j in range(minor):
            b = 2 * math.pi * j / minor
            positions.append(((R + r * math.cos(b)) * math.cos(a), r * math.sin(b), (R + r * math.cos(b)) * math.sin(a)))
    for i in range(major):
        for j in range(minor):
            p0 = i * minor + j
            p1 = ((i + 1) % major) * minor + j
            p2 = ((i + 1) % major) * minor + (j + 1) % minor
            p3 = i * minor + (j + 1) % minor
            indices += [p0, p1, p2, p0, p2, p3]
    return positions, indices


def grid(n):
    positions = [(x, 0, z) for z in range(n + 1) for x in range(n + 1)]
    indices = []
    for z in range(n):
        for x in range(n):
            a = z * (n + 1) + x
            indices += [a, a + n + 1, a + 1, a + 1, a + n + 1, a + n + 2]
    return positions, indices


class ConversionTests(unittest.TestCase):
    def test_base_profile_matches_both_existing_inspectors(self):
        raw = build_glb(*TRIANGLE)
        record = mc.convert_glb(raw)
        self.assertEqual(record['schema'], 'musitu.studio.canonical-mesh.v1')
        self.assertEqual((record['vertex_count'], record['triangle_count']), (3, 1))
        self.assertEqual(record['source_sha256'], hashlib.sha256(raw).hexdigest())
        preflight = inspect_glb(raw)
        self.assertEqual((preflight['vertices'], preflight['triangles']), (3, 1))
        sanitized = sanitize_glb(raw)
        # Independent parser, glTF space: map through the documented axis conversion.
        mapped = sorted((x, -z if z else 0.0, y) for x, y, z in sanitized['positions'])
        self.assertEqual(sorted(tuple(p) for p in record['positions']), mapped)
        self.assertFalse(record['execution_authorized'])
        self.assertFalse(record['commercial_approved'])
        self.assertEqual(record['status'], 'CONVERTED_QUARANTINED')
        self.assertEqual(record['native_import'], 'DISABLED')

    def test_axis_conversion_is_a_proper_rotation_applied_once(self):
        positions, indices, normals, uvs = cube()
        record = mc.convert_glb(build_glb(positions, indices, normals, uvs))
        source = {tuple(f32(v) for v in p): n for p, n in zip(positions, normals)}
        for p, n in zip(record['positions'], record['normals']):
            x, y, z = p
            # inverse mapping msl(x,y,z) -> gltf(x,z,-y)
            original = (x, z, -y if y else 0.0)
            self.assertIn(original, {k for k in source})
        # +Y (glTF up) must become +Z (Studio up); -Z (glTF forward-ish) becomes +Y.
        up = mc.convert_glb(build_glb([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [0, 1, 2]))
        self.assertEqual(up['bounds_m']['max'], [1.0, 0.0, 1.0])
        forward = mc.convert_glb(build_glb([(0, 0, 0), (1, 0, 0), (0, 0, -1)], [0, 1, 2]))
        self.assertEqual(forward['bounds_m']['max'], [1.0, 1.0, 0.0])
        self.assertEqual(record['space']['axis_conversion'], 'gltf(x,y,z)->msl(x,-z,y)')

    def test_winding_and_volume_are_preserved(self):
        record = mc.convert_glb(build_glb(TETRA_P, TETRA_I))
        t = record['topology']
        self.assertTrue(t['watertight'])
        self.assertEqual(t['orientation'], 'outward')
        self.assertAlmostEqual(t['signed_volume_m3'], 1 / 6, places=6)
        self.assertEqual((t['euler_characteristic'], t['genus'], t['components']), (2, 0, 1))
        flipped = [i for tri in zip(TETRA_I[0::3], TETRA_I[2::3], TETRA_I[1::3]) for i in tri]
        inward = mc.convert_glb(build_glb(TETRA_P, flipped))
        self.assertEqual(inward['topology']['orientation'], 'inward')
        self.assertAlmostEqual(inward['topology']['signed_volume_m3'], -1 / 6, places=6)
        self.assertNotEqual(inward['mesh_sha256'], record['mesh_sha256'])

    def test_unit_normalization_from_trusted_allowlist(self):
        raw = build_glb([(0, 0, 0), (100, 0, 0), (0, 100, 0)], [0, 1, 2])
        metres = mc.convert_glb(raw)
        centimetres = mc.convert_glb(raw, unit='cm')
        self.assertEqual(metres['bounds_m']['max'], [100.0, 0.0, 100.0])
        self.assertEqual(centimetres['bounds_m']['max'], [1.0, 0.0, 1.0])
        self.assertEqual(centimetres['space']['metres_per_source_unit'], [1, 100])
        inches = mc.convert_glb(raw, unit='in')
        self.assertEqual(inches['bounds_m']['max'][0], f32(100 * 254 / 10000))
        for unit in ('km', 'parsec', None, 1, 'M', ''):
            with self.subTest(unit=unit), self.assertRaises(mc.MeshRejected):
                mc.convert_glb(raw, unit=unit)
        big = build_glb([(0, 0, 0), (2000, 0, 0), (0, 2000, 0)], [0, 1, 2])
        with self.assertRaises(mc.MeshRejected) as caught:
            mc.convert_glb(big)
        self.assertEqual(caught.exception.code, 'MESH_COORDINATE_BOUNDS')
        self.assertEqual(mc.convert_glb(big, unit='mm')['bounds_m']['max'], [2.0, 0.0, 2.0])

    def test_identity_is_invariant_to_numbering_order_and_rotation(self):
        positions, indices, normals, uvs = cube()
        base = mc.convert_glb(build_glb(positions, indices, normals, uvs))
        rng = random.Random(2099)
        for _ in range(12):
            order = list(range(len(positions)))
            rng.shuffle(order)
            new_index = {old: new for new, old in enumerate(order)}
            triangles = [tuple(new_index[i] for i in indices[k:k + 3]) for k in range(0, len(indices), 3)]
            rng.shuffle(triangles)
            triangles = [t[s:] + t[:s] for t, s in ((t, rng.randrange(3)) for t in triangles)]
            other = mc.convert_glb(build_glb([positions[i] for i in order], [i for t in triangles for i in t],
                                             [normals[i] for i in order], [uvs[i] for i in order]))
            self.assertEqual(other['mesh_sha256'], base['mesh_sha256'])
            self.assertEqual(other['positions'], base['positions'])
            self.assertEqual(other['indices'], base['indices'])
            self.assertNotEqual(other['source_sha256'], base['source_sha256'])

    def test_exact_duplicate_vertices_are_welded_and_unreferenced_removed(self):
        positions = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (9, 9, 9)]
        record = mc.convert_glb(build_glb(positions, [0, 1, 2, 3, 5, 4]))
        self.assertEqual(record['vertex_count'], 4)
        self.assertEqual(record['welding'], {'source_vertices': 7, 'duplicate_vertices_welded': 2,
                                             'unreferenced_vertices_removed': 1, 'canonical_vertices': 4,
                                             'source_index_component': 'u16'})
        clean = mc.convert_glb(build_glb([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)], [0, 1, 2, 1, 3, 2]))
        self.assertEqual(record['mesh_sha256'], clean['mesh_sha256'])
        # A seam (same position, different normal) must NOT be welded away.
        seam = mc.convert_glb(build_glb([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)],
                                        [0, 1, 2, 3, 5, 4],
                                        normals=[(0, 0, 1)] * 3 + [(0, 1, 0)] * 3))
        self.assertEqual(seam['vertex_count'], 6)
        self.assertEqual(seam['topology']['position_vertices'], 4)

    def test_topology_reports(self):
        positions, indices, normals, uvs = cube()
        c = mc.convert_glb(build_glb(positions, indices, normals, uvs))['topology']
        self.assertEqual((c['position_vertices'], c['edges'], c['faces']), (8, 18, 12))
        self.assertTrue(c['watertight'])
        self.assertEqual((c['genus'], c['boundary_edges'], c['nonmanifold_edges']), (0, 0, 0))
        self.assertAlmostEqual(c['signed_volume_m3'], 8.0, places=5)
        self.assertAlmostEqual(c['surface_area_m2'], 24.0, places=5)
        t = mc.convert_glb(build_glb(*torus()))['topology']
        self.assertEqual((t['euler_characteristic'], t['genus'], t['watertight']), (0, 1, True))
        g = mc.convert_glb(build_glb(*grid(6)))['topology']
        self.assertEqual((g['boundary_edges'], g['closed'], g['oriented'], g['genus']), (24, False, True, None))
        self.assertIsNone(g['signed_volume_m3'])
        fin = mc.convert_glb(build_glb([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1)],
                                       [0, 1, 2, 1, 0, 3, 0, 1, 4]))['topology']
        self.assertEqual(fin['nonmanifold_edges'], 1)
        self.assertFalse(fin['watertight'])
        two = mc.convert_glb(build_glb(TETRA_P + [(p[0] + 5, p[1], p[2]) for p in TETRA_P],
                                       TETRA_I + [i + 4 for i in TETRA_I]))['topology']
        self.assertEqual((two['components'], two['genus'], two['watertight']), (2, None, True))
        mixed = list(TETRA_I)
        mixed[0:3] = [0, 1, 2]
        bad = mc.convert_glb(build_glb(TETRA_P, mixed))['topology']
        self.assertGreater(bad['inconsistent_edges'], 0)
        self.assertFalse(bad['oriented'])
        self.assertEqual(bad['orientation'], 'undetermined')
        double = mc.convert_glb(build_glb([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [0, 1, 2, 0, 2, 1]))['topology']
        self.assertEqual(double['opposed_face_pairs'], 1)

    def test_normals_and_uvs_when_supported(self):
        positions, indices, normals, uvs = cube()
        record = mc.convert_glb(build_glb(positions, indices, normals, uvs))
        self.assertEqual(set(record['attributes']), {'position', 'normal', 'uv0'})
        self.assertTrue(record['normal_report']['follow_winding'])
        self.assertTrue(record['uv0_report']['in_unit_square'])
        self.assertEqual(mc.lossy_channels(record), ['normal', 'uv0'])
        inverted = mc.convert_glb(build_glb(positions, indices, [tuple(-x for x in n) for n in normals], uvs))
        self.assertFalse(inverted['normal_report']['follow_winding'])
        self.assertEqual(inverted['normal_report']['corners_following_winding'], 0)
        tiled = mc.convert_glb(build_glb(positions, indices, normals, [(u * 3, v * 3) for u, v in uvs]))
        self.assertFalse(tiled['uv0_report']['in_unit_square'])
        only_uv = mc.convert_glb(build_glb(positions, indices, None, uvs))
        self.assertEqual(set(only_uv['attributes']), {'position', 'uv0'})
        self.assertIsNone(only_uv['normals'])
        for bad_normals, code in (([(0, 0, 2.0)] * 24, 'MESH_NORMAL_NOT_UNIT'), ([(0, 0, 0)] * 24, 'MESH_NORMAL_NOT_UNIT')):
            with self.assertRaises(mc.MeshRejected) as caught:
                mc.convert_glb(build_glb(positions, indices, bad_normals, uvs))
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(mc.MeshRejected) as caught:
            mc.convert_glb(build_glb(positions, indices, normals, [(u * 500, v) for u, v in uvs]))
        self.assertEqual(caught.exception.code, 'MESH_UV_BOUNDS')
        for nan_block in ('normals', 'uvs'):
            n2 = [tuple(n) for n in normals]
            u2 = [tuple(u) for u in uvs]
            if nan_block == 'normals':
                n2[0] = (float('nan'), 0, 1)
            else:
                u2[0] = (float('inf'), 0)
            with self.subTest(block=nan_block), self.assertRaises(mc.MeshRejected):
                mc.convert_glb(build_glb(positions, indices, n2, u2))

    def test_inert_names_and_declared_metadata_are_bounded_and_never_trusted(self):
        def named(d):
            for key in ('scenes', 'nodes', 'meshes', 'buffers', 'bufferViews', 'accessors'):
                for item in d[key]:
                    item['name'] = 'Any label'
        raw = build_glb(*TRIANGLE, mutate=named, asset={'version': '2.0', 'generator': 'Synthetic test writer',
                                                        'copyright': 'none', 'minVersion': '2.0'})
        record = mc.convert_glb(raw)
        self.assertEqual(record['declared_metadata'], {'generator': 'Synthetic test writer', 'copyright': 'none'})
        self.assertEqual(record['mesh_sha256'], mc.convert_glb(build_glb(*TRIANGLE))['mesh_sha256'])
        for asset in ({'version': '2.0', 'generator': 'x' * 257}, {'version': '2.0', 'generator': 'a\nb'},
                      {'version': '2.0', 'minVersion': '2.1'}, {'version': '2.0', 'extras': {}},
                      {'version': '1.0'}, {'version': 2}, {'version': '2.0', 'copyright': 7}):
            with self.subTest(asset=asset), self.assertRaises(mc.MeshRejected):
                mc.convert_glb(build_glb(*TRIANGLE, asset=asset))
        for label in ('x' * 129, 'tab\there', 5, None):
            with self.subTest(label=label), self.assertRaises(mc.MeshRejected):
                mc.convert_glb(build_glb(*TRIANGLE, mutate=lambda d: d['meshes'][0].update(name=label)))


class RejectionTests(unittest.TestCase):
    def assertRejected(self, raw, code=None):
        with self.assertRaises(mc.MeshRejected) as caught:
            mc.convert_glb(raw)
        if code:
            self.assertEqual(caught.exception.code, code)

    def test_unsupported_document_features(self):
        mutations = {
            'extensionsUsed': lambda d: d.update(extensionsUsed=['KHR_draco_mesh_compression']),
            'extensionsRequired': lambda d: d.update(extensionsRequired=['KHR_mesh_quantization']),
            'extensions': lambda d: d.update(extensions={}),
            'extras': lambda d: d.update(extras={'script': 'import os'}),
            'images': lambda d: d.update(images=[{'uri': 'file:///etc/passwd'}]),
            'textures': lambda d: d.update(textures=[]),
            'materials': lambda d: d.update(materials=[{}]),
            'samplers': lambda d: d.update(samplers=[]),
            'skins': lambda d: d.update(skins=[]),
            'animations': lambda d: d.update(animations=[]),
            'cameras': lambda d: d.update(cameras=[]),
            'buffer uri': lambda d: d['buffers'][0].update(uri='https://example.invalid/a.bin'),
            'data uri': lambda d: d['buffers'][0].update(uri='data:application/octet-stream;base64,AAAA'),
            'second buffer': lambda d: d['buffers'].append({'byteLength': 4}),
            'node translation': lambda d: d['nodes'][0].update(translation=[1, 0, 0]),
            'node rotation': lambda d: d['nodes'][0].update(rotation=[0, 0, 0, 1]),
            'node scale': lambda d: d['nodes'][0].update(scale=[1, 1, 1]),
            'node matrix': lambda d: d['nodes'][0].update(matrix=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]),
            'node children': lambda d: d['nodes'][0].update(children=[0]),
            'node camera': lambda d: d['nodes'][0].update(camera=0),
            'node skin': lambda d: d['nodes'][0].update(skin=0),
            'second node': lambda d: d['nodes'].append({'mesh': 0}),
            'second mesh': lambda d: d['meshes'].append(copy.deepcopy(d['meshes'][0])),
            'second primitive': lambda d: d['meshes'][0]['primitives'].append(copy.deepcopy(d['meshes'][0]['primitives'][0])),
            'second scene': lambda d: d['scenes'].append({'nodes': [0]}),
            'scene two roots': lambda d: d['scenes'][0].update(nodes=[0, 0]),
            'mesh weights': lambda d: d['meshes'][0].update(weights=[0.5]),
            'morph targets': lambda d: d['meshes'][0]['primitives'][0].update(targets=[{'POSITION': 0}]),
            'primitive material': lambda d: d['meshes'][0]['primitives'][0].update(material=0),
            'primitive extensions': lambda d: d['meshes'][0]['primitives'][0].update(extensions={'KHR_draco_mesh_compression': {}}),
            'mode lines': lambda d: d['meshes'][0]['primitives'][0].update(mode=1),
            'mode strip': lambda d: d['meshes'][0]['primitives'][0].update(mode=5),
            'no indices': lambda d: d['meshes'][0]['primitives'][0].pop('indices'),
            'tangent': lambda d: d['meshes'][0]['primitives'][0]['attributes'].update(TANGENT=0),
            'color': lambda d: d['meshes'][0]['primitives'][0]['attributes'].update(COLOR_0=0),
            'joints': lambda d: d['meshes'][0]['primitives'][0]['attributes'].update(JOINTS_0=0),
            'second uv': lambda d: d['meshes'][0]['primitives'][0]['attributes'].update(TEXCOORD_1=0),
            'custom attribute': lambda d: d['meshes'][0]['primitives'][0]['attributes'].update(_SCRIPT=0),
            'no position': lambda d: d['meshes'][0]['primitives'][0]['attributes'].pop('POSITION'),
            'sparse': lambda d: d['accessors'][0].update(sparse={'count': 1}),
            'normalized': lambda d: d['accessors'][0].update(normalized=True),
            'accessor offset': lambda d: d['accessors'][0].update(byteOffset=4),
            'accessor extras': lambda d: d['accessors'][0].update(extras={}),
            'byte stride': lambda d: d['bufferViews'][0].update(byteStride=16),
            'view extras': lambda d: d['bufferViews'][0].update(extensions={}),
            'wrong target': lambda d: d['bufferViews'][0].update(target=34963),
            'wrong index target': lambda d: d['bufferViews'][1].update(target=34962),
            'bool scene': lambda d: d.update(scene=False),
            'bool mesh ref': lambda d: d['nodes'][0].update(mesh=False),
            'bool count': lambda d: d['accessors'][0].update(count=True),
            'float count': lambda d: d['accessors'][0].update(count=3.0),
            'string count': lambda d: d['accessors'][0].update(count='3'),
            'double position': lambda d: d['accessors'][0].update(componentType=5130),
            'short position': lambda d: d['accessors'][0].update(componentType=5122),
            'vec4 position': lambda d: d['accessors'][0].update(type='VEC4'),
            'byte indices': lambda d: d['accessors'][1].update(componentType=5121),
            'float indices': lambda d: d['accessors'][1].update(componentType=5126),
            'vec indices': lambda d: d['accessors'][1].update(type='VEC3'),
            'swapped accessors': lambda d: d['meshes'][0]['primitives'][0].update(attributes={'POSITION': 1}, indices=0),
            'list root': lambda d: d.update(nodes={'mesh': 0}),
        }
        for label, mutate in mutations.items():
            with self.subTest(feature=label):
                self.assertRejected(build_glb(*TRIANGLE, mutate=mutate))

    def test_accessor_view_and_buffer_integrity(self):
        cases = {
            'huge count': (lambda d: d['accessors'][0].update(count=999999999), None),
            'count beyond data': (lambda d: d['accessors'][0].update(count=4), 'GLB_ACCESSOR_SIZE'),
            'index count not triple': (lambda d: d['accessors'][1].update(count=2), None),
            'missing min': (lambda d: d['accessors'][0].pop('min'), 'GLB_POSITION_EXTREMA_REQUIRED'),
            'missing max': (lambda d: d['accessors'][0].pop('max'), 'GLB_POSITION_EXTREMA_REQUIRED'),
            'false max': (lambda d: d['accessors'][0].update(max=[5, 5, 5]), 'GLB_ACCESSOR_EXTREMA'),
            'false min': (lambda d: d['accessors'][0].update(min=[-1, 0, 0]), 'GLB_ACCESSOR_EXTREMA'),
            'short extrema': (lambda d: d['accessors'][0].update(max=[1, 1]), 'GLB_ACCESSOR_EXTREMA'),
            'bool extrema': (lambda d: d['accessors'][0].update(max=[True, 1, 0]), 'GLB_ACCESSOR_EXTREMA'),
            'false index max': (lambda d: d['accessors'][1].update(max=[7]), 'GLB_ACCESSOR_EXTREMA'),
            'float index max': (lambda d: d['accessors'][1].update(max=[2.0]), 'GLB_ACCESSOR_EXTREMA'),
            'view overlap': (lambda d: d['bufferViews'][1].update(byteOffset=32), 'GLB_VIEW_LAYOUT'),
            'view beyond buffer': (lambda d: d['bufferViews'][1].update(byteLength=600), None),
            'hidden tail': (lambda d: d['buffers'][0].update(byteLength=44), None),
            'buffer too long': (lambda d: d['buffers'][0].update(byteLength=4096), 'GLB_BUFFER'),
            'buffer zero': (lambda d: d['buffers'][0].update(byteLength=0), 'GLB_BUFFER'),
            'negative offset': (lambda d: d['bufferViews'][0].update(byteOffset=-4), None),
            'view other buffer': (lambda d: d['bufferViews'][0].update(buffer=1), 'GLB_VIEW'),
        }
        for label, (mutate, code) in cases.items():
            with self.subTest(case=label):
                self.assertRejected(build_glb(*TRIANGLE, mutate=mutate), code)
        # A gap between views would hide unreferenced bytes inside the buffer.
        self.assertRejected(build_glb(*TRIANGLE, gap=4), 'GLB_VIEW_LAYOUT')
        self.assertRejected(build_glb(*TRIANGLE, gap=2), 'GLB_VIEW_LAYOUT')
        self.assertEqual(mc.convert_glb(build_glb(*TRIANGLE, mutate=lambda d: d['accessors'][1].update(min=[0], max=[2])))['triangle_count'], 1)

    def test_geometry_integrity(self):
        self.assertRejected(build_glb(TRIANGLE[0], [0, 1, 3]), 'GLB_INDEX_RANGE')
        self.assertRejected(build_glb(TRIANGLE[0], [0, 0, 2]), 'MESH_DEGENERATE_TRIANGLE')
        self.assertRejected(build_glb([(0, 0, 0), (1, 0, 0), (2, 0, 0)], [0, 1, 2]), 'MESH_DEGENERATE_TRIANGLE')
        self.assertRejected(build_glb([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 0, 0)], [0, 1, 2, 0, 3, 2]), 'MESH_DUPLICATE_TRIANGLE')
        self.assertRejected(build_glb(TRIANGLE[0], [0, 1, 2, 1, 2, 0]), 'MESH_DUPLICATE_TRIANGLE')
        for bad in (float('nan'), float('inf'), -float('inf')):
            with self.subTest(value=bad):
                raw = bytearray(build_glb(*TRIANGLE))
                offset = raw.index(b'BIN\0') + 4
                raw[offset:offset + 4] = struct.pack('<f', bad)
                self.assertRejected(bytes(raw), 'GLB_NONFINITE')
        self.assertRejected(build_glb([(0, 0, 0), (5000, 0, 0), (0, 1, 0)], [0, 1, 2]), 'MESH_COORDINATE_BOUNDS')
        self.assertRejected(build_glb([(0, 0, 0), (1e30, 0, 0), (0, 1, 0)], [0, 1, 2]))
        # 32-bit indices are accepted and canonicalized.
        self.assertEqual(mc.convert_glb(build_glb(*TRIANGLE, index_format='I'))['welding']['source_index_component'], 'u32')

    def test_container_corruption(self):
        raw = build_glb(*TRIANGLE)
        json_len = struct.unpack_from('<I', raw, 12)[0]
        cases = {
            'empty': b'', 'short': raw[:27], 'truncated': raw[:-1], 'trailing junk': raw + b'junk',
            'blend magic': b'BLENDER' + raw, 'zip magic': b'PK\x03\x04' + raw[4:],
            'version 1': raw[:4] + struct.pack('<I', 1) + raw[8:],
            'wrong total': raw[:8] + struct.pack('<I', len(raw) + 4) + raw[12:],
            'json type': raw[:16] + b'XXXX' + raw[20:],
            'json length odd': raw[:12] + struct.pack('<I', json_len - 1) + raw[16:],
            'json length huge': raw[:12] + struct.pack('<I', 0xFFFFFFF0) + raw[16:],
            'bin type': raw[:20 + json_len + 4] + b'JSON' + raw[28 + json_len:],
            'bin length': raw[:20 + json_len] + struct.pack('<I', 8) + raw[24 + json_len:],
            'not bytes': bytearray(raw), 'text': 'glTF',
            'oversize': raw + b'\0' * (mc.MAX_BYTES + 1),
        }
        for label, bad in cases.items():
            with self.subTest(case=label):
                self.assertRejected(bad)
        self.assertRejected(build_glb(*TRIANGLE, tail=b'\x01\0\0\0'))
        nonzero_padding = bytearray(raw)
        nonzero_padding[-1] = 1
        self.assertRejected(bytes(nonzero_padding), 'GLB_BUFFER_PADDING')
        no_bin = raw[:20 + json_len]
        no_bin = no_bin[:8] + struct.pack('<I', len(no_bin)) + no_bin[12:]
        self.assertRejected(no_bin)

    def test_json_chunk_hardening(self):
        document = json.dumps({'asset': {'version': '2.0'}}).encode()
        cases = {
            'duplicate key': b'{"asset":{"version":"2.0","version":"2.0"}}',
            'nan': b'{"asset":{"version":"2.0"},"x":NaN}',
            'array root': b'[1,2,3]',
            'deep nesting': b'{"a":' * 20 + b'1' + b'}' * 20,
            'invalid utf8': b'{"asset":"\xff"}',
            'bom': b'\xef\xbb\xbf' + document,
            'nul padding': document + b'\0\0',
            'big integer': b'{"asset":{"version":"2.0"},"x":123456789012345678901234567890}',
            'lone surrogate': b'{"asset":"\\ud800"}',
        }
        for label, text in cases.items():
            with self.subTest(case=label):
                self.assertRejected(build_glb(*TRIANGLE, raw_json=text), 'GLB_JSON' if label != 'array root' else None)
        self.assertRejected(build_glb(*TRIANGLE, raw_json=b'{' + b' ' * 70000 + b'}'), 'GLB_JSON_CHUNK')

    def test_seeded_mutations_never_escape_as_other_exceptions(self):
        positions, indices, normals, uvs = cube()
        seeds = [build_glb(*TRIANGLE), build_glb(positions, indices, normals, uvs), build_glb(TETRA_P, TETRA_I, index_format='I')]
        rng = random.Random(2099)
        accepted = rejected = 0
        for raw in seeds:
            for _ in range(700):
                bad = bytearray(raw)
                for _ in range(rng.choice((1, 1, 1, 2, 4))):
                    bad[rng.randrange(len(bad))] ^= rng.randrange(1, 256)
                try:
                    out = mc.convert_glb(bytes(bad))
                except mc.MeshRejected:
                    rejected += 1
                    continue
                accepted += 1
                self.assertFalse(out['execution_authorized'])
                self.assertFalse(out['commercial_approved'])
                self.assertEqual(mc.verify_mesh(out)['mesh_sha256'], out['mesh_sha256'])
        self.assertEqual(accepted + rejected, 2100)
        self.assertGreater(rejected, 1500)

    def test_structured_json_mutations_never_escape(self):
        rng = random.Random(4099)
        junk = [None, True, False, -1, 0, 1, 2, 3, 2 ** 31, 2 ** 53 - 1, 1.5, -0.0, '', 'x', 'POSITION', [], [0], [[]], {}, {'a': 1}]
        positions, indices, normals, uvs = cube()

        def scramble(node, depth=0):
            if type(node) is dict:
                for key in list(node):
                    roll = rng.random()
                    if roll < 0.06:
                        node[key] = rng.choice(junk)
                    elif roll < 0.09:
                        del node[key]
                    else:
                        scramble(node[key], depth + 1)
                if rng.random() < 0.04:
                    node[rng.choice(['uri', 'extensions', 'extras', 'sparse', 'children', 'matrix', 'x'])] = rng.choice(junk)
            elif type(node) is list:
                for i in range(len(node)):
                    if rng.random() < 0.06:
                        node[i] = rng.choice(junk)
                    else:
                        scramble(node[i], depth + 1)
                if node and rng.random() < 0.04:
                    node.append(copy.deepcopy(node[0]))

        outcomes = {'accepted': 0, 'rejected': 0}
        for _ in range(1500):
            try:
                out = mc.convert_glb(build_glb(positions, indices, normals, uvs, mutate=scramble))
                outcomes['accepted'] += 1
                self.assertEqual(out['status'], 'CONVERTED_QUARANTINED')
            except mc.MeshRejected:
                outcomes['rejected'] += 1
        self.assertEqual(sum(outcomes.values()), 1500)
        self.assertGreater(outcomes['rejected'], 500)


class RecordTests(unittest.TestCase):
    def setUp(self):
        positions, indices, normals, uvs = cube()
        self.record = mc.convert_glb(build_glb(positions, indices, normals, uvs))

    def test_verify_rejects_any_tampering(self):
        self.assertEqual(mc.verify_mesh(self.record), self.record)

        def edit(fn):
            r = copy.deepcopy(self.record)
            fn(r)
            return r

        tampered = {
            'moved vertex': lambda r: r['positions'][0].__setitem__(0, 0.5),
            'identity': lambda r: r.update(mesh_sha256='0' * 64),
            'triangle count': lambda r: r.update(triangle_count=11),
            'swapped triangles': lambda r: r['indices'].__setitem__(slice(0, 6), r['indices'][3:6] + r['indices'][0:3]),
            'rotated triangle': lambda r: r['indices'].__setitem__(slice(0, 3), r['indices'][1:3] + r['indices'][0:1]),
            'integer coordinate': lambda r: r['positions'][0].__setitem__(0, int(r['positions'][0][0])),
            'non binary32': lambda r: r['positions'][0].__setitem__(0, 0.1),
            'nan': lambda r: r['positions'][0].__setitem__(0, float('nan')),
            'negative zero': lambda r: r['uvs'][0].__setitem__(0, -0.0),
            'authorized': lambda r: r.update(execution_authorized=True),
            'commercial': lambda r: r.update(commercial_approved=True),
            'status': lambda r: r.update(status='QUALIFIED'),
            'native import': lambda r: r.update(native_import='ENABLED'),
            'bounds': lambda r: r['bounds_m']['max'].__setitem__(0, 99.0),
            'topology': lambda r: r['topology'].update(watertight=False),
            'dropped normals': lambda r: r.update(normals=None),
            'index range': lambda r: r['indices'].__setitem__(0, 9999),
            'schema': lambda r: r.update(schema='musitu.studio.canonical-mesh.v2'),
            'source digest': lambda r: r.update(source_sha256='xyz'),
            'welding lie': lambda r: r['welding'].update(duplicate_vertices_welded=3),
            'unit': lambda r: r['space'].update(source_unit='km'),
            'extra field': lambda r: r.update(python='exec()'),
            'metadata': lambda r: r['declared_metadata'].update(generator='x' * 600),
        }
        for label, fn in tampered.items():
            with self.subTest(case=label), self.assertRaises(mc.MeshRejected):
                mc.verify_mesh(edit(fn))

    def test_typed_buffer_round_trip_and_identity(self):
        buffer = mc.encode_mesh(self.record)
        self.assertEqual(hashlib.sha256(buffer).hexdigest(), self.record['mesh_sha256'])
        self.assertEqual(len(buffer), self.record['typed_buffer_bytes'])
        descriptor = mc.describe(self.record)
        self.assertEqual(descriptor['schema'], 'musitu.studio.mesh-asset.v1')
        self.assertFalse({'positions', 'normals', 'uvs', 'indices'} & set(descriptor))
        self.assertEqual(mc.decode_mesh(buffer, descriptor), self.record)
        rng = random.Random(7)
        for _ in range(300):
            bad = bytearray(buffer)
            bad[rng.randrange(len(bad))] ^= rng.randrange(1, 256)
            with self.assertRaises(mc.MeshRejected):
                mc.decode_mesh(bytes(bad), descriptor)
        for bad in (buffer[:-1], buffer + b'\0', b'', buffer[:20], bytearray(buffer)):
            with self.assertRaises(mc.MeshRejected):
                mc.decode_mesh(bad, descriptor)
        for key, value in (('mesh_sha256', '0' * 64), ('vertex_count', 23), ('execution_authorized', True),
                           ('schema', 'musitu.studio.canonical-mesh.v1'), ('positions', [])):
            with self.subTest(key=key), self.assertRaises(mc.MeshRejected):
                mc.decode_mesh(buffer, {**descriptor, key: value})

    def test_identity_layout_is_documented_and_stable(self):
        record = mc.convert_glb(build_glb(*TRIANGLE))
        # Canonical order: vertices by first use in the sorted triangle list.
        expected = (b'MUSITU-MESH\x00' + struct.pack('<IIII', 1, 3, 1, 0)
                    + struct.pack('<9f', *[v for p in record['positions'] for v in p])
                    + struct.pack('<3I', 0, 1, 2))
        self.assertEqual(mc.encode_mesh(record), expected)
        self.assertEqual(record['mesh_sha256'], hashlib.sha256(expected).hexdigest())
        # Golden identity: any change to canonicalization or layout must be deliberate.
        self.assertEqual(record['mesh_sha256'], hashlib.sha256(
            b'MUSITU-MESH\x00' + struct.pack('<IIII', 1, 3, 1, 0)
            + struct.pack('<9f', 0, 0, 0, 1, 0, 0, 0, 0, 1) + struct.pack('<3I', 0, 1, 2)).hexdigest())
        self.assertEqual(record['mesh_sha256'], '4cefbb69e0824823e833dca1ebfb93ccea105d8fa2dcb22e42f2b8f7b11d4111')

    def test_safe_conversion_to_existing_mesh_only_contract(self):
        derived = mc.to_mesh_only_glb(self.record)
        self.assertEqual(derived, mc.to_mesh_only_glb(copy.deepcopy(self.record)))
        sanitized = sanitize_glb(derived)
        self.assertEqual(sanitized['triangles'], self.record['triangle_count'])
        self.assertEqual(sanitized['indices'], self.record['indices'])
        self.assertEqual([[x, -z if z else 0.0, y] for x, y, z in sanitized['positions']], self.record['positions'])
        preflight = inspect_glb(derived)
        self.assertEqual((preflight['vertices'], preflight['triangles']), (24, 12))
        # Re-converting the derived positions-only file keeps position topology and is idempotent.
        again = mc.convert_glb(derived)
        self.assertEqual(again['topology']['position_vertices'], 8)
        self.assertEqual(mc.convert_glb(mc.to_mesh_only_glb(again))['mesh_sha256'], again['mesh_sha256'])
        plain = mc.convert_glb(build_glb(TETRA_P, TETRA_I))
        self.assertEqual(mc.lossy_channels(plain), [])
        self.assertEqual(mc.convert_glb(mc.to_mesh_only_glb(plain))['mesh_sha256'], plain['mesh_sha256'])

    def test_randomized_parity_with_existing_sanitizer(self):
        rng = random.Random(31337)
        for case in range(40):
            count = rng.randrange(3, 40)
            points = set()
            while len(points) < count:
                points.add((rng.randrange(-50, 50), rng.randrange(-50, 50), rng.randrange(-50, 50)))
            points = sorted(points)
            rng.shuffle(points)
            triangles = set()
            for _ in range(rng.randrange(1, 60)):
                a, b, c = rng.sample(range(count), 3)
                u = [points[b][i] - points[a][i] for i in range(3)]
                v = [points[c][i] - points[a][i] for i in range(3)]
                cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
                if any(cross):
                    low = min(a, b, c)
                    triangles.add((a, b, c) if low == a else (b, c, a) if low == b else (c, a, b))
            if not triangles:
                continue
            indices = [i for t in sorted(triangles) for i in t]
            raw = build_glb(points, indices)
            record = mc.convert_glb(raw)
            other = sanitize_glb(raw)
            self.assertEqual(record['triangle_count'], other['triangles'])

            def soup(positions, idx, convert):
                out = set()
                for k in range(0, len(idx), 3):
                    tri = [convert(positions[i]) for i in idx[k:k + 3]]
                    low = min(range(3), key=lambda j: tri[j])
                    out.add(tuple(tri[low:] + tri[:low]))
                return out

            self.assertEqual(soup(record['positions'], record['indices'], tuple),
                             soup(other['positions'], other['indices'], lambda p: (float(p[0]), -float(p[2]) if p[2] else 0.0, float(p[1]))),
                             case)

    def test_larger_mesh_stays_bounded(self):
        positions, indices = grid(60)
        record = mc.convert_glb(build_glb(positions, indices))
        self.assertEqual((record['vertex_count'], record['triangle_count']), (3721, 7200))
        self.assertEqual(record['topology']['boundary_edges'], 240)
        self.assertEqual(mc.decode_mesh(mc.encode_mesh(record), mc.describe(record))['mesh_sha256'], record['mesh_sha256'])


try:  # Optional independent oracle. Never a runtime dependency; absent means SKIPPED, not PASS.
    import numpy  # noqa: F401
    import trimesh
except Exception:  # pragma: no cover - depends on the local environment
    trimesh = None


@unittest.skipUnless(trimesh is not None, 'independent oracle trimesh is not installed')
class IndependentOracleTests(unittest.TestCase):
    """Cross-check topology, area, volume and bounds against a separate implementation."""

    def test_trimesh_agrees_on_source_and_derived_files(self):
        import io
        shapes = {'tetra': (TETRA_P, TETRA_I, None, None), 'cube': cube(), 'torus': (*torus(), None, None),
                  'grid': (*grid(6), None, None), 'fine torus': (*torus(24, 12, 3.0, 0.8), None, None)}
        for name, (positions, indices, normals, uvs) in shapes.items():
            raw = build_glb(positions, indices, normals, uvs)
            record = mc.convert_glb(raw)
            topology = record['topology']
            for label, blob in (('source', raw), ('derived', mc.to_mesh_only_glb(record))):
                with self.subTest(shape=name, file=label):
                    loaded = trimesh.load(io.BytesIO(blob), file_type='glb', force='mesh', process=False)
                    merged = trimesh.Trimesh(vertices=loaded.vertices, faces=loaded.faces, process=True)
                    self.assertEqual(len(loaded.faces), record['triangle_count'])
                    self.assertEqual(len(merged.vertices), topology['position_vertices'])
                    self.assertEqual(bool(merged.is_watertight), topology['watertight'])
                    self.assertEqual(bool(merged.is_winding_consistent), topology['oriented'])
                    self.assertEqual(int(merged.euler_number), topology['euler_characteristic'])
                    self.assertAlmostEqual(float(merged.area), topology['surface_area_m2'], places=4)
                    if topology['watertight']:
                        self.assertAlmostEqual(float(merged.volume), topology['signed_volume_m3'], places=4)
                    lo, hi = loaded.bounds
                    for ours, theirs in zip(record['bounds_m']['min'] + record['bounds_m']['max'],
                                            [lo[0], -hi[2], lo[1], hi[0], -lo[2], hi[1]]):
                        self.assertAlmostEqual(ours, float(theirs), places=5)


if __name__ == '__main__':
    unittest.main()
