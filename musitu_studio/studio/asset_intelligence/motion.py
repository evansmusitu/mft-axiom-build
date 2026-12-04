"""Bounded inspection of BVH motion-capture text into an inert, quarantined record.

Pure, deterministic and offline: no file or network I/O, no external reference,
no retargeting and no approval. The input is untrusted bytes. The output is
evidence only: it always carries ``execution_authorized: False`` and
``commercial_approved: False``.

Closed profile ``musitu.studio.bvh-profile.v1``: ASCII, at most 512 KiB, lines at
most 4096 bytes (space, tab, LF and CRLF are the only whitespace; blank lines are
skipped). ``HIERARCHY`` with exactly one ``ROOT``, nested ``JOINT`` blocks and
``End Site`` leaves; at most 128 joints and 32 levels (the root is level 1).
Each joint block is ``OFFSET`` then ``CHANNELS`` then children; a joint has
either one or more ``JOINT`` children or exactly one ``End Site``. Channels are
3 or 6 distinct names from X/Y/Z position and rotation. ``MOTION`` carries
``Frames:`` (1..2000, frames x channels <= 500000) and ``Frame Time:`` (1/240..1
second), then exactly that many frame lines of exactly the total channel count.
Nothing may follow. ``#`` has no meaning: any unknown keyword is rejected.

Identity: ``skeleton_sha256`` is SHA-256 over a typed little-endian layout of
the hierarchy (names, parent indices, offsets, channel layout, end sites), so it
is independent of the motion. ``motion_sha256`` is SHA-256 over a typed header
(frame count, channel count, frame time) and the frame values as little-endian
float64. Negative zero is normalized to zero; digests never depend on number
formatting.
"""
import hashlib
import math
import re
import struct

SCHEMA = 'musitu.studio.motion-inspection.v1'
PROFILE = 'musitu.studio.bvh-profile.v1'

MAX_BYTES = 512 * 1024
MAX_LINE_BYTES = 4096
MAX_JOINTS = 128
MAX_DEPTH = 32
MAX_NAME = 64
MAX_OFFSET = 1000.0
MAX_FRAMES = 2000
MAX_FRAME_VALUES = 500000
MAX_FRAME_VALUE = 100000.0
MIN_FRAME_TIME = 1 / 240
MAX_FRAME_TIME = 1.0
MAX_NUMBER_CHARS = 32

CHANNEL_NAMES = ('Xposition', 'Yposition', 'Zposition', 'Xrotation', 'Yrotation', 'Zrotation')

_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_.:-]{0,63}')
_NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?')
_UINT = re.compile(r'[0-9]{1,5}')
_BAD_BYTE = re.compile(rb'[^\t\n\r\x20-\x7e]')
_KEYWORDS = frozenset(('HIERARCHY', 'ROOT', 'JOINT', 'End', 'OFFSET', 'CHANNELS', 'MOTION', 'Frames:', 'Frame',
                       '{', '}'))
_SKELETON_MAGIC = b'MUSITU-SKELETON\x00'
_MOTION_MAGIC = b'MUSITU-MOTION\x00'
_LAYOUT_VERSION = 1


class MotionRejected(ValueError):
    """Fail-closed rejection with a stable reason code; never includes input bytes."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _require(ok, code):
    if not ok:
        raise MotionRejected(code)


def _number(token, code, range_code, limit):
    _require(len(token) <= MAX_NUMBER_CHARS and _NUMBER.fullmatch(token) is not None, code)
    value = float(token)
    _require(math.isfinite(value), code)
    _require(abs(value) <= limit, range_code)
    return value + 0.0  # -0.0 -> 0.0


def _lines(raw):
    """Validate the byte level, then return non-blank token lists."""
    _require(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES, 'MOTION_SIZE')
    bad = _BAD_BYTE.search(raw)
    if bad is not None:
        raise MotionRejected('MOTION_NOT_ASCII' if raw[bad.start()] >= 0x80 else 'MOTION_CONTROL_CHARACTER')
    out = []
    for line in raw.split(b'\n'):
        if line.endswith(b'\r'):          # the terminator is not part of the line: CRLF and LF files have the same limit
            line = line[:-1]
        _require(len(line) <= MAX_LINE_BYTES, 'MOTION_LINE_TOO_LONG')
        _require(b'\r' not in line, 'MOTION_CONTROL_CHARACTER')
        tokens = line.decode('ascii').split()
        if tokens:
            out.append(tokens)
    return out


def _channels(tokens):
    _require(len(tokens) >= 2 and _UINT.fullmatch(tokens[1]) is not None, 'MOTION_CHANNEL_COUNT')
    declared = int(tokens[1])
    _require(declared in (3, 6) and len(tokens) == 2 + declared, 'MOTION_CHANNEL_COUNT')
    names = tokens[2:]
    _require(all(n in CHANNEL_NAMES for n in names), 'MOTION_CHANNEL_NAME')
    _require(len(set(names)) == len(names), 'MOTION_CHANNEL_DUPLICATE')
    return list(names)


def _offset(tokens):
    _require(len(tokens) == 4, 'MOTION_SYNTAX')
    return [_number(t, 'MOTION_NUMBER', 'MOTION_OFFSET_RANGE', MAX_OFFSET) for t in tokens[1:]]


def _joint_name(tokens, names):
    _require(len(tokens) == 2, 'MOTION_SYNTAX')
    _require(_NAME.fullmatch(tokens[1]) is not None, 'MOTION_JOINT_NAME')
    _require(tokens[1] not in names, 'MOTION_DUPLICATE_JOINT')
    return tokens[1]


def _keyword(tokens):
    _require(tokens[0] in _KEYWORDS, 'MOTION_UNKNOWN_KEYWORD')
    return tokens[0]


def _hierarchy(lines):
    """Iterative parse of the HIERARCHY section; returns (joints, index of the next line)."""
    _require(lines[0] == ['HIERARCHY'], 'MOTION_HIERARCHY_MISSING')
    _require(len(lines) > 1, 'MOTION_UNTERMINATED')
    _require(_keyword(lines[1]) == 'ROOT', 'MOTION_ROOT_MISSING')
    joints = []
    names = set()
    stack = []  # open joint blocks: dicts with the joint index and block state
    pending = None  # joint header read, waiting for its '{'
    pending_end = False  # 'End Site' read, waiting for its '{'
    in_end = None  # state of an open End Site block
    i = 1
    while i < len(lines):
        tokens = lines[i]
        key = _keyword(tokens)
        if pending is not None or pending_end:
            _require(tokens == ['{'], 'MOTION_BLOCK_STRUCTURE')
            if pending_end:
                in_end = {'offset': None}
                pending_end = False
            else:
                stack.append(pending)
                pending = None
            i += 1
            continue
        if in_end is not None:
            if key == 'OFFSET':
                _require(in_end['offset'] is None, 'MOTION_BLOCK_STRUCTURE')
                in_end['offset'] = _offset(tokens)
            else:
                _require(tokens == ['}'] and in_end['offset'] is not None, 'MOTION_BLOCK_STRUCTURE')
                top = stack[-1]
                joints[top['index']]['end_site_offset'] = in_end['offset']
                top['end_site'] = True
                in_end = None
            i += 1
            continue
        if not stack:
            if joints:
                # The single root block is closed: only MOTION may follow.
                _require(key != 'ROOT', 'MOTION_MULTIPLE_ROOTS')
                _require(tokens == ['MOTION'], 'MOTION_SYNTAX')
                return joints, i
            _require(key == 'ROOT', 'MOTION_ROOT_MISSING')
            parent = None
        else:
            top = stack[-1]
            if key == 'OFFSET':
                _require(top['offset'] is False and not top['channels'] and not top['children'] and not top['end_site'],
                         'MOTION_BLOCK_STRUCTURE')
                joints[top['index']]['offset'] = _offset(tokens)
                top['offset'] = True
                i += 1
                continue
            if key == 'CHANNELS':
                _require(top['offset'] and not top['channels'] and not top['children'] and not top['end_site'],
                         'MOTION_BLOCK_STRUCTURE')
                joints[top['index']]['channels'] = _channels(tokens)
                top['channels'] = True
                i += 1
                continue
            if key == '}':
                _require(tokens == ['}'] and top['channels'] and (top['children'] or top['end_site']),
                         'MOTION_BLOCK_STRUCTURE')
                stack.pop()
                i += 1
                continue
            if key == 'End':
                _require(tokens == ['End', 'Site'], 'MOTION_SYNTAX')
                _require(top['channels'] and not top['children'] and not top['end_site'], 'MOTION_BLOCK_STRUCTURE')
                pending_end = True
                i += 1
                continue
            _require(key != 'ROOT', 'MOTION_MULTIPLE_ROOTS')
            _require(key != 'MOTION', 'MOTION_BLOCK_STRUCTURE')  # a block was never closed
            _require(key == 'JOINT', 'MOTION_SYNTAX')
            _require(top['channels'] and not top['end_site'], 'MOTION_BLOCK_STRUCTURE')
            parent = top['index']
        # ROOT or JOINT header
        _require(len(joints) < MAX_JOINTS, 'MOTION_JOINT_LIMIT')
        _require(len(stack) < MAX_DEPTH, 'MOTION_DEPTH_LIMIT')
        name = _joint_name(tokens, names)
        names.add(name)
        if parent is not None:
            stack[-1]['children'] += 1
        joints.append({'name': name, 'parent_index': parent, 'offset': None, 'channels': None,
                       'end_site_offset': None})
        pending = {'index': len(joints) - 1, 'offset': False, 'channels': False, 'children': 0, 'end_site': False}
        i += 1
    raise MotionRejected('MOTION_UNTERMINATED')


def _typed_skeleton(joints):
    parts = [_SKELETON_MAGIC, struct.pack('<II', _LAYOUT_VERSION, len(joints))]
    for joint in joints:
        name = joint['name'].encode('ascii')
        parent = -1 if joint['parent_index'] is None else joint['parent_index']
        parts.append(struct.pack('<H', len(name)) + name + struct.pack('<i', parent))
        parts.append(struct.pack('<3d', *joint['offset']))
        parts.append(struct.pack('<B%dB' % len(joint['channels']), len(joint['channels']),
                                 *[CHANNEL_NAMES.index(c) for c in joint['channels']]))
        end = joint['end_site_offset']
        parts.append(b'\x00' if end is None else b'\x01' + struct.pack('<3d', *end))
    return b''.join(parts)


def _frames(lines, start, total):
    _require(start + 2 <= len(lines), 'MOTION_FRAMES_HEADER')
    head = lines[start + 1]
    _require(len(head) == 2 and head[0] == 'Frames:' and _UINT.fullmatch(head[1]) is not None, 'MOTION_FRAMES_HEADER')
    count = int(head[1])
    _require(1 <= count <= MAX_FRAMES, 'MOTION_FRAME_COUNT_RANGE')
    _require(count * total <= MAX_FRAME_VALUES, 'MOTION_FRAME_DATA_LIMIT')
    _require(start + 2 < len(lines), 'MOTION_FRAME_TIME')
    timing = lines[start + 2]
    _require(len(timing) == 3 and timing[:2] == ['Frame', 'Time:'], 'MOTION_FRAME_TIME')
    frame_time = _number(timing[2], 'MOTION_FRAME_TIME', 'MOTION_FRAME_TIME', 1e300)
    _require(MIN_FRAME_TIME <= frame_time <= MAX_FRAME_TIME, 'MOTION_FRAME_TIME')
    rows = lines[start + 3:]
    _require(len(rows) >= count, 'MOTION_FRAME_COUNT')
    _require(len(rows) == count, 'MOTION_TRAILING_DATA')
    values = []
    for row in rows:
        _require(len(row) == total, 'MOTION_FRAME_WIDTH')
        values.extend(_number(t, 'MOTION_FRAME_VALUE', 'MOTION_FRAME_VALUE_RANGE', MAX_FRAME_VALUE) for t in row)
    return count, frame_time, values


def inspect_bvh(raw):
    """Inspect untrusted BVH bytes into a quarantined record or raise MotionRejected."""
    lines = _lines(raw)
    _require(bool(lines), 'MOTION_HIERARCHY_MISSING')
    joints, start = _hierarchy(lines)
    total = sum(len(j['channels']) for j in joints)
    count, frame_time, values = _frames(lines, start, total)

    out_joints = []
    column = 0
    root_columns = {}
    for index, joint in enumerate(joints):
        parent = joint['parent_index']
        if index == 0:
            for slot, channel in enumerate(joint['channels']):
                if channel.endswith('position'):
                    root_columns[channel[0]] = column + slot
        column += len(joint['channels'])
        out_joints.append({
            'name': joint['name'], 'parent': None if parent is None else joints[parent]['name'],
            'offset': list(joint['offset']), 'channels': list(joint['channels']),
            'end_site_offset': None if joint['end_site_offset'] is None else list(joint['end_site_offset']),
        })
    bounds = None
    if root_columns:
        bounds = {}
        for axis in 'XYZ':
            if axis in root_columns:
                series = values[root_columns[axis]::total]
                bounds[axis] = {'min': min(series), 'max': max(series)}
    packed = struct.pack('<%dd' % len(values), *values)
    motion_buffer = (_MOTION_MAGIC + struct.pack('<IIId', _LAYOUT_VERSION, count, total, frame_time) + packed)
    depth = {}
    deepest = 0
    for joint in joints:
        parent = joint['parent_index']
        depth[joint['name']] = 1 if parent is None else depth[joints[parent]['name']] + 1
        deepest = max(deepest, depth[joint['name']])
    return {
        'schema': SCHEMA, 'profile': PROFILE, 'source_sha256': hashlib.sha256(raw).hexdigest(),
        'joints': out_joints, 'joint_count': len(joints), 'max_depth': deepest, 'total_channels': total,
        'frame_count': count, 'frame_time_s': frame_time, 'duration_s': count * frame_time,
        'root_translation_bounds': bounds,
        'skeleton_sha256': hashlib.sha256(_typed_skeleton(joints)).hexdigest(),
        'motion_sha256': hashlib.sha256(motion_buffer).hexdigest(),
        'status': 'INSPECTED_QUARANTINED', 'retargeting': 'NOT_IMPLEMENTED',
        'execution_authorized': False, 'commercial_approved': False,
    }
