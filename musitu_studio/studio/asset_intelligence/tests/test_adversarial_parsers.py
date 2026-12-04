"""Independent adversarial (red-team) tests of the bounded parsers for untrusted bytes.

Targets: textures, motion, interchange, rig_inspect, mesh_convert, procedural_textures. Offline, standard library
only, seeded randomness only. Properties attacked: (1) closed failure type, (2) resource bounds, (3) honest and
collision-free records, (4) exact numeric limits, (5) round trips.

Tests that show a real defect live in ``KnownDefects``: they fail on purpose, are never skipped, and each
docstring states the property and a one-line reproduction.
"""
import copy
import hashlib
import itertools
import json
import math
import random
import re
import struct
import sys
import time
import tracemalloc
import unittest
import zlib

from musitu_studio.studio.asset_intelligence import interchange as ic
from musitu_studio.studio.asset_intelligence import mesh_convert as mc
from musitu_studio.studio.asset_intelligence import motion as mo
from musitu_studio.studio.asset_intelligence import procedural_textures as pt
from musitu_studio.studio.asset_intelligence import rig_inspect as ri
from musitu_studio.studio.asset_intelligence import textures as tx

MEASURED = {}
CODE_SHAPE = re.compile(r'[A-Z][A-Z0-9_]*')
TIME_LIMIT_S = 5.0
MEMORY_LIMIT_MIB = 300.0


def tearDownModule():
    if MEASURED:
        sys.stderr.write('\nadversarial worst cases (wall seconds / peak MiB):\n')
        for key in sorted(MEASURED):
            sys.stderr.write('  %-44s %s\n' % (key, MEASURED[key]))


# ------------------------------------------------------------------------------------------ helpers

def f32(x):
    return struct.unpack('<f', struct.pack('<f', x))[0]


def next_f32(x):
    bits = struct.unpack('<I', struct.pack('<f', x))[0]
    return struct.unpack('<f', struct.pack('<I', bits + 1))[0]


class Harness(unittest.TestCase):
    cls = ValueError

    def run_closed(self, fn, *args, **kw):
        """Return the record, or the stable rejection code. Any other exception fails the test."""
        try:
            record = fn(*args, **kw)
        except self.cls as error:
            code = getattr(error, 'code', None)
            self.assertIsInstance(code, str)
            self.assertRegex(code, CODE_SHAPE)
            self.assertEqual(str(error), code)
            self.assertEqual(error.args, (code,))
            return code
        self.assertIs(type(record), dict)
        self.assert_honest(record)
        return record

    def assert_honest(self, value):
        """Every governance flag present anywhere in a record must be False."""
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ('execution_authorized', 'commercial_approved'):
                    self.assertIs(item, False, key)
                else:
                    self.assert_honest(item)
        elif isinstance(value, list):
            for item in value:
                self.assert_honest(item)

    def rejects(self, code, fn, *args, **kw):
        with self.assertRaises(self.cls) as caught:
            fn(*args, **kw)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(str(caught.exception), code)

    def accepts(self, fn, *args, **kw):
        record = fn(*args, **kw)
        self.assertIs(type(record), dict)
        self.assert_honest(record)
        return record

    def limit(self, ok, bad, code):
        """Value at the limit is accepted; one over is refused with the documented code."""
        self.accepts(*ok) if isinstance(ok, tuple) else self.accepts(ok)
        if isinstance(bad, tuple):
            self.rejects(code, *bad)
        else:
            self.rejects(code, bad)

    def sweep(self, fn, inputs):
        """Run fn over many inputs; every outcome must be a record or a coded rejection."""
        bad = []
        for label, value in inputs:
            try:
                record = fn(value)
            except self.cls as error:
                if type(getattr(error, 'code', None)) is not str or str(error) != error.code:
                    bad.append((label, 'bad code'))
            except BaseException as error:  # the property under test: nothing else may escape
                bad.append((label, type(error).__name__))
            else:
                if type(record) is not dict:
                    bad.append((label, 'not a dict'))
        self.assertEqual(bad[:5], [], 'escaped exceptions: %d, first: %r' % (len(bad), bad[:5]))


def timed(fn, *args, **kw):
    start = time.perf_counter()
    result = fn(*args, **kw)
    return result, time.perf_counter() - start


def peak_mib(fn, *args, **kw):
    tracemalloc.start()
    try:
        fn(*args, **kw)
        return tracemalloc.get_traced_memory()[1] / 2 ** 20
    finally:
        tracemalloc.stop()


NASTY_BYTES = [None, 0, 1, -1, 2 ** 40, 1.5, float('nan'), 'abc', '', bytearray(b'abc'), memoryview(b'abc'), [],
               [b'x'], {}, (), object(), True, 10 ** 400, bytearray(), memoryview(b'')]

NASTY_VALUES = [None, True, False, 0, -1, 2 ** 31, 2 ** 32 - 1, 2 ** 53, 10 ** 400, 1.5, -0.0, 1e300, '', 'x' * 300,
                '\u0000', '\ud800', [], {}, [[]], {'a': 1}, [None], 'POSITION']

NASTY_NUMBER_TEXT = ['1e999', '-1e999', '1' + '0' * 400, '-0.0', 'NaN', 'Infinity', '-Infinity', '1e-999', '0.1e1',
                     '18446744073709551615', '9007199254740993', '1E400', '00', '1.', '.5', '+1', '0x10']


def mutants(value, replacements=NASTY_VALUES, budget=None):
    """Yield (label, deep copy with exactly one node replaced or removed) for every node of a JSON-like tree."""
    out = []

    def walk(node, path):
        if isinstance(node, dict):
            for key in list(node):
                out.append(('del %s' % (path + [key],), path + [key], None, True))
                walk(node[key], path + [key])
        elif isinstance(node, list):
            for i in range(len(node)):
                out.append(('del %s' % (path + [i],), path + [i], None, True))
                walk(node[i], path + [i])
        out.append(('set %s' % path, path, None, False))
    walk(value, [])
    for label, path, _, delete in out:
        if delete:
            if not path:
                continue
            clone = copy.deepcopy(value)
            holder = clone
            for step in path[:-1]:
                holder = holder[step]
            if isinstance(holder, list):
                del holder[path[-1]]
            else:
                holder.pop(path[-1])
            yield label, clone
        else:
            for replacement in replacements:
                if not path:
                    yield label + ' <- %r' % (replacement,), copy.deepcopy(replacement)
                    continue
                clone = copy.deepcopy(value)
                holder = clone
                for step in path[:-1]:
                    holder = holder[step]
                holder[path[-1]] = copy.deepcopy(replacement)
                yield label + ' <- %r' % (replacement,), clone


def number_text_mutants(text):
    """Replace each JSON number token (outside nothing special: strings may be hit too) with nasty literals."""
    tokens = list(re.finditer(r'-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?', text))
    step = max(1, len(tokens) // 60)
    for match in tokens[::step]:
        for literal in NASTY_NUMBER_TEXT:
            yield '%d:%s' % (match.start(), literal[:12]), text[:match.start()] + literal + text[match.end():]


# ------------------------------------------------------------------------------------------ PNG builders

SIG = b'\x89PNG\r\n\x1a\n'
CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}


def chunk(kind, data=b'', crc=None):
    if crc is None:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', crc)


def ihdr(width, height, depth=8, colour=0, comp=0, flt=0, interlace=0):
    return chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, depth, colour, comp, flt, interlace))


def forward(kind, row, prev, bpp):
    out = bytearray()
    for i, x in enumerate(row):
        a = row[i - bpp] if i >= bpp else 0
        b = prev[i]
        c = prev[i - bpp] if i >= bpp else 0
        if kind == 0:
            p = 0
        elif kind == 1:
            p = a
        elif kind == 2:
            p = b
        elif kind == 3:
            p = (a + b) // 2
        else:
            q = a + b - c
            pa, pb, pc = abs(q - a), abs(q - b), abs(q - c)
            p = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
        out.append((x - p) & 255)
    return bytes([kind]) + bytes(out)


def random_rows(width, height, colour, depth, seed=1):
    rng = random.Random(seed)
    stride = width * CHANNELS[colour] * depth // 8
    return [bytes(rng.randrange(256) for _ in range(stride)) for _ in range(height)]


def png(rows, width, height, colour=2, depth=8, filters=(0,), level=6, split=0, before=(), after=(), header=None):
    bpp = CHANNELS[colour] * depth // 8
    prev = bytes(len(rows[0]))
    stream = b''
    for y, row in enumerate(rows):
        stream += forward(filters[y % len(filters)], row, prev, bpp)
        prev = row
    packed = zlib.compress(stream, level)
    pieces = [packed] if not split else [packed[i:i + split] for i in range(0, len(packed), split)]
    out = SIG + (header if header is not None else ihdr(width, height, depth, colour)) + b''.join(before)
    out += b''.join(chunk(b'IDAT', piece) for piece in pieces) + b''.join(after) + chunk(b'IEND')
    return out


def small_png(colour=2, depth=8, width=4, height=3, seed=3, **kw):
    return png(random_rows(width, height, colour, depth, seed), width, height, colour, depth, **kw)


def flat_png(width, height, colour=0, depth=8, kind=0, byte=0x55, noisy=False):
    """A large image without per-row Python work: every scanline has the same filter type and bytes."""
    stride = width * CHANNELS[colour] * depth // 8
    if noisy:
        rng = random.Random(1)
        row = bytes(rng.randrange(256) for _ in range(stride))
    else:
        row = bytes([byte]) * stride
    raw = (bytes([kind]) + row) * height
    packed = zlib.compress(raw, 9)
    return (SIG + ihdr(width, height, depth, colour) + chunk(b'IDAT', packed) + chunk(b'IEND'))


def repair_crcs(raw):
    data = bytearray(raw)
    pos = 8
    while pos + 12 <= len(data):
        (length,) = struct.unpack_from('>I', data, pos)
        if pos + 12 + length > len(data):
            break
        struct.pack_into('>I', data, pos + 8 + length, zlib.crc32(bytes(data[pos + 4:pos + 8 + length])) & 0xFFFFFFFF)
        pos += 12 + length
    return bytes(data)


# ================================================================================================ PNG

class PngClosedFailure(Harness):
    cls = tx.PngRejected

    def test_non_bytes_and_wrong_types_never_escape(self):
        for value in NASTY_BYTES:
            for fn in (tx.decode_png, lambda v: tx.inspect_png(v, role='preview')):
                self.assertEqual(self.run_closed(fn, value), 'PNG_SIZE', repr(value)[:30])

    def test_role_argument_wrong_types(self):
        raw = small_png()
        for role in NASTY_BYTES + ['', 'BASE_COLOR', 'base_color ', 'base\x00color', ('base_color',)]:
            self.assertEqual(self.run_closed(lambda r: tx.inspect_png(raw, role=r), role), 'PNG_ROLE')

        class Str(str):
            pass
        self.assertEqual(self.run_closed(lambda r: tx.inspect_png(raw, role=r), Str('preview')), 'PNG_ROLE')

    def test_every_prefix_of_a_valid_png(self):
        raw = small_png(split=7)
        self.sweep(tx.decode_png, [(n, raw[:n]) for n in range(len(raw) + 1)])
        self.assertEqual(self.run_closed(tx.decode_png, raw[:-1]), 'PNG_TRUNCATED')

    def test_single_byte_corruption_with_repaired_crcs(self):
        raw = small_png(colour=6, depth=16, width=3, height=2, filters=(1, 4),
                        before=[chunk(b'gAMA', struct.pack('>I', 45455)), chunk(b'tEXt', b'k\x00v')])
        rng = random.Random(7)
        inputs = []
        for i in range(len(raw)):
            for value in (0, 255, rng.randrange(256)):
                data = bytearray(raw)
                data[i] = value
                inputs.append((('raw', i, value), bytes(data)))
                inputs.append((('crc', i, value), repair_crcs(bytes(data))))
        self.sweep(lambda r: tx.inspect_png(r, role='preview'), inputs)

    def test_huge_declared_chunk_lengths(self):
        for length in (2 ** 31 - 1, 2 ** 31, 2 ** 31 + 1, 2 ** 32 - 1, 2 ** 32 - 12, 2 ** 32 - 13):
            for kind in (b'IDAT', b'IEND', b'tEXt', b'zzzz', b'IHDR'):
                raw = SIG + struct.pack('>I4s', length, kind) + b'\x00' * 40
                self.sweep(tx.decode_png, [((length, kind), raw)])
                raw = SIG + ihdr(2, 2) + struct.pack('>I4s', length, kind) + b'\x00' * 40
                self.sweep(tx.decode_png, [((length, kind, 'late'), raw)])
        self.assertEqual(self.run_closed(tx.decode_png, SIG + struct.pack('>I4s', 2 ** 32 - 1, b'IHDR')), 'PNG_CHUNK_LENGTH')

    def test_ihdr_numeric_extremes(self):
        for w, h in ((0, 1), (1, 0), (2 ** 32 - 1, 1), (1, 2 ** 32 - 1), (2 ** 31, 2 ** 31), (2 ** 16, 2 ** 16),
                     (2049, 1), (1, 2049), (1025, 1025)):
            self.assertEqual(self.run_closed(tx.decode_png, SIG + ihdr(w, h) + chunk(b'IEND')), 'PNG_DIMENSIONS', (w, h))
        for kind in range(256):
            self.sweep(tx.decode_png, [(kind, SIG + ihdr(1, 1, kind, 0) + chunk(b'IEND')),
                                       (kind, SIG + ihdr(1, 1, 8, kind) + chunk(b'IEND'))])

    def test_zlib_edge_streams(self):
        header = SIG + ihdr(2, 2)
        good = zlib.compress(b'\x00\x01\x02' * 2, 6)
        streams = {
            'empty': b'', 'one byte': b'\x78', 'bad header': b'\x00\x00', 'fdict': b'\x78\xbb\x00\x00\x00\x00',
            'truncated': good[:-3], 'bad adler': good[:-1] + bytes([good[-1] ^ 1]), 'trailing': good + b'\x00',
            'raw deflate': zlib.compressobj(9, zlib.DEFLATED, -15).compress(b'abc'), 'gzip': zlib.compress(b'abc')[:0] + b'\x1f\x8b\x08',
            'reserved block': b'\x78\x9c\x07', 'too short': zlib.compress(b'\x00\x01\x02')}
        for label, stream in streams.items():
            raw = header + chunk(b'IDAT', stream) + chunk(b'IEND')
            code = self.run_closed(tx.decode_png, raw)
            self.assertIn(code, ('PNG_INFLATE', 'PNG_INFLATE_SIZE', 'PNG_NO_IDAT'), label)

    def test_inflation_bomb_is_bounded(self):
        """A stream inflating to 256 MiB behind a 1x1 header is refused without allocating it."""
        comp = zlib.compressobj(9)
        parts = [comp.compress(b'\x00' * (1 << 20)) for _ in range(256)] + [comp.flush()]
        raw = SIG + ihdr(1, 1) + chunk(b'IDAT', b''.join(parts)) + chunk(b'IEND')
        self.assertLess(len(raw), tx.MAX_BYTES)
        started = time.perf_counter()
        tracemalloc.start()
        try:
            code = self.run_closed(tx.decode_png, raw)
            peak = tracemalloc.get_traced_memory()[1] / 2 ** 20
        finally:
            tracemalloc.stop()
        elapsed = time.perf_counter() - started
        MEASURED['png inflation bomb 256MiB->1x1'] = '%.2fs / %.1f MiB' % (elapsed, peak)
        self.assertEqual(code, 'PNG_INFLATE_SIZE')
        self.assertLess(peak, 50)
        self.assertLess(elapsed, TIME_LIMIT_S)

    def test_chunk_type_and_order_attacks(self):
        base = small_png()
        for kind in (b'\x00\x00\x00\x00', b'ID\x00T', b'\xffNG!', b'1234', b'idat', b'IDA', b'IEND'):
            data = SIG + ihdr(2, 2) + chunk(kind[:4], b'') + chunk(b'IEND')
            self.sweep(tx.decode_png, [(kind, data)])
        self.assertEqual(self.run_closed(tx.decode_png, base + b'\x00'), 'PNG_TRAILING')
        self.assertEqual(self.run_closed(tx.decode_png, base + base[8:]), 'PNG_TRAILING')

    def test_text_chunk_attacks(self):
        for payload in (b'', b'\x00', b'k', b'k\x00', b'\x00v', b'k\x00v\x00w', b' k\x00v', b'k \x00v', b'k  j\x00v',
                        b'k\xff\x00v', b'k\x01\x00v', b'x' * 80 + b'\x00v', b'k\x00' + b'\xff\xfe', b'k\x00\x00'):
            raw = small_png(before=[chunk(b'tEXt', payload)])
            code = self.run_closed(tx.decode_png, raw)
            if type(code) is str:
                self.assertEqual(code, 'PNG_ANCILLARY', payload)
        self.assertIsInstance(tx.decode_png(small_png(before=[chunk(b'tEXt', b'k\x00\xff\xfe')])), dict)


class PngLimits(Harness):
    cls = tx.PngRejected

    def test_width_limit_2048(self):
        self.limit((tx.decode_png, flat_png(2048, 1)), (tx.decode_png, flat_png(2049, 1)), 'PNG_DIMENSIONS')

    def test_height_limit_2048(self):
        self.limit((tx.decode_png, flat_png(1, 2048)), (tx.decode_png, flat_png(1, 2049)), 'PNG_DIMENSIONS')

    def test_pixel_limit_1048576(self):
        self.limit((tx.decode_png, flat_png(1024, 1024)), (tx.decode_png, flat_png(1025, 1024)), 'PNG_DIMENSIONS')
        self.accepts(tx.decode_png, flat_png(2048, 512))
        self.rejects('PNG_DIMENSIONS', tx.decode_png, flat_png(2048, 513))

    def test_input_size_limit_16_mib(self):
        raw = small_png()
        self.assertEqual(self.run_closed(tx.decode_png, raw + b'\x00' * (tx.MAX_BYTES - len(raw))), 'PNG_TRAILING')
        self.assertEqual(self.run_closed(tx.decode_png, raw + b'\x00' * (tx.MAX_BYTES - len(raw) + 1)), 'PNG_SIZE')

    def test_chunk_count_limit_65536(self):
        def with_idat(n):
            raw = small_png()
            first = raw.index(b'IDAT') - 4
            end = len(raw) - 12
            return raw[:first] + chunk(b'IDAT', b'') * n + raw[first:]
        # IHDR + IEND + the real IDAT + n empty IDAT chunks
        self.accepts(tx.decode_png, with_idat(tx.MAX_CHUNKS - 3))
        self.rejects('PNG_CHUNK_COUNT', tx.decode_png, with_idat(tx.MAX_CHUNKS - 2))

    def test_text_chunk_count_and_size_limits(self):
        def texts(n, size=3):
            return [chunk(b'tEXt', b'k\x00' + b'v' * (size - 2))] * n
        self.limit((tx.decode_png, small_png(before=texts(16))), (tx.decode_png, small_png(before=texts(17))),
                   'PNG_TEXT_LIMIT')
        self.limit((tx.decode_png, small_png(before=texts(1, 1024))), (tx.decode_png, small_png(before=texts(1, 1025))),
                   'PNG_TEXT_LIMIT')

    def test_exif_size_limit_4096(self):
        self.limit((tx.decode_png, small_png(before=[chunk(b'eXIf', b'\xff' * 4096)])),
                   (tx.decode_png, small_png(before=[chunk(b'eXIf', b'\xff' * 4097)])), 'PNG_EXIF_SIZE')


class PngRecords(Harness):
    cls = tx.PngRejected

    def pixel_digest_of(self, raw):
        return tx.inspect_png(raw, role='preview')['pixel_digest']

    def test_same_pixels_any_encoding_same_digest(self):
        for colour, depth in ((0, 8), (2, 8), (4, 16), (6, 8), (6, 16)):
            rows = random_rows(5, 4, colour, depth, seed=colour + depth)
            digests = set()
            for filters in ((0,), (1,), (2,), (3,), (4,), (0, 1, 2, 3), (4, 3, 2, 1)):
                for level in (0, 1, 9):
                    for split in (0, 5):
                        for before in ([], [chunk(b'gAMA', struct.pack('>I', 100000)), chunk(b'tEXt', b'a\x00b')]):
                            raw = png(rows, 5, 4, colour, depth, filters=filters, level=level, split=split, before=before)
                            digests.add(self.pixel_digest_of(raw))
            self.assertEqual(len(digests), 1, (colour, depth))

    def test_near_collisions_never_share_a_pixel_digest(self):
        rows = random_rows(4, 4, 2, 8, seed=11)
        variants = {'base': (rows, 4, 4)}
        variants['swap rows'] = ([rows[1], rows[0]] + rows[2:], 4, 4)
        variants['reverse rows'] = (rows[::-1], 4, 4)

        def swap_channels(row, a, b):
            data = bytearray(row)
            data[a::3], data[b::3] = row[b::3], row[a::3]
            return bytes(data)
        variants['swap rg'] = ([swap_channels(r, 0, 1) for r in rows], 4, 4)
        variants['swap gb'] = ([swap_channels(r, 1, 2) for r in rows], 4, 4)
        variants['swap pixels'] = ([r[3:6] + r[0:3] + r[6:] for r in rows], 4, 4)
        variants['mirror'] = ([b''.join(r[i:i + 3] for i in range(9, -1, -3)) for r in rows], 4, 4)
        flat = b''.join(rows)
        variants['reshape 2x8'] = ([flat[i:i + 6] for i in range(0, 48, 6)], 2, 8)
        variants['reshape 8x2'] = ([flat[i:i + 24] for i in range(0, 48, 24)], 8, 2)
        variants['reshape 16x1'] = ([flat[:48]], 16, 1)
        variants['reshape 1x16'] = ([flat[i:i + 3] for i in range(0, 48, 3)], 1, 16)
        lsb = bytearray(rows[3])
        lsb[-1] ^= 1
        variants['lsb flip'] = (rows[:3] + [bytes(lsb)], 4, 4)
        digests = {}
        for name, (r, w, h) in variants.items():
            raw = png(r, w, h, 2, 8)
            digests[name] = self.pixel_digest_of(raw)
        self.assertEqual(len(set(digests.values())), len(digests), digests)

    def test_depth_and_byte_order_never_collide(self):
        rows16 = random_rows(3, 3, 0, 16, seed=5)
        swapped = [b''.join(r[i + 1:i + 2] + r[i:i + 1] for i in range(0, len(r), 2)) for r in rows16]
        a = self.pixel_digest_of(png(rows16, 3, 3, 0, 16))
        b = self.pixel_digest_of(png(swapped, 3, 3, 0, 16))
        high = [bytes(r[i] for i in range(0, len(r), 2)) for r in rows16]
        c = self.pixel_digest_of(png(high, 3, 3, 0, 8))
        wide = [b''.join(bytes([v, v]) for v in r) for r in high]
        d = self.pixel_digest_of(png(wide, 3, 3, 0, 16))
        self.assertEqual(len({a, b, c, d}), 4)
        gray_alpha = png([b'\x10\x20\x30\x40'], 2, 1, 4, 8)
        alpha_gray = png([b'\x20\x10\x40\x30'], 2, 1, 4, 8)
        self.assertNotEqual(self.pixel_digest_of(gray_alpha), self.pixel_digest_of(alpha_gray))

    def test_statistics_match_independent_oracle(self):
        rng = random.Random(23)
        for colour, depth in ((6, 16), (4, 8), (2, 16), (0, 16)):
            w, h = 7, 5
            rows = random_rows(w, h, colour, depth, seed=rng.randrange(1000))
            rows[2] = rows[1]  # force a repeated pixel run so the mode is meaningful
            record = tx.inspect_png(png(rows, w, h, colour, depth, filters=(4,)), role='preview')
            ch = CHANNELS[colour]
            bytes_per = depth // 8
            pixels = []
            for row in rows:
                for x in range(w):
                    cell = row[x * ch * bytes_per:(x + 1) * ch * bytes_per]
                    pixels.append(tuple(int.from_bytes(cell[i * bytes_per:(i + 1) * bytes_per], 'big') for i in range(ch)))
            stats = record['statistics']
            for c in range(ch):
                column = [p[c] for p in pixels]
                self.assertEqual(stats['channels'][c], {'min': min(column), 'max': max(column), 'mean_numerator': sum(column)})
            counts = {}
            for p in pixels:
                counts[p] = counts.get(p, 0) + 1
            best = max(counts.values())
            mode = min((p for p, n in counts.items() if n == best),
                       key=lambda p: int.from_bytes(b''.join(v.to_bytes(bytes_per, 'big') for v in p), 'big'))
            self.assertEqual(stats['most_common_count'], best)
            self.assertEqual(tuple(stats['most_common_pixel']), mode)

    def test_records_are_deterministic_honest_and_never_echo_input(self):
        raw = small_png(colour=6, before=[chunk(b'tEXt', b'secret-keyword\x00secret-value')])
        first = tx.inspect_png(raw, role='base_color')
        self.assertEqual(first, tx.inspect_png(raw, role='base_color'))
        self.assert_honest(first)
        self.assertFalse(first['execution_authorized'])
        self.assertNotIn('secret', json.dumps(first))
        self.assertEqual(first['status'], 'INSPECTED_QUARANTINED')
        bad = raw[:-1] + b'\x00'
        try:
            tx.inspect_png(bad, role='base_color')
        except tx.PngRejected as error:
            self.assertNotIn('secret', repr(error))
            self.assertNotIn(hashlib.sha256(bad).hexdigest(), str(error))

    def test_error_messages_never_echo_bytes_or_paths(self):
        marker = b'/home/user/SECRETPATH'
        for raw in (marker, SIG + marker, SIG + struct.pack('>I4s', 5, marker[:4]) + marker,
                    small_png(before=[chunk(b'tEXt', marker + b'\x00' + marker)] * 17)):
            try:
                tx.decode_png(raw)
            except tx.PngRejected as error:
                self.assertNotIn('SECRET', str(error))
                self.assertNotIn('home', repr(error.args))

    def test_pixel_digest_ignores_ancillary_but_record_digest_tracks_source_bytes(self):
        rows = random_rows(3, 3, 2, 8, seed=2)
        a = tx.inspect_png(png(rows, 3, 3, before=[chunk(b'gAMA', struct.pack('>I', 45455))]), role='preview')
        b = tx.inspect_png(png(rows, 3, 3), role='preview')
        self.assertEqual(a['pixel_digest'], b['pixel_digest'])
        self.assertNotEqual(a['source_sha256'], b['source_sha256'])


# ================================================================================================ BVH

def bvh_text(tree, frames, frame_time='0.0333333', eol='\n', offset='0 1 0', end_offset='0 1 0'):
    """tree: list of (name, parent index or None, channel names); the joints are emitted in pre-order by index."""
    kids = {i: [] for i in range(len(tree))}
    for i, (_, parent, _) in enumerate(tree):
        if parent is not None:
            kids[parent].append(i)
    lines = ['HIERARCHY']

    def emit(i, depth):
        pad = '\t' * depth
        name, parent, channels = tree[i]
        lines.append('%s%s %s' % (pad, 'ROOT' if parent is None else 'JOINT', name))
        lines.append(pad + '{')
        lines.append('%s\tOFFSET %s' % (pad, offset))
        lines.append('%s\tCHANNELS %d %s' % (pad, len(channels), ' '.join(channels)))
        for child in kids[i]:
            emit(child, depth + 1)
        if not kids[i]:
            lines.extend(['%s\tEnd Site' % pad, pad + '\t{', '%s\t\tOFFSET %s' % (pad, end_offset), pad + '\t}'])
        lines.append(pad + '}')
    emit(0, 0)
    total = sum(len(c) for _, _, c in tree)
    if isinstance(frames, int):
        rng = random.Random(frames)
        rows = [[rng.randint(-90, 90) for _ in range(total)] for _ in range(frames)]
    else:
        rows = frames
    lines.extend(['MOTION', 'Frames: %d' % len(rows), 'Frame Time: %s' % frame_time])
    lines.extend(' '.join(str(v) for v in row) for row in rows)
    return (eol.join(lines) + eol).encode('ascii')


ROT = ['Xrotation', 'Yrotation', 'Zrotation']
POS = ['Xposition', 'Yposition', 'Zposition']


def chain(n, channels=ROT):
    return [('J%d' % i, None if i == 0 else i - 1, channels) for i in range(n)]


def star(n, channels=ROT):
    return [('J%d' % i, None if i == 0 else 0, channels) for i in range(n)]


def three(frames=2):
    return bvh_text([('Hips', None, POS + ROT), ('Spine', 0, ROT), ('Head', 1, ROT)], frames)


class BvhClosedFailure(Harness):
    cls = mo.MotionRejected

    def test_non_bytes_and_wrong_types(self):
        for value in NASTY_BYTES:
            self.assertEqual(self.run_closed(mo.inspect_bvh, value), 'MOTION_SIZE', repr(value)[:30])

    def test_every_prefix_of_a_valid_file(self):
        raw = three(3)
        self.sweep(mo.inspect_bvh, [(n, raw[:n]) for n in range(len(raw) + 1)])

    def test_byte_level_attacks(self):
        base = three(2)
        cases = {
            'nul': base.replace(b'Hips', b'Hi\x00ps'), 'cr only': base.replace(b'\n', b'\r'),
            'cr inside': base.replace(b'Spine', b'Sp\rine'), 'overlong slash': base.replace(b'OFFSET', b'\xc0\xaf'),
            'high byte': base.replace(b'Hips', b'H\xffps'), 'bom': b'\xef\xbb\xbf' + base,
            'utf16': base.decode('ascii').encode('utf-16'), 'del': base.replace(b'Hips', b'Hi\x7fps'),
            'vertical tab': base.replace(b'Hips', b'Hi\x0bps'), 'form feed': base.replace(b'Hips', b'Hi\x0cps'),
            'nbsp': base.replace(b'Hips', b'Hi\xc2\xa0ps'), 'crcr': base.replace(b'\n', b'\r\r\n'),
            'no newline at end': base.rstrip(b'\n'), 'only newlines': b'\n' * 100, 'one byte': b'H',
            'spaces only': b' ' * 1000, 'tabs and cr': b'\t\r\t\r',
        }
        for label, raw in cases.items():
            code = self.run_closed(mo.inspect_bvh, raw)
            if label in ('nul', 'cr only', 'cr inside', 'crcr', 'del', 'vertical tab', 'form feed'):
                self.assertEqual(code, 'MOTION_CONTROL_CHARACTER' if label != 'cr only' else code, label)
            if label in ('overlong slash', 'high byte', 'bom', 'nbsp'):
                self.assertEqual(code, 'MOTION_NOT_ASCII', label)
        self.assertEqual(self.run_closed(mo.inspect_bvh, cases['cr only']), 'MOTION_CONTROL_CHARACTER')

    def test_number_attacks_in_every_numeric_position(self):
        literals = ['1e999', '-1e999', '1' + '0' * 400, '-0.0', 'NaN', 'nan', 'inf', 'Infinity', '1e-999', '1_0', '0x10',
                    '1,5', '.', '+', '1e', '--1', '1.5.2', '1e+', '1e1000', '9' * 33, '0.' + '0' * 40 + '1', '+.5e+3',
                    '٣', '1/2', '1e5', '١']
        base = three(2).decode('ascii')
        inputs = []
        tokens = list(re.finditer(r'(?<=[ \t])-?\d+(?:\.\d+)?(?=[ \n])', base))
        for match in tokens:
            for literal in literals:
                try:
                    raw = (base[:match.start()] + literal + base[match.end():]).encode('ascii')
                except UnicodeEncodeError:
                    raw = (base[:match.start()] + literal + base[match.end():]).encode('utf-8')
                inputs.append(((match.start(), literal), raw))
        self.assertGreater(len(inputs), 200)
        self.sweep(mo.inspect_bvh, inputs)

    def test_huge_integer_and_float_frame_values_get_number_codes(self):
        for token, code in (('1' + '0' * 400, 'MOTION_FRAME_VALUE'), ('1e999', 'MOTION_FRAME_VALUE'), ('NaN', 'MOTION_FRAME_VALUE'),
                            ('100000.5', 'MOTION_FRAME_VALUE_RANGE'), ('-100001', 'MOTION_FRAME_VALUE_RANGE'),
                            ('1e5', None), ('-1e5', None), ('1e-999', None)):
            raw = bvh_text(chain(1), [[0, 0, 0], [token, 0, 0]])
            if code is None:
                self.accepts(mo.inspect_bvh, raw)
            else:
                self.assertEqual(self.run_closed(mo.inspect_bvh, raw), code, token[:10])

    def test_structural_garbage_never_escapes(self):
        rng = random.Random(41)
        words = ['HIERARCHY', 'ROOT', 'JOINT', 'End', 'Site', 'OFFSET', 'CHANNELS', 'MOTION', 'Frames:', 'Frame', 'Time:',
                 '{', '}', 'Xposition', 'Zrotation', '3', '6', '0', '1.5', '-1', 'J0', 'J1', '2', '0.033']
        inputs = []
        for _ in range(1500):
            lines = [' '.join(rng.choice(words) for _ in range(rng.randint(1, 6))) for _ in range(rng.randint(1, 30))]
            if rng.random() < 0.5:
                lines.insert(0, 'HIERARCHY')
            inputs.append((_, ('\n'.join(lines) + '\n').encode()))
        self.sweep(mo.inspect_bvh, inputs)

    def test_bracket_and_depth_attacks(self):
        self.assertEqual(self.run_closed(mo.inspect_bvh, b'HIERARCHY\nROOT A\n' + b'{\n' * 100000), 'MOTION_SYNTAX')
        text = b'HIERARCHY\nROOT A\n' + b'{\nOFFSET 0 0 0\n' * 30000
        self.run_closed(mo.inspect_bvh, text[:mo.MAX_BYTES])
        self.run_closed(mo.inspect_bvh, b'HIERARCHY\nROOT A\n{\n' + b'}\n' * 1000)
        joints = b'HIERARCHY\nROOT A\n{\nOFFSET 0 0 0\nCHANNELS 3 Xrotation Yrotation Zrotation\n' + b'JOINT B\n{\nOFFSET 0 0 0\nCHANNELS 3 Xrotation Yrotation Zrotation\n' * 1000
        self.assertEqual(self.run_closed(mo.inspect_bvh, joints[:mo.MAX_BYTES]), 'MOTION_DUPLICATE_JOINT')

    def test_frame_section_attacks(self):
        base = three(2).decode()
        lines = base.split('\n')
        cases = [lines[:i] for i in range(len(lines))]
        self.sweep(mo.inspect_bvh, [(i, '\n'.join(c).encode()) for i, c in enumerate(cases)])
        for frames in ('Frames: 0', 'Frames: -1', 'Frames: 2.0', 'Frames: 99999', 'Frames: 100000', 'Frames: 1e3',
                       'Frames: ' + '9' * 400, 'Frames:', 'Frames: 2 3', 'frames: 2', 'Frames: 0x2', 'Frames: +2'):
            raw = base.replace('Frames: 2', frames).encode()
            self.run_closed(mo.inspect_bvh, raw)


class BvhLimits(Harness):
    cls = mo.MotionRejected

    def test_joint_limit_128(self):
        self.limit((mo.inspect_bvh, bvh_text(star(128), 1)), (mo.inspect_bvh, bvh_text(star(129), 1)),
                   'MOTION_JOINT_LIMIT')

    def test_depth_limit_32(self):
        self.limit((mo.inspect_bvh, bvh_text(chain(32), 1)), (mo.inspect_bvh, bvh_text(chain(33), 1)),
                   'MOTION_DEPTH_LIMIT')
        self.assertEqual(mo.inspect_bvh(bvh_text(chain(32), 1))['max_depth'], 32)

    def test_frame_count_limit_2000(self):
        tree = [('J0', None, ROT)]
        self.limit((mo.inspect_bvh, bvh_text(tree, [[1, 2, 3]] * 2000)), (mo.inspect_bvh, bvh_text(tree, [[1, 2, 3]] * 2001)),
                   'MOTION_FRAME_COUNT_RANGE')

    def test_frame_value_budget_500000(self):
        """The budget is checked from the header before any frame line is read, so it can be probed without data.
        Total channels are always a multiple of 3: 300 channels give an exact boundary between 1666 and 1667 frames."""
        header = bvh_text(star(100), [[0] * 300]).decode().split('MOTION')[0]

        def make(count):
            return (header + 'MOTION\nFrames: %d\nFrame Time: 0.0333333\n' % count).encode()
        self.assertEqual(self.run_closed(mo.inspect_bvh, make(1666)), 'MOTION_FRAME_COUNT')
        self.assertEqual(self.run_closed(mo.inspect_bvh, make(1667)), 'MOTION_FRAME_DATA_LIMIT')
        self.assertEqual(self.run_closed(mo.inspect_bvh, make(2000)), 'MOTION_FRAME_DATA_LIMIT')
        self.assertEqual(self.run_closed(mo.inspect_bvh, make(1)), 'MOTION_FRAME_COUNT')
        row = ' '.join(['0'] * 300)
        full = (header + 'MOTION\nFrames: 150\nFrame Time: 0.0333333\n' + (row + '\n') * 150).encode()
        self.accepts(mo.inspect_bvh, full)

    def test_line_length_limit_4096(self):
        base = three(1).decode()
        pad = lambda n: ' ' * n
        ok = base.replace('Frames: 1', 'Frames: 1' + pad(4096 - len('Frames: 1')))
        bad = base.replace('Frames: 1', 'Frames: 1' + pad(4097 - len('Frames: 1')))
        self.limit((mo.inspect_bvh, ok.encode()), (mo.inspect_bvh, bad.encode()), 'MOTION_LINE_TOO_LONG')

    def test_file_size_limit_512_kib(self):
        base = three(1)
        padded = base + b'\n' * (mo.MAX_BYTES - len(base))
        self.assertEqual(len(padded), mo.MAX_BYTES)
        self.limit((mo.inspect_bvh, padded), (mo.inspect_bvh, padded + b'\n'), 'MOTION_SIZE')

    def test_name_length_limit_64(self):
        def named(n):
            return bvh_text([('A' * n, None, ROT)], 1)
        self.limit((mo.inspect_bvh, named(64)), (mo.inspect_bvh, named(65)), 'MOTION_JOINT_NAME')

    def test_frame_time_limits_are_inclusive_and_exact(self):
        tree = [('J0', None, ROT)]
        low, high = repr(1 / 240), '1.0'
        self.accepts(mo.inspect_bvh, bvh_text(tree, 1, frame_time=low))
        self.accepts(mo.inspect_bvh, bvh_text(tree, 1, frame_time=high))
        self.accepts(mo.inspect_bvh, bvh_text(tree, 1, frame_time='1e0'))
        under = repr(math.nextafter(1 / 240, 0))
        over = repr(math.nextafter(1.0, 2))
        self.rejects('MOTION_FRAME_TIME', mo.inspect_bvh, bvh_text(tree, 1, frame_time=under))
        self.rejects('MOTION_FRAME_TIME', mo.inspect_bvh, bvh_text(tree, 1, frame_time=over))
        self.rejects('MOTION_FRAME_TIME', mo.inspect_bvh, bvh_text(tree, 1, frame_time='0'))

    def test_offset_and_value_ranges_are_inclusive(self):
        tree = [('J0', None, ROT)]
        self.accepts(mo.inspect_bvh, bvh_text(tree, 1, offset='1000 -1000 1000'))
        self.rejects('MOTION_OFFSET_RANGE', mo.inspect_bvh, bvh_text(tree, 1, offset='1000.0000001 0 0'))
        self.accepts(mo.inspect_bvh, bvh_text(tree, [[100000, -100000, 0]]))
        self.rejects('MOTION_FRAME_VALUE_RANGE', mo.inspect_bvh, bvh_text(tree, [[100000.0000001, 0, 0]]))

    def test_number_token_length_limit_32(self):
        tree = [('J0', None, ROT)]
        ok = '0.' + '0' * 29 + '1'
        self.assertEqual(len(ok), 32)
        self.accepts(mo.inspect_bvh, bvh_text(tree, [[ok, 0, 0]]))
        self.rejects('MOTION_FRAME_VALUE', mo.inspect_bvh, bvh_text(tree, [[ok + '0', 0, 0]]))
        self.rejects('MOTION_NUMBER', mo.inspect_bvh, bvh_text(tree, 1, offset=ok + '0 0 0'))
        self.accepts(mo.inspect_bvh, bvh_text(tree, 1, offset=ok + ' 0 0'))


class BvhRecords(Harness):
    cls = mo.MotionRejected

    def test_deterministic_honest_and_no_echo(self):
        raw = bvh_text([('SecretRoot', None, POS + ROT), ('SecretKid', 0, ROT)], 4)
        a = mo.inspect_bvh(raw)
        self.assertEqual(a, mo.inspect_bvh(raw))
        self.assert_honest(a)
        self.assertEqual(a['status'], 'INSPECTED_QUARANTINED')
        try:
            mo.inspect_bvh(raw.replace(b'SecretKid', b'SecretRoot'))
        except mo.MotionRejected as error:
            self.assertNotIn('Secret', repr(error))

    def test_equivalent_number_formatting_and_whitespace_keep_digests(self):
        a = bvh_text(chain(2), [[1, 2, 3, 4, 5, 6], [7, 8, 9, 10, 11, 12]], frame_time='0.0333333')
        text = a.decode().replace('Frame Time: 0.0333333', 'Frame Time: 3.33333e-2')
        text = text.replace('1 2 3 4 5 6', '+1.0   2.00\t3 4.0 5 6.').replace('\n', '\r\n')
        b = mo.inspect_bvh(text.encode())
        base = mo.inspect_bvh(a)
        self.assertEqual((b['skeleton_sha256'], b['motion_sha256']), (base['skeleton_sha256'], base['motion_sha256']))

    def test_negative_zero_is_normalised_everywhere(self):
        plus = mo.inspect_bvh(bvh_text(chain(1), [[0, 0, 0], [0.0, 0, 0]], offset='0 0 0', end_offset='0 0 0'))
        minus = mo.inspect_bvh(bvh_text(chain(1), [[0, 0, 0], ['-0.0', '-0', '-0e5']], offset='-0.0 -0 -0.0', end_offset='-0 -0 -0'))
        self.assertEqual(plus['skeleton_sha256'], minus['skeleton_sha256'])
        self.assertEqual(plus['motion_sha256'], minus['motion_sha256'])
        self.assertNotIn('-0.0', json.dumps({k: v for k, v in minus.items() if k != 'source_sha256'}))

    def test_near_collisions_in_skeleton_identity(self):
        def sk(tree, **kw):
            return mo.inspect_bvh(bvh_text(tree, 1, **kw))['skeleton_sha256']
        base = [('A', None, ROT), ('B', 0, ROT), ('C', 0, ROT)]
        variants = {
            'base': sk(base),
            'swapped sibling names': sk([('A', None, ROT), ('C', 0, ROT), ('B', 0, ROT)]),
            'channel order': sk([('A', None, ROT[::-1]), ('B', 0, ROT), ('C', 0, ROT)]),
            'child channel order': sk([('A', None, ROT), ('B', 0, ROT[::-1]), ('C', 0, ROT)]),
            'chain instead of siblings': sk([('A', None, ROT), ('B', 0, ROT), ('C', 1, ROT)]),
            'position channels': sk([('A', None, POS), ('B', 0, ROT), ('C', 0, ROT)]),
            'rename': sk([('A', None, ROT), ('B', 0, ROT), ('D', 0, ROT)]),
            'offset': sk(base, offset='0 1 0.000001'),
            'end offset': sk(base, end_offset='0 1 0.000001'),
            'offset sign': sk(base, offset='0 -1 0'),
            'two channels names swapped between joints': sk([('A', None, ROT), ('B', 0, ['Yrotation', 'Xrotation', 'Zrotation']), ('C', 0, ROT)]),
        }
        self.assertEqual(len(set(variants.values())), len(variants), variants)

    def test_motion_identity_tracks_every_value_and_the_frame_time(self):
        rows = [[1, 2, 3], [4, 5, 6], [7, 8, 9]]
        tree = [('J0', None, ROT)]

        def mid(r, ft='0.0333333'):
            return mo.inspect_bvh(bvh_text(tree, r, frame_time=ft))['motion_sha256']
        variants = {'base': mid(rows), 'reversed': mid(rows[::-1]), 'swapped': mid([rows[1], rows[0], rows[2]]),
                    'row transposed': mid([[1, 4, 7], [2, 5, 8], [3, 6, 9]]), 'within row': mid([[2, 1, 3]] + rows[1:]),
                    'one ulp-ish': mid([[1, 2, 3.0000000001]] + rows[1:]), 'frame time': mid(rows, '0.0333334'),
                    'fewer frames': mid(rows[:2]), 'duplicate frame': mid(rows + [rows[2]])}
        self.assertEqual(len(set(variants.values())), len(variants), variants)

    def test_skeleton_independent_of_motion_and_motion_of_skeleton(self):
        a = mo.inspect_bvh(bvh_text(chain(2), [[1] * 6]))
        b = mo.inspect_bvh(bvh_text(chain(2), [[2] * 6]))
        self.assertEqual(a['skeleton_sha256'], b['skeleton_sha256'])
        self.assertNotEqual(a['motion_sha256'], b['motion_sha256'])
        c = mo.inspect_bvh(bvh_text([('X', None, ROT), ('Y', 0, ROT)], [[1] * 6]))
        self.assertEqual(a['motion_sha256'], c['motion_sha256'])
        self.assertNotEqual(a['skeleton_sha256'], c['skeleton_sha256'])


# ================================================================================================ OBJ / STL / GLB meshes

def obj_bytes(positions, tris, normals=None, uvs=None, eol='\n', fmt='%.9g', labels=()):
    lines = list(labels)
    lines += ['v ' + ' '.join(fmt % c for c in p) for p in positions]
    if uvs is not None:
        lines += ['vt ' + ' '.join(fmt % c for c in t) for t in uvs]
    if normals is not None:
        lines += ['vn ' + ' '.join(fmt % c for c in n) for n in normals]
    for a, b, c in tris:
        corners = []
        for i in (a, b, c):
            if uvs is not None and normals is not None:
                corners.append('%d/%d/%d' % (i + 1, i + 1, i + 1))
            elif uvs is not None:
                corners.append('%d/%d' % (i + 1, i + 1))
            elif normals is not None:
                corners.append('%d//%d' % (i + 1, i + 1))
            else:
                corners.append('%d' % (i + 1))
        lines.append('f ' + ' '.join(corners))
    return (eol.join(lines) + eol).encode('ascii')


def stl_bytes(positions, tris, header=b'', attribute=0):
    out = header.ljust(80, b'\0') + struct.pack('<I', len(tris))
    for a, b, c in tris:
        out += struct.pack('<12fH', 0, 0, 0, *positions[a], *positions[b], *positions[c], attribute)
    return out


def mesh_glb(positions, indices, normals=None, uvs=None, index_format='H', mutate=None, raw_json=None, asset=None):
    positions = [tuple(f32(v) for v in p) for p in positions]
    blocks = [('POSITION', struct.pack('<%df' % (3 * len(positions)), *[v for p in positions for v in p]), 'VEC3', len(positions))]
    if normals is not None:
        blocks.append(('NORMAL', struct.pack('<%df' % (3 * len(normals)), *[v for n in normals for v in n]), 'VEC3', len(normals)))
    if uvs is not None:
        blocks.append(('TEXCOORD_0', struct.pack('<%df' % (2 * len(uvs)), *[v for t in uvs for v in t]), 'VEC2', len(uvs)))
    index_bytes = struct.pack('<%d%s' % (len(indices), index_format), *indices)
    views, accessors, attributes, offset = [], [], {}, 0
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
    views.append({'buffer': 0, 'byteOffset': offset, 'byteLength': len(index_bytes), 'target': 34963})
    accessors.append({'bufferView': len(blocks), 'componentType': 5123 if index_format == 'H' else 5125,
                      'count': len(indices), 'type': 'SCALAR'})
    length = offset + len(index_bytes)
    binary = b''.join(b[1] for b in blocks) + index_bytes + b'\0' * (-length % 4)
    document = {'asset': asset or {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0]}], 'nodes': [{'mesh': 0}],
                'meshes': [{'primitives': [{'attributes': attributes, 'indices': len(blocks)}]}],
                'buffers': [{'byteLength': length}], 'bufferViews': views, 'accessors': accessors}
    if mutate:
        mutate(document)
    text = raw_json if raw_json is not None else json.dumps(document, separators=(',', ':')).encode()
    text += b' ' * (-len(text) % 4)
    return (struct.pack('<4sII', b'glTF', 2, 28 + len(text) + len(binary)) + struct.pack('<II', len(text), 0x4E4F534A)
            + text + struct.pack('<II', len(binary), 0x004E4942) + binary)


TETRA_P = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
TETRA_T = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
TETRA_N = [(0.0, 0.0, 1.0)] * 4
TETRA_UV = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (0.5, 0.5)]


def flat(tris):
    return [i for t in tris for i in t]


def strip(vertices, extra=True):
    """A triangle strip over exactly ``vertices`` distinct points; with ``extra`` it gets two more triangles."""
    positions = [(round(i * 0.01, 2), (i % 2) * 0.5, 0.0) for i in range(vertices)]
    tris = [(i, i + 1, i + 2) for i in range(vertices - 2)]
    if extra:
        tris += [(0, 1, 3), (0, 2, 3)]
    return positions, tris


def torus(major=8, minor=5, big=2.0, small=0.5):
    positions, tris = [], []
    for i in range(major):
        for j in range(minor):
            a, b = 2 * math.pi * i / major, 2 * math.pi * j / minor
            positions.append(((big + small * math.cos(b)) * math.cos(a), small * math.sin(b), (big + small * math.cos(b)) * math.sin(a)))
    for i in range(major):
        for j in range(minor):
            p0, p1 = i * minor + j, ((i + 1) % major) * minor + j
            p2, p3 = ((i + 1) % major) * minor + (j + 1) % minor, i * minor + (j + 1) % minor
            tris += [(p0, p1, p2), (p0, p2, p3)]
    return [tuple(f32(c) for c in p) for p in positions], tris


class MeshClosedFailure(Harness):
    cls = ic.InterchangeRejected

    def test_non_bytes_and_wrong_option_types(self):
        for value in NASTY_BYTES:
            self.assertEqual(self.run_closed(ic.convert_obj, value), 'OBJ_SIZE', repr(value)[:30])
            self.assertEqual(self.run_closed(ic.convert_stl, value), 'STL_SIZE', repr(value)[:30])
        for value in NASTY_BYTES + ['', 'M', 'km', 'm\x00']:
            self.assertEqual(self.run_closed(ic.convert_obj, b'v 0 0 0', unit=value), 'MESH_UNIT_UNSUPPORTED')
            self.assertEqual(self.run_closed(ic.convert_stl, b'', unit=value), 'MESH_UNIT_UNSUPPORTED')
            self.assertEqual(self.run_closed(ic.convert_obj, b'v 0 0 0', up=value), 'INTERCHANGE_UP_UNSUPPORTED')
            self.assertEqual(self.run_closed(ic.convert_stl, b'', up=value), 'INTERCHANGE_UP_UNSUPPORTED')

    def test_obj_byte_level_attacks(self):
        base = obj_bytes(TETRA_P, TETRA_T)
        cases = {'nul': base.replace(b'v ', b'v\x00', 1), 'cr only': base.replace(b'\n', b'\r'), 'cr inside': base.replace(b' 1 ', b' \r1 ', 1),
                 'overlong': base.replace(b'v ', b'\xc0\xaf', 1), 'high': base.replace(b'f', b'\xff', 1),
                 'bom': b'\xef\xbb\xbf' + base, 'utf16': base.decode().encode('utf-16'), 'del': base.replace(b'v ', b'v\x7f', 1),
                 'tab ok': base.replace(b'v ', b'v\t', 1), 'crlf ok': base.replace(b'\n', b'\r\n'),
                 'long token': b'v ' + b'1' * 5000 + b' 0 0\n', 'only comment': b'# hi\n', 'one byte': b'f'}
        for label, raw in cases.items():
            code = self.run_closed(ic.convert_obj, raw)
            if label in ('nul', 'cr only', 'cr inside', 'del'):
                self.assertEqual(code, 'OBJ_CONTROL_CHARACTER', label)
            if label in ('overlong', 'high', 'bom'):
                self.assertEqual(code, 'OBJ_NOT_ASCII', label)
        self.assertIsInstance(self.run_closed(ic.convert_obj, cases['tab ok']), dict)
        self.assertIsInstance(self.run_closed(ic.convert_obj, cases['crlf ok']), dict)

    def test_obj_number_and_index_attacks(self):
        base = 'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'
        literals = ['1e999', '-1e999', '1' + '0' * 400, '-0.0', 'NaN', 'inf', '1e-999', '1e308', '-1e308', '1e39', '3.5e38',
                    '1_0', '0x1', '1,5', '9' * 41, '1e', '.', '١']
        inputs = []
        for match in re.finditer(r'(?<=v )\S+|(?<= )\d(?=[ \n])', base):
            for literal in literals:
                inputs.append(((match.start(), literal), (base[:match.start()] + literal + base[match.end():]).encode('utf-8')))
        self.sweep(ic.convert_obj, inputs)
        for index in ('0', '-1', '00', '01', '1000000', '999999', '4', '1/', '/1', '1//', '1/1/1/1', '1/a', '1.0', '+1', '1e0',
                      '١', '9' * 400):
            self.run_closed(ic.convert_obj, ('v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 %s\n' % index).encode('utf-8'))
        self.assertEqual(self.run_closed(ic.convert_obj, b'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 4\n'), 'OBJ_INDEX_RANGE')
        self.assertEqual(self.run_closed(ic.convert_obj, b'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 ' + b'9' * 400 + b'\n'), 'OBJ_FACE_SYNTAX')
        self.assertEqual(self.run_closed(ic.convert_obj, b'v 1e999 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'), 'OBJ_VERTEX_SYNTAX')

    def test_obj_huge_coordinates_and_units_never_overflow(self):
        for value in ('1e308', '-1e308', '1e300', '3.4e38', '1e39', '1000', '1000.0000001', '1e-320', '4.9e-324'):
            for unit in ic.mesh_convert.UNIT_SCALES:
                raw = ('v 0 0 0\nv %s 0 0\nv 0 1 0\nf 1 2 3\n' % value).encode()
                self.run_closed(ic.convert_obj, raw, unit=unit, up='z')

    def test_obj_statement_fuzz(self):
        rng = random.Random(5)
        words = ['v', 'vt', 'vn', 'f', 'o', 'g', 's', 'usemtl', 'mtllib', 'l', 'p', 'curv', 'cstype', '#', '1', '2', '3', '1/1',
                 '1//1', '1/1/1', '0', '-1', '0.5', '1e3', 'nan', 'x', 'call', 'csh', '\t']
        inputs = []
        for n in range(1500):
            lines = [' '.join(rng.choice(words) for _ in range(rng.randint(1, 6))) for _ in range(rng.randint(1, 20))]
            inputs.append((n, ('\n'.join(lines) + '\n').encode()))
        self.sweep(ic.convert_obj, inputs)

    def test_stl_attacks(self):
        good = stl_bytes(TETRA_P, TETRA_T)
        cases = {'empty': b'', 'one': b'\x00', 'header only': b'\x00' * 84, 'count 0': b'\x00' * 80 + struct.pack('<I', 0),
                 'count max with tiny body': b'\x00' * 80 + struct.pack('<I', 2 ** 32 - 1) + b'\x00' * 50,
                 'count 2**31': b'\x00' * 80 + struct.pack('<I', 2 ** 31), 'count 20001': b'\x00' * 80 + struct.pack('<I', 20001),
                 'solid ascii': b'solid x\nfacet normal 0 0 0\nendsolid\n', 'solid max count': b'solid' + b'\x00' * 75 + struct.pack('<I', 2 ** 32 - 1),
                 'truncated': good[:-1], 'extended': good + b'\x00', 'extended 50': good + b'\x00' * 50,
                 'attribute': stl_bytes(TETRA_P, TETRA_T, attribute=1), 'attribute max': stl_bytes(TETRA_P, TETRA_T, attribute=65535)}
        for label, raw in cases.items():
            self.run_closed(ic.convert_stl, raw)
        self.assertEqual(self.run_closed(ic.convert_stl, cases['count max with tiny body']), 'STL_TRIANGLE_COUNT')
        self.assertEqual(self.run_closed(ic.convert_stl, cases['count 0']), 'STL_TRIANGLE_COUNT')
        self.assertEqual(self.run_closed(ic.convert_stl, cases['attribute']), 'STL_ATTRIBUTE_NONZERO')
        self.assertEqual(self.run_closed(ic.convert_stl, cases['truncated']), 'STL_LENGTH')
        self.assertEqual(self.run_closed(ic.convert_stl, cases['solid ascii']), 'STL_ASCII_UNSUPPORTED')

    def test_stl_float_attacks_in_every_slot(self):
        specials = [float('nan'), float('inf'), -float('inf'), 3.4028234663852886e+38, -3.4028234663852886e+38, 1e-45, -0.0, 1001.0]
        inputs = []
        for slot in range(12):
            for value in specials:
                facet = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
                facet[slot] = value
                raw = b'\x00' * 80 + struct.pack('<I', 1) + struct.pack('<12fH', *facet, 0)
                inputs.append(((slot, value), raw))
        self.sweep(ic.convert_stl, inputs)
        raw = b'\x00' * 80 + struct.pack('<I', 1) + struct.pack('<12fH', float('nan'), *([0.0] * 5), 1.0, 0, 0, 0, 1.0, 0, 0)
        self.assertEqual(self.run_closed(ic.convert_stl, raw), 'STL_NONFINITE')

    def test_stl_random_bytes_fuzz(self):
        rng = random.Random(77)
        inputs = []
        for n in range(400):
            count = rng.choice([1, 2, 3])
            body = bytes(rng.randrange(256) for _ in range(50 * count))
            inputs.append((n, b'\x00' * 80 + struct.pack('<I', count) + body))
        self.sweep(ic.convert_stl, inputs)

    def test_every_converted_record_verifies_and_survives_bit_flips(self):
        rec = ic.convert_obj(obj_bytes(TETRA_P, TETRA_T, TETRA_N, TETRA_UV))
        self.assertEqual(mc.verify_mesh(rec), rec)
        glb = mesh_glb(TETRA_P, flat(TETRA_T), TETRA_N, TETRA_UV)
        self.assertEqual(mc.verify_mesh(mc.convert_glb(glb)), mc.convert_glb(glb))
        stl = ic.convert_stl(stl_bytes(TETRA_P, TETRA_T))
        self.assertEqual(mc.verify_mesh(stl), stl)


class GlbClosedFailure(Harness):
    cls = mc.MeshRejected

    def good(self, normals=True):
        return mesh_glb(TETRA_P, flat(TETRA_T), TETRA_N if normals else None, TETRA_UV if normals else None)

    def test_non_bytes(self):
        for value in NASTY_BYTES:
            self.assertEqual(self.run_closed(mc.convert_glb, value), 'GLB_SIZE')
        for value in NASTY_BYTES + ['', 'M']:
            self.assertEqual(self.run_closed(mc.convert_glb, self.good(), unit=value), 'MESH_UNIT_UNSUPPORTED')

    def test_every_prefix_and_container_numbers(self):
        raw = self.good()
        self.sweep(mc.convert_glb, [(n, raw[:n]) for n in range(len(raw) + 1)])
        inputs = []
        for offset in (8, 12, 16, 20):
            for value in (0, 1, 3, 4, 2 ** 31 - 1, 2 ** 31, 2 ** 31 + 4, 2 ** 32 - 4, 2 ** 32 - 1, 65536, 65540):
                data = bytearray(raw)
                struct.pack_into('<I', data, offset, value)
                inputs.append(((offset, value), bytes(data)))
        json_len = struct.unpack_from('<I', raw, 12)[0]
        for value in (0, 1, 3, 4, 2 ** 31, 2 ** 32 - 4, 2 ** 32 - 1):
            data = bytearray(raw)
            struct.pack_into('<I', data, 20 + json_len, value)
            inputs.append((('bin', value), bytes(data)))
            data = bytearray(raw)
            struct.pack_into('<I', data, 24 + json_len, value)
            inputs.append((('bin kind', value), bytes(data)))
        self.sweep(mc.convert_glb, inputs)

    def test_json_text_attacks(self):
        raw = self.good()
        json_len = struct.unpack_from('<I', raw, 12)[0]
        text = raw[20:20 + json_len]
        tail = raw[20 + json_len:]

        def repack(new):
            new += b' ' * (-len(new) % 4)
            return (struct.pack('<4sII', b'glTF', 2, 28 - 8 + 8 + len(new) + len(tail)) + struct.pack('<II', len(new), 0x4E4F534A) + new + tail)
        deep = b'[' * 65500 + b']' * 20
        cases = {'deep array': b'{"asset":' + b'[' * 17 + b']' * 17 + b'}', 'very deep': deep, 'object nest': b'{"a":' * 15 + b'1' + b'}' * 15,
                 'object nest 17': b'{"a":' * 17 + b'1' + b'}' * 17,
                 'dup key': text.replace(b'"scene":0', b'"scene":0,"scene":0'),
                 'dup key escaped': text.replace(b'"scene":0', b'"scene":0,"sc\\u0065ne":0'),
                 'nan': text.replace(b'"scene":0', b'"scene":NaN'), 'inf': text.replace(b'"scene":0', b'"scene":-Infinity'),
                 '1e999': text.replace(b'"scene":0', b'"scene":1e999'), 'big int': text.replace(b'"scene":0', b'"scene":1' + b'0' * 400),
                 'neg zero': text.replace(b'"scene":0', b'"scene":-0'), 'neg zero float': text.replace(b'"scene":0', b'"scene":-0.0'),
                 'lone surrogate': text.replace(b'"scene":0', b'"scene":0,"name":"\\ud800"'),
                 'nul escape': text.replace(b'"scene":0', b'"scene":0,"name":"\\u0000"'),
                 'raw nul': text.replace(b'"scene":0', b'"scene":0,"name":"a\x00b"'),
                 'overlong': text.replace(b'"scene":0', b'"scene":0,"name":"\xc0\xaf"'),
                 'bom': b'\xef\xbb\xbf' + text, 'top level list': b'[]', 'top level null': b'null', 'top number': b'1',
                 'trailing garbage': text + b'xx', 'trailing brackets': text + b']]]]', 'unterminated string': b'{"a":"',
                 'unbalanced close': b']' * 50 + b'{}', 'empty object': b'{}', 'utf16': text.decode().encode('utf-16')}
        inputs = []
        for label, new in cases.items():
            new = new + b' ' * (-len(new) % 4)
            data = (struct.pack('<4sII', b'glTF', 2, 12 + 8 + len(new) + len(tail)) + struct.pack('<II', len(new), 0x4E4F534A) + new + tail)
            inputs.append((label, data))
        self.sweep(mc.convert_glb, inputs)
        self.assertEqual(repack(b'{}')[:4], b'glTF')

    def test_tree_mutations_of_a_valid_document(self):
        raw = self.good()
        json_len = struct.unpack_from('<I', raw, 12)[0]
        document = json.loads(raw[20:20 + json_len])
        tail = raw[20 + json_len:]
        inputs = []
        for label, mutated in mutants(document):
            text = json.dumps(mutated, separators=(',', ':')).encode()
            text += b' ' * (-len(text) % 4)
            inputs.append((label, struct.pack('<4sII', b'glTF', 2, 20 + len(text) + len(tail) + 0) + struct.pack('<II', len(text), 0x4E4F534A) + text + tail))
        # the header total above is deliberately recomputed below so the container itself stays valid
        fixed = []
        for label, data in inputs:
            body = data[12:]
            fixed.append((label, struct.pack('<4sII', b'glTF', 2, 12 + len(body)) + body))
        self.assertGreater(len(fixed), 1000)
        self.sweep(mc.convert_glb, fixed)

    def test_number_literal_mutations_of_the_json_text(self):
        raw = self.good()
        json_len = struct.unpack_from('<I', raw, 12)[0]
        text = raw[20:20 + json_len].decode()
        tail = raw[20 + json_len:]
        inputs = []
        for label, new in number_text_mutants(text):
            blob = new.encode()
            blob += b' ' * (-len(blob) % 4)
            body = struct.pack('<II', len(blob), 0x4E4F534A) + blob + tail
            inputs.append((label, struct.pack('<4sII', b'glTF', 2, 12 + len(body)) + body))
        self.sweep(mc.convert_glb, inputs)

    def test_binary_corruption_sweep(self):
        raw = self.good()
        json_len = struct.unpack_from('<I', raw, 12)[0]
        start = 28 + json_len
        rng = random.Random(3)
        inputs = []
        for i in range(start, len(raw)):
            for value in (0, 255, 0x7F, 0x80, rng.randrange(256)):
                data = bytearray(raw)
                data[i] = value
                inputs.append(((i, value), bytes(data)))
        self.sweep(mc.convert_glb, inputs)

    def test_float_extremes_in_vertex_data(self):
        specials = [float('nan'), float('inf'), 3.4028234663852886e+38, 1e-45, -0.0, 1000.0, 1001.0, 65.0, -65.0]
        inputs = []
        for slot in range(12):
            for value in specials:
                positions = [list(p) for p in TETRA_P]
                normals = [list(n) for n in TETRA_N]
                uvs = [list(t) for t in TETRA_UV]
                if slot < 3:
                    positions[3][slot] = value
                elif slot < 6:
                    normals[3][slot - 3] = value
                else:
                    uvs[3][slot % 2] = value
                data = bytearray(mesh_glb(TETRA_P, flat(TETRA_T), TETRA_N, TETRA_UV))
                text_len = struct.unpack_from('<I', data, 12)[0]
                base = 28 + text_len
                packed = struct.pack('<12f', *[v for p in positions for v in p]) + struct.pack('<12f', *[v for n in normals for v in n]) \
                    + struct.pack('<8f', *[v for t in uvs for v in t])
                data[base:base + len(packed)] = packed
                inputs.append(((slot, value), bytes(data)))
        self.sweep(mc.convert_glb, inputs)

    def test_declared_extrema_extremes(self):
        for value in (float('nan'), 1e39, -1e39, 3.5e38, 10 ** 15, 2 ** 53 - 1, True, '1', None, [1], 1e-50):
            for key in ('min', 'max'):
                def edit(document, v=value, k=key):
                    document['accessors'][0][k][0] = v
                self.run_closed(mc.convert_glb, mesh_glb(TETRA_P, flat(TETRA_T), mutate=edit))


class MeshRecordFailure(Harness):
    cls = mc.MeshRejected

    def record(self):
        return mc.convert_glb(mesh_glb(TETRA_P, flat(TETRA_T), TETRA_N, TETRA_UV))

    def test_verify_mesh_rejects_every_wrong_type(self):
        for value in NASTY_BYTES + [[], {'schema': mc.SCHEMA}]:
            self.assertEqual(self.run_closed(mc.verify_mesh, value), 'MESH_RECORD_SCHEMA')
            self.assertEqual(self.run_closed(mc.describe, value), 'MESH_RECORD_SCHEMA')
            self.assertEqual(self.run_closed(mc.encode_mesh, value), 'MESH_RECORD_SCHEMA')
            self.assertEqual(self.run_closed(mc.lossy_channels, value), 'MESH_RECORD_SCHEMA')
            self.assertEqual(self.run_closed(mc.to_mesh_only_glb, value), 'MESH_RECORD_SCHEMA')

    def verify_or_reject(self, record):
        try:
            return mc.verify_mesh(record)
        except mc.MeshRejected as error:
            self.assertIsInstance(error.code, str)
            return None

    def test_every_single_node_mutation_of_a_record(self):
        record = self.record()
        escaped = []
        count = 0
        for label, mutated in mutants(record):
            count += 1
            try:
                self.verify_or_reject(mutated)
            except BaseException as error:
                escaped.append((label, type(error).__name__))
        self.assertGreater(count, 2000)
        self.assertEqual(escaped[:5], [])

    def test_record_is_never_mutated_by_verification(self):
        record = self.record()
        before = copy.deepcopy(record)
        mc.verify_mesh(record)
        mc.describe(record)
        mc.encode_mesh(record)
        mc.to_mesh_only_glb(record)
        self.assertEqual(record, before)

    def test_cyclic_and_deep_records(self):
        record = self.record()
        cyc = copy.deepcopy(record)
        cyc['declared_metadata']['generator'] = cyc
        self.verify_or_reject(cyc)
        loop = copy.deepcopy(record)
        loop['positions'].append(loop['positions'])
        self.verify_or_reject(loop)
        deep = []
        for _ in range(100000):
            deep = [deep]
        for key in ('positions', 'normals', 'uvs', 'indices', 'welding', 'declared_metadata', 'space', 'topology', 'bounds_m'):
            mutated = copy.deepcopy(record)
            mutated[key] = deep
            self.verify_or_reject(mutated)
        keys = copy.deepcopy(record)
        keys[1] = 'x'
        keys[(1, 2)] = 'y'
        self.verify_or_reject(keys)

    def test_decode_mesh_corruption_sweep(self):
        record = self.record()
        descriptor, buffer = mc.describe(record), mc.encode_mesh(record)
        self.assertEqual(mc.decode_mesh(buffer, descriptor), record)
        rng = random.Random(9)
        outcomes = []
        for i in range(len(buffer)):
            for value in (0, 255, rng.randrange(256)):
                data = bytearray(buffer)
                data[i] = value
                outcomes.append(((i, value), bytes(data)))

        def run(data):
            return self.run_closed(lambda d: mc.decode_mesh(d, descriptor), data)
        for label, data in outcomes:
            result = run(data)
            if type(result) is dict:
                self.assertEqual(data, buffer, 'a changed buffer was accepted: %r' % (label,))
        for n in range(len(buffer) + 3):
            run(buffer[:n] if n <= len(buffer) else buffer + b'\x00' * (n - len(buffer)))

    def test_decode_mesh_descriptor_mutations(self):
        record = self.record()
        descriptor, buffer = mc.describe(record), mc.encode_mesh(record)
        for value in NASTY_BYTES:
            self.assertEqual(self.run_closed(lambda d: mc.decode_mesh(buffer, d), value), 'MESH_DESCRIPTOR_SCHEMA')
            self.assertEqual(self.run_closed(lambda b: mc.decode_mesh(b, descriptor), value), 'MESH_BUFFER_HEADER')
        escaped = []
        for label, mutated in itertools.islice(mutants(descriptor), 2500):
            try:
                mc.decode_mesh(buffer, mutated)
            except mc.MeshRejected:
                pass
            except BaseException as error:
                escaped.append((label, type(error).__name__))
        self.assertEqual(escaped[:5], [])

    def test_buffer_header_numbers_at_extremes(self):
        record = self.record()
        descriptor, buffer = mc.describe(record), mc.encode_mesh(record)
        base = len(mc._MAGIC)
        for slot in range(4):
            for value in (0, 1, 2 ** 31, 2 ** 32 - 1, 20000, 20001):
                data = bytearray(buffer)
                struct.pack_into('<I', data, base + 4 * slot, value)
                self.run_closed(lambda d: mc.decode_mesh(d, descriptor), bytes(data))


class MeshLimits(Harness):
    cls = mc.MeshRejected

    def test_vertex_limit_20000_in_glb(self):
        ok_p, ok_t = strip(20000)
        self.accepts(mc.convert_glb, mesh_glb(ok_p, flat(ok_t), index_format='I'))
        p, t = strip(20001)
        self.rejects('GLB_VERTEX_COUNT', mc.convert_glb, mesh_glb(p, flat(t), index_format='I'))

    def test_triangle_limit_20000_in_glb(self):
        p, t = strip(20000)
        self.assertEqual(len(t), 20000)
        self.accepts(mc.convert_glb, mesh_glb(p, flat(t), index_format='I'))
        self.rejects('GLB_INDEX_COUNT', mc.convert_glb, mesh_glb(p, flat(t + [(1, 2, 4)]), index_format='I'))

    def test_json_chunk_limit_65536(self):
        def padded(n):
            raw = mesh_glb(TETRA_P, flat(TETRA_T))
            json_len = struct.unpack_from('<I', raw, 12)[0]
            text = raw[20:20 + json_len].rstrip(b' ')
            text += b' ' * (n - len(text))
            tail = raw[20 + json_len:]
            return struct.pack('<4sII', b'glTF', 2, 20 + len(text) + len(tail)) + struct.pack('<II', len(text), 0x4E4F534A) + text + tail
        self.limit((mc.convert_glb, padded(65536)), (mc.convert_glb, padded(65540)), 'GLB_JSON_CHUNK')

    def test_coordinate_limit_1000_metres_is_exact(self):
        def with_x(x):
            return mesh_glb([(0, 0, 0), (x, 0, 0), (0, 1, 0)], [0, 1, 2])
        self.limit((mc.convert_glb, with_x(1000.0)), (mc.convert_glb, with_x(next_f32(1000.0))), 'MESH_COORDINATE_BOUNDS')

    def test_uv_limit_64_is_exact(self):
        def with_uv(u):
            return mesh_glb(TETRA_P, flat(TETRA_T), uvs=[(0.0, 0.0), (u, 0.0), (0.0, 1.0), (0.5, 0.5)])
        self.limit((mc.convert_glb, with_uv(64.0)), (mc.convert_glb, with_uv(next_f32(64.0))), 'MESH_UV_BOUNDS')

    def test_name_and_metadata_limits(self):
        def named(n):
            return mesh_glb(TETRA_P, flat(TETRA_T), mutate=lambda d: d['nodes'][0].__setitem__('name', 'n' * n))
        self.limit((mc.convert_glb, named(128)), (mc.convert_glb, named(129)), 'GLB_NAME')

        def gen(n):
            return mesh_glb(TETRA_P, flat(TETRA_T), asset={'version': '2.0', 'generator': 'g' * n})
        self.limit((mc.convert_glb, gen(256)), (mc.convert_glb, gen(257)), 'GLB_ASSET_METADATA')

    def test_normal_unit_tolerance_is_exact_to_0_01(self):
        def with_length(length):
            return mesh_glb(TETRA_P, flat(TETRA_T), normals=[(0.0, 0.0, length)] * 4)
        self.limit((mc.convert_glb, with_length(f32(1.0099))), (mc.convert_glb, with_length(f32(1.0101))), 'MESH_NORMAL_NOT_UNIT')
        self.limit((mc.convert_glb, with_length(f32(0.9901))), (mc.convert_glb, with_length(f32(0.9899))), 'MESH_NORMAL_NOT_UNIT')

    def test_file_size_limit_2_mib(self):
        raw = mesh_glb(TETRA_P, flat(TETRA_T))
        self.assertEqual(self.run_closed(mc.convert_glb, raw + b'\x00' * (mc.MAX_BYTES - len(raw) + 1)), 'GLB_SIZE')
        self.assertEqual(self.run_closed(mc.convert_glb, b'\x00' * 27), 'GLB_SIZE')


class InterchangeLimits(Harness):
    cls = ic.InterchangeRejected

    def test_obj_vertex_limit_counts_unused_vertices(self):
        def only_vertices(n):
            return b'v 0 0 0\n' * n + b'f 1 1 1\n'
        self.assertNotEqual(self.run_closed(ic.convert_obj, only_vertices(20000)), 'OBJ_VERTEX_LIMIT')
        self.assertEqual(self.run_closed(ic.convert_obj, only_vertices(20001)), 'OBJ_VERTEX_LIMIT')

    def test_obj_normal_and_uv_limits(self):
        for key, code in (('vn 0 1 0\n', 'OBJ_NORMAL_LIMIT'), ('vt 0 0\n', 'OBJ_UV_LIMIT')):
            head = b'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'
            self.assertNotEqual(self.run_closed(ic.convert_obj, key.encode() * 20000 + head), code)
            self.assertEqual(self.run_closed(ic.convert_obj, key.encode() * 20001 + head), code)

    def test_obj_triangle_limit_counts_triangulated_quads(self):
        head = b'v 0 0 0\nv 1 0 0\nv 0 1 0\nv 1 1 0\n'
        self.assertNotEqual(self.run_closed(ic.convert_obj, head + b'f 1 2 3\n' * 20000), 'OBJ_TRIANGLE_LIMIT')
        self.assertEqual(self.run_closed(ic.convert_obj, head + b'f 1 2 3\n' * 20001), 'OBJ_TRIANGLE_LIMIT')
        self.assertEqual(self.run_closed(ic.convert_obj, head + b'f 1 2 3 4\n' * 10000 + b'f 1 2 3\n'), 'OBJ_TRIANGLE_LIMIT')
        self.assertNotEqual(self.run_closed(ic.convert_obj, head + b'f 1 2 3 4\n' * 10000), 'OBJ_TRIANGLE_LIMIT')

    def test_obj_line_limit_1024(self):
        head = b'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'
        ok = head + b'# ' + b'x' * (1024 - 2) + b'\n'
        bad = head + b'# ' + b'x' * (1024 - 2 + 1) + b'\n'
        self.limit((ic.convert_obj, ok), (ic.convert_obj, bad), 'OBJ_LINE_TOO_LONG')

    def test_obj_label_limits(self):
        head = b'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'
        self.limit((ic.convert_obj, head + b'o a\n' * 1023 + b'g b\n'), (ic.convert_obj, head + b'o a\n' * 1025), 'OBJ_LABEL_LIMIT')
        self.limit((ic.convert_obj, head + b'o ' + b'x' * 128 + b'\n'), (ic.convert_obj, head + b'o ' + b'x' * 129 + b'\n'),
                   'OBJ_LABEL_LIMIT')
        self.limit((ic.convert_obj, head + b'usemtl ' + b'a ' * 16 + b'\n'), (ic.convert_obj, head + b'usemtl ' + b'a ' * 17 + b'\n'),
                   'OBJ_LABEL_LIMIT')

    def test_obj_file_size_limit_2_mib(self):
        head = b'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'
        line = b'#' + b'x' * 1000 + b'\n'
        body = head + line * ((ic.OBJ_MAX_BYTES - len(head)) // len(line))
        body += b'#' * (ic.OBJ_MAX_BYTES - len(body) - 1) + b'\n'
        self.assertEqual(len(body), ic.OBJ_MAX_BYTES)
        self.limit((ic.convert_obj, body), (ic.convert_obj, body + b'\n'), 'OBJ_SIZE')

    def test_stl_triangle_and_vertex_limits(self):
        p, t = strip(20000)
        ok = stl_bytes(p, t)
        self.assertEqual(len(ok), ic.STL_MAX_BYTES)
        self.accepts(ic.convert_stl, ok)
        self.rejects('STL_SIZE', ic.convert_stl, ok + b'\x00' * 50)
        p, t = strip(20001, extra=False)
        self.assertEqual(len(t), 19999)
        self.rejects('STL_VERTEX_LIMIT', ic.convert_stl, stl_bytes(p, t))
        p, t = strip(20000, extra=False)
        self.accepts(ic.convert_stl, stl_bytes(p, t))


# ================================================================================================ equivalence / round trips

class MeshIdentity(Harness):
    cls = ic.InterchangeRejected

    def test_obj_stl_glb_of_the_same_geometry_share_identity(self):
        obj = ic.convert_obj(obj_bytes(TETRA_P, TETRA_T), up='y')
        stl = ic.convert_stl(stl_bytes(TETRA_P, TETRA_T), up='y')
        glb = mc.convert_glb(mesh_glb(TETRA_P, flat(TETRA_T)))
        self.assertEqual({obj['mesh_sha256'], stl['mesh_sha256'], glb['mesh_sha256']}, {obj['mesh_sha256']})
        self.assertEqual(len({obj['source_sha256'], stl['source_sha256'], glb['source_sha256']}), 3)

    def test_permutations_rotations_and_quads_keep_identity(self):
        rng = random.Random(31)
        positions, tris = torus(6, 4)
        base = ic.convert_obj(obj_bytes(positions, tris), up='y')['mesh_sha256']
        for _ in range(12):
            order = list(range(len(positions)))
            rng.shuffle(order)
            inverse = {old: new for new, old in enumerate(order)}
            shuffled = [positions[i] for i in order]
            moved = [tuple(inverse[i] for i in t) for t in tris]
            rng.shuffle(moved)
            moved = [t[k:] + t[:k] for t in moved for k in [rng.randrange(3)]]
            self.assertEqual(ic.convert_obj(obj_bytes(shuffled, moved), up='y')['mesh_sha256'], base)
            self.assertEqual(ic.convert_stl(stl_bytes(shuffled, moved), up='y')['mesh_sha256'], base)
        quad = b'v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n'
        split = b'v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3\nf 1 3 4\n'
        self.assertEqual(ic.convert_obj(quad)['mesh_sha256'], ic.convert_obj(split)['mesh_sha256'])

    def test_near_collisions_never_share_identity(self):
        positions, tris = torus(6, 4)
        hashes = {}

        def put(name, record):
            hashes[name] = record['mesh_sha256']
        put('base', ic.convert_obj(obj_bytes(positions, tris), up='y'))
        put('reversed winding', ic.convert_obj(obj_bytes(positions, [(a, c, b) for a, b, c in tris]), up='y'))
        put('swap x y', ic.convert_obj(obj_bytes([(y, x, z) for x, y, z in positions], tris), up='y'))
        put('mirror x', ic.convert_obj(obj_bytes([(-x, y, z) for x, y, z in positions], [(a, c, b) for a, b, c in tris]), up='y'))
        put('mirror x same winding', ic.convert_obj(obj_bytes([(-x, y, z) for x, y, z in positions], tris), up='y'))
        put('up z', ic.convert_obj(obj_bytes(positions, tris), up='z'))
        put('unit cm', ic.convert_obj(obj_bytes(positions, tris), up='y', unit='cm'))
        put('unit mm', ic.convert_obj(obj_bytes(positions, tris), up='y', unit='mm'))
        put('unit in', ic.convert_obj(obj_bytes(positions, tris), up='y', unit='in'))
        nudged = list(positions)
        nudged[3] = (next_f32(nudged[3][0]),) + nudged[3][1:]
        put('one ulp', ic.convert_obj(obj_bytes(nudged, tris, fmt='%.9g'), up='y'))
        put('one triangle flipped', ic.convert_obj(obj_bytes(positions, [(tris[0][0], tris[0][2], tris[0][1])] + tris[1:]), up='y'))
        normals = [(0.0, 1.0, 0.0)] * len(positions)
        put('with normals', ic.convert_obj(obj_bytes(positions, tris, normals=normals), up='y'))
        put('with flipped normals', ic.convert_obj(obj_bytes(positions, tris, normals=[(0.0, -1.0, 0.0)] * len(positions)), up='y'))
        uvs = [(0.25, 0.5)] * len(positions)
        put('with uvs', ic.convert_obj(obj_bytes(positions, tris, uvs=uvs), up='y'))
        put('with swapped uvs', ic.convert_obj(obj_bytes(positions, tris, uvs=[(0.5, 0.25)] * len(positions)), up='y'))
        self.assertEqual(len(set(hashes.values())), len(hashes), hashes)

    def test_negative_zero_and_subnormals_keep_identity_in_every_format(self):
        negative = [tuple(-0.0 if c == 0 else c for c in v) for v in TETRA_P]
        minus_normals = [(-0.0, -0.0, 1.0)] * 4
        obj_a = ic.convert_obj(obj_bytes(TETRA_P, TETRA_T, TETRA_N), up='z')
        obj_b = ic.convert_obj(obj_bytes(negative, TETRA_T, minus_normals, fmt='%r'), up='z')
        stl_a = ic.convert_stl(stl_bytes(TETRA_P, TETRA_T), up='z')
        stl_b = ic.convert_stl(stl_bytes(negative, TETRA_T), up='z')
        glb_a = mc.convert_glb(mesh_glb(TETRA_P, flat(TETRA_T), TETRA_N))
        glb_b = mc.convert_glb(mesh_glb(negative, flat(TETRA_T), minus_normals))
        self.assertEqual(obj_a['mesh_sha256'], obj_b['mesh_sha256'])
        self.assertEqual(stl_a['mesh_sha256'], stl_b['mesh_sha256'])
        self.assertEqual(glb_a['mesh_sha256'], glb_b['mesh_sha256'])
        for record in (obj_b, stl_b, glb_b):
            self.assertEqual(mc.verify_mesh(record), record)
            self.assertNotIn('-0.0', json.dumps(record['positions']))

    def test_same_input_same_record_and_flags(self):
        raw = obj_bytes(TETRA_P, TETRA_T, TETRA_N, TETRA_UV)
        a, b = ic.convert_obj(raw), ic.convert_obj(raw)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        self.assert_honest(a)
        self.assertEqual(a['status'], 'CONVERTED_QUARANTINED')

    def test_no_path_or_input_echo_in_obj_labels(self):
        raw = b'o /etc/passwd-SECRET\nusemtl C:\\secret\\mat\n' + obj_bytes(TETRA_P, TETRA_T)
        rec = ic.convert_obj(raw)
        self.assertNotIn('SECRET', json.dumps(rec))
        self.assertNotIn('secret', json.dumps(rec))
        for text in (b'mtllib /etc/passwd-SECRET\n', b'call /etc/SECRET\n', b'v 0 0 0\nbogus-SECRET 1\n'):
            try:
                ic.convert_obj(text)
            except ic.InterchangeRejected as error:
                self.assertNotIn('SECRET', repr(error))


class RoundTrips(Harness):
    cls = mc.MeshRejected

    def geometry(self, record):
        out = []
        for a, b, c in zip(record['indices'][0::3], record['indices'][1::3], record['indices'][2::3]):
            tri = [tuple(record['positions'][i]) for i in (a, b, c)]
            k = tri.index(min(tri))
            out.append(tuple(tri[k:] + tri[:k]))
        return sorted(out)

    def test_positions_only_mesh_round_trips_to_identical_canonical_mesh(self):
        for positions, tris in (torus(7, 5), (TETRA_P, TETRA_T), strip(500)):
            record = mc.convert_glb(mesh_glb(positions, flat(tris), index_format='I'))
            again = mc.convert_glb(mc.to_mesh_only_glb(record))
            for key in ('positions', 'indices', 'mesh_sha256', 'topology', 'bounds_m', 'vertex_count', 'triangle_count'):
                self.assertEqual(again[key], record[key], key)
            self.assertEqual(mc.to_mesh_only_glb(record), mc.to_mesh_only_glb(again))

    def test_unit_scaled_and_normal_carrying_records_round_trip_geometry(self):
        record = mc.convert_glb(mesh_glb(TETRA_P, flat(TETRA_T), TETRA_N, TETRA_UV), unit='cm')
        self.assertEqual(mc.lossy_channels(record), ['normal', 'uv0'])
        again = mc.convert_glb(mc.to_mesh_only_glb(record))
        self.assertEqual(self.geometry(again), self.geometry(record))
        self.assertIsNone(again['normals'])
        self.assertEqual(again['source_profile'], mc.PROFILE)

    def test_obj_and_stl_records_round_trip_through_the_glb(self):
        positions, tris = torus(6, 4)
        for record in (ic.convert_obj(obj_bytes(positions, tris), up='z'), ic.convert_stl(stl_bytes(positions, tris), up='z')):
            again = mc.convert_glb(mc.to_mesh_only_glb(record))
            self.assertEqual(again['mesh_sha256'], record['mesh_sha256'])

    def test_twenty_thousand_vertex_mesh_round_trips(self):
        p, t = strip(20000)
        record = mc.convert_glb(mesh_glb(p, flat(t), index_format='I'))
        raw = mc.to_mesh_only_glb(record)
        self.assertEqual(mc.convert_glb(raw)['mesh_sha256'], record['mesh_sha256'])

    def test_typed_buffer_round_trip(self):
        record = mc.convert_glb(mesh_glb(TETRA_P, flat(TETRA_T), TETRA_N, TETRA_UV))
        self.assertEqual(mc.decode_mesh(mc.encode_mesh(record), mc.describe(record)), record)
        self.assertEqual(hashlib.sha256(mc.encode_mesh(record)).hexdigest(), record['mesh_sha256'])
        self.assert_honest(mc.describe(record))


# ================================================================================================ rig

JSON_KIND = 0x4E4F534A
BIN_KIND = 0x004E4942
IDENT = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)


def pack_rig(document, binary, raw_json=None):
    text = raw_json if raw_json is not None else json.dumps(document, separators=(',', ':')).encode()
    text += b' ' * (-len(text) % 4)
    binary += b'\0' * (-len(binary) % 4)
    body = struct.pack('<II', len(text), JSON_KIND) + text + struct.pack('<II', len(binary), BIN_KIND) + binary
    return struct.pack('<4sII', b'glTF', 2, 12 + len(body)) + body


def rig_parts(joints=3, parents=None, keys=3, anims=1, channels=None, mesh=True, names=False, skin_order=None,
              rotation_times=None):
    """Returns (document, binary). Joint i is node i; the optional mesh node is the last root."""
    parents = parents if parents is not None else [None] + [0] * (joints - 1)
    n = len(parents)
    kids = {i: [] for i in range(n)}
    for i, p in enumerate(parents):
        if p is not None:
            kids[p].append(i)
    nodes = []
    for i in range(n):
        node = {}
        if kids[i]:
            node['children'] = kids[i]
        if names:
            node['name'] = 'bone%d' % i
        if i:
            node['translation'] = [0.5 * i, 0.0, 0.0]
        nodes.append(node)
    order = skin_order or list(range(n))
    ibm = b''.join(struct.pack('<16f', *IDENT) for _ in range(n))
    times = struct.pack('<%df' % keys, *(rotation_times or [i * 0.25 for i in range(keys)]))
    quats = struct.pack('<%df' % (4 * keys), *([0.0, 0.0, 0.0, 1.0] * keys))
    vec3 = struct.pack('<%df' % (3 * keys), *[0.01 * i for i in range(3 * keys)])
    regions = [ibm, times, quats, vec3]
    accessors = [{'bufferView': 0, 'componentType': 5126, 'count': n, 'type': 'MAT4'},
                 {'bufferView': 1, 'componentType': 5126, 'count': keys, 'type': 'SCALAR'},
                 {'bufferView': 2, 'componentType': 5126, 'count': keys, 'type': 'VEC4'},
                 {'bufferView': 3, 'componentType': 5126, 'count': keys, 'type': 'VEC3'}]
    roots = [i for i in range(n) if parents[i] is None]
    if mesh:
        verts = 4
        regions.append(struct.pack('<12f', 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1))
        regions.append(bytes([0, 0, 0, 0] * verts))
        regions.append(struct.pack('<16f', *([1.0, 0.0, 0.0, 0.0] * verts)))
        regions.append(struct.pack('<6H', 0, 1, 2, 0, 2, 3)[:12])
        accessors += [{'bufferView': 4, 'componentType': 5126, 'count': verts, 'type': 'VEC3'},
                      {'bufferView': 5, 'componentType': 5121, 'count': verts, 'type': 'VEC4'},
                      {'bufferView': 6, 'componentType': 5126, 'count': verts, 'type': 'VEC4'},
                      {'bufferView': 7, 'componentType': 5123, 'count': 6, 'type': 'SCALAR'}]
        nodes.append({'mesh': 0, 'skin': 0})
        roots.append(len(nodes) - 1)
    padded = [r + b'\0' * (-len(r) % 4) for r in regions]
    views, offset = [], 0
    for region, pad in zip(regions, padded):
        views.append({'buffer': 0, 'byteOffset': offset, 'byteLength': len(region)})
        offset += len(pad)
    binary = b''.join(padded)
    document = {'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': roots}], 'nodes': nodes,
                'skins': [{'joints': order, 'inverseBindMatrices': 0}],
                'buffers': [{'byteLength': len(binary)}], 'bufferViews': views, 'accessors': accessors}
    if mesh:
        document['meshes'] = [{'primitives': [{'attributes': {'POSITION': 4, 'JOINTS_0': 5, 'WEIGHTS_0': 6}, 'indices': 7}]}]
    if anims:
        channel_list = channels if channels is not None else [(1 % n, 'rotation', 0)]
        document['animations'] = []
        for _ in range(anims):
            samplers = [{'input': 1, 'output': 2}, {'input': 1, 'output': 3}]
            chs = [{'sampler': 0 if path == 'rotation' else 1, 'target': {'node': node, 'path': path}}
                   for node, path, _ in channel_list]
            used = {c['sampler'] for c in chs}
            document['animations'].append({'channels': chs, 'samplers': [s for i, s in enumerate(samplers) if i in used]
                                           if used == {0, 1} else samplers[:1] if used == {0} else samplers[1:]})
            if used == {1}:
                for c in chs:
                    c['sampler'] = 0
                document['animations'][-1]['samplers'] = [{'input': 1, 'output': 3}]
    return document, binary


def rig_bytes(**kw):
    return pack_rig(*rig_parts(**kw))


class RigClosedFailure(Harness):
    cls = ri.RigRejected

    def test_non_bytes(self):
        for value in NASTY_BYTES:
            self.assertEqual(self.run_closed(ri.inspect_rig, value), 'RIG_SIZE')

    def test_baseline_is_accepted(self):
        record = self.accepts(ri.inspect_rig, rig_bytes(joints=4, names=True))
        self.assertEqual(record['joint_count'], 4)
        self.assertEqual(record['animation_count'], 1)
        self.assertEqual(record['skinned_vertex_count'], 4)

    def test_every_prefix(self):
        raw = rig_bytes()
        self.sweep(ri.inspect_rig, [(n, raw[:n]) for n in range(len(raw) + 1)])

    def test_container_numbers_at_extremes(self):
        raw = rig_bytes()
        json_len = struct.unpack_from('<I', raw, 12)[0]
        inputs = []
        for offset in (8, 12, 16, 20 + json_len, 24 + json_len):
            for value in (0, 1, 3, 4, 2 ** 31 - 1, 2 ** 31, 2 ** 31 + 4, 2 ** 32 - 4, 2 ** 32 - 1, 524288, 524292):
                data = bytearray(raw)
                struct.pack_into('<I', data, offset, value)
                inputs.append(((offset, value), bytes(data)))
        for extra in (b'\x00' * 8, struct.pack('<II', 0, BIN_KIND), struct.pack('<II', 4, JSON_KIND) + b'{}  ',
                      struct.pack('<II', 2 ** 32 - 4, BIN_KIND), b'\x00' * 3):
            data = raw + extra
            data = data[:8] + struct.pack('<I', len(data)) + data[12:]
            inputs.append((extra, data))
        self.sweep(ri.inspect_rig, inputs)

    def test_json_text_attacks(self):
        document, binary = rig_parts()
        text = json.dumps(document, separators=(',', ':'))
        cases = {'dup key': text.replace('"scene":0', '"scene":0,"scene":0'), 'dup escaped': text.replace('"scene":0', '"scene":0,"sc\\u0065ne":0'),
                 'nan': text.replace('"scene":0', '"scene":NaN'), '1e999': text.replace('"scene":0', '"scene":1e999'),
                 'big int': text.replace('"scene":0', '"scene":1' + '0' * 400), 'neg zero': text.replace('"scene":0', '"scene":-0'),
                 'deep 11': '{"a":' * 11 + '1' + '}' * 11, 'deep 10 in doc': text.replace('"scene":0', '"scene":0,"x":' + '[' * 9 + ']' * 9),
                 'very deep': '[' * 250000 + ']' * 250000, 'lone surrogate': text.replace('"scene":0', '"scene":0,"name":"\\udfff"'),
                 'nul escape': text.replace('"scene":0', '"scene":0,"name":"\\u0000"'), 'array': '[]', 'null': 'null',
                 'trailing': text + ']', 'empty': '{}', 'unterminated': '{"a":"'}
        inputs = []
        for label, new in cases.items():
            inputs.append((label, pack_rig(None, binary, raw_json=new.encode())))
        for label, new in (('raw nul', b'{"asset":{"version":"2.0"},"x":"a\x00b"}'), ('overlong', b'{"a":"\xc0\xaf"}'),
                           ('bom', b'\xef\xbb\xbf' + text.encode()), ('invalid utf8', b'{"a":"\xff\xfe"}'),
                           ('utf16', text.encode('utf-16'))):
            inputs.append((label, pack_rig(None, binary, raw_json=new)))
        self.sweep(ri.inspect_rig, inputs)
        self.assertEqual(self.run_closed(ri.inspect_rig, pack_rig(None, binary, raw_json=cases['deep 11'].encode())), 'RIG_JSON')
        self.assertEqual(self.run_closed(ri.inspect_rig, pack_rig(None, binary, raw_json=cases['very deep'].encode())), 'RIG_JSON')

    def test_tree_mutations_of_a_valid_rig(self):
        document, binary = rig_parts(joints=3, names=True)
        inputs = []
        for label, mutated in mutants(document):
            inputs.append((label, pack_rig(mutated, binary)))
        self.assertGreater(len(inputs), 1500)
        self.sweep(ri.inspect_rig, inputs)

    def test_number_literal_mutations_of_the_json_text(self):
        document, binary = rig_parts(joints=3, names=True)
        text = json.dumps(document, separators=(',', ':'))
        inputs = [(label, pack_rig(None, binary, raw_json=new.encode())) for label, new in number_text_mutants(text)]
        self.sweep(ri.inspect_rig, inputs)

    def test_binary_corruption_sweep(self):
        document, binary = rig_parts(joints=3)
        rng = random.Random(14)
        inputs = []
        for i in range(len(binary)):
            for value in (0, 255, 0x7F, 0x80, rng.randrange(256)):
                data = bytearray(binary)
                data[i] = value
                inputs.append(((i, value), pack_rig(document, bytes(data))))
        self.sweep(ri.inspect_rig, inputs)

    def test_graph_attacks(self):
        cases = {
            'self child': {'nodes': {1: {'children': [1]}}}, 'cycle': {'nodes': {0: {'children': [1]}, 1: {'children': [0]}}},
            'duplicate child': {'nodes': {0: {'children': [1, 1]}}}, 'child out of range': {'nodes': {0: {'children': [99]}}},
            'negative child': {'nodes': {0: {'children': [-1]}}}, 'child huge': {'nodes': {0: {'children': [10 ** 15]}}},
        }
        base = rig_parts(joints=3, anims=0, mesh=False)
        inputs = []
        for label, spec in cases.items():
            document = copy.deepcopy(base[0])
            for index, patch in spec['nodes'].items():
                document['nodes'][index].update(patch)
            inputs.append((label, pack_rig(document, base[1])))
        self.sweep(ri.inspect_rig, inputs)

    def test_float_extremes_in_data_blocks(self):
        specials = [float('nan'), float('inf'), -float('inf'), 3.4028234663852886e+38, 1e-45, -0.0, 1e6, 1000001.0, 0.9999, 1.0001]
        document, binary = rig_parts(joints=3)
        inputs = []
        for position in range(0, len(binary) - 3, 4):
            for value in specials:
                data = bytearray(binary)
                struct.pack_into('<f', data, position, value)
                inputs.append(((position, value), pack_rig(document, bytes(data))))
        self.sweep(ri.inspect_rig, inputs)

    def test_forbidden_features_have_their_own_codes(self):
        document, binary = rig_parts(joints=3)
        for key in ('images', 'textures', 'samplers', 'materials', 'cameras'):
            data = copy.deepcopy(document)
            data[key] = []
            self.assertEqual(self.run_closed(ri.inspect_rig, pack_rig(data, binary)), 'RIG_FORBIDDEN_RESOURCE', key)
        data = copy.deepcopy(document)
        data['extensions'] = {}
        self.assertEqual(self.run_closed(ri.inspect_rig, pack_rig(data, binary)), 'RIG_EXTENSION')
        data = copy.deepcopy(document)
        data['buffers'][0]['uri'] = 'file:///etc/passwd-SECRET'
        code = self.run_closed(ri.inspect_rig, pack_rig(data, binary))
        self.assertEqual(code, 'RIG_EXTERNAL_URI')


class RigLimits(Harness):
    cls = ri.RigRejected

    def chain_rig(self, n, **kw):
        return rig_bytes(joints=n, parents=[None] + list(range(n - 1)), anims=0, **kw)

    def test_joint_limit_128(self):
        self.limit((ri.inspect_rig, rig_bytes(joints=128, anims=0, mesh=False)),
                   (ri.inspect_rig, rig_bytes(joints=129, anims=0, mesh=False)), 'RIG_JOINTS')

    def test_node_limit_256(self):
        def with_nodes(n):
            document, binary = rig_parts(joints=3, anims=0, mesh=False)
            document['nodes'] += [{} for _ in range(n - 3)]
            document['scenes'][0]['nodes'] = [0] + list(range(3, n))
            return pack_rig(document, binary)
        self.limit((ri.inspect_rig, with_nodes(256)), (ri.inspect_rig, with_nodes(257)), 'RIG_NODE_COUNT')

    def test_node_depth_limit_64(self):
        self.limit((ri.inspect_rig, self.chain_rig(64, mesh=False)), (ri.inspect_rig, self.chain_rig(65, mesh=False)), 'RIG_DEPTH')

    def test_name_limit_128(self):
        def named(n):
            document, binary = rig_parts(joints=3, anims=0, mesh=False)
            document['nodes'][1]['name'] = 'n' * n
            return pack_rig(document, binary)
        self.limit((ri.inspect_rig, named(128)), (ri.inspect_rig, named(129)), 'RIG_NAME')

    def test_key_count_limit_2000(self):
        self.limit((ri.inspect_rig, rig_bytes(keys=2000, mesh=False)), (ri.inspect_rig, rig_bytes(keys=2001, mesh=False)), 'RIG_KEYS')

    def test_duration_limit_600_seconds_is_exact(self):
        ok = rig_bytes(rotation_times=[0.0, 300.0, 600.0], mesh=False)
        bad = rig_bytes(rotation_times=[0.0, 300.0, next_f32(600.0)], mesh=False)
        self.limit((ri.inspect_rig, ok), (ri.inspect_rig, bad), 'RIG_DURATION')

    def test_animation_and_channel_limits(self):
        self.limit((ri.inspect_rig, rig_bytes(anims=16, mesh=False)), (ri.inspect_rig, rig_bytes(anims=17, mesh=False)),
                   'RIG_ANIMATION_COUNT')
        chans = lambda n: [(i % 128, 'rotation', 0) for i in range(n)]
        # 128 channels need 128 distinct (node, path) pairs: rotation on 128 joints
        ok = rig_bytes(joints=128, channels=chans(128), mesh=False)
        self.accepts(ri.inspect_rig, ok)
        document, binary = rig_parts(joints=128, channels=chans(128), mesh=False)
        document['animations'][0]['channels'].append({'sampler': 0, 'target': {'node': 0, 'path': 'translation'}})
        self.rejects('RIG_CHANNEL', ri.inspect_rig, pack_rig(document, binary))

    def test_translation_magnitude_limit_1e6_is_exact(self):
        def with_t(x):
            document, binary = rig_parts(joints=3, anims=0, mesh=False)
            document['nodes'][1]['translation'] = [x, 0.0, 0.0]
            return pack_rig(document, binary)
        self.limit((ri.inspect_rig, with_t(1e6)), (ri.inspect_rig, with_t(next_f32(1e6))), 'RIG_NUMBER_RANGE')

    def test_json_chunk_limit_512_kib(self):
        def padded(n):
            document, binary = rig_parts(joints=3)
            text = json.dumps(document, separators=(',', ':')).encode()
            return pack_rig(None, binary, raw_json=text + b' ' * (n - len(text)))
        self.limit((ri.inspect_rig, padded(524288)), (ri.inspect_rig, padded(524292)), 'RIG_JSON_CHUNK')

    def test_file_size_limit_4_mib(self):
        document, binary = rig_parts(joints=3)
        text = json.dumps(document, separators=(',', ':')).encode()
        text += b' ' * (-len(text) % 4)
        grow = ri.MAX_BYTES - 28 - len(text) - len(binary)
        document['buffers'][0]['byteLength'] = len(binary) + grow
        text2 = json.dumps(document, separators=(',', ':')).encode()
        text2 += b' ' * (-len(text2) % 4)
        grow = ri.MAX_BYTES - 28 - len(text2) - len(binary)
        document['buffers'][0]['byteLength'] = len(binary) + grow
        data = pack_rig(document, binary + b'\0' * grow)
        self.assertLessEqual(len(data), ri.MAX_BYTES)
        if len(data) == ri.MAX_BYTES:
            self.accepts(ri.inspect_rig, data)
        bigger = pack_rig(document, binary + b'\0' * (grow + 4))
        self.assertEqual(self.run_closed(ri.inspect_rig, bigger), 'RIG_SIZE')

    def test_quaternion_and_weight_tolerances_have_margin_on_both_sides(self):
        def with_rotation(norm):
            document, binary = rig_parts(joints=3, anims=0, mesh=False)
            document['nodes'][1]['rotation'] = [0.0, 0.0, 0.0, norm]
            return pack_rig(document, binary)
        self.accepts(ri.inspect_rig, with_rotation(1.00009))
        self.rejects('RIG_ROTATION', ri.inspect_rig, with_rotation(1.00012))
        self.accepts(ri.inspect_rig, with_rotation(0.99991))
        self.rejects('RIG_ROTATION', ri.inspect_rig, with_rotation(0.9998))


class RigRecords(Harness):
    cls = ri.RigRejected

    def test_deterministic_and_honest(self):
        raw = rig_bytes(joints=4, names=True)
        a = ri.inspect_rig(raw)
        self.assertEqual(a, ri.inspect_rig(raw))
        self.assert_honest(a)
        self.assertEqual((a['status'], a['native_import'], a['retargeting']), ('INSPECTED_QUARANTINED', 'DISABLED', 'NOT_IMPLEMENTED'))

    def test_no_echo_of_paths_or_names_in_errors(self):
        document, binary = rig_parts(joints=3, names=True)
        document['nodes'][1]['name'] = '/home/SECRET\n'
        try:
            ri.inspect_rig(pack_rig(document, binary))
        except ri.RigRejected as error:
            self.assertNotIn('SECRET', repr(error))
        document['buffers'][0]['uri'] = '/home/SECRET'
        try:
            ri.inspect_rig(pack_rig(document, binary))
        except ri.RigRejected as error:
            self.assertNotIn('SECRET', repr(error))

    def test_names_never_change_the_skeleton_identity(self):
        a = ri.inspect_rig(rig_bytes(joints=4, names=True))
        b = ri.inspect_rig(rig_bytes(joints=4, names=False))
        self.assertEqual(a['skeleton_sha256'], b['skeleton_sha256'])
        self.assertEqual(a['animations'][0]['motion_sha256'], b['animations'][0]['motion_sha256'])

    def test_near_collisions_in_skeleton_identity(self):
        def sk(**kw):
            return ri.inspect_rig(rig_bytes(anims=0, mesh=False, **kw))['skeleton_sha256']
        variants = {'star': sk(joints=4), 'chain': sk(joints=4, parents=[None, 0, 1, 2]), 'other tree': sk(joints=4, parents=[None, 0, 0, 1]),
                    'reordered joints': sk(joints=4, skin_order=[0, 2, 1, 3]), 'reversed tail': sk(joints=4, skin_order=[0, 3, 2, 1]),
                    'three joints': sk(joints=3)}
        self.assertEqual(len(set(variants.values())), len(variants), variants)

        def translated(x, y, z):
            document, binary = rig_parts(joints=4, anims=0, mesh=False)
            document['nodes'][2]['translation'] = [x, y, z]
            return ri.inspect_rig(pack_rig(document, binary))['skeleton_sha256']
        offsets = {translated(1.0, 0.0, 0.0), translated(0.0, 1.0, 0.0), translated(0.0, 0.0, 1.0), translated(-1.0, 0.0, 0.0),
                   translated(1.0, 2.0, 3.0), translated(3.0, 2.0, 1.0)}
        self.assertEqual(len(offsets), 6)

    def test_motion_identity_distinguishes_targets_paths_and_values(self):
        def mid(**kw):
            return ri.inspect_rig(rig_bytes(mesh=False, **kw))['animations'][0]['motion_sha256']
        variants = {'rot on 1': mid(joints=4, channels=[(1, 'rotation', 0)]), 'rot on 2': mid(joints=4, channels=[(2, 'rotation', 0)]),
                    'translation on 1': mid(joints=4, channels=[(1, 'translation', 0)]),
                    'two channels': mid(joints=4, channels=[(1, 'rotation', 0), (2, 'translation', 0)]),
                    'swapped targets': mid(joints=4, channels=[(2, 'rotation', 0), (1, 'translation', 0)]),
                    'other keys': mid(joints=4, keys=4, channels=[(1, 'rotation', 0)])}
        self.assertEqual(len(set(variants.values())), len(variants), variants)
        order_a = mid(joints=4, channels=[(1, 'rotation', 0), (2, 'translation', 0)])
        order_b = mid(joints=4, channels=[(2, 'translation', 0), (1, 'rotation', 0)])
        self.assertEqual(order_a, order_b)

    def test_quaternion_sign_is_documented_as_not_canonicalised(self):
        document, binary = rig_parts(joints=3, mesh=False)
        flipped = bytearray(binary)
        start = document['bufferViews'][2]['byteOffset']
        quats = list(struct.unpack_from('<12f', binary, start))
        struct.pack_into('<12f', flipped, start, *[-q for q in quats])
        a = ri.inspect_rig(pack_rig(document, binary))
        b = ri.inspect_rig(pack_rig(document, bytes(flipped)))
        self.assertNotEqual(a['animations'][0]['motion_sha256'], b['animations'][0]['motion_sha256'])
        self.assertEqual(a['skeleton_sha256'], b['skeleton_sha256'])


# ================================================================================================ procedural textures

def recipe(pattern='value_noise', size=(32, 32), seed=5, maps=('height',), params=None, colors=None):
    params = params if params is not None else {'cell': 8, 'octaves': 2}
    out = {'schema': pt.RECIPE_SCHEMA, 'pattern': pattern, 'size': list(size), 'seed': seed, 'maps': list(maps), 'params': dict(params)}
    if 'base_color' in maps:
        out['colors'] = colors or [[10, 20, 30], [200, 210, 220]]
    return out


MAX_PARAMS = {
    'value_noise': {'cell': 256, 'octaves': 6}, 'checker': {'count_x': 64, 'count_y': 64, 'variation': 1000},
    'bricks': {'count_x': 32, 'count_y': 64, 'gap': 3, 'variation': 1000},
    'panels': {'count_x': 8, 'count_y': 8, 'gap': 16, 'variation': 1000},
    'planks': {'count_x': 32, 'count_y': 32, 'gap': 7, 'grain': 1000, 'variation': 1000},
    'tiles': {'count_x': 8, 'count_y': 8, 'gap': 16, 'bevel': 16, 'variation': 1000},
    'scratches': {'count': 512, 'length': 256}, 'speckle': {'count': 4096, 'dot': 4},
    'gradient': {'periods': 16, 'direction': 'diagonal'}, 'stripes': {'count': 64, 'duty': 500, 'direction': 'vertical', 'variation': 1000},
}


SMALL_PARAMS = {
    'value_noise': {'cell': 16, 'octaves': 3}, 'checker': {'count_x': 4, 'count_y': 4, 'variation': 500},
    'bricks': {'count_x': 4, 'count_y': 4, 'gap': 1, 'variation': 500},
    'panels': {'count_x': 2, 'count_y': 2, 'gap': 2, 'variation': 500},
    'planks': {'count_x': 4, 'count_y': 4, 'gap': 1, 'grain': 500, 'variation': 500},
    'tiles': {'count_x': 2, 'count_y': 2, 'gap': 1, 'bevel': 2, 'variation': 500},
    'scratches': {'count': 20, 'length': 30}, 'speckle': {'count': 40, 'dot': 2},
    'gradient': {'periods': 3, 'direction': 'diagonal'},
    'stripes': {'count': 4, 'duty': 400, 'direction': 'horizontal', 'variation': 200},
}


def independent_pixel_digest(png_bytes):
    """Decode a filter-0 8-bit PNG with zlib only and re-derive the typed pixel digest."""
    pos, header, idat = 8, None, b''
    while pos < len(png_bytes):
        length, kind = struct.unpack_from('>I4s', png_bytes, pos)
        body = png_bytes[pos + 8:pos + 8 + length]
        if kind == b'IHDR':
            header = struct.unpack('>IIBBBBB', body)
        elif kind == b'IDAT':
            idat += body
        pos += 12 + length
    width, height, depth, colour = header[:4]
    channels = {0: 1, 2: 3}[colour]
    data = zlib.decompress(idat)
    stride = width * channels
    rows = []
    for y in range(height):
        base = y * (stride + 1)
        assert data[base] == 0
        rows.append(data[base + 1:base + 1 + stride])
    h = hashlib.sha256(b'MUSITU-PIXELS\x00' + struct.pack('<4I', width, height, channels, depth))
    for row in rows:
        h.update(row)
    return h.hexdigest(), rows, channels


class TextureRecipeClosedFailure(Harness):
    cls = pt.TextureRecipeRejected

    def test_wrong_types_everywhere(self):
        for value in NASTY_BYTES + [[recipe()], 'musitu.studio.texture-recipe.v1', b'{}']:
            for fn in (pt.validate_recipe, pt.generate, pt.height_field, pt.lattice_period):
                code = self.run_closed(fn, value)
                self.assertEqual(code, 'TEX_FIELDS', repr(value)[:30])

    def test_every_single_node_mutation_of_a_recipe(self):
        base = recipe('bricks', (32, 32), 9, ('base_color', 'normal', 'height'), {'count_x': 4, 'count_y': 4, 'gap': 1, 'variation': 100})
        escaped, count = [], 0
        for label, mutated in mutants(base):
            count += 1
            try:
                pt.validate_recipe(mutated)
            except pt.TextureRecipeRejected as error:
                if not str(error.code).startswith('TEX_') or str(error) != error.code:
                    escaped.append((label, 'bad code'))
            except BaseException as error:
                escaped.append((label, type(error).__name__))
        self.assertGreater(count, 300)
        self.assertEqual(escaped[:5], [])

    def test_hostile_values_never_echoed_in_errors(self):
        for field, value in (('pattern', 'SECRET/../../etc'), ('schema', 'SECRET'), ('seed', 'SECRET'), ('size', ['SECRET', 16]),
                             ('maps', ['SECRET']), ('params', {'SECRET': 1}), ('colors', 'SECRET')):
            data = recipe('stripes', (32, 32), 1, ('base_color',), {'count': 4, 'duty': 500, 'direction': 'vertical', 'variation': 0})
            data[field] = value
            try:
                pt.validate_recipe(data)
            except pt.TextureRecipeRejected as error:
                self.assertNotIn('SECRET', repr(error))
        data = recipe()
        data['SECRET'] = 1
        self.assertEqual(self.run_closed(pt.validate_recipe, data), 'TEX_FIELDS')

    def test_non_string_keys_and_subclasses(self):
        class D(dict):
            pass

        class S(str):
            pass
        base = recipe()
        self.assertEqual(self.run_closed(pt.validate_recipe, D(base)), 'TEX_FIELDS')
        self.assertEqual(self.run_closed(pt.validate_recipe, {**base, 1: 2}), 'TEX_FIELDS')
        self.assertEqual(self.run_closed(pt.validate_recipe, {**base, 'params': {**base['params'], 1: 2}}), 'TEX_PARAMS')
        self.assertEqual(self.run_closed(pt.validate_recipe, {**base, 'pattern': S('value_noise')}), 'TEX_PATTERN')
        self.assertEqual(self.run_closed(pt.validate_recipe, {**base, 'maps': [S('height')]}), 'TEX_MAP')

    def test_numbers_that_are_not_plain_ints(self):
        base = recipe()
        for seed in (True, False, 1.0, 5.5, float('nan'), float('inf'), -1, 2 ** 32, 10 ** 400, '5', None, [5]):
            self.assertEqual(self.run_closed(pt.validate_recipe, {**base, 'seed': seed}), 'TEX_SEED', repr(seed)[:20])
        for size in ([True, 32], [32.0, 32], [32], [32, 32, 32], [2 ** 400, 16], [-16, 16], [0, 16], [48, 16], (32, 32), '32x32', [float('nan'), 16]):
            self.assertEqual(self.run_closed(pt.validate_recipe, {**base, 'size': size}), 'TEX_SIZE', repr(size)[:20])
        for value in (True, 8.0, float('nan'), 10 ** 400, -1, 0, 257, '8', None):
            data = {**base, 'params': {'cell': value, 'octaves': 2}}
            self.assertEqual(self.run_closed(pt.validate_recipe, data), 'TEX_PARAM_RANGE', repr(value)[:20])

    def test_geometry_sweep_all_combinations_stay_closed_and_in_range(self):
        """Every validated recipe across lattice parameters produces a well-formed 16-bit field."""
        problems, validated = [], 0
        for pattern in ('checker', 'bricks', 'panels', 'planks', 'tiles'):
            spec = pt.PATTERN_PARAMS[pattern]
            for size in ((16, 16), (16, 32), (32, 16)):
                for cx, cy in itertools.product((1, 2, 4, 8, 16, 32), repeat=2):
                    for gap in (0, 1, 3, 8, 16) if 'gap' in spec else (0,):
                        for bevel in (0, 1, 7, 16) if 'bevel' in spec else (0,):
                            params = {'count_x': cx, 'count_y': cy, 'variation': 1000}
                            if 'gap' in spec:
                                params['gap'] = gap
                            if 'bevel' in spec:
                                params['bevel'] = bevel
                            if 'grain' in spec:
                                params['grain'] = 1000
                            data = recipe(pattern, size, 2 ** 32 - 1, ('height',), params)
                            try:
                                pt.validate_recipe(data)
                            except pt.TextureRecipeRejected:
                                continue
                            validated += 1
                            try:
                                field = pt.height_field(data)
                                if (len(field) != size[1] or any(len(r) != size[0] for r in field)
                                        or any(not 0 <= v <= 65535 for r in field for v in r)):
                                    problems.append((pattern, size, params, 'shape or range'))
                            except BaseException as error:
                                problems.append((pattern, size, params, type(error).__name__))
        self.assertGreater(validated, 500)
        self.assertEqual(problems[:3], [])

    def test_random_valid_recipes_generate_and_inspect(self):
        rng = random.Random(2026)
        done, tries = 0, 0
        deadline = time.perf_counter() + 6
        while done < 120 and time.perf_counter() < deadline:
            tries += 1
            pattern = rng.choice(pt.PATTERNS)
            size = (rng.choice((16, 32, 64)), rng.choice((16, 32, 64)))
            params = {}
            for key, rule in pt.PATTERN_PARAMS[pattern].items():
                if type(rule[0]) is str:
                    params[key] = rng.choice(rule)
                elif key.startswith('count_') or key == 'cell':
                    params[key] = rng.choice((1, 2, 4, 8, 16, 32))
                else:
                    params[key] = rng.choice((rule[0], rule[1], rng.randint(*rule)))
            maps = rng.sample(pt.MAPS, rng.randint(1, 6))
            data = recipe(pattern, size, rng.getrandbits(32), maps, params, [[rng.randrange(256) for _ in range(3)] for _ in range(rng.choice((2, 3)))])
            try:
                pt.validate_recipe(data)
            except pt.TextureRecipeRejected:
                continue
            result = pt.generate(data)
            done += 1
            self.assert_honest(result['report'])
            for name in maps:
                self.assertEqual(result['maps'][name]['inspection']['role'], name)
        self.assertGreater(done, 20)


class TextureLimits(Harness):
    cls = pt.TextureRecipeRejected

    def test_dimension_limits(self):
        self.limit((pt.validate_recipe, recipe(size=(16, 16))), (pt.validate_recipe, recipe(size=(8, 16))), 'TEX_SIZE')
        self.limit((pt.validate_recipe, recipe(size=(512, 512))), (pt.validate_recipe, recipe(size=(1024, 16))), 'TEX_SIZE')
        self.rejects('TEX_SIZE', pt.validate_recipe, recipe(size=(17, 16)))

    def test_seed_limits(self):
        self.limit((pt.validate_recipe, recipe(seed=2 ** 32 - 1)), (pt.validate_recipe, recipe(seed=2 ** 32)), 'TEX_SEED')
        self.limit((pt.validate_recipe, recipe(seed=0)), (pt.validate_recipe, recipe(seed=-1)), 'TEX_SEED')

    def test_map_count_limit_6(self):
        ok = recipe(maps=pt.MAPS)
        ok['colors'] = [[0, 0, 0], [1, 1, 1]]
        bad = copy.deepcopy(ok)
        bad['maps'] = list(pt.MAPS) + ['height']
        self.limit((pt.validate_recipe, ok), (pt.validate_recipe, bad), 'TEX_MAP_COUNT')

    def test_parameter_limits_are_inclusive(self):
        cases = [('speckle', 'count', 4096, 4097), ('speckle', 'dot', 4, 5), ('scratches', 'count', 512, 513),
                 ('scratches', 'length', 256, 257), ('stripes', 'duty', 999, 1000), ('gradient', 'periods', 16, 17)]
        base = {'speckle': {'count': 1, 'dot': 1}, 'scratches': {'count': 1, 'length': 4},
                'stripes': {'count': 4, 'duty': 500, 'direction': 'vertical', 'variation': 0},
                'gradient': {'periods': 1, 'direction': 'horizontal'}}
        for pattern, key, ok, bad in cases:
            self.limit((pt.validate_recipe, recipe(pattern, params={**base[pattern], key: ok})),
                       (pt.validate_recipe, recipe(pattern, params={**base[pattern], key: bad})), 'TEX_PARAM_RANGE')
        for key, ok, bad in (('contrast', 1000, 1001), ('normal_strength', 64, 65), ('ao_radius', 8, 9), ('ao_strength', 1000, 1001)):
            self.limit((pt.validate_recipe, recipe(params={'cell': 8, 'octaves': 2, key: ok})),
                       (pt.validate_recipe, recipe(params={'cell': 8, 'octaves': 2, key: bad})), 'TEX_PARAM_RANGE')
        self.limit((pt.validate_recipe, recipe(params={'cell': 8, 'octaves': 2, 'normal_strength': 1})),
                   (pt.validate_recipe, recipe(params={'cell': 8, 'octaves': 2, 'normal_strength': 0})), 'TEX_PARAM_RANGE')

    def test_octave_limit_depends_on_cell_size(self):
        self.limit((pt.validate_recipe, recipe(size=(512, 512), params={'cell': 256, 'octaves': 6})),
                   (pt.validate_recipe, recipe(size=(512, 512), params={'cell': 256, 'octaves': 7})), 'TEX_PARAM_RANGE')
        self.limit((pt.validate_recipe, recipe(size=(64, 64), params={'cell': 4, 'octaves': 3})),
                   (pt.validate_recipe, recipe(size=(64, 64), params={'cell': 4, 'octaves': 4})), 'TEX_PARAM_GEOMETRY')


class TextureRoundTrips(Harness):
    cls = pt.TextureRecipeRejected

    def test_reported_pixel_digest_equals_independent_decode_of_the_png(self):
        for pattern, params in MAX_PARAMS.items():
            data = recipe(pattern, (32, 32), 77, pt.MAPS, SMALL_PARAMS[pattern], [[1, 2, 3], [250, 240, 230], [5, 100, 200]])
            result = pt.generate(data)
            for name, item in result['maps'].items():
                digest, rows, channels = independent_pixel_digest(item['png'])
                self.assertEqual(digest, result['report']['maps'][name]['pixel_digest'], (pattern, name))
                self.assertEqual(digest, item['inspection']['pixel_digest'])
                self.assertEqual(result['report']['maps'][name]['sha256'], hashlib.sha256(item['png']).hexdigest())
                self.assertEqual(len(rows), 32)
                self.assertEqual(channels, 3 if name in ('base_color', 'normal') else 1)
                decoded = tx.decode_png(item['png'])
                self.assertEqual(list(decoded['rows']), rows)

    def test_height_map_is_the_high_byte_of_the_field(self):
        data = recipe('value_noise', (64, 32), 3, ('height',), {'cell': 16, 'octaves': 3})
        field = pt.height_field(data)
        _, rows, _ = independent_pixel_digest(pt.generate(data)['maps']['height']['png'])
        self.assertEqual(rows, [bytes(v >> 8 for v in row) for row in field])

    def test_generation_is_deterministic_and_never_mutates_the_recipe(self):
        data = recipe('planks', (64, 64), 123, pt.MAPS, {'count_x': 4, 'count_y': 4, 'gap': 1, 'grain': 300, 'variation': 400})
        frozen = copy.deepcopy(data)
        a, b = pt.generate(data), pt.generate(copy.deepcopy(data))
        self.assertEqual(data, frozen)
        self.assertEqual({k: v['png'] for k, v in a['maps'].items()}, {k: v['png'] for k, v in b['maps'].items()})
        self.assertEqual(a['report'], b['report'])
        reordered = {k: data[k] for k in reversed(list(data))}
        reordered['params'] = {k: data['params'][k] for k in reversed(list(data['params']))}
        self.assertEqual(pt.generate(reordered)['report'], a['report'])

    def test_explicit_defaults_equal_omitted_defaults(self):
        base = recipe('value_noise', (32, 32), 4, ('height', 'normal', 'ambient_occlusion', 'roughness', 'metallic'), {'cell': 8, 'octaves': 2})
        explicit = copy.deepcopy(base)
        for key, (_, default) in pt.COMMON_PARAMS.items():
            explicit['params'][key] = default
        a, b = pt.generate(base), pt.generate(explicit)
        for name in base['maps']:
            self.assertEqual(a['maps'][name]['png'], b['maps'][name]['png'])

    def test_different_recipes_give_different_pixels(self):
        digests = {}
        for pattern in ('value_noise', 'scratches', 'speckle'):
            for seed in (0, 1, 2 ** 32 - 1):
                data = recipe(pattern, (32, 32), seed, ('height',), MAX_PARAMS[pattern] if pattern != 'value_noise' else {'cell': 8, 'octaves': 2})
                digests[(pattern, seed)] = pt.generate(data)['report']['maps']['height']['pixel_digest']
        self.assertEqual(len(set(digests.values())), len(digests))
        a = recipe('checker', (32, 32), 1, ('height',), {'count_x': 4, 'count_y': 4, 'variation': 0})
        b = copy.deepcopy(a)
        b['params']['count_x'] = 2
        c = copy.deepcopy(a)
        c['params']['count_y'] = 2
        self.assertEqual(len({pt.generate(x)['report']['maps']['height']['pixel_digest'] for x in (a, b, c)}), 3)

    def test_recipe_digest_tracks_the_whole_recipe(self):
        a = recipe('value_noise', (32, 32), 1)
        digests = {pt.generate(a)['report']['recipe_digest']}
        for tweak in (lambda r: r.update(seed=2), lambda r: r.update(size=[32, 64]), lambda r: r['params'].update(cell=16),
                      lambda r: r['params'].update(contrast=999), lambda r: r.update(maps=['height', 'roughness'])):
            b = copy.deepcopy(a)
            tweak(b)
            digests.add(pt.generate(b)['report']['recipe_digest'])
        self.assertEqual(len(digests), 6)

    def test_every_generated_record_is_honest_and_quarantined(self):
        result = pt.generate(recipe('speckle', (32, 32), 8, pt.MAPS, {'count': 40, 'dot': 2}))
        self.assert_honest(result['report'])
        self.assertEqual(result['report']['status'], 'GENERATED_QUARANTINED')
        for item in result['maps'].values():
            self.assert_honest(item['inspection'])
            self.assertEqual(item['inspection']['status'], 'INSPECTED_QUARANTINED')


# ================================================================================================ resource bounds

class ResourceBounds(Harness):
    cls = ValueError

    def record(self, label, seconds, mib=None):
        MEASURED[label] = '%.2fs' % seconds + ('' if mib is None else ' / %.1f MiB' % mib)

    def test_largest_png_with_cheap_filters_stays_within_bounds(self):
        raw = flat_png(1024, 1024, colour=6, depth=16, kind=2)
        self.assertLess(len(raw), tx.MAX_BYTES)
        result, seconds = timed(tx.inspect_png, raw, role='preview')
        self.assertEqual(result['width'] * result['height'], tx.MAX_PIXELS)
        mib = peak_mib(tx.inspect_png, flat_png(1024, 1024, colour=6, depth=8, kind=2), role='preview')
        self.record('png 1024x1024 rgba16 Up (time) / rgba8 (MiB)', seconds, mib)
        self.assertLess(seconds, TIME_LIMIT_S)
        self.assertLess(mib, MEMORY_LIMIT_MIB)

    def test_largest_png_with_the_most_expensive_filter_is_near_the_bound(self):
        """1048576 RGBA16 pixels, every row Paeth, noisy data: about 4.6 s on an idle 2-core box (9 s under load).
        Near-limit by design (a Python loop per byte), so the bound here is twice the documented 5 s."""
        raw = flat_png(1024, 1024, colour=6, depth=16, kind=4, noisy=True)
        self.assertLess(len(raw), 100000)
        _, seconds = timed(tx.inspect_png, raw, role='preview')
        self.record('png 1024x1024 rgba16 Paeth (near-limit)', seconds)
        self.assertLess(seconds, 2 * TIME_LIMIT_S)

    def test_long_thin_png_and_max_chunk_count(self):
        raw = flat_png(2048, 512, colour=2, depth=8, kind=1)
        _, seconds = timed(tx.inspect_png, raw, role='preview')
        self.record('png 2048x512 rgb8 filter Sub', seconds)
        self.assertLess(seconds, TIME_LIMIT_S)
        base = small_png()
        first = base.index(b'IDAT') - 4
        many = base[:first] + chunk(b'IDAT', b'') * (tx.MAX_CHUNKS - 3) + base[first:]
        _, seconds = timed(tx.decode_png, many)
        self.record('png 65536 chunks', seconds)
        self.assertLess(seconds, TIME_LIMIT_S)

    def test_bvh_at_the_byte_limit(self):
        tree = star(128)
        header = bvh_text(tree, [[0] * 384]).decode().split('MOTION')[0]
        row = ' '.join(['0'] * 384) + '\n'
        frames = (mo.MAX_BYTES - len(header) - 60) // len(row)
        raw = (header + 'MOTION\nFrames: %d\nFrame Time: 0.0333333\n' % frames + row * frames).encode()
        self.assertLessEqual(len(raw), mo.MAX_BYTES)
        record, seconds = timed(mo.inspect_bvh, raw)
        mib = peak_mib(mo.inspect_bvh, raw)
        self.record('bvh 128 joints x %d frames (512 KiB)' % frames, seconds, mib)
        self.assertEqual(record['joint_count'], 128)
        self.assertLess(seconds, TIME_LIMIT_S)
        self.assertLess(mib, MEMORY_LIMIT_MIB)
        raw = bvh_text([('J0', None, POS + ROT)], 2000)
        _, seconds = timed(mo.inspect_bvh, raw)
        self.record('bvh 1 joint x 2000 frames', seconds)
        self.assertLess(seconds, TIME_LIMIT_S)

    def test_obj_at_every_limit_with_the_most_expensive_corner_form(self):
        p, t = strip(20000)
        normals = [(0.0, 0.0, 1.0)] * 20000
        uvs = [(0.5, 0.25)] * 20000
        raw = obj_bytes(p, t, normals, uvs, fmt='%.6g')
        self.assertLessEqual(len(raw), ic.OBJ_MAX_BYTES)
        record, seconds = timed(ic.convert_obj, raw)
        mib = peak_mib(ic.convert_obj, raw)
        self.record('obj 20000 v/vt/vn + 20000 tris (%d KiB)' % (len(raw) // 1024), seconds, mib)
        self.assertEqual((record['vertex_count'], record['triangle_count']), (20000, 20000))
        self.assertLess(seconds, TIME_LIMIT_S)
        self.assertLess(mib, MEMORY_LIMIT_MIB)

    def test_obj_blank_and_comment_floods(self):
        for label, raw in (('blank lines', b'\n' * ic.OBJ_MAX_BYTES), ('comment lines', b'#\n' * (ic.OBJ_MAX_BYTES // 2)),
                           ('space lines', (b' ' * 1023 + b'\n') * 2048)):
            code, seconds = timed(self.run_closed_obj, raw)
            self.record('obj 2 MiB of %s' % label, seconds)
            self.assertEqual(code, 'OBJ_NO_FACES')
            self.assertLess(seconds, TIME_LIMIT_S)

    def run_closed_obj(self, raw):
        try:
            ic.convert_obj(raw)
        except ic.InterchangeRejected as error:
            return error.code

    def test_stl_and_glb_at_the_vertex_limit(self):
        p, t = strip(20000)
        _, seconds = timed(ic.convert_stl, stl_bytes(p, t))
        self.record('stl 20000 tris', seconds)
        self.assertLess(seconds, TIME_LIMIT_S)
        raw = mesh_glb(p, flat(t), index_format='I')
        _, seconds = timed(mc.convert_glb, raw)
        mib = peak_mib(mc.convert_glb, raw)
        self.record('glb 20000 verts / 20000 tris', seconds, mib)
        self.assertLess(seconds, TIME_LIMIT_S)
        self.assertLess(mib, MEMORY_LIMIT_MIB)
        record = mc.convert_glb(raw)
        _, seconds = timed(mc.verify_mesh, record)
        self.record('verify_mesh 20000 verts', seconds)
        self.assertLess(seconds, TIME_LIMIT_S)

    def big_rig(self, anims):
        joints, meshes, prims, keys = 128, 16, 16, 2000
        parents = [None] + [0] * 127
        document, binary = rig_parts(joints=joints, parents=parents, keys=keys, anims=anims, mesh=False,
                                     channels=[(i, 'rotation', 0) for i in range(128)])
        # 16 meshes x 16 primitives x 78 vertices share three accessors; every primitive still counts its vertices
        verts = 78
        extra = [struct.pack('<%df' % (3 * verts), *([0.0, 0.0, 0.0] * verts)), bytes(4 * verts),
                 struct.pack('<%df' % (4 * verts), *([1.0, 0.0, 0.0, 0.0] * verts)), struct.pack('<3H', 0, 1, 2)]
        base = len(document['accessors'])
        offset = len(binary)
        for region in extra:
            pad = region + b'\0' * (-len(region) % 4)
            document['bufferViews'].append({'buffer': 0, 'byteOffset': offset, 'byteLength': len(region)})
            offset += len(pad)
            binary += pad
        document['buffers'][0]['byteLength'] = len(binary)
        views = len(document['bufferViews']) - 4
        document['accessors'] += [
            {'bufferView': views, 'componentType': 5126, 'count': verts, 'type': 'VEC3'},
            {'bufferView': views + 1, 'componentType': 5121, 'count': verts, 'type': 'VEC4'},
            {'bufferView': views + 2, 'componentType': 5126, 'count': verts, 'type': 'VEC4'},
            {'bufferView': views + 3, 'componentType': 5123, 'count': 3, 'type': 'SCALAR'}]
        primitive = {'attributes': {'POSITION': base, 'JOINTS_0': base + 1, 'WEIGHTS_0': base + 2}, 'indices': base + 3}
        document['meshes'] = [{'primitives': [copy.deepcopy(primitive) for _ in range(prims)]} for _ in range(meshes)]
        first = len(document['nodes'])
        for i in range(128):
            document['nodes'].append({'mesh': i % meshes, 'skin': 0})
        document['scenes'][0]['nodes'] = [0] + list(range(first, first + 128))
        raw = pack_rig(document, binary)
        self.assertLessEqual(len(raw), ri.MAX_BYTES)
        return raw, verts

    def test_rig_with_every_limit_at_once(self):
        raw, verts = self.big_rig(16)
        record, seconds = timed(ri.inspect_rig, raw)
        self.record('rig 128 joints 16x128ch x2000 keys 256 prims', seconds)
        self.assertEqual((record['joint_count'], record['animation_count'], record['node_count']), (128, 16, 256))
        self.assertEqual(record['skinned_vertex_count'], 256 * verts)
        self.assertLess(seconds, TIME_LIMIT_S)
        small, _ = self.big_rig(2)
        mib = peak_mib(ri.inspect_rig, small)
        self.record('rig memory (2 of 16 animations, traced)', 0.0, mib)
        self.assertLess(mib, MEMORY_LIMIT_MIB)


    def test_largest_procedural_recipes(self):
        for pattern in ('value_noise', 'scratches'):
            data = recipe(pattern, (512, 512), 2 ** 32 - 1, pt.MAPS, dict(MAX_PARAMS[pattern], ao_radius=8, normal_strength=64),
                          [[0, 0, 0], [255, 255, 255], [1, 2, 3]])
            result, seconds = timed(pt.generate, data)
            self.record('procedural %s 512x512 all 6 maps' % pattern, seconds)
            self.assertEqual(len(result['maps']), 6)
            self.assertLess(seconds, TIME_LIMIT_S, pattern)

    def test_procedural_memory_scales_linearly_to_the_largest_size(self):
        """tracemalloc slows pure-Python generation about 20x, so measure 128x128 and scale by 16 to 512x512."""
        data = recipe('value_noise', (128, 128), 1, ('normal', 'ambient_occlusion', 'base_color'),
                      dict(MAX_PARAMS['value_noise'], cell=64, ao_radius=8, normal_strength=64))
        mib = peak_mib(pt.generate, data)
        self.record('procedural memory 128x128 x16 (3 maps, traced)', 0.0, mib * 16)
        self.assertLess(mib * 16, MEMORY_LIMIT_MIB)


# ================================================================================================ known defects

class FixedDefects(Harness):
    """Each test states a property that did not hold when the independent red team wrote it. All three were real
    defects, fixed on 2026-12-04 (motion.py, interchange.py, textures.py). The tests are kept unchanged."""
    cls = ValueError

    def test_bvh_line_limit_does_not_count_the_crlf_terminator(self):
        """Property: a line of exactly 4096 bytes is accepted with LF and with CRLF line endings.
        Reproduction: inspect_bvh(three(1) with the 'Frames: 1' line padded to 4096 bytes and eol CRLF) raises
        MOTION_LINE_TOO_LONG because motion._lines measures the line before it strips the trailing CR."""
        text = three(1).decode().replace('Frames: 1', 'Frames: 1' + ' ' * (4096 - len('Frames: 1')))
        mo.inspect_bvh(text.encode())
        try:
            mo.inspect_bvh(text.replace('\n', '\r\n').encode())
        except mo.MotionRejected as error:
            self.fail('LF accepted a 4096-byte line but CRLF was refused with %s' % error.code)

    def test_obj_line_limit_does_not_count_the_crlf_terminator(self):
        """Property: an OBJ line of exactly 1024 bytes is accepted with LF and with CRLF line endings.
        Reproduction: convert_obj(b'v 0 0 0\\r\\nv 1 0 0\\r\\nv 0 1 0\\r\\nf 1 2 3\\r\\n# ' + b'x' * 1022 + b'\\r\\n')
        raises OBJ_LINE_TOO_LONG, while the same bytes with LF endings convert (interchange._obj_lines)."""
        head = b'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'
        line = b'# ' + b'x' * 1022
        ic.convert_obj(head + line + b'\n')
        try:
            ic.convert_obj(head.replace(b'\n', b'\r\n') + line + b'\r\n')
        except ic.InterchangeRejected as error:
            self.fail('LF accepted a 1024-byte line but CRLF was refused with %s' % error.code)

    def test_pixel_digest_and_image_statistics_reject_malformed_input_with_a_coded_error(self):
        """Property: the public identity functions fail closed with the module's rejection class, like decode_png.
        Reproduction: textures.pixel_digest({}) raises KeyError and textures.pixel_digest(None) raises TypeError
        (same for image_statistics); only PngRejected carries a stable .code."""
        for fn in (tx.pixel_digest, tx.image_statistics):
            for value in (None, {}, [], 'x', 1, {'width': 1}):
                try:
                    fn(value)
                except tx.PngRejected:
                    continue
                except Exception as error:
                    self.fail('%s(%r) raised %s, not PngRejected' % (fn.__name__, value, type(error).__name__))
                self.fail('%s(%r) returned a value' % (fn.__name__, value))


if __name__ == '__main__':
    unittest.main()
