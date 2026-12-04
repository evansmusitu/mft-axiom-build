"""Offline tests of the independent native verifier.

They replay the checked-in GENUINE evidence of two owner-authorized local CPU
runs (see ../evidence) and prove that every single tampering is detected. No
Blender, network or provider is used here.
"""
import copy
import json
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

from musitu_studio.studio.msl_native import verify, worker
from musitu_studio.studio.msl_v2.compile_plan import compile_scene

ROOT = Path(__file__).resolve().parents[1]
SCENES = {'orbit_reveal': ROOT.parent / 'msl_v2' / 'fixtures' / 'orbit_reveal.json',
          'conformance_all_ops': ROOT / 'fixtures' / 'conformance_all_ops.json'}
PROFILE = worker.load_profile()


def glb_split(glb):
    size = struct.unpack_from('<I', glb, 12)[0]
    return json.loads(glb[20:20 + size]), glb[20 + size:]


def glb_join(document, tail):
    text = json.dumps(document, separators=(',', ':')).encode()
    text += b' ' * (-len(text) % 4)
    return struct.pack('<4sII', b'glTF', 2, 20 + len(text) + len(tail)) + struct.pack('<II', len(text), 0x4E4F534A) + text + tail


class Replay(unittest.TestCase):
    scene_id = 'conformance_all_ops'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run_dir = Path(self.tmp.name) / 'run'
        shutil.copytree(ROOT / 'evidence' / self.scene_id, self.run_dir)
        self.scene = SCENES[self.scene_id].read_bytes()
        self.plan = compile_scene(self.scene)

    def verify(self):
        return verify.verify_run(self.run_dir, self.scene, PROFILE)

    def assertMismatch(self, code=None):
        with self.assertRaises(verify.NativeMismatch) as caught:
            self.verify()
        if code:
            self.assertEqual(caught.exception.code, code, str(caught.exception))
        return caught.exception

    def edit_json(self, name, fn):
        path = self.run_dir / name
        data = json.loads(path.read_text())
        fn(data)
        path.write_text(json.dumps(data))

    def rebind(self):
        """Make evidence digests self-consistent again after an artifact edit, as an attacker would."""
        import hashlib
        files = {p.name: p.read_bytes() for p in (self.run_dir / 'artifacts').iterdir()}
        digests = {n: {'bytes': len(b), 'sha256': hashlib.sha256(b).hexdigest()} for n, b in files.items()}
        self.edit_json('evidence.json', lambda e: e.update(files=digests))
        self.edit_json('reopen.json', lambda r: r.update(blend_sha256=digests['scene.blend']['sha256']))

    def edit_glb(self, fn, binary=None):
        path = self.run_dir / 'artifacts' / 'scene.glb'
        document, tail = glb_split(path.read_bytes())
        fn(document)
        if binary:
            tail = binary(bytearray(tail))
        path.write_bytes(glb_join(document, bytes(tail)))
        self.rebind()


class GenuineEvidenceTests(unittest.TestCase):
    def test_both_checked_in_runs_verify_and_never_claim_acceptance(self):
        for scene_id, scene in SCENES.items():
            with self.subTest(scene=scene_id):
                out = verify.verify_run(ROOT / 'evidence' / scene_id, scene.read_bytes(), PROFILE)
                self.assertEqual(out['result'], 'PASS')
                self.assertEqual(out['qualification'], 'LOCAL_NATIVE_RENDER_VERIFIED')
                self.assertFalse(out['gate5_accepted'])
                self.assertFalse(out['gate6_accepted'])
                self.assertEqual(out['commercial_release'], 'NO_GO')
                receipt = json.loads((ROOT / 'evidence' / scene_id / 'worker_receipt.json').read_text())
                self.assertEqual(receipt['state'], 'VERIFIED')
                self.assertEqual(receipt['verification'], out)
                self.assertEqual(receipt['execution_mode'], 'CPU_ONLY')
                self.assertFalse(receipt['gpu_verified'])
                self.assertEqual(receipt['independent_approvals'], '0/12')
                self.assertTrue(receipt['blender']['tree_verified'])
                self.assertFalse(receipt['isolation']['certified_production_sandbox'])
                self.assertEqual(receipt['blender']['executable_sha256'], PROFILE['blender']['executable_sha256'])

    def test_native_counts_versus_compiler_estimates(self):
        orbit = verify.verify_run(ROOT / 'evidence' / 'orbit_reveal', SCENES['orbit_reveal'].read_bytes(), PROFILE)
        self.assertEqual(orbit['checks']['evidence']['native_triangles'], 888)
        self.assertEqual(orbit['checks']['evidence']['estimated_triangles'], 888)
        full = verify.verify_run(ROOT / 'evidence' / 'conformance_all_ops', SCENES['conformance_all_ops'].read_bytes(), PROFILE)
        # The estimator is a conservative upper bound: cylinder 128 vs 124 native, sphere 1024 vs 960.
        self.assertEqual(full['checks']['evidence']['native_triangles'], 3350)
        self.assertEqual(full['checks']['evidence']['estimated_triangles'], 3462)
        self.assertEqual(full['checks']['glb']['verified_animation_samples'], 43)
        self.assertEqual(full['checks']['glb']['qualified_extensions'], ['KHR_materials_emissive_strength'])
        self.assertEqual(full['checks']['reopen']['materials'], 4)  # the unused material is not saved

    def test_transferred_structural_verifier_rejects_the_genuine_export(self):
        """Documents the real defect: the base verifier cannot accept official exporter output."""
        from musitu_studio.studio.msl_v2 import verify_v2
        glb = (ROOT / 'evidence' / 'orbit_reveal' / 'artifacts' / 'scene.glb').read_bytes()
        with self.assertRaises(ValueError):
            verify_v2.glb_check(glb)
        normalized, strengths = verify.qualify_glb_extensions(glb)
        self.assertEqual(verify_v2.glb_check(normalized)['declared_triangles'], 888)
        self.assertEqual(list(strengths.values()), [1.600000023841858])

    def test_scene_from_another_plan_is_rejected(self):
        with self.assertRaises(verify.NativeMismatch):
            verify.verify_run(ROOT / 'evidence' / 'orbit_reveal', SCENES['conformance_all_ops'].read_bytes(), PROFILE)
        scene = json.loads(SCENES['orbit_reveal'].read_bytes())
        scene['seed'] = 2100
        with self.assertRaises(verify.NativeMismatch) as caught:
            verify.verify_run(ROOT / 'evidence' / 'orbit_reveal', json.dumps(scene).encode(), PROFILE)
        self.assertEqual(caught.exception.code, 'EVIDENCE_BINDING')


class ArtifactTamperTests(Replay):
    def test_file_set_and_links(self):
        artifacts = self.run_dir / 'artifacts'
        (artifacts / 'extra.txt').write_text('x')
        self.assertMismatch('ARTIFACT_SET')
        (artifacts / 'extra.txt').unlink()
        (artifacts / 'preview.png').unlink()
        self.assertMismatch('ARTIFACT_SET')
        (artifacts / 'preview.png').symlink_to(artifacts / 'scene.glb')
        self.assertMismatch('ARTIFACT_FILE')
        (artifacts / 'preview.png').unlink()
        shutil.copy(ROOT / 'evidence' / self.scene_id / 'artifacts' / 'preview.png', artifacts / 'preview.png')
        self.verify()
        import os
        os.link(artifacts / 'scene.glb', Path(self.tmp.name) / 'hardlink')
        self.assertMismatch('ARTIFACT_FILE')

    def test_any_byte_change_breaks_digest_binding(self):
        for name in verify.EXPECTED_FILES:
            with self.subTest(file=name):
                path = self.run_dir / 'artifacts' / name
                original = path.read_bytes()
                changed = bytearray(original)
                changed[len(changed) // 2] ^= 1
                path.write_bytes(bytes(changed))
                self.assertMismatch('EVIDENCE_FILE_DIGESTS')
                path.write_bytes(original)
        self.verify()

    def test_png_content_is_checked_not_only_its_digest(self):
        import zlib
        path = self.run_dir / 'artifacts' / 'preview.png'

        def chunk(kind, body):
            return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))

        uniform = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 320, 200, 8, 2, 0, 0, 0))
                   + chunk(b'IDAT', zlib.compress((b'\0' + b'\0\0\0' * 320) * 200)) + chunk(b'IEND', b''))
        path.write_bytes(uniform)
        self.rebind()
        self.assertMismatch('PNG_STRUCTURE')
        path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 640, 400, 8, 2, 0, 0, 0)) + chunk(b'IEND', b''))
        self.rebind()
        self.assertMismatch('PNG_STRUCTURE')

    def test_blend_magic(self):
        (self.run_dir / 'artifacts' / 'scene.blend').write_bytes(b'NOTBLEND' + b'\0' * 2000)
        self.rebind()
        self.assertMismatch('BLEND_MAGIC')

    def test_reports_must_be_regular_json(self):
        (self.run_dir / 'reopen.json').write_text('{not json')
        self.assertMismatch('REPORT_JSON')
        (self.run_dir / 'reopen.json').unlink()
        self.assertMismatch('REPORT_FILE')


class EvidenceTamperTests(Replay):
    def test_each_evidence_claim_is_checked(self):
        cases = {
            'EVIDENCE_RESULT': lambda e: e.update(result='FAIL'),
            'EVIDENCE_BINDING': lambda e: e.update(plan_sha256='0' * 64),
            'EVIDENCE_BLENDER_VERSION': lambda e: e['blender'].update(version=[4, 5, 14]),
            'EVIDENCE_BLENDER_MODE': lambda e: e['blender'].update(factory_startup=False),
            'EVIDENCE_NETWORK_NOT_ISOLATED': lambda e: e.update(network_interfaces=['eth0', 'lo']),
            'EVIDENCE_ENVIRONMENT_NOT_SANITIZED': lambda e: e['environment_keys'].append('MODAL_TOKEN_ID'),
            'EVIDENCE_ESTIMATE': lambda e: e['estimate'].update(triangles=1),
            'EVIDENCE_MESH_OBJECTS': lambda e: e['measured'].update(mesh_objects=27),
            'EVIDENCE_UNIQUE_MESHES': lambda e: e['measured'].update(unique_mesh_datablocks=26),
            'EVIDENCE_TRIANGLES': lambda e: e['measured'].update(evaluated_triangles=3462),
            'EVIDENCE_TEXT_DATABLOCKS': lambda e: e['measured'].update(text_datablocks=1),
            'EVIDENCE_TIMELINE': lambda e: e['measured'].update(fps=[50, 2.0]),
            'EVIDENCE_TRIANGLES_BY_ID': lambda e: e['measured']['triangles_by_id'].update(crate=14),
            'EVIDENCE_RENDER_PROFILE': lambda e: e['render'].update(device='GPU'),
        }
        original = (self.run_dir / 'evidence.json').read_text()
        for code, fn in cases.items():
            with self.subTest(code=code):
                self.edit_json('evidence.json', fn)
                self.assertMismatch(code)
                (self.run_dir / 'evidence.json').write_text(original)
        for key, value in (('samples', 4096), ('resolution', [3840, 2160, 100]), ('threads', 64), ('engine', 'BLENDER_EEVEE_NEXT'),
                           ('film_transparent', True)):
            with self.subTest(render=key):
                self.edit_json('evidence.json', lambda e: e['render'].__setitem__(key, value))
                self.assertMismatch('EVIDENCE_RENDER_PROFILE')
                (self.run_dir / 'evidence.json').write_text(original)
        self.verify()


class ReopenTamperTests(Replay):
    def obj(self, report, key):
        return next(o for o in report['objects'] if o['msl_id'] == key)

    def test_each_native_fact_is_compared_with_the_plan(self):
        cases = {
            'REOPEN_SCHEMA': lambda r: r.update(schema='x'),
            'REOPEN_FILE_BINDING': lambda r: r.update(blend_sha256='0' * 64),
            'REOPEN_BLENDER_MODE': lambda r: r['blender'].update(scripts_auto_execute=True),
            'REOPEN_NETWORK_NOT_ISOLATED': lambda r: r.update(network_interfaces=[]),
            'REOPEN_PLAN_BINDING': lambda r: r['scene'].update(msl_plan_sha256=None),
            'REOPEN_TIMELINE': lambda r: r['scene'].update(frame_end=250),
            'REOPEN_ACTIVE_CAMERA': lambda r: r['scene'].update(camera='cam_plan'),
            'REOPEN_UNITS': lambda r: r['scene'].update(unit_scale=0.01),
            'REOPEN_WORLD': lambda r: r['scene'].update(world_use_nodes=True),
            'REOPEN_RENDER_PROFILE': lambda r: r['render'].update(samples=512),
            'REOPEN_FOREIGN_DATA': lambda r: r['counts'].update(texts=1),
            'REOPEN_COUNTS': lambda r: r['counts'].update(meshes=8),
            'REOPEN_OBJECT_COUNT': lambda r: r['objects'].pop(),
            'REOPEN_OBJECT_IDENTITY': lambda r: self.obj(r, 'crate').update(msl_id=None),
            'REOPEN_OBJECT_FLAGS': lambda r: self.obj(r, 'crate').update(modifiers=1),
            'REOPEN_OBJECT_SET': lambda r: (self.obj(r, 'crate').update(msl_id='intruder', name='intruder')),
            'REOPEN_HIERARCHY': lambda r: self.obj(r, 'crate').update(parent='world'),
            'REOPEN_TRANSFORM': lambda r: self.obj(r, 'drum')['location'].__setitem__(0, 1.6),
            'REOPEN_TRIANGLES': lambda r: self.obj(r, 'drum')['mesh'].update(triangles=128),
            'REOPEN_DIMENSIONS': lambda r: self.obj(r, 'drum')['mesh']['bounds_max'].__setitem__(2, 0.7),
            'REOPEN_MATERIAL_ASSIGNMENT': lambda r: self.obj(r, 'drum')['mesh'].update(materials=['steel']),
            'REOPEN_LINKED_MESH_USERS': lambda r: self.obj(r, 'post')['mesh'].update(users=1),
            'REOPEN_EMPTY': lambda r: self.obj(r, 'rig').update(data='Cube'),
            'REOPEN_UNEXPECTED_ANIMATION': lambda r: self.obj(r, 'drum').update(animation={'fcurves': []}),
            'REOPEN_ANIMATION_EXTRAS': lambda r: self.obj(r, 'orb')['animation'].update(drivers=1),
            'REOPEN_FCURVE_COUNT': lambda r: self.obj(r, 'orb')['animation']['fcurves'].pop(),
            'REOPEN_FCURVE': lambda r: self.obj(r, 'orb')['animation']['fcurves'][0].update(extrapolation='LINEAR'),
            'REOPEN_KEY_COUNT': lambda r: self.obj(r, 'orb')['animation']['fcurves'][0]['keys'].pop(),
            'REOPEN_KEYFRAME': lambda r: self.obj(r, 'orb')['animation']['fcurves'][0]['keys'][1].__setitem__(0, 7.0),
            'REOPEN_LIGHT': lambda r: self.obj(r, 'key')['light'].update(energy=5000.0),
            'REOPEN_AREA_LIGHT': lambda r: self.obj(r, 'key').update(world_minus_z=[0.0, 0.0, -1.0]),
            'REOPEN_POINT_LIGHT': lambda r: self.obj(r, 'fill')['light'].update(type='SUN'),
            'REOPEN_CAMERA': lambda r: self.obj(r, 'cam_wide')['camera'].update(clip_end=100.0),
            'REOPEN_CAMERA_LENS': lambda r: self.obj(r, 'cam_plan')['camera'].update(ortho_scale=2.0),
            'REOPEN_SHOT_MARKERS': lambda r: r['markers'][1].update(frame=9),
            'REOPEN_MATERIAL_SET': lambda r: r['materials'][0].update(name='renamed'),
            'REOPEN_MATERIAL_GRAPH': lambda r: r['materials'][0].update(links=2),
            'REOPEN_MATERIAL_VALUES': lambda r: r['materials'][0]['principled'].update(roughness=0.01),
        }
        original = (self.run_dir / 'reopen.json').read_text()
        for code, fn in cases.items():
            with self.subTest(code=code):
                self.edit_json('reopen.json', fn)
                self.assertMismatch(code)
                (self.run_dir / 'reopen.json').write_text(original)
        self.verify()

    def test_more_reopen_cases(self):
        original = (self.run_dir / 'reopen.json').read_text()
        cases = [
            ('REOPEN_KEYFRAME', lambda r: self.obj(r, 'crate')['animation']['fcurves'][0]['keys'][0].__setitem__(2, 'BEZIER')),
            ('REOPEN_KEYFRAME', lambda r: self.obj(r, 'halo')['animation']['fcurves'][2]['keys'][1].__setitem__(1, 0.9)),
            ('REOPEN_TRANSFORM', lambda r: self.obj(r, 'rig').update(rotation_mode='XYZ')),
            ('REOPEN_TRANSFORM', lambda r: self.obj(r, 'rig')['scale'].__setitem__(0, 1.4)),
            ('REOPEN_TRANSFORM', lambda r: self.obj(r, 'halo')['rotation_quaternion'].__setitem__(1, 0.4)),
            ('REOPEN_MESH_SHARING', lambda r: next(o for o in r['objects'] if o['msl_id'].startswith('I_') and o['data'] == self.obj(r, 'post')['data']).update(data='Copy')),
            ('REOPEN_MATERIAL_GRAPH', lambda r: r['materials'][0]['principled'].update(linked_inputs=['Base Color'])),
            ('REOPEN_MATERIAL_GRAPH', lambda r: r['materials'][0]['node_types'].append('ShaderNodeScript')),
            ('REOPEN_FOREIGN_DATA', lambda r: r['counts'].update(libraries=1)),
            ('REOPEN_FOREIGN_DATA', lambda r: r['counts'].update(images=1)),
            ('REOPEN_FOREIGN_DATA', lambda r: r['counts'].update(node_groups=1)),
            ('REOPEN_OBJECT_FLAGS', lambda r: self.obj(r, 'orb').update(library=True)),
            ('REOPEN_OBJECT_FLAGS', lambda r: self.obj(r, 'orb').update(hide_render=True)),
            ('REOPEN_OBJECT_FLAGS', lambda r: self.obj(r, 'orb').update(constraints=1)),
        ]
        for code, fn in cases:
            with self.subTest(code=code):
                self.edit_json('reopen.json', fn)
                self.assertMismatch(code)
                (self.run_dir / 'reopen.json').write_text(original)
        # A negated quaternion is the same rotation and must still pass.
        self.edit_json('reopen.json', lambda r: self.obj(r, 'halo').update(
            rotation_quaternion=[-v for v in self.obj(r, 'halo')['rotation_quaternion']]))
        self.verify()


class GlbTamperTests(Replay):
    def node(self, document, name):
        return next(n for n in document['nodes'] if n.get('name') == name)

    def test_each_exported_fact_is_compared_with_the_plan(self):
        cases = {
            'GLB_NODE_SET': lambda d: self.node(d, 'crate').update(name='intruder'),
            'GLB_HIERARCHY': lambda d: (self.node(d, 'rig')['children'].remove(d['nodes'].index(self.node(d, 'crate'))),
                                        self.node(d, 'world')['children'].append(d['nodes'].index(self.node(d, 'crate')))),
            'GLB_TRANSFORM': lambda d: self.node(d, 'crate')['translation'].__setitem__(1, 9.0),
            'GLB_TRIANGLES': lambda d: d['accessors'][d['meshes'][self.node(d, 'ground')['mesh']]['primitives'][0]['indices']].update(count=3),
            'GLB_DIMENSIONS': lambda d: d['accessors'][d['meshes'][self.node(d, 'crate')['mesh']]['primitives'][0]['attributes']['POSITION']]['max'].__setitem__(0, 5.0),
            'GLB_MATERIAL_ASSIGNMENT': lambda d: d['meshes'][self.node(d, 'crate')['mesh']]['primitives'][0].update(
                material=[m['name'] for m in d['materials']].index('clay')),
            'GLB_MATERIAL_SET': lambda d: d['materials'][0].update(name='renamed'),
            'GLB_MATERIAL_VALUES': lambda d: next(m for m in d['materials'] if m['name'] == 'steel')['pbrMetallicRoughness'].update(roughnessFactor=0.9),
            'GLB_EMISSION': lambda d: next(m for m in d['materials'] if m['name'] == 'soft_glow').update(emissiveFactor=[1, 1, 1]),
            'GLB_UNEXPECTED_TEXTURE': lambda d: next(m for m in d['materials'] if m['name'] == 'steel').update(normalTexture={'index': 0}),
            'GLB_UNEXPECTED_CONTENT': lambda d: d.update(cameras=[{'type': 'perspective'}]),
            'GLB_SCENE_ROOTS': lambda d: d['scenes'][0]['nodes'].append(d['nodes'].index(self.node(d, 'crate'))),
            'GLB_MESH_SHARING': lambda d: (d['meshes'].append(copy.deepcopy(d['meshes'][self.node(d, 'post')['mesh']])),
                                           next(n for n in d['nodes'] if n.get('name', '').startswith('I_') and n.get('mesh') == self.node(d, 'post')['mesh']).update(mesh=len(d['meshes']) - 1)),
            'GLB_EMPTY_HAS_MESH': lambda d: self.node(d, 'rig').update(mesh=0),
            'GLB_MESH_MISSING': lambda d: self.node(d, 'crate').pop('mesh'),
            'GLB_PRIMITIVE': lambda d: d['meshes'][self.node(d, 'crate')['mesh']]['primitives'].append(
                copy.deepcopy(d['meshes'][self.node(d, 'crate')['mesh']]['primitives'][0])),
        }
        pristine = (self.run_dir / 'artifacts' / 'scene.glb').read_bytes()
        for code, fn in cases.items():
            with self.subTest(code=code):
                (self.run_dir / 'artifacts' / 'scene.glb').write_bytes(pristine)
                self.edit_glb(fn)
                self.assertMismatch(code)
        (self.run_dir / 'artifacts' / 'scene.glb').write_bytes(pristine)
        self.rebind()
        self.verify()

    def test_animation_values_times_and_channels(self):
        pristine = (self.run_dir / 'artifacts' / 'scene.glb').read_bytes()
        document, tail = glb_split(pristine)
        names = [n.get('name') for n in document['nodes']]
        animation = next(a for a in document['animations'] if any(names[c['target']['node']] == 'orb' for c in a['channels']))
        channel = next(c for c in animation['channels'] if c['target']['path'] == 'translation')
        sampler = animation['samplers'][channel['sampler']]

        def offset(accessor_index):
            accessor = document['accessors'][accessor_index]
            return 8 + document['bufferViews'][accessor['bufferView']].get('byteOffset', 0) + accessor.get('byteOffset', 0)

        def poke(accessor_index, element, value, width):
            def apply(binary):
                struct.pack_into('<f', binary, offset(accessor_index) + 4 * width * element, value)
                return binary
            return apply

        cases = [
            ('GLB_ANIMATION_VALUE', None, poke(sampler['output'], 3, 99.0, 3)),
            ('GLB_ANIMATION_TIME', None, poke(sampler['input'], 2, 0.1234567, 1)),
            ('GLB_ANIMATION_TIME', None, poke(sampler['input'], 11, 40.0, 1)),
            ('GLB_UNEXPECTED_ANIMATION', lambda d: d['animations'][0]['channels'][0]['target'].update(node=names.index('drum')), None),
            ('GLB_UNEXPECTED_ANIMATION', lambda d: d['animations'].append(copy.deepcopy(d['animations'][0])), None),
            ('GLB_ANIMATION_MISSING', lambda d: d.pop('animations'), None),
        ]
        for code, json_edit, binary_edit in cases:
            with self.subTest(code=code):
                (self.run_dir / 'artifacts' / 'scene.glb').write_bytes(pristine)
                self.edit_glb(json_edit or (lambda d: None), binary_edit)
                self.assertMismatch(code)

    def mesh_layout(self, document, name):
        primitive = document['meshes'][self.node(document, name)['mesh']]['primitives'][0]

        def where(accessor_index):
            accessor = document['accessors'][accessor_index]
            view = document['bufferViews'][accessor['bufferView']]
            return 8 + view.get('byteOffset', 0) + accessor.get('byteOffset', 0), accessor

        return where(primitive['indices']), where(primitive['attributes']['POSITION'])

    def test_decoded_geometry_is_verified_and_identity_ignores_triangle_order(self):
        pristine = (self.run_dir / 'artifacts' / 'scene.glb').read_bytes()
        document, _ = glb_split(pristine)
        baseline = self.verify()['checks']['glb']
        (index_at, index_accessor), (position_at, position_accessor) = self.mesh_layout(document, 'crate')
        self.assertEqual(index_accessor['componentType'], 5123)

        def indices(binary):
            return list(struct.unpack_from('<%dH' % index_accessor['count'], binary, index_at))

        def store(binary, values):
            struct.pack_into('<%dH' % len(values), binary, index_at, *values)
            return binary

        def reorder(binary):
            values = indices(binary)
            return store(binary, values[3:6] + values[0:3] + values[9:] + values[6:9])

        def rotate(binary):
            values = indices(binary)
            return store(binary, values[1:3] + values[0:1] + values[3:])

        for label, edit in (('reordered triangles', reorder), ('rotated triangle', rotate)):
            with self.subTest(case=label):
                (self.run_dir / 'artifacts' / 'scene.glb').write_bytes(pristine)
                self.edit_glb(lambda d: None, edit)
                changed = self.verify()['checks']['glb']
                self.assertNotEqual((self.run_dir / 'artifacts' / 'scene.glb').read_bytes(), glb_join(document, glb_split(pristine)[1]))
                self.assertEqual(changed['semantic_sha256'], baseline['semantic_sha256'])
                self.assertEqual(changed['geometry'], baseline['geometry'])

        def flip_one(binary):
            values = indices(binary)
            return store(binary, [values[0], values[2], values[1]] + values[3:])

        def flip_all(binary):
            values = indices(binary)
            return store(binary, [v for k in range(0, len(values), 3) for v in (values[k], values[k + 2], values[k + 1])])

        def collapse(binary):
            values = indices(binary)
            return store(binary, [values[0], values[0], values[2]] + values[3:])

        def duplicate(binary):
            values = indices(binary)
            return store(binary, values[0:3] + values[0:3] + values[6:])

        def dent(binary):
            # Pull one corner of the box to its centre: bounds change and the solid loses volume.
            x, y, z = struct.unpack_from('<3f', binary, position_at)
            for k in range(position_accessor['count']):
                if struct.unpack_from('<3f', binary, position_at + 12 * k) == (x, y, z):
                    struct.pack_into('<3f', binary, position_at + 12 * k, 0.0, 0.0, 0.0)
            return binary

        cases = [('GLB_GEOMETRY_TOPOLOGY', flip_one), ('GLB_GEOMETRY_TOPOLOGY', flip_all), ('GLB_GEOMETRY', collapse),
                 ('GLB_GEOMETRY', duplicate), ('GLB_GEOMETRY_VOLUME', dent)]
        for code, edit in cases:
            with self.subTest(code=code, edit=edit.__name__):
                (self.run_dir / 'artifacts' / 'scene.glb').write_bytes(pristine)
                self.edit_glb(lambda d: None, edit)
                self.assertMismatch(code)

    def test_analytic_tessellated_volumes(self):
        import math
        self.assertEqual(verify.tessellated_volume('box.v1', {'dimensions_m': [1.5, 1, 1.5]}), 2.25)
        cylinder = verify.tessellated_volume('cylinder.v1', {'dimensions_m': [2, 2, 3]})
        self.assertLess(cylinder, math.pi * 3)
        self.assertAlmostEqual(cylinder / (math.pi * 3), 0.9936, places=3)
        sphere = verify.tessellated_volume('sphere.v1', {'dimensions_m': [2, 2, 2]})
        self.assertLess(sphere, 4 / 3 * math.pi)
        self.assertGreater(sphere, 0.97 * 4 / 3 * math.pi)
        torus = verify.tessellated_volume('torus.v1', {'major_radius_m': 2, 'minor_radius_m': 0.5})
        self.assertLess(torus, 2 * math.pi ** 2 * 2 * 0.25)
        self.assertGreater(torus, 0.9 * 2 * math.pi ** 2 * 2 * 0.25)
        self.assertIsNone(verify.tessellated_volume('plane.v1', {'dimensions_m': [1, 1]}))
        # The native meshes match these formulas to float32 precision.
        geometry = self.verify()['checks']['glb']['geometry']
        self.assertAlmostEqual(geometry['crate']['signed_volume_m3'], 2.25, places=5)
        self.assertAlmostEqual(geometry['orb']['signed_volume_m3'],
                               verify.tessellated_volume('sphere.v1', {'dimensions_m': [1.4, 1.4, 1.4]}), places=4)
        self.assertAlmostEqual(geometry['halo']['signed_volume_m3'],
                               verify.tessellated_volume('torus.v1', {'major_radius_m': 1.6, 'minor_radius_m': 0.2}), places=4)
        self.assertIsNone(geometry['ground']['signed_volume_m3'])

    def test_only_the_single_reviewed_exporter_extension_is_admitted(self):
        glb = (self.run_dir / 'artifacts' / 'scene.glb').read_bytes()
        document, tail = glb_split(glb)
        emissive = next(i for i, m in enumerate(document['materials']) if 'extensions' in m)
        cases = {
            'draco': lambda d: d.update(extensionsUsed=['KHR_materials_emissive_strength', 'KHR_draco_mesh_compression']),
            'required': lambda d: d.update(extensionsRequired=['KHR_materials_emissive_strength']),
            'other extension on material': lambda d: d['materials'][emissive]['extensions'].update(KHR_materials_transmission={}),
            'extra field': lambda d: d['materials'][emissive]['extensions']['KHR_materials_emissive_strength'].update(script='x'),
            'huge strength': lambda d: d['materials'][emissive]['extensions']['KHR_materials_emissive_strength'].update(emissiveStrength=1e9),
            'zero strength': lambda d: d['materials'][emissive]['extensions']['KHR_materials_emissive_strength'].update(emissiveStrength=0),
            'bool strength': lambda d: d['materials'][emissive]['extensions']['KHR_materials_emissive_strength'].update(emissiveStrength=True),
            'declared but unused': lambda d: [m.pop('extensions', None) for m in d['materials']],
            'used but undeclared': lambda d: d.pop('extensionsUsed'),
            'extension on node': lambda d: d['nodes'][0].update(extensions={'KHR_lights_punctual': {'light': 0}}),
            'extension on root': lambda d: d.update(extensions={'KHR_lights_punctual': {'lights': []}}),
            'uri buffer': lambda d: d['buffers'][0].update(uri='https://example.invalid/x.bin'),
            'sparse accessor': lambda d: d['accessors'][0].update(sparse={'count': 1}),
        }
        for label, fn in cases.items():
            with self.subTest(case=label):
                changed = copy.deepcopy(document)
                fn(changed)
                with self.assertRaises(verify.NativeMismatch):
                    verify.check_glb(self.plan, glb_join(changed, tail))
        for bad in (b'', b'glTF', glb[:-4], glb + b'\0\0\0\0', bytearray(glb), 'text'):
            with self.assertRaises(verify.NativeMismatch):
                verify.check_glb(self.plan, bad)
        duplicate = glb_join(document, tail).replace(b'{"asset":', b'{"asset":{"version":"2.0"},"asset":', 1)
        duplicate = duplicate[:8] + struct.pack('<I', len(duplicate)) + struct.pack('<I', struct.unpack_from('<I', duplicate, 12)[0] + 27) + duplicate[16:]
        with self.assertRaises(verify.NativeMismatch):
            verify.check_glb(self.plan, duplicate)


class SemanticsTests(unittest.TestCase):
    def test_track_value_matches_msl_semantics(self):
        linear = {'interpolation': 'LINEAR', 'keys': [{'tick': 0, 'value': [0, 0, 0]}, {'tick': 4, 'value': [4, 8, -4]}, {'tick': 6, 'value': [0, 0, 0]}]}
        self.assertEqual(verify.track_value(linear, 0), [0, 0, 0])
        self.assertEqual(verify.track_value(linear, 1), [1, 2, -1])
        self.assertEqual(verify.track_value(linear, 4), [4, 8, -4])
        self.assertEqual(verify.track_value(linear, 5), [2, 4, -2])
        self.assertEqual(verify.track_value(linear, 9), [0, 0, 0])  # constant after the last key
        step = dict(linear, interpolation='STEP')
        self.assertEqual(verify.track_value(step, 3), [0, 0, 0])
        self.assertEqual(verify.track_value(step, 4), [4, 8, -4])
        self.assertEqual(verify.track_value(step, 5), [4, 8, -4])

    def test_native_rate_and_fractional_animation_rule(self):
        plan = compile_scene(SCENES['conformance_all_ops'].read_bytes())
        self.assertEqual(verify.native_rate(plan), (25, 1))
        self.assertFalse(verify.fractional_animated(plan))
        scene = json.loads(SCENES['conformance_all_ops'].read_bytes())
        scene['fps'] = {'num': 50, 'den': 3}
        fractional = compile_scene(json.dumps(scene).encode())
        self.assertEqual(verify.native_rate(fractional), (50, 3))
        self.assertTrue(verify.fractional_animated(fractional))
        scene['tracks'] = []
        self.assertFalse(verify.fractional_animated(compile_scene(json.dumps(scene).encode())))

    def test_expectations_cover_every_plan_entity(self):
        plan = compile_scene(SCENES['conformance_all_ops'].read_bytes())
        expected = verify.expectations(plan)
        self.assertEqual(expected['mesh_objects'], plan['estimate']['instances'])
        self.assertEqual(expected['unique_meshes'], plan['estimate']['unique_meshes'])
        self.assertLessEqual(expected['triangles'], plan['estimate']['triangles'])
        self.assertEqual(expected['object_count'], 35)
        self.assertEqual(expected['used_materials'], ['beacon', 'clay', 'soft_glow', 'steel'])
        self.assertEqual(expected['nodes']['orb']['location'], [0, 0, 1.2])
        self.assertEqual(set(expected['tracks']), {'orb', 'halo', 'crate'})


if __name__ == '__main__':
    unittest.main()
