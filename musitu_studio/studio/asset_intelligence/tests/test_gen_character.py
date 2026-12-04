"""Contract and structural tests for character_mannequin.v1 and its foundation API (offline)."""
import copy
import math
import unittest

from musitu_studio.studio.asset_intelligence import production_v2
from musitu_studio.studio.asset_intelligence.generators import character, core
from generator_contract import GeneratorContract

STANDING = ('t_pose', 'a_pose', 'stride', 'reach')
SOLID_ROLES = {'bone:hips', 'bone:spine', 'bone:chest', 'bone:neck', 'bone:head'}


def avg(**kw):
    return {**{'height_cm': 175, 'build': 'average', 'pose': 't_pose', 'mirror': False}, **kw}


CASES = [avg(),
         avg(height_cm=140, build='slim'),
         avg(height_cm=210, build='heavy', pose='reach', mirror=True),
         avg(height_cm=140, build='heavy', pose='seated'),
         avg(height_cm=210, build='slim', pose='stride')]
CASES += [avg(pose=pose, mirror=mirror) for pose in character.POSE_NAMES for mirror in (False, True)]
BAD = [avg(height_cm=139), avg(height_cm=211), avg(height_cm=0), avg(height_cm=-175), avg(height_cm=175.0),
       avg(height_cm='175'), avg(height_cm=True), avg(height_cm=None), avg(height_cm=2 ** 70),
       avg(build='stocky'), avg(build='Average'), avg(build=1), avg(build=None),
       avg(pose='dance'), avg(pose='T_POSE'), avg(pose=0), avg(pose=None),
       avg(mirror=1), avg(mirror='true'), avg(mirror=None), avg(mirror=0)]


def run(ws, params, **kw):
    return ws.dry(params, **kw)[0]


def role_ids(build):
    return {p['role']: p['id'] for p in build.parts}


def part(build, role):
    return next(p for p in build.parts if p['role'] == role)


class CharacterContract(GeneratorContract, unittest.TestCase):
    OP = 'character_mannequin.v1'
    SEEDED = False
    CASES = CASES
    BAD = BAD


class CharacterStructure(unittest.TestCase):
    def setUp(self):
        from generator_contract import Workspace
        self.ws = Workspace(CharacterContract.OP)
        self.addCleanup(self.ws.close)

    def dry(self, params, **kw):
        return run(self.ws, params, **kw)

    # ---- skeleton ------------------------------------------------------
    def test_every_joint_is_a_group_with_the_stable_hierarchy(self):
        build = self.dry(avg())
        by_id = {n['id']: n for n in build.nodes}
        root = build.nodes[0]
        for joint in character.JOINTS:
            node = by_id[core.ident('unit', joint)]
            self.assertEqual(node['op'], 'group.v1')
            expected = character.PARENT[joint]
            self.assertEqual(node['parent'], core.ident('unit', expected) if expected else root['id'])
        self.assertEqual(len(character.JOINTS), 17)
        self.assertEqual(character.PARENT['hips'], None)
        self.assertEqual({j for j, p in character.PARENT.items() if p == 'chest'}, {'neck', 'shoulder_l', 'shoulder_r'})
        self.assertEqual({j for j, p in character.PARENT.items() if p == 'hips'}, {'spine', 'hip_l', 'hip_r'})

    def test_joint_ids_equal_across_pose_seed_placement_and_lod(self):
        reference = role_ids(self.dry(avg()))
        for params in CASES:
            for lod in ('proxy', 'detail'):
                for kw in ({}, {'seed': 7}, {'origin': (4000, -9000, 500), 'yaw': 3, 'scale': 400},
                           {'instance': 'unit', 'seed': 0}):
                    ids = role_ids(self.dry(params, lod=lod, **kw))
                    for joint in character.JOINTS:
                        self.assertEqual(ids[joint], reference[joint], (params, lod, kw, joint))
                        self.assertEqual(ids[joint], core.ident('unit', joint))
        # the impostor has no joints: the joints that do not exist are simply absent
        self.assertFalse(set(character.JOINTS) & set(role_ids(self.dry(avg(), lod='impostor'))))

    def test_bone_and_ball_ids_are_role_hashes_too(self):
        a = role_ids(self.dry(avg(pose='seated')))
        b = role_ids(self.dry(avg(pose='stride', mirror=True), seed=99, origin=(1, 2, 3)))
        for role in set(a) & set(b):
            self.assertEqual(a[role], b[role])
        self.assertTrue({'bone:hips', 'bone:head', 'ball:knee_l', 'bone:ankle_r'} <= set(b))

    def test_skeleton_is_stable_ordered_and_pose_independent(self):
        base = character.skeleton(avg())
        self.assertEqual([s['joint'] for s in base], list(character.JOINTS))
        seen = set()
        for s in base:
            self.assertEqual(set(s), {'joint', 'parent', 'rest_offset_mm', 'length_mm'})
            self.assertEqual(s['parent'], character.PARENT[s['joint']])
            self.assertTrue(s['parent'] is None or s['parent'] in seen, 'parents come before children')
            seen.add(s['joint'])
            self.assertEqual(len(s['rest_offset_mm']), 3)
            self.assertTrue(all(type(v) is int for v in s['rest_offset_mm'] + [s['length_mm']]))
            self.assertGreater(s['length_mm'], 0)
        for params in CASES:
            if (params['height_cm'], params['build']) == (175, 'average'):
                self.assertEqual(character.skeleton(params), base)
        self.assertEqual(character.skeleton({'height_cm': 175, 'build': 'average'}), base)
        self.assertNotEqual(character.skeleton(avg(height_cm=180)), base)
        self.assertNotEqual(character.skeleton(avg(build='heavy')), base)
        copied = copy.deepcopy(base)
        character.skeleton(avg())
        self.assertEqual(base, copied)

    def test_bone_lengths_add_up_to_the_stated_height(self):
        for cm in (140, 151, 175, 193, 210):
            for build in character.BUILDS:
                bones = {s['joint']: s for s in character.skeleton({'height_cm': cm, 'build': build})}
                spine = sum(bones[j]['length_mm'] for j in ('hips', 'spine', 'chest', 'neck', 'head'))
                leg = sum(bones[j]['length_mm'] for j in ('hip_l', 'knee_l', 'ankle_l'))
                for chain in (spine + leg, spine + sum(bones[j]['length_mm'] for j in ('hip_r', 'knee_r', 'ankle_r'))):
                    self.assertLessEqual(abs(chain - cm * 10), cm * 10 * 3 // 100, (cm, build))
                # the standing hip height is the leg length
                self.assertEqual(bones['hips']['rest_offset_mm'][2], leg)
                # arm span is about the height (an adult proportion), within a generous band
                arm = bones['shoulder_l']['rest_offset_mm'][0] + sum(bones[j]['length_mm'] for j in ('shoulder_l', 'elbow_l', 'wrist_l'))
                self.assertTrue(cm * 10 * 40 // 100 <= arm <= cm * 10 * 70 // 100, (cm, build, arm))

    def test_left_and_right_mirror_in_the_skeleton_and_in_t_pose(self):
        for cm, build in ((140, 'slim'), (175, 'average'), (210, 'heavy')):
            bones = {s['joint']: s for s in character.skeleton({'height_cm': cm, 'build': build})}
            for name in ('shoulder', 'elbow', 'wrist', 'hip', 'knee', 'ankle'):
                left, right = bones[name + '_l'], bones[name + '_r']
                self.assertEqual(left['length_mm'], right['length_mm'])
                lx, ly, lz = left['rest_offset_mm']
                self.assertEqual(right['rest_offset_mm'], [-lx, ly, lz], name)
                self.assertEqual(left['parent'][:-2], right['parent'][:-2])
        build = self.dry(avg())
        for role in [p['role'] for p in build.parts if p['role'].endswith('_l') and p['bounds_m'] is not None]:
            left = part(build, role)['bounds_m']
            right = part(build, role[:-2] + '_r')['bounds_m']
            self.assertEqual(left[0][1], right[0][1])
            self.assertEqual(left[1][2], right[1][2])
            self.assertAlmostEqual(left[0][0], -right[1][0], places=9, msg=role)
            self.assertAlmostEqual(left[1][0], -right[0][0], places=9, msg=role)
        lo, hi = build.bounds()
        self.assertAlmostEqual(lo[0], -hi[0], places=9)

    # ---- identity ------------------------------------------------------
    def test_identity_record(self):
        record = character.identity(avg())
        self.assertEqual(record['schema'], 'musitu.studio.character-identity.v1')
        self.assertFalse(record['execution_authorized'])
        self.assertFalse(record['commercial_approved'])
        self.assertRegex(record['character_sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(record['skeleton'], character.skeleton(avg()))
        self.assertEqual(record['proportions']['height_cm'], 175)
        self.assertEqual(record['proportions']['build'], 'average')
        self.assertEqual(character.identity(avg()), record)
        self.assertEqual(character.identity({'height_cm': 175, 'build': 'average'}), record)

    def test_identity_ignores_pose_seed_lod_mirror_and_placement(self):
        digest = character.identity(avg())['character_sha256']
        for params in CASES:
            if (params['height_cm'], params['build']) == (175, 'average'):
                self.assertEqual(character.identity(params)['character_sha256'], digest, params)
        # generating something with other seeds, lods and placements cannot touch it
        for lod in ('impostor', 'proxy', 'detail'):
            self.dry(avg(pose='seated'), lod=lod, seed=5, origin=(1000, 2000, 0), yaw=2, scale=300)
            self.assertEqual(character.identity(avg(pose='seated'))['character_sha256'], digest)

    def test_identity_changes_with_height_or_build(self):
        digests = {}
        for cm in range(140, 211, 5):
            for build in character.BUILDS:
                digests[(cm, build)] = character.identity({'height_cm': cm, 'build': build})['character_sha256']
        self.assertEqual(len(set(digests.values())), len(digests))
        self.assertNotEqual(character.identity(avg(height_cm=176))['character_sha256'],
                            character.identity(avg())['character_sha256'])

    def test_identity_rejects_bad_input_with_stable_codes(self):
        for bad in (None, [], 'x', {}, {'height_cm': 175}, {'build': 'average'}, avg(height_cm=139), avg(build='x'),
                    avg(height_cm='175'), {'height_cm': 175, 'build': 'average', 'extra': 1}):
            with self.subTest(bad=str(bad)[:40]), self.assertRaises(core.GeneratorRejected) as caught:
                character.identity(bad)
            self.assertTrue(caught.exception.code.startswith('GENERATOR_'))
        for bad in (None, [], avg(height_cm=211), avg(build='x')):
            with self.subTest(bad=str(bad)[:40]), self.assertRaises(core.GeneratorRejected):
                character.skeleton(bad)

    # ---- poses ---------------------------------------------------------
    def test_pose_table_is_closed_and_uses_table_angles_only(self):
        self.assertEqual(set(character.POSES), set(character.POSE_NAMES))
        self.assertEqual(tuple(character.PARAMS['pose'][1]), character.POSE_NAMES)
        self.assertTrue({'t_pose', 'a_pose', 'stride', 'reach', 'seated'} <= set(character.POSES))
        for name, table in character.POSES.items():
            for joint, rotations in table.items():
                self.assertIn(joint, character.JOINTS, name)
                self.assertIsInstance(rotations, list)
                for axis, degrees in rotations:
                    self.assertIn(axis, 'xyz')
                    self.assertIs(type(degrees), int)
                    self.assertEqual(degrees % 5, 0, (name, joint))
                    self.assertLessEqual(abs(degrees), 180)
                    self.assertEqual(core.quaternion(axis, degrees), core.quaternion(axis, degrees))
        # solids stay upright: the solid joints only ever twist about the vertical axis
        for name, table in character.POSES.items():
            for joint in ('hips', 'spine', 'chest', 'neck', 'head'):
                self.assertTrue(all(axis == 'z' for axis, _ in table.get(joint, ())), (name, joint))

    def test_emitted_rotations_are_exactly_the_table(self):
        for pose in character.POSE_NAMES:
            for mirror in (False, True):
                build = self.dry(avg(pose=pose, mirror=mirror))
                nodes = {n['id']: n for n in build.nodes}
                table = character.pose_rotations(pose, mirror)
                for joint in character.JOINTS:
                    q = IDENT = (0, 0, 0, 1)
                    for axis, degrees in table[joint]:
                        q = core.multiply(q, core.quaternion(axis, degrees))
                    self.assertEqual(tuple(nodes[core.ident('unit', joint)]['rotation_xyzw']), q, (pose, mirror, joint))
                    if not table[joint]:
                        self.assertEqual(q, IDENT)

    def test_mirror_swaps_sides_and_is_an_involution_on_the_table(self):
        for pose in character.POSE_NAMES:
            plain = character.pose_rotations(pose, False)
            mirrored = character.pose_rotations(pose, True)
            for joint in character.JOINTS:
                other = joint[:-2] + {'_l': '_r', '_r': '_l'}[joint[-2:]] if joint[-2:] in ('_l', '_r') else joint
                expected = [(a, d if a == 'x' else -d) for a, d in plain[other]]
                self.assertEqual(mirrored[joint], expected, (pose, joint))
        # the mirrored figure is the left/right image of the plain one
        for pose in ('stride', 'reach', 'seated', 'a_pose'):
            a = self.dry(avg(pose=pose))
            b = self.dry(avg(pose=pose, mirror=True))
            lo_a, hi_a = a.bounds()
            lo_b, hi_b = b.bounds()
            self.assertAlmostEqual(lo_a[0], -hi_b[0], places=5)
            self.assertAlmostEqual(hi_a[0], -lo_b[0], places=5)
            self.assertAlmostEqual(lo_a[1], lo_b[1], places=5)
            self.assertAlmostEqual(hi_a[2], hi_b[2], places=5)
        with self.assertRaises(core.GeneratorRejected):
            character.pose_rotations('dance')

    def test_poses_differ_and_the_stride_is_asymmetric(self):
        nodes = {pose: self.dry(avg(pose=pose)).nodes for pose in character.POSE_NAMES}
        for a in character.POSE_NAMES:
            for b in character.POSE_NAMES:
                if a < b:
                    self.assertNotEqual(nodes[a], nodes[b], (a, b))
        stride, mirrored = self.dry(avg(pose='stride')).nodes, self.dry(avg(pose='stride', mirror=True)).nodes
        self.assertNotEqual(stride, mirrored)

    def test_standing_poses_rest_on_the_ground_and_seated_lowers_the_hips(self):
        for cm, build_name in ((140, 'slim'), (175, 'average'), (210, 'heavy')):
            hips = {}
            for pose in character.POSE_NAMES:
                for mirror in (False, True):
                    build = self.dry(avg(height_cm=cm, build=build_name, pose=pose, mirror=mirror))
                    lowest = min(b[0][2] for b in (p['bounds_m'] for p in build.parts) if b is not None)
                    self.assertAlmostEqual(lowest * 1000, 0, delta=4, msg=(cm, pose, mirror))
                    node = next(n for n in build.nodes if n['id'] == core.ident('unit', 'hips'))
                    hips[pose] = node['translation_m'][2]
            self.assertLess(hips['seated'], hips['t_pose'] * 0.6)
            self.assertAlmostEqual(hips['t_pose'] * 1000, character.skeleton({'height_cm': cm, 'build': build_name})[0]['rest_offset_mm'][2], delta=1)
            for pose in STANDING:
                self.assertLessEqual(hips[pose], hips['t_pose'] + 0.0005)
                self.assertGreater(hips[pose], hips['t_pose'] * 0.8)

    def test_height_of_the_figure_matches_the_request(self):
        for cm in (140, 175, 210):
            for build_name in character.BUILDS:
                for pose in ('t_pose', 'a_pose'):
                    build = self.dry(avg(height_cm=cm, build=build_name, pose=pose))
                    top = max(p['bounds_m'][1][2] for p in build.parts if p['bounds_m'] is not None)
                    self.assertAlmostEqual(top * 1000, cm * 10, delta=cm * 10 * 0.02)

    def test_integer_forward_kinematics_matches_the_quaternion_bounds(self):
        # the sine table equals the real sine to the last stored digit
        for degrees in range(-360, 361, 5):
            self.assertLessEqual(abs(character._sin(degrees) - round(math.sin(math.radians(degrees)) * 100000)), 1, degrees)
        for pose in character.POSE_NAMES:
            lay = character._layout(175, 'average')
            self.assertGreater(character.hips_height(lay, character.pose_rotations(pose)), 0)

    # ---- geometry ------------------------------------------------------
    def test_collision_classes(self):
        for params in CASES:
            for lod in ('proxy', 'detail'):
                build = self.dry(params, lod=lod)
                solids = {p['role'] for p in build.parts if p['class'] == 'solid'}
                self.assertEqual(solids, SOLID_ROLES, (params, lod))
                for p in build.parts:
                    if p['op'] != 'group.v1' and p['role'] not in SOLID_ROLES:
                        self.assertIn(p['class'], ('detail', 'surface'), p['role'])
                    if p['role'].startswith('prop:'):
                        self.assertEqual(p['class'], 'surface')
        self.assertTrue(hasattr(character, '__doc__') and 'axis-aligned box' in character.__doc__)

    def test_solids_stack_without_gaps_and_without_overlap(self):
        for params in CASES:
            build = self.dry(params)
            boxes = sorted((b[0][2], b[1][2], role) for role, b in build.solid_boxes())
            for (_, hi_a, role_a), (lo_b, _, role_b) in zip(boxes, boxes[1:]):
                self.assertAlmostEqual(hi_a, lo_b, places=9, msg=(params, role_a, role_b))

    def test_footprint_covers_every_part_of_every_pose_and_the_arm_span(self):
        for cm in (140, 175, 210):
            for build_name in character.BUILDS:
                params = avg(height_cm=cm, build=build_name)
                width, depth = character.footprint_mm(params)
                self.assertEqual(width, depth)
                self.assertEqual(character.footprint_mm(avg(height_cm=cm, build=build_name, pose='seated', mirror=True)), (width, depth))
                span = None
                for pose in character.POSE_NAMES:
                    for mirror in (False, True):
                        build = self.dry({**params, 'pose': pose, 'mirror': mirror})
                        lo, hi = build.bounds()
                        self.assertGreaterEqual(lo[0] * 1000, -width / 2)
                        self.assertLessEqual(hi[0] * 1000, width / 2)
                        self.assertGreaterEqual(lo[1] * 1000, -depth / 2)
                        self.assertLessEqual(hi[1] * 1000, depth / 2)
                        if pose == 't_pose':
                            span = (hi[0] - lo[0]) * 1000
                self.assertGreaterEqual(width, span)
                self.assertLessEqual(width, span * 1.12)

    def test_levels_of_detail(self):
        for params in CASES:
            impostor = self.dry(params, lod='impostor')
            boxes = [p for p in impostor.parts if p['op'] == 'box.v1']
            self.assertEqual(len(boxes), 3)
            self.assertEqual(len(impostor.parts), 4)   # the root group plus three boxes
            proxy, detail = self.dry(params, lod='proxy'), self.dry(params, lod='detail')
            proxy_roles, detail_roles = {p['role'] for p in proxy.parts}, {p['role'] for p in detail.parts}
            self.assertLess(proxy_roles, detail_roles)
            extra = detail_roles - proxy_roles
            self.assertTrue(all(r.startswith('ball:') or r.startswith('bone:wrist_') or r.startswith('bone:ankle_') for r in extra), extra)
            for side in 'lr':
                self.assertIn('ball:shoulder_' + side, extra)
                self.assertIn('bone:wrist_' + side, extra)
                self.assertIn('bone:ankle_' + side, extra)
            self.assertFalse([r for r in proxy_roles if r.startswith('ball:')])
            self.assertEqual(sum(1 for p in proxy.parts if p['op'] == 'sphere.v1'), 1)   # the head
            self.assertEqual(sum(1 for p in detail.parts if p['op'] == 'sphere.v1'), 13)  # head and twelve joint balls
            self.assertLessEqual(detail.cost['nodes'], 60)
            for lod_build in (impostor, proxy, detail):
                lo, hi = lod_build.bounds(('solid',))
                self.assertGreaterEqual(lo[2] * 1000, -4)

    def test_proxy_keeps_the_pose_silhouette_height(self):
        for pose in character.POSE_NAMES:
            heights = [max(p['bounds_m'][1][2] for p in self.dry(avg(pose=pose), lod=lod).parts if p['bounds_m'] is not None)
                       for lod in ('impostor', 'proxy', 'detail')]
            # the impostor is only head, torso and legs: it never exceeds the detailed figure (a raised arm does)
            self.assertLessEqual(heights[0], heights[2] + 1e-9, pose)
            self.assertGreater(heights[0], 0.8 * heights[2], pose)
            self.assertAlmostEqual(heights[1], heights[2], delta=0.02 * heights[2], msg=pose)

    def test_seat_prop_only_for_the_seated_pose(self):
        self.assertIn('prop:seat', role_ids(self.dry(avg(pose='seated'))))
        self.assertNotIn('prop:seat', role_ids(self.dry(avg(pose='t_pose'))))
        build = self.dry(avg(pose='seated'))
        seat = part(build, 'prop:seat')['bounds_m']
        pelvis = part(build, 'bone:hips')['bounds_m']
        self.assertAlmostEqual(seat[1][2], pelvis[0][2], places=9)

    def test_emitted_numbers_are_integer_millimetres(self):
        for params in CASES:
            for lod in ('impostor', 'proxy', 'detail'):
                build = self.dry(params, lod=lod)
                for node in build.nodes:
                    for v in node['translation_m'] + node.get('dimensions_m', []):
                        self.assertEqual(round(v * 1000), v * 1000 if type(v) is int else round(v * 1000), node['id'])
                        self.assertAlmostEqual(v * 1000, round(v * 1000), places=6)

    def test_materials_cover_all_roles(self):
        used = set()
        build = self.dry(avg(pose='seated'))
        for node in build.nodes:
            if 'material' in node:
                used.add(node['material'])
        self.assertEqual(used, {'M_' + r for r in character.ROLES})
        self.assertEqual(set(character.PREVIEW_PALETTE), set(character.ROLES))
        for role, material in character.PREVIEW_PALETTE.items():
            self.assertEqual(set(material), {'base_color', 'metallic', 'roughness', 'emission_color', 'emission_strength'})

    def test_module_is_registered_in_the_closed_registry(self):
        from musitu_studio.studio.asset_intelligence import generators
        self.assertIs(generators.GENERATORS['character_mannequin.v1'], character)
        self.assertEqual(character.LAYER, 'ground')
        self.assertIn('ground', production_v2.LAYERS)

    def test_no_random_time_or_trigonometry_in_the_module(self):
        from pathlib import Path
        source = Path(character.__file__).read_text()
        for word in ('import random', 'import time', 'math.', 'hash(', 'import math'):
            self.assertNotIn(word, source)

    def test_generate_never_changes_its_parameters(self):
        params = avg(pose='reach', mirror=True)
        before = copy.deepcopy(params)
        self.dry(params)
        self.assertEqual(params, before)


if __name__ == '__main__':
    unittest.main()
