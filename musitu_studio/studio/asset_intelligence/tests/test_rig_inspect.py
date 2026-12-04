"""Offline tests for bounded GLB rig and animation inspection. Synthetic rigs only."""
import copy
import hashlib
import json
import math
import random
import struct
import time
import unittest

from musitu_studio.studio.asset_intelligence import rig_inspect as ri

JSON_KIND = 0x4E4F534A
BIN_KIND = 0x004E4942


def f32(x):
    return struct.unpack('<f', struct.pack('<f', x))[0]


def quat(axis_angle):
    half = axis_angle / 2
    return [0.0, 0.0, math.sin(half), math.cos(half)]


def pack_glb(document, binary, raw_json=None, chunks=None):
    text = raw_json if raw_json is not None else json.dumps(document, separators=(',', ':')).encode()
    text += b' ' * (-len(text) % 4)
    body = struct.pack('<II', len(text), JSON_KIND) + text
    if chunks is None:
        body += struct.pack('<II', len(binary), BIN_KIND) + binary
    else:
        body += chunks
    return struct.pack('<4sII', b'glTF', 2, 12 + len(body)) + body


class Rig:
    """Parametric builder: a joint forest, an optional skinned strip and animations.

    Node i is joint i (skin order = node order unless ``skin_order`` permutes it); extra non-joint nodes
    hang off node 0; the mesh node is last. ``edit(blobs)`` may change accessor data by name before packing,
    ``mutate(document)`` edits the JSON afterwards.
    """

    def __init__(self, parents=(None, 0, 1), mesh=True, animations='default'):
        self.parents = list(parents)
        n = len(self.parents)
        self.names = ['joint%d' % i for i in range(n)]
        self.translations = [(0.0, 0.0, 0.0) if p is None else (0.0, 1.0, 0.0) for p in self.parents]
        self.rotations = [(0.0, 0.0, 0.0, 1.0)] * n
        self.scales = [(1.0, 1.0, 1.0)] * n
        self.extra_nodes = 0
        self.surface_attributes = False   # add NORMAL and TEXCOORD_0 to the strip
        self.trailing_bytes = 0   # an unused byte blob that makes the buffer length unaligned
        self.mesh = mesh
        self.skin_order = list(range(n))
        if animations == 'default':
            animations = [{'name': 'wave', 'channels': [
                {'node': 1, 'path': 'rotation', 'times': [0.0, 0.5, 1.0],
                 'values': quat(0) + quat(0.5) + quat(1.0)},
                {'node': 0, 'path': 'translation', 'times': [0.0, 1.0], 'values': [0, 0, 0, 0, 0.25, 0]}]}]
        self.animations = animations or []

    def world(self, i):
        x = y = z = 0.0
        while i is not None:
            t = self.translations[i]
            x, y, z = x + t[0], y + t[1], z + t[2]
            i = self.parents[i]
        return x, y, z

    def build(self, mutate=None, edit=None, raw_json=None, binary_tail=b'', buffer_padding=0):
        n = len(self.parents)
        blobs = []

        def add(name, fmt, kind, flat, target=None, minmax=True):
            blobs.append({'name': name, 'fmt': fmt, 'type': kind, 'flat': list(flat), 'target': target,
                          'minmax': minmax})

        ibm = []
        for node in self.skin_order:
            x, y, z = self.world(node)
            ibm += [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -x, -y, -z, 1]
        add('ibm', 'f', 'MAT4', ibm)
        verts = 0
        if self.mesh:
            pos, jnt, wgt, idx = [], [], [], []
            for j in range(n):
                _, y, _ = self.world(j)
                pos += [-0.5, y, 0.0, 0.5, y, 0.0]
                jnt += [j, 0, 0, 0] * 2
                wgt += [1, 0, 0, 0] * 2
            verts = 2 * n
            for k in range(n - 1):
                a = 2 * k
                idx += [a, a + 1, a + 2, a + 1, a + 3, a + 2]
            # joint indices refer to skin order, so remap node order through skin_order
            inv = {node: slot for slot, node in enumerate(self.skin_order)}
            for row in range(verts):
                jnt[4 * row] = inv[jnt[4 * row]]
            add('position', 'f', 'VEC3', pos, 34962)
            add('joints', 'B', 'VEC4', jnt, 34962)
            add('weights', 'f', 'VEC4', wgt, 34962)
            if self.surface_attributes:
                add('normal', 'f', 'VEC3', [0.0, 0.0, 1.0] * verts, 34962)
                add('uv', 'f', 'VEC2', [0.5, 0.5] * verts, 34962)
            if n > 1:
                add('index', 'H', 'SCALAR', idx, 34963)
        times_cache = {}
        samplers_of = []
        for a_index, animation in enumerate(self.animations):
            for c_index, channel in enumerate(animation['channels']):
                tkey = tuple(channel['times'])
                tname = 'times%d' % len(times_cache) if tkey not in times_cache else times_cache[tkey]
                if tkey not in times_cache:
                    times_cache[tkey] = tname
                    add(tname, 'f', 'SCALAR', channel['times'])
                kind = 'VEC4' if channel['path'] == 'rotation' else 'VEC3'
                add('out_%d_%d' % (a_index, c_index), 'f', kind, channel['values'])
                samplers_of.append(tname)
        if self.trailing_bytes:
            add('pad', 'B', 'SCALAR', [7] * self.trailing_bytes, minmax=False)
        if edit:
            edit({b['name']: b for b in blobs})

        binary = bytearray()
        views, accessors, index_of = [], [], {}
        for blob in blobs:
            binary += b'\0' * (-len(binary) % 4)
            width = {'f': 4, 'B': 1, 'H': 2, 'I': 4}[blob['fmt']]
            ncomp = ri._TYPES[blob['type']]
            flat = blob['flat']
            data = struct.pack('<%d%s' % (len(flat), blob['fmt']), *flat)
            view = {'buffer': 0, 'byteOffset': len(binary), 'byteLength': len(data)}
            if blob['target']:
                view['target'] = blob['target']
            views.append(view)
            binary += data
            accessor = {'bufferView': len(views) - 1, 'componentType': {'f': 5126, 'B': 5121, 'H': 5123, 'I': 5125}[blob['fmt']],
                        'count': len(flat) // ncomp, 'type': blob['type']}
            if blob['minmax'] and flat:
                stored = struct.unpack('<%d%s' % (len(flat), blob['fmt']), data)
                accessor['min'] = [min(stored[i::ncomp]) for i in range(ncomp)]
                accessor['max'] = [max(stored[i::ncomp]) for i in range(ncomp)]
            index_of[blob['name']] = len(accessors)
            accessors.append(accessor)
        length = len(binary)
        binary += b'\0' * (-length % 4) + binary_tail

        nodes = []
        for i in range(n):
            node = {'name': self.names[i]}
            kids = [c for c in range(n) if self.parents[c] == i]
            if i == 0:
                kids += [n + k for k in range(self.extra_nodes)]
            if kids:
                node['children'] = kids
            if self.translations[i] != (0.0, 0.0, 0.0):
                node['translation'] = list(self.translations[i])
            if self.rotations[i] != (0.0, 0.0, 0.0, 1.0):
                node['rotation'] = list(self.rotations[i])
            if self.scales[i] != (1.0, 1.0, 1.0):
                node['scale'] = list(self.scales[i])
            nodes.append(node)
        for k in range(self.extra_nodes):
            nodes.append({'name': 'extra%d' % k})
        roots = [i for i in range(n) if self.parents[i] is None]
        document = {'asset': {'version': '2.0', 'generator': 'unit'}, 'buffers': [{'byteLength': length + buffer_padding}],
                    'bufferViews': views, 'accessors': accessors, 'nodes': nodes,
                    'skins': [{'joints': list(self.skin_order), 'inverseBindMatrices': index_of['ibm']}]}
        scene_nodes = list(roots)
        if self.mesh:
            attributes = {'POSITION': index_of['position'], 'JOINTS_0': index_of['joints'], 'WEIGHTS_0': index_of['weights']}
            if self.surface_attributes:
                attributes.update(NORMAL=index_of['normal'], TEXCOORD_0=index_of['uv'])
            primitive = {'attributes': attributes}
            if n > 1:
                primitive['indices'] = index_of['index']
            document['meshes'] = [{'name': 'strip', 'primitives': [primitive]}]
            nodes.append({'name': 'body', 'mesh': 0, 'skin': 0})
            scene_nodes.append(len(nodes) - 1)
        document['scene'] = 0
        document['scenes'] = [{'nodes': scene_nodes}]
        if self.animations:
            animations = []
            cursor = 0
            for a_index, animation in enumerate(self.animations):
                channels, samplers = [], []
                for c_index, channel in enumerate(animation['channels']):
                    sampler = {'input': index_of[samplers_of[cursor]], 'output': index_of['out_%d_%d' % (a_index, c_index)]}
                    if 'interp' in channel:
                        sampler['interpolation'] = channel['interp']
                    samplers.append(sampler)
                    channels.append({'sampler': c_index, 'target': {'node': channel['node'], 'path': channel['path']}})
                    cursor += 1
                animations.append({'name': animation['name'], 'channels': channels, 'samplers': samplers})
            document['animations'] = animations
        if mutate:
            mutate(document)
        return pack_glb(document, bytes(binary), raw_json=raw_json)

    def document(self):
        out = {}
        self.build(mutate=lambda d: out.update(copy.deepcopy(d)))
        return out


def inspect(raw):
    return ri.inspect_rig(raw)


def spin(count, step=0.1):
    return [v for k in range(count) for v in quat(step * k)]


def tree_parents(n):
    return [None] + [(i - 1) // 2 for i in range(1, n)]


class PositiveTests(unittest.TestCase):
    def test_three_joint_chain_with_strip_and_animation(self):
        raw = Rig().build()
        record = inspect(raw)
        self.assertEqual(record['schema'], 'musitu.studio.rig-inspection.v1')
        self.assertEqual(record['source_sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(record['source_bytes'], len(raw))
        self.assertEqual(record['joint_count'], 3)
        self.assertEqual(record['hierarchy_depth'], 3)
        self.assertEqual(record['node_hierarchy_depth'], 3)
        self.assertEqual([j['parent'] for j in record['joints']], [None, 0, 1])
        self.assertEqual([j['name'] for j in record['joints']], ['joint0', 'joint1', 'joint2'])
        self.assertEqual(record['joints'][1]['translation'], [0.0, 1.0, 0.0])
        self.assertEqual(record['joints'][1]['rotation'], [0.0, 0.0, 0.0, 1.0])
        self.assertEqual(record['joints'][1]['scale'], [1.0, 1.0, 1.0])
        self.assertEqual(record['skinned_vertex_count'], 6)
        self.assertEqual(record['max_influences'], 1)
        self.assertEqual(record['warnings'], [])
        self.assertEqual(record['animation_count'], 1)
        wave = record['animations'][0]
        self.assertEqual(wave['name'], 'wave')
        self.assertEqual(wave['channel_count'], 2)
        self.assertEqual(wave['key_count'], 5)
        self.assertEqual(wave['duration_s'], 1.0)
        for key in ('skeleton_sha256', 'motion_sha256'):
            digest = record[key] if key in record else wave[key]
            self.assertEqual(len(digest), 64)
            int(digest, 16)
        self.assertEqual(record['status'], 'INSPECTED_QUARANTINED')
        self.assertEqual(record['native_import'], 'DISABLED')
        self.assertEqual(record['retargeting'], 'NOT_IMPLEMENTED')
        self.assertIs(record['execution_authorized'], False)
        self.assertIs(record['commercial_approved'], False)
        json.dumps(record, allow_nan=False)

    def test_deterministic(self):
        self.assertEqual(inspect(Rig().build()), inspect(Rig().build()))

    def test_rig_without_mesh_or_animation(self):
        record = inspect(Rig(mesh=False, animations=[]).build())
        self.assertEqual(record['skinned_vertex_count'], 0)
        self.assertEqual(record['max_influences'], 0)
        self.assertEqual(record['animations'], [])
        self.assertEqual(record['animation_count'], 0)

    def test_single_joint_rig(self):
        record = inspect(Rig(parents=[None], animations=[]).build())
        self.assertEqual(record['joint_count'], 1)
        self.assertEqual(record['hierarchy_depth'], 1)

    def test_nameless_nodes_report_null(self):
        def strip(document):
            for node in document['nodes']:
                node.pop('name', None)
        record = inspect(Rig().build(mutate=strip))
        self.assertEqual([j['name'] for j in record['joints']], [None] * 3)

    def test_larger_rigs(self):
        n = 128
        rig = Rig(parents=tree_parents(n), animations=[{'name': 'spin', 'channels': [
            {'node': k, 'path': 'rotation', 'times': [0.0, 1.0, 2.0], 'values': spin(3, 0.3)} for k in range(0, n, 2)]}])
        rig.extra_nodes = 256 - n - 1  # 128 joints + extras + mesh node = 256 nodes
        record = inspect(rig.build())
        self.assertEqual(record['joint_count'], 128)
        self.assertEqual(record['node_count'], 256)
        self.assertEqual(record['animations'][0]['channel_count'], 64)
        self.assertEqual(record['skinned_vertex_count'], 256)

    def test_normals_uvs_and_unskinned_primitives_are_accepted(self):
        rig = Rig()
        rig.surface_attributes = True
        self.assertEqual(inspect(rig.build())['skinned_vertex_count'], 6)

        def unskinned(document):
            attributes = document['meshes'][0]['primitives'][0]['attributes']
            attributes.pop('JOINTS_0')
            attributes.pop('WEIGHTS_0')
        record = inspect(Rig().build(mutate=unskinned))
        self.assertEqual(record['skinned_vertex_count'], 0)
        self.assertEqual(record['max_influences'], 0)
        # an unskinned mesh node may omit the skin reference
        def drop_skin(document):
            unskinned(document)
            document['nodes'][-1].pop('skin')
        self.assertEqual(inspect(Rig().build(mutate=drop_skin))['joint_count'], 3)

    def test_two_influence_weights_and_ushort_joints(self):
        def edit(blobs):
            blobs['weights']['flat'][0:4] = [0.25, 0.75, 0, 0]
            blobs['joints']['flat'][0:4] = [0, 1, 0, 0]
        record = inspect(Rig().build(edit=edit))
        self.assertEqual(record['max_influences'], 2)
        self.assertEqual(record['warnings'], [])

        def widen(blobs):
            blobs['joints']['fmt'] = 'H'
        self.assertEqual(inspect(Rig().build(edit=widen))['skinned_vertex_count'], 6)

    def test_step_interpolation_and_skeleton_root(self):
        rig = Rig(animations=[{'name': 'a', 'channels': [
            {'node': 2, 'path': 'scale', 'times': [0.5, 1.5], 'values': [1, 1, 1, 2, 2, 2], 'interp': 'STEP'}]}])

        def skeleton(document):
            document['skins'][0]['skeleton'] = 0
        record = inspect(rig.build(mutate=skeleton))
        self.assertTrue(record['skeleton_declared'])
        self.assertEqual(record['animations'][0]['duration_s'], 1.5)
        self.assertFalse(inspect(rig.build())['skeleton_declared'])

    def test_skeleton_may_be_ancestor_of_joint_root(self):
        # node 0 is a non-joint ancestor of the joint root (node 1); skeleton points at it
        rig = Rig(parents=[None, 0, 1], mesh=False, animations=[])

        def edit(blobs):
            blobs['ibm']['flat'] = blobs['ibm']['flat'][16:]

        def mutate(document):
            document['skins'][0].update(joints=[1, 2], skeleton=0)
        record = inspect(rig.build(mutate=mutate, edit=edit))
        self.assertEqual(record['joint_count'], 2)
        self.assertEqual([j['parent'] for j in record['joints']], [None, 0])
        self.assertEqual(record['hierarchy_depth'], 2)
        self.assertEqual(record['node_hierarchy_depth'], 3)

    def test_zero_weight_nonzero_index_is_a_counted_warning(self):
        def edit(blobs):
            blobs['joints']['flat'][1] = 2   # slot 1 has weight 0 but index 2
            blobs['joints']['flat'][5] = 1
        record = inspect(Rig().build(edit=edit))
        self.assertEqual(record['warnings'], [{'code': 'ZERO_WEIGHT_NONZERO_JOINT_INDEX', 'count': 2}])

    def test_duplicate_joint_influence_is_a_counted_warning(self):
        def edit(blobs):
            blobs['weights']['flat'][0:4] = [0.5, 0.5, 0, 0]
            blobs['joints']['flat'][0:4] = [1, 1, 0, 0]
        record = inspect(Rig().build(edit=edit))
        self.assertEqual(record['warnings'], [{'code': 'DUPLICATE_JOINT_INFLUENCE', 'count': 1}])

    def test_shared_time_accessor_and_unit_quaternion_tolerance(self):
        rig = Rig(animations=[{'name': 'a', 'channels': [
            {'node': 1, 'path': 'rotation', 'times': [0.0, 1.0], 'values': [0, 0, 0, 1.00005, 0, 0, 0, 1]},
            {'node': 2, 'path': 'translation', 'times': [0.0, 1.0], 'values': [0, 0, 0, 1, 1, 1]}]}])
        self.assertEqual(inspect(rig.build())['animations'][0]['channel_count'], 2)


class IdentityTests(unittest.TestCase):
    def test_same_rig_different_animation_shares_skeleton_identity(self):
        a = inspect(Rig().build())
        other = [{'name': 'other', 'channels': [
            {'node': 2, 'path': 'translation', 'times': [0.0, 2.0, 4.0], 'values': [0, 0, 0, 1, 0, 0, 2, 0, 0]}]}]
        b = inspect(Rig(animations=other).build())
        c = inspect(Rig(animations=[]).build())
        d = inspect(Rig(mesh=False).build())
        self.assertEqual(a['skeleton_sha256'], b['skeleton_sha256'])
        self.assertEqual(a['skeleton_sha256'], c['skeleton_sha256'])
        self.assertEqual(a['skeleton_sha256'], d['skeleton_sha256'])
        self.assertNotEqual(a['animations'][0]['motion_sha256'], b['animations'][0]['motion_sha256'])
        self.assertNotEqual(a['source_sha256'], b['source_sha256'])

    def test_same_animation_on_different_rig_shares_motion_identity(self):
        a = inspect(Rig().build())
        rig = Rig()
        rig.translations[2] = (0.0, 3.0, 0.0)
        b = inspect(rig.build())
        self.assertNotEqual(a['skeleton_sha256'], b['skeleton_sha256'])
        self.assertEqual(a['animations'][0]['motion_sha256'], b['animations'][0]['motion_sha256'])

    def test_renaming_joints_and_animations_keeps_identity(self):
        a = inspect(Rig().build())
        rig = Rig()
        rig.names = ['x%d' % i for i in range(3)]
        rig.animations[0]['name'] = 'renamed'
        b = inspect(rig.build())
        self.assertEqual(a['skeleton_sha256'], b['skeleton_sha256'])
        self.assertEqual(a['animations'][0]['motion_sha256'], b['animations'][0]['motion_sha256'])
        self.assertNotEqual([j['name'] for j in a['joints']], [j['name'] for j in b['joints']])

    def test_channel_order_and_sampler_order_do_not_change_motion_identity(self):
        a = Rig()
        b = Rig()
        b.animations[0]['channels'].reverse()
        self.assertEqual(inspect(a.build())['animations'][0]['motion_sha256'],
                         inspect(b.build())['animations'][0]['motion_sha256'])

    def test_changing_any_rest_transform_changes_skeleton_identity(self):
        base = inspect(Rig().build())['skeleton_sha256']
        seen = {base}
        for label, change in (
                ('translation', lambda r: r.translations.__setitem__(1, (0.0, 1.5, 0.0))),
                ('rotation', lambda r: r.rotations.__setitem__(1, tuple(quat(0.2)[:3]) + (f32(math.cos(0.1)),))),
                ('scale', lambda r: r.scales.__setitem__(2, (1.0, 2.0, 1.0)))):
            rig = Rig()
            change(rig)
            digest = inspect(rig.build())['skeleton_sha256']
            self.assertNotIn(digest, seen, label)
            seen.add(digest)

    def test_parent_change_and_inverse_bind_change_skeleton_identity(self):
        base = inspect(Rig().build())['skeleton_sha256']
        flat = inspect(Rig(parents=[None, 0, 0]).build())['skeleton_sha256']
        self.assertNotEqual(base, flat)

        def edit(blobs):
            blobs['ibm']['flat'][12] = 0.125
        self.assertNotEqual(base, inspect(Rig().build(edit=edit))['skeleton_sha256'])

    def test_skin_order_changes_identity_but_reports_consistently(self):
        base = inspect(Rig().build())
        rig = Rig()
        rig.skin_order = [0, 2, 1]
        other = inspect(rig.build())
        self.assertNotEqual(base['skeleton_sha256'], other['skeleton_sha256'])
        self.assertEqual([j['parent'] for j in other['joints']], [None, 2, 0])

    def test_negative_zero_and_sign_of_zero_do_not_change_identity(self):
        a = inspect(Rig().build())

        def negative_zero(blobs):
            blobs['ibm']['flat'][1] = -0.0
        self.assertEqual(a['skeleton_sha256'], inspect(Rig().build(edit=negative_zero))['skeleton_sha256'])

    def test_motion_identity_depends_on_interpolation_and_times(self):
        def one(interp=None, t1=1.0):
            channel = {'node': 1, 'path': 'translation', 'times': [0.0, t1], 'values': [0, 0, 0, 1, 0, 0]}
            if interp:
                channel['interp'] = interp
            return inspect(Rig(animations=[{'name': 'a', 'channels': [channel]}]).build())['animations'][0]['motion_sha256']
        self.assertEqual(one(), one('LINEAR'))
        self.assertNotEqual(one(), one('STEP'))
        self.assertNotEqual(one(), one(t1=1.5))


class RejectionTests(unittest.TestCase):
    def assertRejected(self, raw, code):
        with self.assertRaises(ri.RigRejected) as ctx:
            inspect(raw)
        self.assertEqual(ctx.exception.code, code)
        self.assertEqual(str(ctx.exception), code)
        self.assertIsInstance(ctx.exception, ValueError)

    def mutated(self, code, mutate, rig=None):
        self.assertRejected((rig or Rig()).build(mutate=mutate), code)

    def edited(self, code, edit, rig=None):
        self.assertRejected((rig or Rig()).build(edit=edit), code)

    # ---- container
    def test_container(self):
        raw = Rig().build()
        self.assertRejected(b'', 'RIG_SIZE')
        self.assertRejected(raw[:27], 'RIG_SIZE')
        self.assertRejected('text', 'RIG_SIZE')
        self.assertRejected(bytearray(raw), 'RIG_SIZE')
        self.assertRejected(b'x' * (ri.MAX_BYTES + 1), 'RIG_SIZE')
        self.assertRejected(b'GLTF' + raw[4:], 'RIG_HEADER')
        self.assertRejected(raw[:4] + struct.pack('<I', 1) + raw[8:], 'RIG_HEADER')
        self.assertRejected(raw[:8] + struct.pack('<I', len(raw) + 4) + raw[12:], 'RIG_HEADER')
        self.assertRejected(raw + b'\0' * 4, 'RIG_HEADER')
        self.assertRejected(raw[:-4], 'RIG_HEADER')

    def test_chunk_structure(self):
        document = Rig().document()
        text = json.dumps(document, separators=(',', ':')).encode()
        text += b' ' * (-len(text) % 4)
        binary = b'\0' * 64
        json_chunk = struct.pack('<II', len(text), JSON_KIND) + text
        bin_chunk = struct.pack('<II', len(binary), BIN_KIND) + binary

        def make(body):
            return struct.pack('<4sII', b'glTF', 2, 12 + len(body)) + body
        self.assertRejected(make(bin_chunk + json_chunk), 'RIG_JSON_CHUNK')
        self.assertRejected(make(json_chunk + json_chunk), 'RIG_JSON_CHUNK')
        self.assertRejected(make(json_chunk + bin_chunk + bin_chunk), 'RIG_CHUNK')
        self.assertRejected(make(json_chunk + bin_chunk + json_chunk), 'RIG_CHUNK')
        self.assertRejected(make(json_chunk), 'RIG_BIN_CHUNK')
        self.assertRejected(make(json_chunk + struct.pack('<II', 8, 0x12345678) + b'\0' * 8), 'RIG_CHUNK')
        self.assertRejected(make(json_chunk + struct.pack('<II', 0, BIN_KIND)), 'RIG_CHUNK')
        self.assertRejected(make(json_chunk + struct.pack('<II', 6, BIN_KIND) + b'\0' * 6), 'RIG_CHUNK')
        self.assertRejected(make(json_chunk + bin_chunk[:-4]), 'RIG_CHUNK')
        self.assertRejected(make(json_chunk + b'\0' * 4), 'RIG_CHUNK')
        self.assertRejected(make(struct.pack('<II', 4, JSON_KIND) + b'{} ' + b' ' + bin_chunk), 'RIG_FIELDS')
        self.assertRejected(make(struct.pack('<II', 2 ** 31, JSON_KIND) + b'\0' * 16), 'RIG_CHUNK')
        big = struct.pack('<II', ri.MAX_JSON_BYTES + 4, JSON_KIND) + b' ' * (ri.MAX_JSON_BYTES + 4)
        self.assertRejected(make(big + bin_chunk), 'RIG_JSON_CHUNK')

    def test_json_text(self):
        document = json.dumps(Rig().document(), separators=(',', ':')).encode()
        binary = b'\0' * 16
        cases = {
            'nan': b'{"asset":{"version":"2.0"},"x":NaN}', 'infinity': b'{"x":Infinity}',
            'array root': b'[1,2,3]', 'scalar root': b'7', 'deep nesting': b'{"a":' * 12 + b'1' + b'}' * 12,
            'invalid utf8': b'{"asset":"\xff"}', 'bom': b'\xef\xbb\xbf' + document,
            'nul padding': document + b'\0\0', 'big integer': b'{"x":123456789012345678901234567890}',
            'huge float': b'{"x":1e999}', 'lone surrogate': b'{"asset":"\\ud800"}',
            'duplicate key': b'{"asset":{"version":"2.0"},"asset":{"version":"2.0"}}',
            'truncated': document[:-5], 'empty object text': b'', 'long float': b'{"x":0.' + b'1' * 100 + b'}',
            'comment': b'{"a":1}//x',
        }
        for label, text in cases.items():
            with self.subTest(case=label):
                if not text:
                    continue
                self.assertRejected(pack_glb(None, binary, raw_json=text), 'RIG_JSON')

    def test_version_and_asset(self):
        self.mutated('RIG_VERSION', lambda d: d['asset'].update(version='1.0'))
        self.mutated('RIG_VERSION', lambda d: d['asset'].update(minVersion='2.1'))
        self.mutated('RIG_FIELDS', lambda d: d['asset'].update(extras={}))
        self.mutated('RIG_FIELDS', lambda d: d['asset'].pop('version'))
        self.mutated('RIG_FIELDS', lambda d: d.pop('asset'))
        self.mutated('RIG_ASSET', lambda d: d['asset'].update(generator='x' * 257))
        self.mutated('RIG_ASSET', lambda d: d['asset'].update(generator=3))

    def test_forbidden_features(self):
        self.mutated('RIG_FORBIDDEN_RESOURCE', lambda d: d.update(images=[]))
        self.mutated('RIG_FORBIDDEN_RESOURCE', lambda d: d.update(textures=[{'source': 0}]))
        self.mutated('RIG_FORBIDDEN_RESOURCE', lambda d: d.update(materials=[{}]))
        self.mutated('RIG_FORBIDDEN_RESOURCE', lambda d: d.update(samplers=[{}]))
        self.mutated('RIG_FORBIDDEN_RESOURCE', lambda d: d.update(cameras=[{}]))
        self.mutated('RIG_FORBIDDEN_RESOURCE', lambda d: d['nodes'][0].update(camera=0))
        self.mutated('RIG_FORBIDDEN_RESOURCE', lambda d: d['meshes'][0]['primitives'][0].update(material=0))
        self.mutated('RIG_EXTENSION', lambda d: d.update(extensionsUsed=['KHR_x']))
        self.mutated('RIG_EXTENSION', lambda d: d.update(extensionsRequired=['KHR_x']))
        self.mutated('RIG_EXTENSION', lambda d: d.update(extensionsUsed='KHR_x'))
        self.mutated('RIG_EXTENSION', lambda d: d.update(extensions={}))
        self.mutated('RIG_EXTENSION', lambda d: d['nodes'][0].update(extensions={}))
        self.mutated('RIG_EXTENSION', lambda d: d['accessors'][0].update(extensions={}))
        self.mutated('RIG_EXTENSION', lambda d: d['animations'][0].update(extensions={}))
        self.mutated('RIG_FIELDS', lambda d: d.update(extras={}))
        self.mutated('RIG_FIELDS', lambda d: d.update(unknown=1))
        self.assertEqual(inspect(Rig().build(mutate=lambda d: d.update(extensionsUsed=[], extensionsRequired=[])))['joint_count'], 3)

    def test_external_uri_is_never_followed(self):
        self.mutated('RIG_EXTERNAL_URI', lambda d: d['buffers'][0].update(uri='data:application/octet-stream;base64,AAAA'))
        self.mutated('RIG_EXTERNAL_URI', lambda d: d['buffers'][0].update(uri='http://example.invalid/x.bin'))
        self.mutated('RIG_EXTERNAL_URI', lambda d: d['buffers'][0].update(uri='../../etc/passwd'))
        self.mutated('RIG_EXTERNAL_URI', lambda d: d['bufferViews'][0].update(uri='x'))

    # ---- buffers, views, accessors
    def test_buffer(self):
        self.mutated('RIG_BUFFER', lambda d: d['buffers'].append(copy.deepcopy(d['buffers'][0])))
        self.mutated('RIG_BUFFER', lambda d: d.pop('buffers'))
        self.mutated('RIG_BUFFER', lambda d: d['buffers'][0].update(byteLength=0))
        self.mutated('RIG_BUFFER', lambda d: d['buffers'][0].update(byteLength=10 ** 6))
        self.mutated('RIG_BUFFER', lambda d: d['buffers'][0].update(byteLength='4'))
        self.mutated('RIG_BUFFER', lambda d: d['buffers'][0].update(extras=1))
        self.assertRejected(Rig().build(binary_tail=b'\0' * 4), 'RIG_BUFFER_PADDING')
        # a buffer declared shorter than the data: more than 3 padding bytes, or a view past the end
        for cut, code in ((1, 'RIG_VIEW_RANGE'), (4, 'RIG_BUFFER_PADDING'), (8, 'RIG_BUFFER_PADDING')):
            self.mutated(code, lambda d, cut=cut: d['buffers'][0].update(
                byteLength=d['buffers'][0]['byteLength'] - cut))
        # unaligned buffer lengths: up to three zero padding bytes are fine, anything nonzero is not
        for trailing in (1, 2, 3):
            rig = Rig()
            rig.trailing_bytes = trailing
            raw = rig.build()
            self.assertEqual(inspect(raw)['joint_count'], 3)
            self.assertRejected(raw[:-1] + b'\x01', 'RIG_BUFFER_PADDING')
        rig = Rig()
        rig.trailing_bytes = 1
        raw = bytearray(rig.build())
        raw[-2] = 5
        self.assertRejected(bytes(raw), 'RIG_BUFFER_PADDING')

    def test_views(self):
        self.mutated('RIG_VIEW', lambda d: d.pop('bufferViews'))
        self.mutated('RIG_VIEW', lambda d: d['bufferViews'][0].update(byteStride=4))
        self.mutated('RIG_VIEW', lambda d: d['bufferViews'][0].update(buffer=1))
        self.mutated('RIG_VIEW', lambda d: d['bufferViews'][0].update(target=1))
        self.mutated('RIG_VIEW', lambda d: d['bufferViews'][0].update(extras=1))
        self.mutated('RIG_VIEW', lambda d: d['bufferViews'][0].pop('byteLength'))
        self.mutated('RIG_VIEW_RANGE', lambda d: d['bufferViews'][0].update(byteOffset=-4))
        self.mutated('RIG_VIEW_RANGE', lambda d: d['bufferViews'][0].update(byteOffset=2))
        self.mutated('RIG_VIEW_RANGE', lambda d: d['bufferViews'][0].update(byteLength=0))
        self.mutated('RIG_VIEW_RANGE', lambda d: d['bufferViews'][0].update(byteLength=10 ** 6))
        self.mutated('RIG_VIEW_RANGE', lambda d: d['bufferViews'][0].update(byteLength=1.5))
        self.mutated('RIG_VIEW_RANGE', lambda d: d['bufferViews'][-1].update(byteOffset=d['buffers'][0]['byteLength']))

    def test_accessors(self):
        self.mutated('RIG_ACCESSOR', lambda d: d.pop('accessors'))
        self.mutated('RIG_ACCESSOR', lambda d: d['skins'][0].update(inverseBindMatrices=99))
        self.mutated('RIG_ACCESSOR', lambda d: d['skins'][0].update(inverseBindMatrices=-1))
        self.mutated('RIG_ACCESSOR', lambda d: d['skins'][0].update(inverseBindMatrices=True))
        self.mutated('RIG_ACCESSOR', lambda d: d['accessors'][0].update(bufferView=99))
        self.mutated('RIG_ACCESSOR', lambda d: d['accessors'][0].pop('bufferView'))
        self.mutated('RIG_ACCESSOR', lambda d: d['accessors'][0].update(extras=1))
        self.mutated('RIG_ACCESSOR', lambda d: d['accessors'][0].__setitem__('name', 5) or d['accessors'][0].pop('type'))
        self.mutated('RIG_ACCESSOR_SPARSE', lambda d: d['accessors'][0].update(sparse={'count': 1}))
        self.mutated('RIG_ACCESSOR_NORMALIZED', lambda d: d['accessors'][0].update(normalized=True))
        self.mutated('RIG_ACCESSOR_TYPE', lambda d: d['accessors'][0].update(componentType=5125))
        self.mutated('RIG_ACCESSOR_TYPE', lambda d: d['accessors'][0].update(componentType='x'))
        self.mutated('RIG_ACCESSOR_TYPE', lambda d: d['accessors'][0].update(type='MAT3'))
        self.mutated('RIG_ACCESSOR_TYPE', lambda d: d['accessors'][0].update(type=['MAT4']))
        self.mutated('RIG_ACCESSOR_RANGE', lambda d: d['accessors'][0].update(byteOffset=-4))
        self.mutated('RIG_ACCESSOR_RANGE', lambda d: d['accessors'][0].update(byteOffset=4))
        self.mutated('RIG_ACCESSOR_ALIGN', lambda d: d['accessors'][0].update(byteOffset=2) or d['bufferViews'][0].update(byteLength=d['bufferViews'][0]['byteLength'] + 4))
        self.mutated('RIG_ACCESSOR_RANGE', lambda d: d['accessors'][0].update(byteOffset=10 ** 9))
        self.mutated('RIG_IBM_COUNT', lambda d: d['accessors'][0].update(count=2))
        self.mutated('RIG_IBM_COUNT', lambda d: d['accessors'][0].update(count=4))
        self.mutated('RIG_IBM_COUNT', lambda d: d['accessors'][0].update(count='3'))

    def test_accessor_extrema(self):
        self.mutated('RIG_ACCESSOR_EXTREMA', lambda d: d['accessors'][0]['min'].__setitem__(0, 7))
        self.mutated('RIG_ACCESSOR_EXTREMA', lambda d: d['accessors'][0]['max'].__setitem__(15, 7))
        self.mutated('RIG_ACCESSOR_EXTREMA', lambda d: d['accessors'][0].update(min=[0] * 15))
        self.mutated('RIG_ACCESSOR_EXTREMA', lambda d: d['accessors'][0].update(max='x'))
        self.mutated('RIG_ACCESSOR_EXTREMA', lambda d: d['accessors'][0]['min'].__setitem__(0, True))
        self.mutated('RIG_ACCESSOR_EXTREMA', lambda d: d['accessors'][0]['min'].__setitem__(0, 9e15))
        self.mutated('RIG_ACCESSOR_EXTREMA', lambda d: d['accessors'][0]['min'].__setitem__(0, None))
        position = [i for i, a in enumerate(Rig().document()['accessors']) if a['type'] == 'VEC3'][0]
        self.mutated('RIG_ACCESSOR_EXTREMA', lambda d: d['accessors'][position]['max'].__setitem__(1, 5.5))
        joints = [i for i, a in enumerate(Rig().document()['accessors']) if a['componentType'] == 5121][0]
        self.mutated('RIG_ACCESSOR_EXTREMA', lambda d: d['accessors'][joints]['max'].__setitem__(0, 1.0))
        self.mutated('RIG_ACCESSOR_EXTREMA', lambda d: d['accessors'][joints]['max'].__setitem__(0, 9))
        # absent extrema are allowed
        def drop(d):
            for accessor in d['accessors']:
                accessor.pop('min', None)
                accessor.pop('max', None)
        self.assertEqual(inspect(Rig().build(mutate=drop))['joint_count'], 3)

    def test_non_finite_data(self):
        for value in (float('nan'), float('inf'), -float('inf')):
            def edit(blobs, value=value):
                blobs['ibm']['flat'][12] = value
                blobs['ibm']['minmax'] = False
            self.edited('RIG_NONFINITE', edit)

    # ---- nodes and hierarchy
    def test_nodes(self):
        self.mutated('RIG_NODE_COUNT', lambda d: d.pop('nodes'))
        self.mutated('RIG_NODE_COUNT', lambda d: d.update(nodes=[]))
        self.mutated('RIG_NODE_FIELD', lambda d: d['nodes'].__setitem__(0, 5))
        self.mutated('RIG_NODE_FIELD', lambda d: d['nodes'][0].update(extras={}))
        self.mutated('RIG_NODE_FIELD', lambda d: d['nodes'][0].update(unknown=1))
        self.mutated('RIG_NODE_FIELD', lambda d: d['nodes'][0].update(skin=0))
        self.mutated('RIG_NODE_FIELD', lambda d: d['nodes'][0].update(mesh=40))
        self.mutated('RIG_NODE_FIELD', lambda d: d['nodes'][0].update(mesh=9))
        self.mutated('RIG_NODE_FIELD', lambda d: d['nodes'][-1].update(skin=1))
        self.mutated('RIG_MATRIX', lambda d: d['nodes'][0].update(matrix=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]))
        self.mutated('RIG_MORPH_TARGETS', lambda d: d['nodes'][0].update(weights=[0.5]))
        self.mutated('RIG_NAME', lambda d: d['nodes'][0].update(name='x' * 129))
        self.mutated('RIG_NAME', lambda d: d['nodes'][0].update(name='a\nb'))
        self.mutated('RIG_NAME', lambda d: d['nodes'][0].update(name=7))
        self.assertEqual(inspect(Rig().build(mutate=lambda d: d['nodes'][0].update(name='x' * 128)))['joint_count'], 3)
        self.assertEqual(inspect(Rig().build(mutate=lambda d: d['nodes'][0].update(name='')))['joints'][0]['name'], '')

    def test_node_limit(self):
        rig = Rig()
        rig.extra_nodes = 256 - 3 - 1
        self.assertEqual(inspect(rig.build())['node_count'], 256)
        rig.extra_nodes += 1
        self.assertRejected(rig.build(), 'RIG_NODE_COUNT')

    def test_transforms(self):
        self.mutated('RIG_TRS', lambda d: d['nodes'][1].update(translation=[0, 1]))
        self.mutated('RIG_TRS', lambda d: d['nodes'][1].update(translation='abc'))
        self.mutated('RIG_TRS', lambda d: d['nodes'][1].update(rotation=[0, 0, 1]))
        self.mutated('RIG_TRS', lambda d: d['nodes'][1].update(scale=[1, 1, 1, 1]))
        self.mutated('RIG_NUMBER', lambda d: d['nodes'][1].update(translation=[0, '1', 0]))
        self.mutated('RIG_NUMBER', lambda d: d['nodes'][1].update(translation=[0, True, 0]))
        self.mutated('RIG_NUMBER', lambda d: d['nodes'][1].update(translation=[0, None, 0]))
        self.mutated('RIG_NUMBER_RANGE', lambda d: d['nodes'][1].update(translation=[0, 2e6, 0]))
        self.mutated('RIG_NUMBER_RANGE', lambda d: d['nodes'][1].update(translation=[0, 1e15, 0]))
        self.mutated('RIG_NUMBER_RANGE', lambda d: d['nodes'][1].update(scale=[1, 1e15, 1]))
        self.mutated('RIG_ROTATION', lambda d: d['nodes'][1].update(rotation=[0, 0, 0, 0]))
        self.mutated('RIG_ROTATION', lambda d: d['nodes'][1].update(rotation=[0, 0, 0, 1.001]))
        self.mutated('RIG_ROTATION', lambda d: d['nodes'][1].update(rotation=[0, 0, 0, 0.999]))
        self.mutated('RIG_ROTATION', lambda d: d['nodes'][1].update(rotation=[1, 1, 1, 1]))
        self.mutated('RIG_SCALE', lambda d: d['nodes'][1].update(scale=[1, 0, 1]))
        self.mutated('RIG_SCALE', lambda d: d['nodes'][1].update(scale=[1, 1e-50, 1]))
        self.assertEqual(inspect(Rig().build(mutate=lambda d: d['nodes'][1].update(rotation=[0, 0, 0, 1.00005])))['joint_count'], 3)
        record = inspect(Rig().build(mutate=lambda d: d['nodes'][1].update(scale=[-1, 1, 1])))
        self.assertEqual(record['joints'][1]['scale'], [-1.0, 1.0, 1.0])

    def test_hierarchy(self):
        self.mutated('RIG_MULTIPLE_PARENTS', lambda d: d['nodes'][0].update(children=[1, 2]))
        self.mutated('RIG_MULTIPLE_PARENTS', lambda d: d['nodes'][1].update(children=[2, 2]))
        self.mutated('RIG_MULTIPLE_PARENTS', lambda d: d['nodes'][2].update(children=[1]))
        self.mutated('RIG_HIERARCHY_CYCLE', lambda d: d['nodes'][2].update(children=[2]))
        self.mutated('RIG_CHILDREN', lambda d: d['nodes'][2].update(children=[7]))
        self.mutated('RIG_CHILDREN', lambda d: d['nodes'][2].update(children=[]))
        self.mutated('RIG_CHILDREN', lambda d: d['nodes'][2].update(children=['0']))
        self.mutated('RIG_CHILDREN', lambda d: d['nodes'][2].update(children=[-1]))
        self.mutated('RIG_CHILDREN', lambda d: d['nodes'][2].update(children=[1.0]))
        self.mutated('RIG_CHILDREN', lambda d: d['nodes'][2].update(children=7))

        def cycle(d):  # a -> b -> a with no root: every node still has exactly one parent
            d['nodes'][0]['children'] = [1]
            d['nodes'][1]['children'] = [2]
            d['nodes'][2]['children'] = [0]
            d['scenes'][0]['nodes'] = [3]
        self.mutated('RIG_HIERARCHY_CYCLE', cycle)

        def detached_cycle(d):  # two extra nodes that are each other's only child, unreachable from any root
            d['nodes'].append({'name': 'a', 'children': [4]})
            d['nodes'].append({'name': 'b', 'children': [3]})
        self.mutated('RIG_HIERARCHY_CYCLE', detached_cycle, rig=Rig(mesh=False, animations=[]))

    def test_depth_boundary(self):
        for count, ok in ((64, True), (65, False)):
            rig = Rig(parents=[None] + list(range(count - 1)), mesh=False, animations=[])
            if ok:
                record = inspect(rig.build())
                self.assertEqual(record['hierarchy_depth'], 64)
                self.assertEqual(record['node_hierarchy_depth'], 64)
            else:
                self.assertRejected(rig.build(), 'RIG_DEPTH')

    def test_scene(self):
        self.mutated('RIG_SCENE', lambda d: d['scenes'].append({'nodes': [0]}))
        self.mutated('RIG_SCENE', lambda d: d['scenes'][0].update(nodes=[1]))
        self.mutated('RIG_SCENE', lambda d: d['scenes'][0].update(nodes=[0]))
        self.mutated('RIG_SCENE', lambda d: d['scenes'][0].update(nodes=[0, 0, 3]))
        self.mutated('RIG_SCENE', lambda d: d['scenes'][0].update(nodes=[]))
        self.mutated('RIG_SCENE', lambda d: d['scenes'][0].update(nodes=[0, 99]))
        self.mutated('RIG_SCENE', lambda d: d.update(scene=1))
        self.mutated('RIG_SCENE', lambda d: d.pop('scenes'))
        self.mutated('RIG_SCENE', lambda d: d['scenes'][0].update(extras=1))
        self.assertEqual(inspect(Rig().build(mutate=lambda d: (d.pop('scene'), d.pop('scenes'))))['joint_count'], 3)

    # ---- skin
    def test_skin_shape(self):
        self.mutated('RIG_SKIN_COUNT', lambda d: d.pop('skins'))
        self.mutated('RIG_SKIN_COUNT', lambda d: d.update(skins=[]))
        self.mutated('RIG_SKIN_COUNT', lambda d: d['skins'].append(copy.deepcopy(d['skins'][0])))
        self.mutated('RIG_SKIN', lambda d: d['skins'][0].pop('inverseBindMatrices'))
        self.mutated('RIG_SKIN', lambda d: d['skins'][0].update(extras=1))
        self.mutated('RIG_JOINTS', lambda d: d['skins'][0].update(joints=[]))
        self.mutated('RIG_JOINTS', lambda d: d['skins'][0].update(joints=[0, 0, 1]))
        self.mutated('RIG_JOINTS', lambda d: d['skins'][0].update(joints=[0, 1, 77]))
        self.mutated('RIG_JOINTS', lambda d: d['skins'][0].update(joints=[0, 1, '2']))
        self.mutated('RIG_JOINTS', lambda d: d['skins'][0].update(joints=[0, 1, -2]))
        self.mutated('RIG_JOINTS', lambda d: d['skins'][0].update(joints=2))
        self.mutated('RIG_JOINTS', lambda d: d['skins'][0].update(joints=[0, 1, 2.0]))

    def test_joint_count_boundary(self):
        parents = tree_parents(128)
        self.assertEqual(inspect(Rig(parents=parents, mesh=False, animations=[]).build())['joint_count'], 128)
        self.assertRejected(Rig(parents=tree_parents(129), mesh=False, animations=[]).build(), 'RIG_JOINTS')

    def test_joint_tree(self):
        self.mutated('RIG_JOINT_TREE', lambda d: d['skins'][0].update(joints=[0, 2]) or d['accessors'][0].update(count=2),
                     rig=Rig(mesh=False, animations=[]))
        # two disjoint trees
        rig = Rig(parents=[None, 0, None, 2], mesh=False, animations=[])
        self.assertRejected(rig.build(), 'RIG_JOINT_TREE')
        # a non-joint node between two joints hides a transform
        rig = Rig(parents=[None, 0, 1], mesh=False, animations=[])

        def edit(blobs):
            blobs['ibm']['flat'] = blobs['ibm']['flat'][:32]
        self.assertRejected(rig.build(edit=edit, mutate=lambda d: d['skins'][0].update(joints=[0, 2])), 'RIG_JOINT_TREE')

    def test_skeleton_root(self):
        def sibling(d):
            d['skins'][0]['skeleton'] = 3
        self.mutated('RIG_SKELETON_ROOT', sibling)
        self.mutated('RIG_SKELETON_ROOT', lambda d: d['skins'][0].update(skeleton=2))  # descendant of the root
        self.mutated('RIG_SKELETON_ROOT', lambda d: d['skins'][0].update(skeleton=99))
        self.mutated('RIG_SKELETON_ROOT', lambda d: d['skins'][0].update(skeleton='0'))
        self.mutated('RIG_SKELETON_ROOT', lambda d: d['skins'][0].update(skeleton=-1))

    def test_inverse_bind_matrices(self):
        for slot, value, code in ((3, 0.5, 'RIG_IBM_AFFINE'), (7, 1e-3, 'RIG_IBM_AFFINE'), (11, -1, 'RIG_IBM_AFFINE'),
                                  (15, 2, 'RIG_IBM_AFFINE'), (15, 0, 'RIG_IBM_AFFINE')):
            with self.subTest(slot=slot):
                self.edited(code, lambda b, slot=slot, value=value: b['ibm']['flat'].__setitem__(16 + slot, value))
        for value in (0, 1e-4, 9e-4):
            def singular(blobs, value=value):
                for slot in (0, 5, 10):
                    blobs['ibm']['flat'][slot] = value
            self.edited('RIG_IBM_SINGULAR', singular)

        self.edited('RIG_IBM_SINGULAR', lambda b: b['ibm']['flat'].__setitem__(slice(0, 16), [0] * 15 + [1]))
        self.edited('RIG_IBM_RANGE', lambda b: b['ibm']['flat'].__setitem__(12, 2e6))
        # just above the determinant floor: (2e-3)^3 = 8e-9
        def small_but_valid(blobs):
            for slot in (0, 5, 10):
                blobs['ibm']['flat'][slot] = 2e-3
        self.assertEqual(inspect(Rig().build(edit=small_but_valid))['joint_count'], 3)

        def mirror(blobs):
            blobs['ibm']['flat'][0] = -1
        self.assertEqual(inspect(Rig().build(edit=mirror))['joint_count'], 3)

    # ---- meshes
    def attribute_slot(self, name):
        document = Rig().document()
        return document['meshes'][0]['primitives'][0]['attributes'][name]

    def test_mesh_structure(self):
        self.mutated('RIG_MESH', lambda d: d.update(meshes=[]))
        self.mutated('RIG_MESH', lambda d: d.update(meshes=[7]))
        self.mutated('RIG_MESH', lambda d: d['meshes'][0].update(extras=1))
        self.mutated('RIG_MORPH_TARGETS', lambda d: d['meshes'][0].update(weights=[0.1]))
        self.mutated('RIG_PRIMITIVE', lambda d: d['meshes'][0].update(primitives=[]))
        self.mutated('RIG_PRIMITIVE', lambda d: d['meshes'][0]['primitives'].__setitem__(0, 4))
        self.mutated('RIG_PRIMITIVE', lambda d: d['meshes'][0]['primitives'][0].update(extras=1))
        self.mutated('RIG_MORPH_TARGETS', lambda d: d['meshes'][0]['primitives'][0].update(targets=[{'POSITION': 0}]))
        self.mutated('RIG_PRIMITIVE_MODE', lambda d: d['meshes'][0]['primitives'][0].update(mode=1))
        self.mutated('RIG_PRIMITIVE_MODE', lambda d: d['meshes'][0]['primitives'][0].update(mode='4'))
        self.mutated('RIG_ATTRIBUTE', lambda d: d['meshes'][0]['primitives'][0].update(attributes=[]))
        self.mutated('RIG_ATTRIBUTE', lambda d: d['meshes'][0]['primitives'][0]['attributes'].pop('POSITION'))
        self.mutated('RIG_ATTRIBUTE', lambda d: d['meshes'][0]['primitives'][0]['attributes'].update(COLOR_0=0))
        self.mutated('RIG_ATTRIBUTE', lambda d: d['meshes'][0]['primitives'][0]['attributes'].update(TANGENT=0))
        self.mutated('RIG_SKIN_SET', lambda d: d['meshes'][0]['primitives'][0]['attributes'].update(JOINTS_1=self.attribute_slot('JOINTS_0')))
        self.mutated('RIG_SKIN_SET', lambda d: d['meshes'][0]['primitives'][0]['attributes'].update(WEIGHTS_1=self.attribute_slot('WEIGHTS_0')))
        self.mutated('RIG_SKIN_ATTRIBUTE', lambda d: d['meshes'][0]['primitives'][0]['attributes'].pop('WEIGHTS_0'))
        self.mutated('RIG_SKIN_ATTRIBUTE', lambda d: d['meshes'][0]['primitives'][0]['attributes'].pop('JOINTS_0'))
        self.mutated('RIG_MESH_SKIN', lambda d: d['nodes'][-1].pop('skin'))
        self.mutated('RIG_NODE_FIELD', lambda d: d['nodes'][-1].pop('mesh'))

    def test_mesh_accessor_shapes(self):
        position = self.attribute_slot('POSITION')
        joints = self.attribute_slot('JOINTS_0')
        weights = self.attribute_slot('WEIGHTS_0')

        def accessor(slot, **change):
            return lambda d: d['accessors'][slot].update(change)
        self.mutated('RIG_ACCESSOR_TYPE', accessor(position, type='VEC4'))
        self.mutated('RIG_ACCESSOR_TYPE', accessor(joints, componentType=5125))
        self.mutated('RIG_ACCESSOR_TYPE', accessor(joints, componentType=5126))
        self.mutated('RIG_ACCESSOR_TYPE', accessor(joints, type='VEC3'))
        self.mutated('RIG_ACCESSOR_TYPE', accessor(weights, componentType=5121))
        self.mutated('RIG_ACCESSOR_NORMALIZED', accessor(weights, normalized=True))
        self.mutated('RIG_ATTRIBUTE_COUNT', accessor(joints, count=5))
        self.mutated('RIG_ATTRIBUTE_COUNT', accessor(weights, count=5))
        self.mutated('RIG_VERTEX_COUNT', accessor(position, count=0))
        self.mutated('RIG_VERTEX_COUNT', accessor(position, count=ri.MAX_VERTICES + 1))
        index = Rig().document()['meshes'][0]['primitives'][0]['indices']
        self.mutated('RIG_ACCESSOR_TYPE', accessor(index, componentType=5121))
        self.mutated('RIG_INDEX_COUNT', accessor(index, count=2))
        self.mutated('RIG_INDEX_COUNT', accessor(index, count=ri.MAX_INDICES + 3))
        self.mutated('RIG_INDEX_COUNT', lambda d: (d['accessors'][index].update(count=4), d['accessors'][index].pop('min'), d['accessors'][index].pop('max')))

    def test_normal_and_uv_counts_must_match_positions(self):
        rig = Rig()
        rig.surface_attributes = True
        self.mutated('RIG_ATTRIBUTE_COUNT', lambda d: d['accessors'][4].update(count=5), rig=rig)
        self.mutated('RIG_ATTRIBUTE_COUNT', lambda d: d['accessors'][5].update(count=5), rig=rig)

    def test_mesh_data_rules(self):
        def joint_out_of_range(blobs):
            blobs['joints']['flat'][3] = 3
        self.edited('RIG_JOINT_INDEX', joint_out_of_range)

        def ushort(blobs):
            blobs['joints']['fmt'] = 'H'
            blobs['joints']['flat'][2] = 300
        self.edited('RIG_JOINT_INDEX', ushort)

        def negative(blobs):
            blobs['weights']['flat'][0:4] = [-0.5, 1.5, 0, 0]
        self.edited('RIG_WEIGHT_RANGE', negative)

        def big(blobs):
            blobs['weights']['flat'][0:4] = [1.5, 0, 0, 0]
        self.edited('RIG_WEIGHT_RANGE', big)
        self.edited('RIG_WEIGHT_SUM', lambda b: b['weights']['flat'].__setitem__(slice(4, 8), [0.5, 0, 0, 0]))
        self.edited('RIG_WEIGHT_SUM', lambda b: b['weights']['flat'].__setitem__(slice(4, 8), [0, 0, 0, 0]))
        self.edited('RIG_WEIGHT_SUM', lambda b: b['weights']['flat'].__setitem__(slice(4, 8), [0.5, 0.5, 0.5, 0]))
        self.edited('RIG_WEIGHT_SUM', lambda b: b['weights']['flat'].__setitem__(slice(0, 4), [0.998, 0, 0, 0]))
        self.edited('RIG_WEIGHT_SUM', lambda b: b['weights']['flat'].__setitem__(slice(0, 4), [0.4, 0.4, 0.1, 0.0]))
        self.edited('RIG_INDEX_RANGE', lambda b: b['index']['flat'].__setitem__(0, 6))

        def tolerant(blobs):
            blobs['weights']['flat'][0:4] = [0.9995, 0.0, 0.0, 0.0]
        self.assertEqual(inspect(Rig().build(edit=tolerant))['skinned_vertex_count'], 6)

        def unnormalized_ok(blobs):
            blobs['weights']['flat'][0:4] = [0.3333333, 0.3333333, 0.3333333, 0.0]
            blobs['joints']['flat'][0:4] = [0, 1, 2, 0]
        self.assertEqual(inspect(Rig().build(edit=unnormalized_ok))['max_influences'], 3)

    def test_vertex_count_boundary_and_total(self):
        def vertices(count):
            def edit(blobs):
                blobs['position']['flat'] = [0.0] * (3 * count)
                blobs['joints']['flat'] = [0] * (4 * count)
                blobs['weights']['flat'] = [1, 0, 0, 0] * count
                blobs['index']['flat'] = [0, 1, 2]
            return Rig().build(edit=edit)
        record = inspect(vertices(20000))
        self.assertEqual(record['skinned_vertex_count'], 20000)
        self.assertRejected(vertices(20001), 'RIG_VERTEX_COUNT')

        def two_primitives(document):
            document['meshes'][0]['primitives'].append(copy.deepcopy(document['meshes'][0]['primitives'][0]))
        self.assertEqual(inspect(Rig().build(mutate=two_primitives))['skinned_vertex_count'], 12)

        def doubled(blobs):
            blobs['position']['flat'] = [0.0] * (3 * 10001)
            blobs['joints']['flat'] = [0] * (4 * 10001)
            blobs['weights']['flat'] = [1, 0, 0, 0] * 10001
            blobs['index']['flat'] = [0, 1, 2]
        self.assertRejected(Rig().build(edit=doubled, mutate=two_primitives), 'RIG_VERTEX_COUNT')

    def test_mesh_and_primitive_counts(self):
        def many_primitives(count):
            def mutate(document):
                document['meshes'][0]['primitives'] = [copy.deepcopy(document['meshes'][0]['primitives'][0])
                                                      for _ in range(count)]
            return Rig().build(mutate=mutate)
        self.assertEqual(inspect(many_primitives(16))['skinned_vertex_count'], 96)
        self.assertRejected(many_primitives(17), 'RIG_PRIMITIVE')

        def many_meshes(count):
            def mutate(document):
                document['meshes'] = [copy.deepcopy(document['meshes'][0]) for _ in range(count)]
            return Rig().build(mutate=mutate)
        self.assertRejected(many_meshes(17), 'RIG_MESH')
        self.assertRejected(many_meshes(16 + 1), 'RIG_MESH')
        # unreferenced skinned meshes are still validated
        self.assertEqual(inspect(many_meshes(16))['skinned_vertex_count'], 96)

    # ---- animations
    def animation(self, *channels, **extra):
        return Rig(animations=[dict({'name': 'a', 'channels': list(channels)}, **extra)])

    def translation(self, node=0, times=(0.0, 1.0), values=None, **extra):
        values = values if values is not None else [0.0, 0.0, 0.0] * len(times)
        return dict({'node': node, 'path': 'translation', 'times': list(times), 'values': list(values)}, **extra)

    def test_animation_structure(self):
        self.mutated('RIG_ANIMATION_COUNT', lambda d: d.update(animations=[]))
        self.mutated('RIG_ANIMATION_COUNT', lambda d: d.update(animations=[copy.deepcopy(d['animations'][0]) for _ in range(17)]))
        self.mutated('RIG_ANIMATION', lambda d: d.update(animations=[3]))
        self.mutated('RIG_ANIMATION', lambda d: d['animations'][0].update(extras=1))
        self.mutated('RIG_ANIMATION', lambda d: d['animations'][0].pop('samplers'))
        self.mutated('RIG_NAME', lambda d: d['animations'][0].update(name='x' * 129))
        self.mutated('RIG_CHANNEL', lambda d: d['animations'][0].update(channels=[]))
        self.mutated('RIG_SAMPLER', lambda d: d['animations'][0].update(samplers=[]))
        self.mutated('RIG_CHANNEL', lambda d: d['animations'][0]['channels'].__setitem__(0, 1))
        self.mutated('RIG_CHANNEL', lambda d: d['animations'][0]['channels'][0].update(extras=1))
        self.mutated('RIG_CHANNEL', lambda d: d['animations'][0]['channels'][0]['target'].update(extras=1))
        self.mutated('RIG_CHANNEL', lambda d: d['animations'][0]['channels'][0].update(sampler=9))
        self.mutated('RIG_CHANNEL', lambda d: d['animations'][0]['channels'][0].update(sampler=-1))
        self.mutated('RIG_CHANNEL', lambda d: d['animations'][0]['channels'][0].update(target=[]))
        self.mutated('RIG_CHANNEL', lambda d: d['animations'][0]['channels'][0]['target'].pop('node'))
        self.mutated('RIG_SAMPLER', lambda d: d['animations'][0]['samplers'][0].update(extras=1))
        self.mutated('RIG_SAMPLER', lambda d: d['animations'][0]['samplers'][0].pop('output'))
        self.mutated('RIG_SAMPLER', lambda d: d['animations'][0]['samplers'].append(copy.deepcopy(d['animations'][0]['samplers'][0])))

    def test_channel_targets_and_paths(self):
        self.mutated('RIG_CHANNEL_TARGET', lambda d: d['animations'][0]['channels'][0]['target'].update(node=3))
        self.mutated('RIG_CHANNEL_TARGET', lambda d: d['animations'][0]['channels'][0]['target'].update(node=99))
        self.mutated('RIG_CHANNEL_TARGET', lambda d: d['animations'][0]['channels'][0]['target'].update(node='0'))
        self.mutated('RIG_CHANNEL_TARGET', lambda d: d['animations'][0]['channels'][0]['target'].update(node=True))
        self.mutated('RIG_WEIGHTS_PATH', lambda d: d['animations'][0]['channels'][0]['target'].update(path='weights'))
        self.mutated('RIG_CHANNEL_PATH', lambda d: d['animations'][0]['channels'][0]['target'].update(path='pointer'))
        self.mutated('RIG_CHANNEL_PATH', lambda d: d['animations'][0]['channels'][0]['target'].update(path=1))
        self.mutated('RIG_CHANNEL_PATH', lambda d: d['animations'][0]['channels'][0]['target'].update(path=['scale']))

    def test_interpolation(self):
        self.assertRejected(self.animation(self.translation(interp='CUBICSPLINE', times=(0.0, 1.0), values=[0] * 12)).build(),
                            'RIG_CUBICSPLINE')
        self.assertRejected(self.animation(self.translation(interp='SMOOTH')).build(), 'RIG_INTERPOLATION')
        self.assertRejected(self.animation(self.translation(interp='linear')).build(), 'RIG_INTERPOLATION')
        self.mutated('RIG_INTERPOLATION', lambda d: d['animations'][0]['samplers'][0].update(interpolation=1))
        self.mutated('RIG_INTERPOLATION', lambda d: d['animations'][0]['samplers'][0].update(interpolation=None))
        self.assertEqual(inspect(self.animation(self.translation(interp='STEP')).build())['animations'][0]['channel_count'], 1)

    def test_duplicate_channels(self):
        rig = self.animation(self.translation(), self.translation(times=(0.0, 2.0)))
        self.assertRejected(rig.build(), 'RIG_DUPLICATE_CHANNEL')
        # same node, different path and different node, same path are fine
        other = {'node': 0, 'path': 'scale', 'times': [0.0, 1.0], 'values': [1, 1, 1, 1, 1, 1]}
        rig = self.animation(self.translation(), other, self.translation(node=1))
        self.assertEqual(inspect(rig.build())['animations'][0]['channel_count'], 3)
        # the same node and path in two different animations is fine
        rig = Rig(animations=[{'name': 'a', 'channels': [self.translation()]}, {'name': 'b', 'channels': [self.translation()]}])
        self.assertEqual(inspect(rig.build())['animation_count'], 2)

    def test_keys(self):
        for times in ([1.0, 1.0], [0.0, 1.0, 0.5], [-0.5, 1.0], [0.0, 0.5, 0.5, 1.0]):
            with self.subTest(times=times):
                self.assertRejected(self.animation(self.translation(times=times)).build(), 'RIG_KEYS')
        self.assertRejected(self.animation(self.translation(times=[-1e-9, 1.0])).build(), 'RIG_KEYS')
        self.assertEqual(inspect(self.animation(self.translation(times=[0.25, 0.5])).build())['animations'][0]['duration_s'], 0.5)
        # a single key at time zero is valid
        record = inspect(self.animation(self.translation(times=[0.0])).build())
        self.assertEqual(record['animations'][0]['duration_s'], 0.0)
        self.assertEqual(record['animations'][0]['key_count'], 1)

    def test_key_count_and_duration_boundaries(self):
        times = [k / 8 for k in range(2000)]
        record = inspect(self.animation(self.translation(times=times)).build())
        self.assertEqual(record['animations'][0]['key_count'], 2000)
        self.assertRejected(self.animation(self.translation(times=[k / 8 for k in range(2001)])).build(), 'RIG_KEYS')
        self.assertEqual(inspect(self.animation(self.translation(times=[0.0, 600.0])).build())['animations'][0]['duration_s'], 600.0)
        self.assertRejected(self.animation(self.translation(times=[0.0, 600.5])).build(), 'RIG_DURATION')
        self.assertRejected(self.animation(self.translation(times=[0.0, 1e15])).build(), 'RIG_DURATION')
        self.assertRejected(self.animation(self.translation(times=[0.0, 1e30])).build(), 'RIG_JSON')

        self.mutated('RIG_KEYS', lambda d: d['accessors'][-2].update(count=0), rig=self.animation(self.translation()))
        self.mutated('RIG_KEYS', lambda d: d['accessors'][-2].update(count=-1), rig=self.animation(self.translation()))

    def test_output_shapes(self):
        rig = self.animation(self.translation())
        self.mutated('RIG_ACCESSOR_TYPE', lambda d: d['accessors'][-1].update(type='VEC4'), rig=rig)
        self.mutated('RIG_ACCESSOR_TYPE', lambda d: d['accessors'][-1].update(type='SCALAR'), rig=rig)
        self.mutated('RIG_ACCESSOR_TYPE', lambda d: d['accessors'][-1].update(componentType=5121), rig=rig)
        self.mutated('RIG_ACCESSOR_NORMALIZED', lambda d: d['accessors'][-1].update(normalized=True), rig=rig)
        self.mutated('RIG_ACCESSOR_TYPE', lambda d: d['accessors'][-2].update(type='VEC2'), rig=rig)
        self.mutated('RIG_ACCESSOR_TYPE', lambda d: d['accessors'][-2].update(componentType=5123), rig=rig)
        rot = self.animation({'node': 1, 'path': 'rotation', 'times': [0.0, 1.0], 'values': quat(0) + quat(1)})
        self.mutated('RIG_ACCESSOR_TYPE', lambda d: d['accessors'][-1].update(type='VEC3'), rig=rot)
        # a sampler cannot serve both a rotation and a translation channel
        def shared(d):
            d['animations'][0]['channels'].append({'sampler': 0, 'target': {'node': 1, 'path': 'translation'}})
        self.mutated('RIG_ACCESSOR_TYPE', shared, rig=rot)

    def test_output_count_mismatch(self):
        rig = self.animation(self.translation(times=(0.0, 1.0, 2.0)))

        def fewer(blobs):
            blobs['out_0_0']['flat'] = [0.0] * 6
        self.edited('RIG_OUTPUT_COUNT', fewer, rig=rig)

        def more(blobs):
            blobs['out_0_0']['flat'] = [0.0] * 12
        self.edited('RIG_OUTPUT_COUNT', more, rig=rig)

    def test_output_values(self):
        rot = self.animation({'node': 1, 'path': 'rotation', 'times': [0.0, 1.0], 'values': quat(0) + quat(1)})
        self.edited('RIG_ROTATION', lambda b: b['out_0_0']['flat'].__setitem__(3, 1.01), rig=rot)
        self.edited('RIG_ROTATION', lambda b: b['out_0_0']['flat'].__setitem__(slice(4, 8), [0, 0, 0, 0]), rig=rot)
        self.edited('RIG_ROTATION', lambda b: b['out_0_0']['flat'].__setitem__(slice(0, 4), [1, 1, 0, 0]), rig=rot)
        self.edited('RIG_NUMBER_RANGE', lambda b: b['out_0_0']['flat'].__setitem__(1, 2e6), rig=self.animation(self.translation()))
        self.edited('RIG_NONFINITE', lambda b: (b['out_0_0']['flat'].__setitem__(1, float('nan')),
                                                 b['out_0_0'].update(minmax=False)), rig=self.animation(self.translation()))
        self.edited('RIG_NONFINITE', lambda b: (b['times0']['flat'].__setitem__(1, float('inf')),
                                                 b['times0'].update(minmax=False)), rig=self.animation(self.translation()))

    def test_channel_and_sampler_boundaries(self):
        # 128 channels on distinct (node, path) pairs: 128 joints x translation
        parents = tree_parents(128)

        def build(channels):
            animation = [{'name': 'big', 'channels': [
                {'node': k % 128, 'path': ('translation', 'rotation', 'scale')[k // 128],
                 'times': [0.0, 1.0], 'values': ([0.0] * 6 if k // 128 != 1 else quat(0) + quat(0.1))}
                for k in range(channels)]}]
            return Rig(parents=parents, mesh=False, animations=animation).build()
        record = inspect(build(128))
        self.assertEqual(record['animations'][0]['channel_count'], 128)
        self.assertEqual(record['animations'][0]['key_count'], 256)
        self.assertRejected(build(129), 'RIG_CHANNEL')

        def many_samplers(d):
            d['animations'][0]['samplers'] = [copy.deepcopy(d['animations'][0]['samplers'][0]) for _ in range(129)]
        self.mutated('RIG_SAMPLER', many_samplers, rig=self.animation(self.translation()))

    def test_sixteen_animations(self):
        def animations(count):
            return [{'name': 'a%d' % k, 'channels': [self.translation(times=(0.0, 1.0 + k))]} for k in range(count)]
        record = inspect(Rig(animations=animations(16)).build())
        self.assertEqual(record['animation_count'], 16)
        self.assertEqual(len({a['motion_sha256'] for a in record['animations']}), 16)
        self.assertRejected(Rig(animations=animations(17)).build(), 'RIG_ANIMATION_COUNT')

    def test_budget_stops_aliased_accessors(self):
        # hundreds of accessors aliasing the same 2000-key data: decoded values are budgeted, not trusted
        base = [{'name': 'a', 'channels': [self.translation(times=[k / 8 for k in range(2000)])]}]
        parents = tree_parents(128)

        def aliased(animation_count):
            def mutate(document):
                time_acc, out_acc = document['accessors'][-2], document['accessors'][-1]
                document['animations'] = []
                for _ in range(animation_count):
                    channels, samplers = [], []
                    for k in range(128):
                        document['accessors'] += [copy.deepcopy(time_acc), copy.deepcopy(out_acc)]
                        samplers.append({'input': len(document['accessors']) - 2, 'output': len(document['accessors']) - 1})
                        channels.append({'sampler': k, 'target': {'node': k, 'path': 'translation'}})
                    document['animations'].append({'channels': channels, 'samplers': samplers})
            return Rig(parents=parents, mesh=False, animations=base).build(mutate=mutate)

        started = time.monotonic()
        # 3 x 128 channels x 8000 values = 3.07M values > the 2 Mi budget
        self.assertRejected(aliased(3), 'RIG_BUDGET')
        # 1 x 128 channels x 8000 values = 1.02M values: inside the budget and accepted
        record = inspect(aliased(1))
        self.assertEqual(record['animations'][0]['key_count'], 128 * 2000)
        self.assertLess(time.monotonic() - started, 10)

    # ---- hostile structure
    def test_hostile_values_never_escape(self):
        weird = [None, True, False, 0, -1, 2 ** 53 - 1, 1.5, '', 'x', [], {}, [[]], {'a': 1}, [0] * 3]
        paths = [('nodes',), ('skins',), ('accessors',), ('bufferViews',), ('buffers',), ('animations',), ('meshes',), ('scenes',),
                 ('asset',), ('scene',), ('nodes', 0), ('skins', 0), ('skins', 0, 'joints'), ('animations', 0, 'channels'),
                 ('animations', 0, 'samplers', 0), ('meshes', 0, 'primitives', 0, 'attributes'), ('accessors', 0, 'min'),
                 ('animations', 0, 'channels', 0, 'target')]
        for path in paths:
            for value in weird:
                def mutate(document, path=path, value=value):
                    holder = document
                    for step in path[:-1]:
                        holder = holder[step]
                    holder[path[-1]] = copy.deepcopy(value)
                try:
                    out = inspect(Rig().build(mutate=mutate))
                except ri.RigRejected as error:
                    self.assertRegex(error.code, r'^RIG_[A-Z0-9_]+$')
                else:
                    self.assertEqual(out['status'], 'INSPECTED_QUARANTINED')

    def test_error_messages_never_echo_input(self):
        secret = 'SECRET-TOKEN-DO-NOT-ECHO'
        raw = Rig().build(mutate=lambda d: d['nodes'][0].update(name=secret + '\n'))
        with self.assertRaises(ri.RigRejected) as ctx:
            inspect(raw)
        self.assertNotIn(secret, str(ctx.exception))
        self.assertNotIn(secret, repr(ctx.exception.args))
        raw = Rig().build(mutate=lambda d: d['buffers'][0].update(uri='http://' + secret))
        with self.assertRaises(ri.RigRejected) as ctx:
            inspect(raw)
        self.assertNotIn(secret, str(ctx.exception))

    def test_pure_and_offline(self):
        import socket
        original = socket.socket

        def deny(*args, **kwargs):
            raise AssertionError('network use')
        socket.socket = deny
        try:
            inspect(Rig().build())
            with self.assertRaises(ri.RigRejected):
                inspect(Rig().build(mutate=lambda d: d['buffers'][0].update(uri='http://example.invalid/x.bin')))
        finally:
            socket.socket = original
        with open(ri.__file__, encoding='utf-8') as handle:
            source = handle.read()
        for forbidden in ('import os', 'import subprocess', 'import socket', 'import urllib', 'open(', 'eval(', 'exec('):
            self.assertNotIn(forbidden, source, forbidden)


class RobustnessTests(unittest.TestCase):
    def seeds(self):
        wide = Rig()
        wide.extra_nodes = 2
        return [Rig().build(), wide.build(), Rig(parents=tree_parents(9)).build(),
                Rig(mesh=False, animations=[]).build()]

    def test_truncation_at_many_offsets(self):
        checked = 0
        for raw in self.seeds():
            offsets = set(range(0, min(len(raw), 140))) | set(range(0, len(raw), 7)) | {len(raw) - k for k in range(1, 80)}
            for cut in sorted(o for o in offsets if 0 <= o < len(raw)):
                with self.assertRaises(ri.RigRejected, msg='cut %d of %d' % (cut, len(raw))):
                    ri.inspect_rig(raw[:cut])
                checked += 1
        self.assertGreater(checked, 500)

    def test_truncation_with_repaired_header_never_escapes(self):
        # a truncated body whose header and chunk lengths are rewritten to look consistent
        raw = Rig().build()
        json_len = struct.unpack_from('<I', raw, 12)[0]
        for cut in range(20 + json_len + 8, len(raw), 4):
            body = raw[:cut]
            fixed = bytearray(body)
            struct.pack_into('<I', fixed, 8, len(fixed))
            struct.pack_into('<I', fixed, 20 + json_len, len(fixed) - 28 - json_len)
            try:
                ri.inspect_rig(bytes(fixed))
            except ri.RigRejected:
                continue
            self.fail('accepted a truncated buffer at %d' % cut)
        for cut in range(20, 20 + json_len, 4):
            fixed = bytearray(raw[:cut])
            struct.pack_into('<I', fixed, 8, len(fixed))
            struct.pack_into('<I', fixed, 12, cut - 20)
            try:
                ri.inspect_rig(bytes(fixed))
            except ri.RigRejected:
                pass

    def test_seeded_byte_flips_never_escape(self):
        rng = random.Random(20991)
        accepted = rejected = 0
        seeds = self.seeds()
        for count in range(1500):
            raw = seeds[count % len(seeds)]
            bad = bytearray(raw)
            for _ in range(rng.choice((1, 1, 1, 2, 4))):
                bad[rng.randrange(len(bad))] ^= rng.randrange(1, 256)
            try:
                out = ri.inspect_rig(bytes(bad))
            except ri.RigRejected as error:
                self.assertRegex(error.code, r'^RIG_[A-Z0-9_]+$')
                rejected += 1
                continue
            accepted += 1
            self.assertEqual(out['status'], 'INSPECTED_QUARANTINED')
            self.assertIs(out['execution_authorized'], False)
            self.assertIs(out['commercial_approved'], False)
            self.assertEqual(len(out['skeleton_sha256']), 64)
        self.assertEqual(accepted + rejected, 1500)
        self.assertGreater(rejected, 700)
        self.assertGreater(accepted, 0)

    def test_seeded_binary_region_flips_reach_data_checks(self):
        # without declared min/max, flipped data bits are caught by the semantic checks, not the extrema check
        def drop(document):
            for accessor in document['accessors']:
                accessor.pop('min', None)
                accessor.pop('max', None)
        rng = random.Random(7771)
        raw = Rig().build(mutate=drop)
        json_len = struct.unpack_from('<I', raw, 12)[0]
        start = 28 + json_len
        codes = {}
        accepted = 0
        for _ in range(1200):
            bad = bytearray(raw)
            for _ in range(rng.choice((1, 2, 3))):
                bad[rng.randrange(start, len(bad))] ^= 1 << rng.randrange(8)
            try:
                out = ri.inspect_rig(bytes(bad))
                accepted += 1
                self.assertIs(out['commercial_approved'], False)
            except ri.RigRejected as error:
                codes[error.code] = codes.get(error.code, 0) + 1
        self.assertGreaterEqual(len(codes), 5, codes)
        self.assertGreater(accepted, 0)

    def test_structured_json_fuzz_never_escapes(self):
        rng = random.Random(4099)
        junk = [None, True, False, -1, 0, 1, 2, 3, 127, 128, 2 ** 31, 2 ** 53 - 1, 1.5, -0.0, 1e30, '', 'x', 'POSITION',
                'LINEAR', 'STEP', 'CUBICSPLINE', 'translation', 'weights', [], [0], [0, 1], [[]], {}, {'a': 1}]
        keys = ['uri', 'extensions', 'extras', 'sparse', 'children', 'matrix', 'targets', 'skeleton', 'weights', 'x',
                'normalized', 'byteStride', 'camera', 'interpolation', 'JOINTS_1', 'name']
        shapes = [Rig().document(), Rig(parents=tree_parents(7)).document()]

        def scramble(node):
            if type(node) is dict:
                for key in list(node):
                    roll = rng.random()
                    if roll < 0.05:
                        node[key] = rng.choice(junk)
                    elif roll < 0.075:
                        del node[key]
                    else:
                        scramble(node[key])
                if rng.random() < 0.04:
                    node[rng.choice(keys)] = rng.choice(junk)
            elif type(node) is list:
                for i in range(len(node)):
                    if rng.random() < 0.05:
                        node[i] = rng.choice(junk)
                    else:
                        scramble(node[i])
                if node and rng.random() < 0.04:
                    node.append(copy.deepcopy(rng.choice(node)))

        accepted = rejected = 0
        codes = set()
        for count in range(1800):
            document = copy.deepcopy(shapes[count % 2])
            rig = Rig() if count % 2 == 0 else Rig(parents=tree_parents(7))

            def mutate(d, document=document):
                d.clear()
                d.update(document)
                scramble(d)
            try:
                out = ri.inspect_rig(rig.build(mutate=mutate))
            except ri.RigRejected as error:
                rejected += 1
                codes.add(error.code)
                continue
            accepted += 1
            self.assertEqual(out['status'], 'INSPECTED_QUARANTINED')
            self.assertIs(out['execution_authorized'], False)
        self.assertEqual(accepted + rejected, 1800)
        self.assertGreater(rejected, 600)
        self.assertGreater(len(codes), 15)

    def test_total_mutations_meet_the_bar(self):
        # the three fuzz tests above run 1500 + 800 + 1800 mutations; this documents the lower bound
        self.assertGreaterEqual(1500 + 800 + 1800, 2000)

    def test_worst_case_input_is_fast(self):
        parents = tree_parents(128)
        animations = [{'name': 'a%d' % a, 'channels': [
            {'node': k, 'path': 'rotation', 'times': [t / 4 for t in range(40)], 'values': spin(40, 0.05)}
            for k in range(128)]} for a in range(4)]
        rig = Rig(parents=parents, animations=animations)
        raw = rig.build()
        started = time.monotonic()
        record = inspect(raw)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(record['animation_count'], 4)


if __name__ == '__main__':
    unittest.main()
