"""Offline tests for bounded BVH inspection and OBJ / binary STL interchange. Synthetic data only."""
import hashlib
import inspect
import random
import re
import struct
import unittest

from musitu_studio.studio.asset_intelligence import interchange as ic
from musitu_studio.studio.asset_intelligence import mesh_convert as mc
from musitu_studio.studio.asset_intelligence import motion as mo
from musitu_studio.studio.asset_intelligence.tests.test_mesh_convert import (
    TETRA_I, TETRA_P, build_glb, cube, f32)


# ------------------------------------------------------------------ BVH fixtures

def fmt(values):
    return ' '.join(repr(float(v)) for v in values)


def bvh(frames=None, *, frame_time='0.0333333', offsets=None, root_channels=None, eol='\n', mutate=None):
    """Three-joint chain: Hips (root) -> Spine -> Head (End Site)."""
    offsets = offsets or [(0, 0, 0), (0, 10, 0), (0, 5, 1)]
    root_channels = root_channels or ['Xposition', 'Yposition', 'Zposition', 'Zrotation', 'Xrotation', 'Yrotation']
    frames = frames if frames is not None else [[0, 90, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6],
                                                [1, 91, 2, 10, 0, 0, 3, 4, 5, 6, 7, 8]]
    lines = ['HIERARCHY', 'ROOT Hips', '{', '  OFFSET %s' % fmt(offsets[0]),
             '  CHANNELS %d %s' % (len(root_channels), ' '.join(root_channels)),
             '  JOINT Spine', '  {', '    OFFSET %s' % fmt(offsets[1]), '    CHANNELS 3 Zrotation Xrotation Yrotation',
             '    JOINT Head', '    {', '      OFFSET %s' % fmt(offsets[2]),
             '      CHANNELS 3 Zrotation Xrotation Yrotation',
             '      End Site', '      {', '        OFFSET 0 4 0', '      }', '    }', '  }', '}',
             'MOTION', 'Frames: %d' % len(frames), 'Frame Time: %s' % frame_time]
    lines += [fmt(f) for f in frames]
    if mutate:
        lines = mutate(lines)
    return (eol.join(lines) + eol).encode('ascii')


def replace_line(old, new):
    def apply(lines):
        out = []
        for line in lines:
            out.append(new if line.strip() == old else line)
        assert out != lines, old
        return out
    return apply


def bvh_with(old, new, **kw):
    return bvh(mutate=replace_line(old, new), **kw)


def raises(testcase, cls, code, call, *args, **kw):
    with testcase.assertRaises(cls) as caught:
        call(*args, **kw)
    testcase.assertEqual(caught.exception.code, code)
    testcase.assertNotIn('Hips', str(caught.exception))


def chain_bvh(joints, depth_chain, frames=1, channels=3):
    """Skeleton with ``joints`` joints; the first ``depth_chain`` are one long chain, the rest are root leaves."""
    names = ['J%d' % i for i in range(joints)]
    cha = ' '.join(['Xrotation', 'Yrotation', 'Zrotation'][:3])
    lines = ['HIERARCHY']
    indent = ''
    parents = []

    def head(kind, name, ind):
        return ['%s%s %s' % (ind, kind, name), ind + '{', ind + ' OFFSET 0 1 0', ind + ' CHANNELS 3 ' + cha]
    # chain
    lines += head('ROOT', names[0], '')
    open_blocks = 1
    for i in range(1, depth_chain):
        lines += head('JOINT', names[i], ' ' * i)
        open_blocks += 1
    if depth_chain > 1 or joints == 1:  # a joint has either an End Site or JOINT children, never both
        lines += ['End Site', '{', 'OFFSET 0 1 0', '}']
    lines += ['}'] * (open_blocks - 1)
    # leaf children of the root
    for i in range(depth_chain, joints):
        lines += head('JOINT', names[i], ' ')
        lines += ['End Site', '{', 'OFFSET 0 1 0', '}', '}']
    lines += ['}']
    lines += ['MOTION', 'Frames: %d' % frames, 'Frame Time: 0.04']
    lines += [' '.join(['0'] * (3 * joints)) for _ in range(frames)]
    return ('\n'.join(lines) + '\n').encode('ascii')


class MotionProfileTests(unittest.TestCase):
    def test_positive_profile_record(self):
        raw = bvh()
        r = mo.inspect_bvh(raw)
        self.assertEqual(r['schema'], 'musitu.studio.motion-inspection.v1')
        self.assertEqual(r['source_sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual([j['name'] for j in r['joints']], ['Hips', 'Spine', 'Head'])
        self.assertEqual([j['parent'] for j in r['joints']], [None, 'Hips', 'Spine'])
        self.assertEqual(r['joints'][1]['offset'], [0.0, 10.0, 0.0])
        self.assertEqual(r['joints'][0]['channels'][:3], ['Xposition', 'Yposition', 'Zposition'])
        self.assertEqual(r['joints'][2]['end_site_offset'], [0.0, 4.0, 0.0])
        self.assertIsNone(r['joints'][0]['end_site_offset'])
        self.assertEqual((r['joint_count'], r['total_channels'], r['frame_count']), (3, 12, 2))
        self.assertEqual(r['max_depth'], 3)
        self.assertEqual(r['frame_time_s'], 0.0333333)
        self.assertAlmostEqual(r['duration_s'], 2 * 0.0333333)
        self.assertEqual(r['root_translation_bounds'],
                         {'X': {'min': 0.0, 'max': 1.0}, 'Y': {'min': 90.0, 'max': 91.0}, 'Z': {'min': 0.0, 'max': 2.0}})
        for key in ('skeleton_sha256', 'motion_sha256'):
            self.assertRegex(r[key], r'^[0-9a-f]{64}$')
        self.assertEqual(r['status'], 'INSPECTED_QUARANTINED')
        self.assertEqual(r['retargeting'], 'NOT_IMPLEMENTED')
        self.assertIs(r['execution_authorized'], False)
        self.assertIs(r['commercial_approved'], False)

    def test_deterministic_and_whitespace_tolerant(self):
        raw = bvh()
        self.assertEqual(mo.inspect_bvh(raw), mo.inspect_bvh(raw))
        crlf = mo.inspect_bvh(bvh(eol='\r\n'))
        tabs = mo.inspect_bvh(raw.replace(b'  ', b'\t').replace(b' 0 ', b'\t0\t'))
        padded = mo.inspect_bvh(b'\n\n' + raw + b'\n  \n\n')
        for other in (crlf, tabs, padded):
            self.assertEqual(other['skeleton_sha256'], mo.inspect_bvh(raw)['skeleton_sha256'])
            self.assertEqual(other['motion_sha256'], mo.inspect_bvh(raw)['motion_sha256'])
            self.assertNotEqual(other['source_sha256'], '')
        self.assertEqual(crlf['joints'], mo.inspect_bvh(raw)['joints'])

    def test_skeleton_identity_is_independent_of_motion_but_not_of_the_rig(self):
        base = mo.inspect_bvh(bvh())
        other_motion = mo.inspect_bvh(bvh(frames=[[5, 5, 5, 1, 1, 1, 0, 0, 0, 0, 0, 0]], frame_time='0.05'))
        self.assertEqual(other_motion['skeleton_sha256'], base['skeleton_sha256'])
        self.assertNotEqual(other_motion['motion_sha256'], base['motion_sha256'])
        self.assertNotEqual(other_motion['source_sha256'], base['source_sha256'])
        # Same values, different timing or different frame/channel split: different motion identity.
        retimed = mo.inspect_bvh(bvh(frame_time='0.05'))
        self.assertEqual(retimed['skeleton_sha256'], base['skeleton_sha256'])
        self.assertNotEqual(retimed['motion_sha256'], base['motion_sha256'])
        self.assertEqual(mo.inspect_bvh(bvh(frame_time='0.0333333'))['motion_sha256'], base['motion_sha256'])
        nine = [[0] * 9, [1] * 9]
        for variant in (bvh(offsets=[(0, 0, 0), (0, 10.5, 0), (0, 5, 1)]),
                        bvh(root_channels=['Xposition', 'Yposition', 'Zposition', 'Xrotation', 'Zrotation', 'Yrotation']),
                        bvh().replace(b'Hips', b'Pelvis'), bvh().replace(b'Head', b'head'),
                        bvh().replace(b'OFFSET 0 4 0', b'OFFSET 0 4 1'),
                        bvh().replace(b'Spine', b'Back'),
                        bvh(root_channels=['Xposition', 'Yposition', 'Zposition'], frames=nine)):
            rec = mo.inspect_bvh(variant)
            self.assertNotEqual(rec['skeleton_sha256'], base['skeleton_sha256'])
        # the end site is part of the rig
        no_end_offset = bvh().replace(b'OFFSET 0 4 0', b'OFFSET 0 4 0.5')
        self.assertNotEqual(mo.inspect_bvh(no_end_offset)['skeleton_sha256'], base['skeleton_sha256'])

    def test_negative_zero_and_number_formats_do_not_change_identity(self):
        a = mo.inspect_bvh(bvh(frames=[[0, 90, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6]]))
        raw = bvh(frames=[[0, 90, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6]]).replace(b'0.0 90.0 0.0', b'-0 9.0e1 +0.00')
        b = mo.inspect_bvh(raw)
        self.assertEqual(a['motion_sha256'], b['motion_sha256'])
        self.assertEqual(a['root_translation_bounds'], b['root_translation_bounds'])

    def test_rotation_only_root_has_no_translation_bounds(self):
        raw = bvh(root_channels=['Zrotation', 'Xrotation', 'Yrotation'],
                  frames=[[0] * 9, [1] * 9])
        self.assertIsNone(mo.inspect_bvh(raw)['root_translation_bounds'])
        partial = bvh(root_channels=['Yposition', 'Zrotation', 'Xrotation'], frames=[[3] * 9, [4] * 9])
        self.assertEqual(mo.inspect_bvh(partial)['root_translation_bounds'], {'Y': {'min': 3.0, 'max': 4.0}})

    def test_branching_skeleton_and_limits_accepted_at_the_boundary(self):
        branching = mo.inspect_bvh(chain_bvh(5, 3, frames=2))
        self.assertEqual([j['parent'] for j in branching['joints']], [None, 'J0', 'J1', 'J0', 'J0'])
        full = mo.inspect_bvh(chain_bvh(128, 32, frames=300))
        self.assertEqual((full['joint_count'], full['max_depth'], full['total_channels']), (128, 32, 384))
        self.assertEqual(full['frame_count'], 300)
        self.assertTrue(mo.inspect_bvh(chain_bvh(1, 1, frames=2000))['frame_count'], 2000)

    def test_frame_time_boundaries(self):
        mo.inspect_bvh(bvh(frame_time='1'))
        mo.inspect_bvh(bvh(frame_time='0.0041666666666666666'))
        mo.inspect_bvh(bvh(frame_time='1.0'))
        for bad in ('0.004166', '1.0001', '0', '-0.04', 'abc', '1e-9', 'nan', 'inf', '0.04x'):
            with self.subTest(t=bad):
                raises(self, mo.MotionRejected, 'MOTION_FRAME_TIME', mo.inspect_bvh, bvh(frame_time=bad))


class MotionRejectionTests(unittest.TestCase):
    def check(self, raw, code):
        raises(self, mo.MotionRejected, code, mo.inspect_bvh, raw)

    def test_byte_level(self):
        good = bvh()
        self.check(b'', 'MOTION_SIZE')
        self.check('HIERARCHY'.encode(), 'MOTION_UNTERMINATED')
        self.check(good + b' ' * (mo.MAX_BYTES), 'MOTION_SIZE')
        self.check(bytearray(good), 'MOTION_SIZE')
        self.check(good.replace(b'Spine', b'Sp\xc3\xaene'), 'MOTION_NOT_ASCII')
        self.check(b'\xef\xbb\xbf' + good, 'MOTION_NOT_ASCII')
        for ctl in (b'\x00', b'\x01', b'\x0b', b'\x0c', b'\x1b', b'\x7f'):
            self.check(good.replace(b'Spine', b'Sp' + ctl + b'ne'), 'MOTION_CONTROL_CHARACTER')
        self.check(good.replace(b'Spine', b'Sp\rne'), 'MOTION_CONTROL_CHARACTER')
        self.check(good.replace(b'Frames: 2', b'Frames: 2' + b' ' * 4097), 'MOTION_LINE_TOO_LONG')
        self.check(b'\n' * 10, 'MOTION_HIERARCHY_MISSING')

    def test_header_and_structure(self):
        good = bvh()
        self.check(good.replace(b'HIERARCHY', b'hierarchy'), 'MOTION_HIERARCHY_MISSING')
        self.check(good.replace(b'HIERARCHY\n', b'HIERARCHY\n# comment\n'), 'MOTION_UNKNOWN_KEYWORD')
        self.check(good.replace(b'HIERARCHY\nROOT Hips', b'HIERARCHY\nJOINT Hips'), 'MOTION_ROOT_MISSING')
        self.check(b'MOTION\n' + good, 'MOTION_HIERARCHY_MISSING')
        self.check(b'HIERARCHY\n', 'MOTION_UNTERMINATED')
        self.check(b'HIERARCHY\nROOT A\n{\n', 'MOTION_UNTERMINATED')
        self.check(b'HIERARCHY\nROOT A\n', 'MOTION_UNTERMINATED')
        self.check(good.replace(b'MOTION\n', b'ROOT Second\n{\nOFFSET 0 0 0\nCHANNELS 3 Xrotation Yrotation Zrotation\n'
                                b'End Site\n{\nOFFSET 0 0 0\n}\n}\nMOTION\n'), 'MOTION_MULTIPLE_ROOTS')
        self.check(good.replace(b'HIERARCHY', b'HIERARCHY\nROOT Zero\n{', 1), 'MOTION_MULTIPLE_ROOTS')
        # missing / misplaced brace
        self.check(good.replace(b'ROOT Hips\n{', b'ROOT Hips'), 'MOTION_BLOCK_STRUCTURE')
        self.check(good.replace(b'ROOT Hips\n{', b'ROOT Hips {'), 'MOTION_SYNTAX')
        self.check(good.replace(b'  JOINT Spine\n  {', b'  JOINT Spine\n  OFFSET 0 0 0'), 'MOTION_BLOCK_STRUCTURE')
        self.check(good.replace(b'      {\n        OFFSET 0 4 0', b'      {\n        OFFSET 0 4 0\n        OFFSET 0 4 0'),
                   'MOTION_BLOCK_STRUCTURE')
        self.check(good.replace(b'        OFFSET 0 4 0\n', b''), 'MOTION_BLOCK_STRUCTURE')
        self.check(good.replace(b'      {\n        OFFSET', b'      {\n    CHANNELS 3 Xrotation Yrotation Zrotation\n        OFFSET'),
                   'MOTION_BLOCK_STRUCTURE')
        self.check(good.replace(b'      }\n    }\n  }\n}\nMOTION', b'      }\n    }\n  }\nMOTION'), 'MOTION_BLOCK_STRUCTURE')
        self.check(good.replace(b'    }\n  }\n}\nMOTION', b'    }\n  }\n}\n}\nMOTION'), 'MOTION_SYNTAX')
        self.check(good.replace(b'MOTION\n', b'MOTION\nMOTION\n'), 'MOTION_FRAMES_HEADER')
        self.check(good.replace(b'}\nMOTION', b'}\nJOINT Late\nMOTION'), 'MOTION_SYNTAX')

    def test_blocks_must_have_offset_then_channels_then_children(self):
        def hier(body):
            return ('HIERARCHY\nROOT A\n{\n%s}\nMOTION\nFrames: 1\nFrame Time: 0.04\n0 0 0\n' % body).encode()
        ok_channels = 'CHANNELS 3 Xrotation Yrotation Zrotation\n'
        leaf = 'End Site\n{\nOFFSET 0 1 0\n}\n'
        mo.inspect_bvh(hier('OFFSET 0 0 0\n' + ok_channels + leaf))
        self.check(hier(ok_channels + 'OFFSET 0 0 0\n' + leaf), 'MOTION_BLOCK_STRUCTURE')
        self.check(hier('OFFSET 0 0 0\n' + leaf), 'MOTION_BLOCK_STRUCTURE')
        self.check(hier('OFFSET 0 0 0\n' + ok_channels), 'MOTION_BLOCK_STRUCTURE')  # childless joint
        self.check(hier('OFFSET 0 0 0\n' + ok_channels + leaf + leaf), 'MOTION_BLOCK_STRUCTURE')
        self.check(hier('OFFSET 0 0 0\n' + ok_channels + leaf + 'JOINT B\n{\n'), 'MOTION_BLOCK_STRUCTURE')
        self.check(hier('OFFSET 0 0 0\n' + ok_channels + ok_channels + leaf), 'MOTION_BLOCK_STRUCTURE')
        self.check(hier('OFFSET 0 0 0\nOFFSET 0 0 0\n' + ok_channels + leaf), 'MOTION_BLOCK_STRUCTURE')
        self.check(hier('OFFSET 0 0 0\n' + ok_channels + 'End Site\n{\n}\n'), 'MOTION_BLOCK_STRUCTURE')
        self.check(hier('OFFSET 0 0 0\n' + ok_channels + 'End  Site\n{\nOFFSET 0 1 0\n}\n'.replace('End  Site', 'End Sites')),
                   'MOTION_SYNTAX')
        self.check(hier('OFFSET 0 0 0\n' + ok_channels + 'End Site extra\n{\nOFFSET 0 1 0\n}\n'), 'MOTION_SYNTAX')
        self.check(hier('OFFSET 0 0 0\n' + ok_channels + 'End Site\n{\nCHANNELS 3 Xrotation Yrotation Zrotation\n}\n'),
                   'MOTION_BLOCK_STRUCTURE')
        self.check(hier('OFFSET 0 0 0\n' + ok_channels + 'End Site\n{\nOFFSET 0 1 0\nJOINT Q\n}\n'),
                   'MOTION_BLOCK_STRUCTURE')
        self.check(hier('OFFSET 0 0 0\n' + ok_channels + leaf + '} extra\n'), 'MOTION_BLOCK_STRUCTURE')

    def test_unknown_keywords_and_externals(self):
        good = bvh()
        for word in (b'INCLUDE other.bvh', b'include x', b'#include x', b'Hips', b'ROOT_', b'Offset 0 0 0',
                     b'offset 0 0 0', b'CHANNEL 3 Xrotation', b'EndSite', b'Frames 2', b'Motion', b'Joint X',
                     b'; comment', b'<script>', b'JOINT_ B'):
            with self.subTest(word=word):
                raw = good.replace(b'  JOINT Spine', b'  ' + word + b'\n  JOINT Spine')
                try:
                    mo.inspect_bvh(raw)
                except mo.MotionRejected as error:
                    self.assertTrue(error.code.startswith('MOTION_'))
                else:
                    self.fail('accepted')
        self.check(good.replace(b'  JOINT Spine', b'  INCLUDE other\n  JOINT Spine'), 'MOTION_UNKNOWN_KEYWORD')
        self.check(good.replace(b'  JOINT Spine', b'  call other\n  JOINT Spine'), 'MOTION_UNKNOWN_KEYWORD')

    def test_joint_names_and_limits(self):
        good = bvh()
        for name in (b'1abc', b'_x', b'-x', b'a b', b'a/b', b'a' * 65, b'a$', b'a\\b', b'a;b', b'A\xc3\xa9', b'x*'):
            with self.subTest(name=name):
                raw = good.replace(b'JOINT Spine', b'JOINT ' + name)
                with self.assertRaises(mo.MotionRejected) as caught:
                    mo.inspect_bvh(raw)
                self.assertIn(caught.exception.code, ('MOTION_JOINT_NAME', 'MOTION_SYNTAX', 'MOTION_NOT_ASCII'))
        self.check(good.replace(b'JOINT Spine', b'JOINT ' + b'a' * 65), 'MOTION_JOINT_NAME')
        self.check(good.replace(b'JOINT Spine', b'JOINT 1abc'), 'MOTION_JOINT_NAME')
        self.check(good.replace(b'JOINT Spine', b'JOINT'), 'MOTION_SYNTAX')
        self.check(good.replace(b'JOINT Spine', b'JOINT Spine Extra'), 'MOTION_SYNTAX')
        self.check(good.replace(b'JOINT Head', b'JOINT Hips'), 'MOTION_DUPLICATE_JOINT')
        self.check(good.replace(b'JOINT Head', b'JOINT Spine'), 'MOTION_DUPLICATE_JOINT')
        mo.inspect_bvh(good.replace(b'JOINT Spine', b'JOINT ' + b'a' * 64))
        mo.inspect_bvh(good.replace(b'JOINT Spine', b'JOINT A_b.c:d-9'))
        self.check(chain_bvh(129, 5), 'MOTION_JOINT_LIMIT')
        self.check(chain_bvh(33, 33), 'MOTION_DEPTH_LIMIT')
        mo.inspect_bvh(chain_bvh(32, 32))

    def test_offsets(self):
        good = bvh()
        for text, code in (('OFFSET 0 1000.01 0', 'MOTION_OFFSET_RANGE'), ('OFFSET -1000.5 0 0', 'MOTION_OFFSET_RANGE'),
                           ('OFFSET 1e30 0 0', 'MOTION_OFFSET_RANGE'), ('OFFSET 0 0', 'MOTION_SYNTAX'),
                           ('OFFSET 0 0 0 0', 'MOTION_SYNTAX'), ('OFFSET', 'MOTION_SYNTAX'),
                           ('OFFSET nan 0 0', 'MOTION_NUMBER'), ('OFFSET inf 0 0', 'MOTION_NUMBER'),
                           ('OFFSET -inf 0 0', 'MOTION_NUMBER'), ('OFFSET 1e999 0 0', 'MOTION_NUMBER'),
                           ('OFFSET 0x10 0 0', 'MOTION_NUMBER'), ('OFFSET 1_0 0 0', 'MOTION_NUMBER'),
                           ('OFFSET 1,5 0 0', 'MOTION_NUMBER'), ('OFFSET 1e 0 0', 'MOTION_NUMBER'),
                           ('OFFSET . 0 0', 'MOTION_NUMBER'), ('OFFSET --1 0 0', 'MOTION_NUMBER'),
                           ('OFFSET 0 ' + '1' * 40 + ' 0', 'MOTION_NUMBER'), ('OFFSET 1e1234 0 0', 'MOTION_NUMBER')):
            with self.subTest(text=text):
                raw = good.replace(b'OFFSET 0.0 10.0 0.0', text.encode())
                self.check(raw, code)
        mo.inspect_bvh(good.replace(b'OFFSET 0.0 10.0 0.0', b'OFFSET -1000 1000 +.5e0'))
        self.check(good.replace(b'OFFSET 0 4 0', b'OFFSET 0 4'), 'MOTION_SYNTAX')
        self.check(good.replace(b'OFFSET 0 4 0', b'OFFSET 0 4 2000'), 'MOTION_OFFSET_RANGE')

    def test_channels(self):
        good = bvh()
        line = b'CHANNELS 3 Zrotation Xrotation Yrotation'
        for text, code in ((b'CHANNELS 3 Zrotation Zrotation Yrotation', 'MOTION_CHANNEL_DUPLICATE'),
                           (b'CHANNELS 3 Zrotation Xrotation Xposition Yposition', 'MOTION_CHANNEL_COUNT'),
                           (b'CHANNELS 3 Zrotation Xrotation', 'MOTION_CHANNEL_COUNT'),
                           (b'CHANNELS 2 Zrotation Xrotation', 'MOTION_CHANNEL_COUNT'),
                           (b'CHANNELS 0', 'MOTION_CHANNEL_COUNT'), (b'CHANNELS 1 Xrotation', 'MOTION_CHANNEL_COUNT'),
                           (b'CHANNELS 4 Xposition Yposition Zposition Xrotation', 'MOTION_CHANNEL_COUNT'),
                           (b'CHANNELS 7 Xposition Yposition Zposition Xrotation Yrotation Zrotation Zrotation',
                            'MOTION_CHANNEL_COUNT'),
                           (b'CHANNELS', 'MOTION_CHANNEL_COUNT'), (b'CHANNELS -3 A B C', 'MOTION_CHANNEL_COUNT'),
                           (b'CHANNELS x Xrotation Yrotation Zrotation', 'MOTION_CHANNEL_COUNT'),
                           (b'CHANNELS 3 Zrotation Xrotation Wrotation', 'MOTION_CHANNEL_NAME'),
                           (b'CHANNELS 3 zrotation Xrotation Yrotation', 'MOTION_CHANNEL_NAME'),
                           (b'CHANNELS 3 Zrotation Xrotation Yrotation_', 'MOTION_CHANNEL_NAME'),
                           (b'CHANNELS 3 Zscale Xrotation Yrotation', 'MOTION_CHANNEL_NAME')):
            with self.subTest(text=text):
                self.check(good.replace(line, text, 1), code)
        for text in (b'CHANNELS 3 Xposition Yposition Zposition', b'CHANNELS 3 Yrotation Yposition Xrotation'):
            self.assertEqual(mo.inspect_bvh(good.replace(line, text, 1))['total_channels'], 12)
        # 6-channel inner joint needs 3 more values per frame
        frames = [[0] * 15, [1] * 15]
        raw = bvh(frames=frames).replace(line, b'CHANNELS 6 Xrotation Yrotation Zrotation Xposition Yposition Zposition', 1)
        self.assertEqual(mo.inspect_bvh(raw)['total_channels'], 15)

    def test_motion_section(self):
        good = bvh()
        self.check(good.replace(b'Frames: 2', b'Frames:'), 'MOTION_FRAMES_HEADER')
        self.check(good.replace(b'Frames: 2', b'Frames: 2 3'), 'MOTION_FRAMES_HEADER')
        self.check(good.replace(b'Frames: 2', b'Frames: -2'), 'MOTION_FRAMES_HEADER')
        self.check(good.replace(b'Frames: 2', b'Frames: 2.0'), 'MOTION_FRAMES_HEADER')
        self.check(good.replace(b'Frames: 2', b'Frames: 0x2'), 'MOTION_FRAMES_HEADER')
        self.check(good.replace(b'Frames: 2', b'Frames: 1e1'), 'MOTION_FRAMES_HEADER')
        self.check(good.replace(b'Frames: 2', b'Frames: 123456'), 'MOTION_FRAMES_HEADER')
        self.check(good.replace(b'Frames: 2', b'frames: 2'), 'MOTION_FRAMES_HEADER')
        self.check(good.replace(b'Frames: 2', b'Frames: 0'), 'MOTION_FRAME_COUNT_RANGE')
        self.check(good.replace(b'Frames: 2', b'Frames: 2001'), 'MOTION_FRAME_COUNT_RANGE')
        self.check(good.replace(b'Frames: 2', b'Frames: 99999'), 'MOTION_FRAME_COUNT_RANGE')
        self.check(good.replace(b'Frame Time: 0.0333333', b'Frame Time:'), 'MOTION_FRAME_TIME')
        self.check(good.replace(b'Frame Time: 0.0333333', b'Frame  Time 0.04'), 'MOTION_FRAME_TIME')
        self.check(good.replace(b'Frame Time: 0.0333333', b'FrameTime: 0.04'), 'MOTION_FRAME_TIME')
        self.check(good.replace(b'Frame Time: 0.0333333', b'Frame Time: 0.04 0.05'), 'MOTION_FRAME_TIME')
        cut = good.split(b'\n')
        self.assertEqual(cut[20], b'MOTION')
        self.check(b'\n'.join(cut[:20]), 'MOTION_UNTERMINATED')
        self.check(b'\n'.join(cut[:21]), 'MOTION_FRAMES_HEADER')
        self.check(b'\n'.join(cut[:22]), 'MOTION_FRAME_TIME')
        self.check(b'\n'.join(cut[:23]), 'MOTION_FRAME_COUNT')
        self.check(b'\n'.join(cut[:24]), 'MOTION_FRAME_COUNT')

    def test_frame_data(self):
        row = [0, 90, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6]
        self.check(bvh(frames=[row[:-1], row]), 'MOTION_FRAME_WIDTH')
        self.check(bvh(frames=[row, row + [1]]), 'MOTION_FRAME_WIDTH')
        self.check(bvh(frames=[row, []]), 'MOTION_FRAME_COUNT')
        self.check(bvh(frames=[row, row]) + b'1 2 3\n', 'MOTION_TRAILING_DATA')
        self.check(bvh(frames=[row, row]) + (fmt(row) + '\n').encode(), 'MOTION_TRAILING_DATA')
        self.check(bvh(frames=[row, row]) + b'garbage\n', 'MOTION_TRAILING_DATA')
        self.check(bvh(frames=[row, row]) + b'MOTION\n', 'MOTION_TRAILING_DATA')
        self.check(bvh(frames=[row]).replace(b'Frames: 1', b'Frames: 2'), 'MOTION_FRAME_COUNT')
        self.check(bvh(frames=[row, row, row]).replace(b'Frames: 3', b'Frames: 1'), 'MOTION_TRAILING_DATA')
        for tok, code in (('nan', 'MOTION_FRAME_VALUE'), ('inf', 'MOTION_FRAME_VALUE'), ('-Infinity', 'MOTION_FRAME_VALUE'),
                          ('1e999', 'MOTION_FRAME_VALUE'), ('0x10', 'MOTION_FRAME_VALUE'), ('1_0', 'MOTION_FRAME_VALUE'),
                          ('abc', 'MOTION_FRAME_VALUE'), ('1,5', 'MOTION_FRAME_VALUE'), ('1' * 40, 'MOTION_FRAME_VALUE'),
                          ('100000.5', 'MOTION_FRAME_VALUE_RANGE'), ('-100001', 'MOTION_FRAME_VALUE_RANGE'),
                          ('1e300', 'MOTION_FRAME_VALUE_RANGE')):
            with self.subTest(tok=tok):
                raw = bvh(frames=[row, row]).rstrip(b'\n')
                raw = raw[:raw.rindex(b' ')] + b' ' + tok.encode() + b'\n'
                self.check(raw, code)
        mo.inspect_bvh(bvh(frames=[[100000, -100000] + [0] * 10]))
        # a frame row that looks like a keyword is only a bad number
        self.check(bvh(frames=[row, row]).replace(b'\n0.0 90.0 0.0 0.0 ', b'\nEnd Site 0.0 0.0 ', 1), 'MOTION_FRAME_VALUE')

    def test_frame_value_budget(self):
        header = bvh(frames=[[0] * 12]).split(b'Frames')[0]
        # 42 joints x 6 channels = 252 channels; 2000 x 252 = 504000 > 500000 (rejected before any data is read)
        wide = chain_bvh(42, 1, frames=1).replace(b'CHANNELS 3 Xrotation Yrotation Zrotation',
                                                   b'CHANNELS 6 Xposition Yposition Zposition Xrotation Yrotation Zrotation')
        head = wide.split(b'MOTION')[0] + b'MOTION\nFrames: 2000\nFrame Time: 0.04\n'
        self.check(head, 'MOTION_FRAME_DATA_LIMIT')
        ok = wide.split(b'MOTION')[0] + b'MOTION\nFrames: 1\nFrame Time: 0.04\n' + b' '.join([b'0'] * 252) + b'\n'
        self.assertEqual(mo.inspect_bvh(ok)['total_channels'], 252)
        self.assertTrue(header)

    def test_size_limit_exact(self):
        good = bvh()
        padded = good + b'\n' * (mo.MAX_BYTES - len(good))
        self.assertEqual(len(padded), mo.MAX_BYTES)
        mo.inspect_bvh(padded)
        self.check(padded + b'\n', 'MOTION_SIZE')

    def test_non_bytes_inputs(self):
        for bad in (None, 'HIERARCHY', 12, [], bytearray(bvh()), memoryview(bvh())):
            with self.subTest(kind=type(bad).__name__):
                self.check(bad, 'MOTION_SIZE')

    def test_error_messages_never_echo_input(self):
        marker = b'SECRETNAME'
        for raw in (bvh().replace(b'Spine', marker + b'$'), bvh().replace(b'Zrotation', marker, 1),
                    bvh().replace(b'Frame Time', marker)):
            with self.assertRaises(mo.MotionRejected) as caught:
                mo.inspect_bvh(raw)
            self.assertNotIn('SECRET', str(caught.exception))
            self.assertNotIn('SECRET', repr(caught.exception.args))


class MotionFuzzTests(unittest.TestCase):
    def test_seeded_mutations_only_reject_or_return_a_consistent_record(self):
        rng = random.Random(20261204)
        seeds = [bvh(), bvh(eol='\r\n'), chain_bvh(6, 3, frames=3)]
        accepted = rejected = 0
        codes = set()
        for n in range(2400):
            data = bytearray(seeds[n % len(seeds)])
            for _ in range(rng.choice((1, 1, 2, 3, 6))):
                if not data:
                    break
                roll = rng.random()
                pos = rng.randrange(len(data))
                if roll < 0.40:
                    data[pos] ^= 1 << rng.randrange(8)
                elif roll < 0.55:
                    data[pos] = rng.randrange(256)
                elif roll < 0.70:
                    del data[pos:pos + rng.randrange(1, 12)]
                elif roll < 0.82:
                    data[pos:pos] = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 8)))
                elif roll < 0.90:
                    data = data[:pos]
                elif roll < 0.96:
                    # digit-preserving mutation reaches deeper than random bytes
                    digits = [i for i, b in enumerate(data) if 48 <= b <= 57]
                    if digits:
                        data[rng.choice(digits)] = 48 + rng.randrange(10)
                else:
                    lines = bytes(data).split(b'\n')
                    k = rng.randrange(len(lines))
                    lines.insert(k, lines[rng.randrange(len(lines))])
                    data = bytearray(b'\n'.join(lines))
            raw = bytes(data)
            try:
                record = mo.inspect_bvh(raw)
            except mo.MotionRejected as error:
                rejected += 1
                codes.add(error.code)
                self.assertRegex(error.code, r'^MOTION_[A-Z_]+$')
                continue
            accepted += 1
            self.assertEqual(record, mo.inspect_bvh(raw))
            self.assertEqual(record['joint_count'], len(record['joints']))
            self.assertEqual(record['total_channels'], sum(len(j['channels']) for j in record['joints']))
            self.assertTrue(1 <= record['frame_count'] <= 2000)
            self.assertIs(record['execution_authorized'], False)
            self.assertIs(record['commercial_approved'], False)
        self.assertGreater(accepted, 20)
        self.assertGreater(rejected, 1000)
        self.assertGreater(len(codes), 12)


# ------------------------------------------------------------------ mesh fixtures

def num(x):
    return repr(float(f32(x)))


def obj_text(positions, triangles, normals=None, uvs=None, *, vertex_form=None, quads=None):
    """OBJ for glTF-space data; ``triangles`` index positions (and normals / uvs one-to-one)."""
    lines = ['# synthetic', 'o thing']
    lines += ['v ' + ' '.join(num(c) for c in p) for p in positions]
    if uvs is not None:
        lines += ['vt ' + ' '.join(num(c) for c in t) for t in uvs]
    if normals is not None:
        lines += ['vn ' + ' '.join(num(c) for c in n) for n in normals]

    def corner(i):
        i += 1
        if uvs is not None and normals is not None:
            return '%d/%d/%d' % (i, i, i)
        if uvs is not None:
            return '%d/%d' % (i, i)
        if normals is not None:
            return '%d//%d' % (i, i)
        return str(i)
    if quads:
        lines += ['f ' + ' '.join(corner(i) for i in q) for q in quads]
    else:
        lines += ['f ' + ' '.join(corner(i) for i in triangles[k:k + 3]) for k in range(0, len(triangles), 3)]
    return ('\n'.join(lines) + '\n').encode('ascii')


def stl_bytes(positions, triangles, *, header=b'', normals=None, attribute=0):
    """Binary STL from glTF-space data written in Z-up source axes: glTF (x, y, z) -> source (x, -z, y)."""
    out = [header.ljust(80, b'\0')[:80], struct.pack('<I', len(triangles) // 3)]
    for k in range(0, len(triangles), 3):
        pts = [positions[i] for i in triangles[k:k + 3]]
        normal = normals[k // 3] if normals else (0.0, 0.0, 0.0)
        out.append(struct.pack('<3f', *normal))
        for x, y, z in pts:
            out.append(struct.pack('<3f', x, -z, y))
        out.append(struct.pack('<H', attribute))
    return b''.join(out)


def raw_stl(facets, count=None, header=b''):
    """facets: list of 12-float tuples (+ attribute)."""
    body = b''.join(struct.pack('<12fH', *(list(f) + [0] * (13 - len(f)))) if len(f) < 13 else struct.pack('<12fH', *f)
                    for f in facets)
    return header.ljust(80, b'\0')[:80] + struct.pack('<I', len(facets) if count is None else count) + body


CUBE_P, CUBE_I, CUBE_N, CUBE_UV = cube()
CUBE_QUADS = [list(range(b, b + 4)) for b in range(0, 24, 4)]
Z_TRI = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]


class InterchangeEquivalenceTests(unittest.TestCase):
    def check_same(self, record, reference):
        self.assertEqual(record['mesh_sha256'], reference['mesh_sha256'])
        for key in ('positions', 'indices', 'normals', 'uvs', 'vertex_count', 'triangle_count', 'topology'):
            self.assertEqual(record[key], reference[key])
        self.assertEqual(mc.verify_mesh(record), record)

    def test_tetrahedron_glb_obj_stl_share_identity(self):
        glb = mc.convert_glb(build_glb(TETRA_P, TETRA_I))
        obj = ic.convert_obj(obj_text(TETRA_P, TETRA_I))
        stl = ic.convert_stl(stl_bytes(TETRA_P, TETRA_I))
        self.check_same(obj, glb)
        self.check_same(stl, glb)
        self.assertTrue(glb['topology']['watertight'])
        self.assertEqual(glb['topology']['orientation'], 'outward')
        self.assertEqual(len({glb['source_sha256'], obj['source_sha256'], stl['source_sha256']}), 3)

    def test_cube_glb_obj_stl_share_identity(self):
        glb = mc.convert_glb(build_glb(CUBE_P, CUBE_I))
        self.assertEqual(glb['vertex_count'], 8)
        self.check_same(ic.convert_obj(obj_text(CUBE_P, CUBE_I)), glb)
        self.check_same(ic.convert_obj(obj_text(CUBE_P, None, quads=CUBE_QUADS)), glb)
        self.check_same(ic.convert_stl(stl_bytes(CUBE_P, CUBE_I)), glb)
        self.assertTrue(glb['topology']['watertight'])

    def test_quad_is_split_a_b_c_and_a_c_d(self):
        quad = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
        from_quad = ic.convert_obj(obj_text(quad, None, quads=[[0, 1, 2, 3]]))
        from_tris = ic.convert_obj(obj_text(quad, [0, 1, 2, 0, 2, 3]))
        self.assertEqual(from_quad['mesh_sha256'], from_tris['mesh_sha256'])
        other_split = ic.convert_obj(obj_text(quad, [0, 1, 3, 1, 2, 3]))
        self.assertNotEqual(other_split['mesh_sha256'], from_quad['mesh_sha256'])
        self.assertEqual(from_quad['triangle_count'], 2)

    def test_obj_with_normals_and_uvs_matches_glb(self):
        glb = mc.convert_glb(build_glb(CUBE_P, CUBE_I, CUBE_N, CUBE_UV))
        self.assertEqual(glb['vertex_count'], 24)
        self.check_same(ic.convert_obj(obj_text(CUBE_P, CUBE_I, CUBE_N, CUBE_UV)), glb)
        self.check_same(ic.convert_obj(obj_text(CUBE_P, None, CUBE_N, CUBE_UV, quads=CUBE_QUADS)), glb)
        only_n = mc.convert_glb(build_glb(CUBE_P, CUBE_I, CUBE_N))
        self.check_same(ic.convert_obj(obj_text(CUBE_P, CUBE_I, CUBE_N)), only_n)
        only_uv = mc.convert_glb(build_glb(CUBE_P, CUBE_I, None, CUBE_UV))
        self.check_same(ic.convert_obj(obj_text(CUBE_P, CUBE_I, None, CUBE_UV)), only_uv)
        self.assertNotEqual(glb['mesh_sha256'], only_n['mesh_sha256'])
        self.assertTrue(glb['normal_report']['follow_winding'])

    def test_one_vertex_per_distinct_corner(self):
        # Shared positions, but the two faces use different normals: seam vertices are not merged.
        positions = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
        text = ('v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nvn 0 0 1\nvn 0 1 0\nvn 1 0 0\n'
                'f 1//1 2//1 3//1\nf 1//2 3//2 4//2\nf 1//3 4//3 2//3\n').encode()
        record = ic.convert_obj(text)
        self.assertEqual(record['vertex_count'], 9)
        self.assertEqual(record['welding']['source_vertices'], 9)
        # identical corners are shared
        shared = ic.convert_obj(b'v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nvn 0 0 1\n'
                                b'f 1//1 2//1 3//1\nf 1//1 3//1 4//1\n')
        self.assertEqual(shared['vertex_count'], 4)
        self.assertEqual(shared['welding']['source_vertices'], 4)

    def test_unused_vn_vt_and_labels_are_ignored(self):
        plain = ic.convert_obj(obj_text(TETRA_P, TETRA_I))
        text = obj_text(TETRA_P, TETRA_I).decode().replace('f ', 'vn 0 0 1\nvt 0.5 0.5\ng a b\ns off\nusemtl x\nf ', 1)
        again = ic.convert_obj(text.encode())
        self.assertEqual(again['mesh_sha256'], plain['mesh_sha256'])
        self.assertIsNone(again['normals'])
        self.assertIsNone(again['uvs'])

    def test_text_variations(self):
        plain = ic.convert_obj(obj_text(TETRA_P, TETRA_I))
        text = obj_text(TETRA_P, TETRA_I).decode()
        variants = [text.replace('\n', '\r\n'), text.replace(' ', '\t'), text.replace('v ', 'v   ').replace('\n', ' \n'),
                    '\n\n' + text + '\n\n', '# first\n' + text, text.replace('\nf ', ' # inline\nf '),
                    text.replace('0.0', '-0.0').replace('1.0', '1e0').replace(' 1e0', ' +1.000')]
        for variant in variants:
            with self.subTest(variant=variant[:40]):
                self.assertEqual(ic.convert_obj(variant.encode())['mesh_sha256'], plain['mesh_sha256'])

    def test_orientation_follows_winding(self):
        flipped = [i for t in zip(TETRA_I[0::3], TETRA_I[2::3], TETRA_I[1::3]) for i in t]
        inward = ic.convert_stl(stl_bytes(TETRA_P, flipped))
        outward = ic.convert_stl(stl_bytes(TETRA_P, TETRA_I))
        self.assertEqual(inward['topology']['orientation'], 'inward')
        self.assertEqual(outward['topology']['orientation'], 'outward')
        self.assertNotEqual(inward['mesh_sha256'], outward['mesh_sha256'])
        self.assertEqual(ic.convert_obj(obj_text(TETRA_P, flipped))['mesh_sha256'], inward['mesh_sha256'])

    def test_stl_facet_normals_header_and_vertex_order_are_ignored(self):
        base = ic.convert_stl(stl_bytes(TETRA_P, TETRA_I))
        weird = ic.convert_stl(stl_bytes(TETRA_P, TETRA_I, header=b'solid but binary', normals=[(9, 9, 9)] * 4))
        self.assertEqual(weird['mesh_sha256'], base['mesh_sha256'])
        order = [3, 0, 1, 2]
        shuffled = [TETRA_I[3 * k + j] for k in order for j in range(3)]
        self.assertEqual(ic.convert_stl(stl_bytes(TETRA_P, shuffled))['mesh_sha256'], base['mesh_sha256'])
        for n in ((0, 0, 0), (1e30, -1e30, 3)):
            self.assertEqual(ic.convert_stl(stl_bytes(TETRA_P, TETRA_I, normals=[n] * 4))['mesh_sha256'], base['mesh_sha256'])

    def test_stl_welds_by_exact_value_only(self):
        positions = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)]
        record = ic.convert_stl(stl_bytes(positions, [0, 1, 2, 1, 3, 2]))
        self.assertEqual((record['vertex_count'], record['triangle_count']), (4, 2))
        self.assertEqual(record['welding']['source_vertices'], 4)
        nearly = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 0, 1e-6), (1, 1, 0), (0, 1, 0)]
        record = ic.convert_stl(stl_bytes(nearly, [0, 1, 2, 3, 4, 5]))
        self.assertEqual(record['vertex_count'], 6 - 1)
        self.assertEqual(record['welding']['source_vertices'], 5)

    def test_up_axis_and_unit(self):
        tri = [(0, 0, 0), (1, 0, 0), (0, 2, 3)]
        y_up = ic.convert_obj(obj_text(tri, [0, 1, 2]), up='y')
        self.assertEqual(y_up['bounds_m']['max'], [1.0, 0.0, 2.0])
        self.assertEqual(y_up['bounds_m']['min'], [0.0, -3.0, 0.0])
        # Z-up source (x, y, z) -> glTF (x, z, -y) -> Studio (x, y, z): source axes are kept.
        text = b'v 0 0 0\nv 1 0 0\nv 0 2 3\nf 1 2 3\n'
        z_up = ic.convert_obj(text, up='z')
        self.assertEqual(z_up['bounds_m']['max'], [1.0, 2.0, 3.0])
        self.assertEqual(z_up['bounds_m']['min'], [0.0, 0.0, 0.0])
        as_y = ic.convert_obj(text, up='y')
        self.assertEqual(as_y['bounds_m']['max'], [1.0, 0.0, 2.0])
        self.assertNotEqual(as_y['mesh_sha256'], z_up['mesh_sha256'])
        # equivalence: STL (default z-up) equals OBJ with up='z'
        self.assertEqual(ic.convert_stl(stl_bytes(TETRA_P, TETRA_I))['mesh_sha256'],
                         ic.convert_obj(obj_text([(x, -z, y) for x, y, z in TETRA_P], TETRA_I), up='z')['mesh_sha256'])

    def test_up_axis_mapping_on_stl_and_normals(self):
        facet = (0, 0, 1) + (0, 0, 0) + (1, 0, 0) + (0, 2, 3)
        raw = raw_stl([facet])
        z = ic.convert_stl(raw, up='z')
        y = ic.convert_stl(raw, up='y')
        self.assertEqual(z['bounds_m']['max'], [1.0, 2.0, 3.0])
        self.assertEqual(y['bounds_m']['max'], [1.0, 0.0, 2.0])
        self.assertEqual(y['bounds_m']['min'], [0.0, -3.0, 0.0])
        # normals use the same mapping as positions
        text = (b'v 0 0 0\nv 1 0 0\nv 0 1 0\nvn 0 0 1\nvn 0 0 1\nvn 0 0 1\nf 1//1 2//2 3//3\n')
        zn = ic.convert_obj(text, up='z')
        self.assertEqual([tuple(n) for n in zn['normals']], [(0.0, 0.0, 1.0)] * 3)
        yn = ic.convert_obj(text, up='y')
        self.assertEqual([tuple(n) for n in yn['normals']], [(0.0, -1.0, 0.0)] * 3)
        self.assertEqual(zn['normal_report']['follow_winding'], True)
        self.assertEqual(yn['normal_report']['follow_winding'], True)

    def test_unit_scaling_and_bounds(self):
        text = b'v 0 0 0\nv 100 0 0\nv 0 100 0\nf 1 2 3\n'
        self.assertEqual(ic.convert_obj(text)['bounds_m']['max'], [100.0, 0.0, 100.0])
        self.assertEqual(ic.convert_obj(text, unit='cm')['bounds_m']['max'], [1.0, 0.0, 1.0])
        self.assertEqual(ic.convert_obj(text, unit='cm')['space']['metres_per_source_unit'], [1, 100])
        self.assertEqual(ic.convert_obj(text, unit='in')['bounds_m']['max'][0], f32(100 * 254 / 10000))
        big = b'v 0 0 0\nv 2000 0 0\nv 0 2000 0\nf 1 2 3\n'
        raises(self, ic.InterchangeRejected, 'MESH_COORDINATE_BOUNDS', ic.convert_obj, big)
        self.assertEqual(ic.convert_obj(big, unit='mm')['bounds_m']['max'], [2.0, 0.0, 2.0])
        stl = stl_bytes([(0, 0, 0), (100, 0, 0), (0, 100, 0)], [0, 1, 2])
        self.assertEqual(ic.convert_stl(stl, unit='cm')['bounds_m']['max'], [1.0, 0.0, 1.0])
        raises(self, ic.InterchangeRejected, 'MESH_COORDINATE_BOUNDS',
               ic.convert_stl, stl_bytes([(0, 0, 0), (2000, 0, 0), (0, 2000, 0)], [0, 1, 2]))
        self.assertEqual(ic.convert_stl(stl_bytes([(0, 0, 0), (2000, 0, 0), (0, 2000, 0)], [0, 1, 2]),
                                        unit='mm')['bounds_m']['max'], [2.0, 0.0, 2.0])

    def test_option_validation(self):
        obj = obj_text(TETRA_P, TETRA_I)
        stl = stl_bytes(TETRA_P, TETRA_I)
        for unit in ('km', 'M', '', None, 1, ['m']):
            raises(self, ic.InterchangeRejected, 'MESH_UNIT_UNSUPPORTED', ic.convert_obj, obj, unit=unit)
            raises(self, ic.InterchangeRejected, 'MESH_UNIT_UNSUPPORTED', ic.convert_stl, stl, unit=unit)
        for up in ('x', 'Y', 'Z', '', None, 0, '+z'):
            raises(self, ic.InterchangeRejected, 'INTERCHANGE_UP_UNSUPPORTED', ic.convert_obj, obj, up=up)
            raises(self, ic.InterchangeRejected, 'INTERCHANGE_UP_UNSUPPORTED', ic.convert_stl, stl, up=up)

    def test_records_are_quarantined_and_deterministic(self):
        for record in (ic.convert_obj(obj_text(TETRA_P, TETRA_I)), ic.convert_stl(stl_bytes(TETRA_P, TETRA_I))):
            self.assertEqual(record['status'], 'CONVERTED_QUARANTINED')
            self.assertIs(record['execution_authorized'], False)
            self.assertIs(record['commercial_approved'], False)
            self.assertEqual(record['native_import'], 'DISABLED')
            self.assertEqual(record['index_component'], 'u32')
            self.assertEqual(record['welding']['source_index_component'], 'u32')
        raw = obj_text(CUBE_P, CUBE_I, CUBE_N, CUBE_UV)
        self.assertEqual(ic.convert_obj(raw), ic.convert_obj(raw))
        raw = stl_bytes(CUBE_P, CUBE_I)
        self.assertEqual(ic.convert_stl(raw), ic.convert_stl(raw))
        self.assertEqual(ic.convert_stl(raw)['source_sha256'], hashlib.sha256(raw).hexdigest())

    def test_modules_have_no_io_or_dynamic_execution(self):
        for module in (mo, ic):
            source = inspect.getsource(module)
            code = re.sub(r'""".*?"""', '', source, flags=re.S)
            for forbidden in (r'\bimport (os|sys|socket|subprocess|urllib|http|ctypes|pickle|marshal|importlib)\b',
                              r'\bfrom (os|sys|socket|subprocess|urllib|http|ctypes|pickle|marshal|importlib)\b',
                              r'\bopen\(', r'\beval\(', r'\bexec\(', r'\b__import__\b', r'(?<!re\.)\bcompile\('):
                self.assertIsNone(re.search(forbidden, code), forbidden)


class ObjRejectionTests(unittest.TestCase):
    TRI = 'v 0 0 0\nv 1 0 0\nv 0 1 0\n'

    def check(self, raw, code):
        if isinstance(raw, str):
            raw = raw.encode('latin-1')
        raises(self, ic.InterchangeRejected, code, ic.convert_obj, raw)

    def test_each_statement_class_has_its_own_code(self):
        t = self.TRI + 'f 1 2 3\n'
        for word in ('mtllib x.mtl', 'maplib a.map', 'usemap foo', 'call other.obj', 'shadow_obj s.obj', 'trace_obj t.obj'):
            with self.subTest(word=word):
                self.check(t + word + '\n', 'OBJ_EXTERNAL_REFERENCE')
                self.check(word + '\n' + t, 'OBJ_EXTERNAL_REFERENCE')
        self.check(t + 'csh -c ls\n', 'OBJ_COMMAND_STATEMENT')
        for word in ('vp 0.5', 'curv 0 1 1 2', 'curv2 1 2', 'surf 0 1 0 1 1 2', 'cstype bspline', 'deg 3', 'parm u 0 1',
                     'trim 0 1 1', 'hole 0 1 1', 'scrv 0 1 1', 'sp 1 2', 'end'):
            with self.subTest(word=word):
                self.check(t + word + '\n', 'OBJ_FREEFORM_UNSUPPORTED')
        for word in ('l 1 2', 'p 1', 'l 1/1 2/2'):
            self.check(t + word + '\n', 'OBJ_LINES_POINTS_UNSUPPORTED')
        for word in ('bevel on', 'c_interp on', 'd_interp off', 'lod 3', 'ctech cparm 1', 'stech 1', 'bmat u 1',
                     'con 1 2', 'step 1', 'V 0 0 0', 'F 1 2 3', 'vw 1', 'foo', 'v1 1 2 3', 'f1 1 2 3', 'vn1 0 0 1',
                     'mg 1 2', 'g1', 'MTLLIB x', 'Mtllib x', 'usemtl_ x', '$x', '\\', '/', 'f/1', '1 2 3', '0'):
            with self.subTest(word=word):
                self.check(t + word + '\n', 'OBJ_UNKNOWN_STATEMENT')

    def test_vertex_normal_uv_syntax(self):
        face = 'f 1 2 3\n'
        for line, code in (('v 1 2', 'OBJ_VERTEX_SYNTAX'), ('v 1 2 3 4', 'OBJ_VERTEX_SYNTAX'), ('v 1 2 3 1.0', 'OBJ_VERTEX_SYNTAX'),
                           ('v', 'OBJ_VERTEX_SYNTAX'), ('v nan 0 0', 'OBJ_VERTEX_SYNTAX'), ('v inf 0 0', 'OBJ_VERTEX_SYNTAX'),
                           ('v -inf 0 0', 'OBJ_VERTEX_SYNTAX'), ('v 1e999 0 0', 'OBJ_VERTEX_SYNTAX'),
                           ('v 0x1 0 0', 'OBJ_VERTEX_SYNTAX'), ('v 1_0 0 0', 'OBJ_VERTEX_SYNTAX'),
                           ('v 1,0 0 0', 'OBJ_VERTEX_SYNTAX'), ('v 1 2 abc', 'OBJ_VERTEX_SYNTAX'),
                           ('v 1 2 ' + '9' * 41, 'OBJ_VERTEX_SYNTAX'), ('v 1 2 1e1000', 'OBJ_VERTEX_SYNTAX'),
                           ('v 1/2 0 0', 'OBJ_VERTEX_SYNTAX'), ('v 0 0 0\r\r', 'OBJ_CONTROL_CHARACTER'),
                           ('vn 0 1', 'OBJ_NORMAL_SYNTAX'), ('vn 0 0 1 1', 'OBJ_NORMAL_SYNTAX'), ('vn nan 0 1', 'OBJ_NORMAL_SYNTAX'),
                           ('vt 0', 'OBJ_UV_SYNTAX'), ('vt 0 0 0', 'OBJ_UV_SYNTAX'), ('vt 0 nan', 'OBJ_UV_SYNTAX'),
                           ('vt', 'OBJ_UV_SYNTAX')):
            with self.subTest(line=line):
                self.check(self.TRI + line + '\n' + face, code)

    def test_face_syntax_and_indices(self):
        head = self.TRI + 'v 1 1 0\nvt 0 0\nvn 0 0 1\n'
        for corners, code in (('1 2', 'OBJ_FACE_CORNERS'), ('1', 'OBJ_FACE_CORNERS'), ('', 'OBJ_FACE_CORNERS'),
                              ('1 2 3 4 1', 'OBJ_FACE_TOO_MANY_CORNERS'), ('1 2 3 4 5 6', 'OBJ_FACE_TOO_MANY_CORNERS'),
                              ('0 1 2', 'OBJ_INDEX_NONPOSITIVE'), ('-1 2 3', 'OBJ_INDEX_NONPOSITIVE'),
                              ('1 2 -3', 'OBJ_INDEX_NONPOSITIVE'), ('1/0 2/1 3/1', 'OBJ_INDEX_NONPOSITIVE'),
                              ('1/1/-1 2/1/1 3/1/1', 'OBJ_INDEX_NONPOSITIVE'), ('1//0 2//1 3//1', 'OBJ_INDEX_NONPOSITIVE'),
                              ('01 2 3', 'OBJ_INDEX_NONPOSITIVE'),
                              ('1 2 5', 'OBJ_INDEX_RANGE'), ('1 2 999999', 'OBJ_INDEX_RANGE'), ('1/2 2/1 3/1', 'OBJ_INDEX_RANGE'),
                              ('1//2 2//1 3//1', 'OBJ_INDEX_RANGE'), ('1/1/2 2/1/1 3/1/1', 'OBJ_INDEX_RANGE'),
                              ('1 2 1234567', 'OBJ_FACE_SYNTAX'), ('1 2 +3', 'OBJ_FACE_SYNTAX'), ('1 2 3.0', 'OBJ_FACE_SYNTAX'),
                              ('1 2 a', 'OBJ_FACE_SYNTAX'), ('1 2 3/', 'OBJ_FACE_SYNTAX'), ('1/ 2/ 3/', 'OBJ_FACE_SYNTAX'),
                              ('1/1/ 2/1/ 3/1/', 'OBJ_FACE_SYNTAX'), ('1/1/1/1 2/1/1/1 3/1/1/1', 'OBJ_FACE_SYNTAX'),
                              ('/1 /1 /1', 'OBJ_FACE_SYNTAX'), ('1//1/ 2//1/ 3//1/', 'OBJ_FACE_SYNTAX'),
                              ('1// 2// 3//', 'OBJ_FACE_SYNTAX'), ('1/x 2/1 3/1', 'OBJ_FACE_SYNTAX'),
                              ('1/1 2 3', 'OBJ_FACE_FORM_MIXED'), ('1 2/1 3', 'OBJ_FACE_FORM_MIXED'),
                              ('1/1 2//1 3/1', 'OBJ_FACE_FORM_MIXED'), ('1/1/1 2/1 3/1/1', 'OBJ_FACE_FORM_MIXED'),
                              ('1//1 2//1 3/1/1', 'OBJ_FACE_FORM_MIXED')):
            with self.subTest(corners=corners):
                self.check(head + 'f ' + corners + '\n', code)
        self.check(head + 'f 1 2 3\nf 1/1 2/1 3/1\n', 'OBJ_FACE_FORM_MIXED')
        self.check(head + 'f 1/1/1 2/1/1 3/1/1\nf 1 2 4\n', 'OBJ_FACE_FORM_MIXED')

    def test_structure(self):
        self.check(b'', 'OBJ_SIZE')
        self.check('# only a comment\n', 'OBJ_NO_FACES')
        self.check(self.TRI, 'OBJ_NO_FACES')
        self.check('v 0 0 0\nv 1 0 0\nf 1 2 2\n', 'OBJ_VERTEX_COUNT')
        self.check('f 1 2 3\n', 'OBJ_VERTEX_COUNT')
        self.check(self.TRI + 'f 1 2 4\n', 'OBJ_INDEX_RANGE')
        self.check(self.TRI + 'f 1 2 3 # mtllib\n' + 'mtllib x\n', 'OBJ_EXTERNAL_REFERENCE')
        for bad in (None, 'v 0 0 0', bytearray(b'v 0 0 0'), 5):
            raises(self, ic.InterchangeRejected, 'OBJ_SIZE', ic.convert_obj, bad)

    def test_bytes_and_lines(self):
        t = self.TRI + 'f 1 2 3\n'
        self.check(b'\xef\xbb\xbf' + t.encode(), 'OBJ_NOT_ASCII')
        self.check(t.replace('v 0 0 0', 'v 0 0 0 # caf\xe9'), 'OBJ_NOT_ASCII')
        self.check(t + '# \x80\n', 'OBJ_NOT_ASCII')
        for ctl in ('\x00', '\x01', '\x0b', '\x0c', '\x1b', '\x7f', '\r'):
            self.check(t.replace('v 0 0 0', 'v 0 0 0 # a' + ctl + 'b'), 'OBJ_CONTROL_CHARACTER')
        self.check(t + '#' + 'a' * 1024 + '\n', 'OBJ_LINE_TOO_LONG')
        ic.convert_obj((t + '#' + 'a' * 1023 + '\n').encode())
        ic.convert_obj((t + '#' + 'a' * 1022 + '\r\n').encode())
        self.check(t + '#' + 'a' * 1021 + '\r\r\n', 'OBJ_CONTROL_CHARACTER')

    def test_counts_and_size_limits(self):
        t = self.TRI + 'f 1 2 3\n'
        ic.convert_obj(t.encode() + b'\n' * (ic.OBJ_MAX_BYTES - len(t)))
        self.check(t.encode() + b'\n' * (ic.OBJ_MAX_BYTES - len(t) + 1), 'OBJ_SIZE')
        verts = ''.join('v %d %d 0\n' % (i % 100, i // 100) for i in range(ic.OBJ_MAX_VERTICES))
        record = ic.convert_obj((verts + 'f 1 2 101\n').encode())
        self.assertEqual(record['vertex_count'], 3)
        self.assertEqual(record['welding']['unreferenced_vertices_removed'], ic.OBJ_MAX_VERTICES - 3)
        self.check(verts + 'v 0 0 0\nf 1 2 101\n', 'OBJ_VERTEX_LIMIT')
        self.check('vn 0 0 1\n' * (ic.OBJ_MAX_NORMALS + 1) + t, 'OBJ_NORMAL_LIMIT')
        self.check('vt 0 0\n' * (ic.OBJ_MAX_UVS + 1) + t, 'OBJ_UV_LIMIT')
        ic.convert_obj(('vn 0 0 1\n' * ic.OBJ_MAX_NORMALS + 'vt 0 0\n' * ic.OBJ_MAX_UVS + t).encode())

    def test_corner_expansion_is_bounded(self):
        # Grid vertices that appear with three different normals expand to ~30000 distinct corners.
        side = 100
        verts = ''.join('v %d %d 0\n' % (x, y) for y in range(side + 1) for x in range(side + 1))
        normals = 'vn 0 0 1\nvn 0 0 1\nvn 0 0 1\n'

        def quad(x, y):
            n = (x + y) % 3 + 1
            return 'f ' + ' '.join('%d//%d' % (i, n) for i in (y * 101 + x + 1, y * 101 + x + 2, (y + 1) * 101 + x + 2,
                                                              (y + 1) * 101 + x + 1)) + '\n'
        faces = ''.join(quad(x, y) for y in range(side) for x in range(side))
        self.check(verts + normals + faces, 'OBJ_VERTEX_LIMIT')
        # a small fan with a seam: positions shared, normals differ -> corners differ
        small = ic.convert_obj(b'v 0 0 0\nv 1 0 0\nv 0 1 0\nvn 0 0 1\nvn 0 0 1\nf 1//1 2//1 3//1\nf 3//2 2//2 1//2\n')
        self.assertEqual(small['welding']['source_vertices'], 6)

    def test_triangle_limit_after_triangulation(self):
        # a 100 x 100 grid of quads: exactly 20000 triangles, accepted
        side = 100
        verts = ''.join('v %d %d 0\n' % (x, y) for y in range(side + 1) for x in range(side + 1))
        quads = ''.join('f %d %d %d %d\n' % (y * 101 + x + 1, y * 101 + x + 2, (y + 1) * 101 + x + 2, (y + 1) * 101 + x + 1)
                        for y in range(side) for x in range(side))
        record = ic.convert_obj((verts + quads).encode())
        self.assertEqual((record['triangle_count'], record['vertex_count']), (20000, 10201))
        self.assertEqual(mc.verify_mesh(record), record)
        self.check(verts + quads + 'f 1 2 102\n', 'OBJ_TRIANGLE_LIMIT')
        self.check(verts + quads + 'f 1 2 102 101\n', 'OBJ_TRIANGLE_LIMIT')
        # the limit counts triangles, not statements: 10001 quads is already too many
        self.check('v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\n' + 'f 1 2 3 4\n' * 10001, 'OBJ_TRIANGLE_LIMIT')

    def test_label_limits(self):
        t = self.TRI + 'f 1 2 3\n'
        ic.convert_obj((t + 'o a\ng a b c\ns 1\nusemtl m\no\ng\n').encode())
        ic.convert_obj((t + 'o ' + 'a' * 128 + '\n').encode())
        self.check(t + 'o ' + 'a' * 129 + '\n', 'OBJ_LABEL_LIMIT')
        self.check(t + 'g ' + ' '.join(['a'] * 17) + '\n', 'OBJ_LABEL_LIMIT')
        ic.convert_obj((t + 'g ' + ' '.join(['a'] * 16) + '\n').encode())
        ic.convert_obj((t + 's off\n' * ic.OBJ_MAX_LABELS).encode())
        self.check(t + 's off\n' * (ic.OBJ_MAX_LABELS + 1), 'OBJ_LABEL_LIMIT')

    def test_canonical_mesh_rejections_keep_their_code(self):
        self.check('v 0 0 0\nv 1 0 0\nv 2 0 0\nf 1 2 3\n', 'MESH_DEGENERATE_TRIANGLE')
        self.check('v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 2\n', 'MESH_DEGENERATE_TRIANGLE')
        self.check('v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 0\nf 1 2 3\nf 4 2 3\n', 'MESH_DUPLICATE_TRIANGLE')
        self.check('v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\nf 1 2 3\n', 'MESH_DUPLICATE_TRIANGLE')
        self.check('v 0 0 0\nv 1 0 0\nv 0 1e4 0\nf 1 2 3\n', 'MESH_COORDINATE_BOUNDS')
        self.check('v 0 0 0\nv 1 0 0\nv 0 1 0\nvn 0 0 2\nf 1//1 2//1 3//1\n', 'MESH_NORMAL_NOT_UNIT')
        self.check('v 0 0 0\nv 1 0 0\nv 0 1 0\nvn 0 0 0\nf 1//1 2//1 3//1\n', 'MESH_NORMAL_NOT_UNIT')
        self.check('v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 100 0\nf 1/1 2/1 3/1\n', 'MESH_UV_BOUNDS')
        self.check('v 0 0 0\nv 1 0 0\nv 0 1 0\nv 1e39 0 0\nf 1 2 3\nf 1 2 4\n', 'GLB_NUMBER_RANGE')
        self.check('v 0 0 0\nv 1 0 0\nv 0 1 0\nvn 1e39 0 0\nf 1//1 2//1 3//1\n', 'GLB_NUMBER_RANGE')

    def test_error_messages_never_echo_input(self):
        for raw in (b'v 0 0 0\nv 1 0 0\nv 0 1 0\nmtllib SECRETFILE.mtl\n', b'v SECRETVALUE 0 0\n', b'SECRETWORD\n',
                    b'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1/SECRET 2 3\n'):
            with self.assertRaises(ic.InterchangeRejected) as caught:
                ic.convert_obj(raw)
            self.assertNotIn('SECRET', str(caught.exception))
            self.assertRegex(caught.exception.code, r'^[A-Z0-9_]+$')


class StlRejectionTests(unittest.TestCase):
    GOOD = stl_bytes(TETRA_P, TETRA_I)

    def check(self, raw, code):
        raises(self, ic.InterchangeRejected, code, ic.convert_stl, raw)

    def test_size_and_count(self):
        self.check(b'', 'STL_SIZE')
        self.check(b'\0' * 83, 'STL_SIZE')
        self.check(b'\0' * 84, 'STL_TRIANGLE_COUNT')
        self.check(self.GOOD[:80] + struct.pack('<I', 0), 'STL_TRIANGLE_COUNT')
        self.check(self.GOOD[:80] + struct.pack('<I', 20001) + self.GOOD[84:], 'STL_TRIANGLE_COUNT')
        self.check(self.GOOD[:80] + struct.pack('<I', 0xFFFFFFFF) + self.GOOD[84:], 'STL_TRIANGLE_COUNT')
        self.check(self.GOOD[:-1], 'STL_LENGTH')
        self.check(self.GOOD + b'\0', 'STL_LENGTH')
        self.check(self.GOOD[:80] + struct.pack('<I', 5) + self.GOOD[84:], 'STL_LENGTH')
        self.check(self.GOOD[:80] + struct.pack('<I', 3) + self.GOOD[84:], 'STL_LENGTH')
        self.check(b'\0' * (ic.STL_MAX_BYTES + 1), 'STL_SIZE')
        for bad in (None, 'solid', bytearray(self.GOOD), memoryview(self.GOOD), 7):
            self.check(bad, 'STL_SIZE')

    def test_ascii_stl_is_rejected(self):
        ascii_stl = (b'solid thing\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\n'
                     b'endloop\nendfacet\nendsolid thing\n')
        self.check(ascii_stl, 'STL_ASCII_UNSUPPORTED')
        self.check(b'solid', 'STL_ASCII_UNSUPPORTED')
        self.check(b'solid ' + b'x' * 200, 'STL_ASCII_UNSUPPORTED')
        self.check(b'solid x\n' + b' ' * 77 + struct.pack('<I', 1) + b'\0' * 49, 'STL_ASCII_UNSUPPORTED')
        self.check(b'solid x' + b'\0' * 73 + struct.pack('<I', 0), 'STL_TRIANGLE_COUNT')
        self.check(b'solid' + self.GOOD[5:-1], 'STL_ASCII_UNSUPPORTED')
        self.check(b'solid' + self.GOOD[5:] + b'\0', 'STL_ASCII_UNSUPPORTED')
        # a binary file whose header merely starts with "solid" and whose length is exact is binary
        record = ic.convert_stl(b'solid binary header' + self.GOOD[19:])
        self.assertEqual(record['triangle_count'], 4)
        # other text is not mistaken for ASCII STL, but is not binary either
        self.check(b'facet normal 0 0 1\n', 'STL_SIZE')
        self.check(b'SOLID thing\n' + b'\0' * 200, 'STL_TRIANGLE_COUNT')

    def test_attribute_and_numbers(self):
        facet = (0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0)
        ic.convert_stl(raw_stl([facet]))
        for attribute in (1, 0xFFFF, 0x8000):
            with self.subTest(attribute=attribute):
                self.check(raw_stl([facet + (attribute,)]), 'STL_ATTRIBUTE_NONZERO')
        self.check(raw_stl([facet, facet + (7,)]), 'STL_ATTRIBUTE_NONZERO')
        for slot in range(12):
            for bad in (float('nan'), float('inf'), float('-inf')):
                values = list(facet)
                values[slot] = bad
                with self.subTest(slot=slot, bad=bad):
                    self.check(raw_stl([tuple(values)]), 'STL_NONFINITE')
        # raw NaN with a payload and signalling pattern
        data = bytearray(raw_stl([facet]))
        data[84 + 12:84 + 16] = struct.pack('<I', 0x7F800001)
        self.check(bytes(data), 'STL_NONFINITE')
        data[84 + 12:84 + 16] = struct.pack('<I', 0xFF800000)
        self.check(bytes(data), 'STL_NONFINITE')
        # nonzero attribute is reported before geometry problems
        self.check(raw_stl([facet[:6] + (float('nan'),) * 6 + (1,)]), 'STL_ATTRIBUTE_NONZERO')

    def test_vertex_limit_and_canonical_codes(self):
        n = ic.STL_MAX_TRIANGLES
        facets = [(0, 0, 1) + (3 * i, 0, 0) + (3 * i + 1, 0, 0) + (3 * i, 1, 0) for i in range(n)]
        facets = [(0, 0, 1, i * 0.001 + 0.0, 0, 0, i * 0.001 + 0.0005, 0, 0, i * 0.001, 0.0005, 0) for i in range(n)]
        # every facet has 3 private vertices: 60000 distinct vertices exceeds the 20000 bound
        self.check(raw_stl(facets), 'STL_VERTEX_LIMIT')
        facet = (0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0)
        self.check(raw_stl([facet, facet]), 'MESH_DUPLICATE_TRIANGLE')
        self.check(raw_stl([(0, 0, 1, 0, 0, 0, 1, 0, 0, 2, 0, 0)]), 'MESH_DEGENERATE_TRIANGLE')
        self.check(raw_stl([(0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0)]), 'MESH_RECORD_COUNTS')  # only 2 welded vertices
        self.check(raw_stl([(0, 0, 1, 0, 0, 0, 1e4, 0, 0, 0, 1, 0)]), 'MESH_COORDINATE_BOUNDS')
        self.check(raw_stl([(0, 0, 1, 0, 0, 0, 3e38, 0, 0, 0, 1, 0)]), 'MESH_COORDINATE_BOUNDS')
        raises(self, ic.InterchangeRejected, 'MESH_COORDINATE_BOUNDS', ic.convert_stl,
               raw_stl([(0, 0, 1, 0, 0, 0, 3e38, 0, 0, 0, 1, 0)]), unit='ft')

    def test_limit_of_20000_triangles_is_accepted(self):
        side = 100  # a 100 x 100 quad grid: 20000 triangles on 10201 shared vertices
        facets = []
        for y in range(side):
            for x in range(side):
                a, b, c, d = (x, y, 0), (x + 1, y, 0), (x + 1, y + 1, 0), (x, y + 1, 0)
                facets.append((0, 0, 1) + a + b + c)
                facets.append((0, 0, 1) + a + c + d)
        record = ic.convert_stl(raw_stl(facets))
        self.assertEqual((record['triangle_count'], record['vertex_count']), (20000, 10201))
        self.assertEqual(mc.verify_mesh(record), record)
        self.check(raw_stl(facets + [facets[0]]), 'STL_SIZE')

    def test_error_messages_never_echo_input(self):
        with self.assertRaises(ic.InterchangeRejected) as caught:
            ic.convert_stl(b'solid SECRETNAME\n' + b'x' * 30)
        self.assertNotIn('SECRET', str(caught.exception))


class InterchangeFuzzTests(unittest.TestCase):
    def run_fuzz(self, seeds, convert, mutate_extra, rng, rounds, kinds=None):
        accepted = rejected = 0
        codes = set()
        for n in range(rounds):
            data = bytearray(seeds[n % len(seeds)])
            for _ in range(rng.choice((1, 1, 2, 3, 5))):
                if not data:
                    break
                roll = rng.random()
                pos = rng.randrange(len(data))
                if roll < 0.45:
                    data[pos] ^= 1 << rng.randrange(8)
                elif roll < 0.58:
                    data[pos] = rng.randrange(256)
                elif roll < 0.68:
                    del data[pos:pos + rng.randrange(1, 10)]
                elif roll < 0.76:
                    data[pos:pos] = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 6)))
                elif roll < 0.82:
                    data = data[:pos]
                else:
                    mutate_extra(data, rng)
            raw = bytes(data)
            try:
                record = convert(raw)
            except ic.InterchangeRejected as error:
                rejected += 1
                codes.add(error.code)
                self.assertRegex(error.code, r'^[A-Z0-9_]+$')
                continue
            accepted += 1
            self.assertEqual(mc.verify_mesh(record), record)
            self.assertEqual(record, convert(raw))
            self.assertIs(record['execution_authorized'], False)
            self.assertIs(record['commercial_approved'], False)
            self.assertEqual(record['status'], 'CONVERTED_QUARANTINED')
        return accepted, rejected, codes

    def test_obj_seeded_mutations(self):
        def digits(data, rng):
            where = [i for i, b in enumerate(data) if 48 <= b <= 57]
            if where:
                data[rng.choice(where)] = 48 + rng.randrange(10)

        seeds = [obj_text(TETRA_P, TETRA_I), obj_text(CUBE_P, CUBE_I, CUBE_N, CUBE_UV),
                 obj_text(CUBE_P, None, CUBE_N, None, quads=CUBE_QUADS), obj_text(CUBE_P, None, None, CUBE_UV, quads=CUBE_QUADS),
                 obj_text(CUBE_P, CUBE_I).replace(b'\n', b'\r\n')]
        accepted, rejected, codes = self.run_fuzz(seeds, ic.convert_obj, digits, random.Random(777001), 3000)
        self.assertGreater(accepted, 30)
        self.assertGreater(rejected, 1500)
        self.assertGreater(len(codes), 10)

    def test_obj_line_level_mutations(self):
        rng = random.Random(777002)
        statements = ['mtllib a', 'v 1 2', 'vn 0 0 1', 'f 1 2', 'f 1 2 3 4 5', 'f -1 -2 -3', 'f 0 1 2', 'l 1 2', 'p 1',
                      'curv 0 1 1 2', 'o x', 'g a b', 's 1', 'usemtl x', '# c', 'foo', 'f 1/1 2/1 3/1', 'f 1//1 2//1 3//1',
                      'vt 0.5 0.5', 'v 0 0 0', 'f 4 4 4', 'csh x', 'v 1e999 0 0', 'f 1 2 3 4', 'f 9 9 9', 'f 1 2 3']
        base = obj_text(CUBE_P, CUBE_I).decode().split('\n')
        for n in range(1600):
            lines = list(base)
            for _ in range(rng.choice((1, 2, 3))):
                k = rng.randrange(len(lines) + 1)
                roll = rng.random()
                if roll < 0.5:
                    lines.insert(k, rng.choice(statements))
                elif roll < 0.8 and lines:
                    lines[min(k, len(lines) - 1)] = rng.choice(statements)
                elif lines:
                    del lines[min(k, len(lines) - 1)]
            raw = '\n'.join(lines).encode()
            try:
                record = ic.convert_obj(raw)
            except ic.InterchangeRejected as error:
                self.assertRegex(error.code, r'^[A-Z0-9_]+$')
            else:
                self.assertEqual(mc.verify_mesh(record), record)

    def test_stl_seeded_mutations(self):
        def floats(data, rng):
            if len(data) >= 134:
                k = 84 + 50 * rng.randrange((len(data) - 84) // 50) + 4 * rng.randrange(12)
                data[k:k + 4] = struct.pack('<f', rng.choice((0.0, 1.0, -1.0, 0.5, 1e30, 3.4e38, float('nan'), float('inf'))))
        seeds = [stl_bytes(TETRA_P, TETRA_I), stl_bytes(CUBE_P, CUBE_I), stl_bytes(CUBE_P, CUBE_I, header=b'solid cube'),
                 stl_bytes(TETRA_P, TETRA_I, normals=[(0, 0, 1)] * 4)]
        accepted, rejected, codes = self.run_fuzz(seeds, ic.convert_stl, floats, random.Random(777003), 3000)
        self.assertGreater(accepted, 30)
        self.assertGreater(rejected, 1500)
        self.assertGreater(len(codes), 5)

    def test_stl_header_count_mutations(self):
        rng = random.Random(777004)
        base = stl_bytes(CUBE_P, CUBE_I)
        for _ in range(1500):
            data = bytearray(base)
            data[80:84] = struct.pack('<I', rng.choice((0, 1, 11, 12, 13, 20000, 20001, 2 ** 31, 2 ** 32 - 1, rng.randrange(2 ** 32))))
            if rng.random() < 0.3:
                data[0:5] = b'solid'
            if rng.random() < 0.3:
                data += bytes(rng.randrange(256) for _ in range(rng.randrange(0, 60)))
            try:
                record = ic.convert_stl(bytes(data))
            except ic.InterchangeRejected as error:
                self.assertRegex(error.code, r'^STL_[A-Z_]+$|^MESH_[A-Z_]+$')
            else:
                self.assertEqual(mc.verify_mesh(record), record)


if __name__ == '__main__':
    unittest.main()
