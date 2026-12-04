"""Offline tests for bounded PNG texture inspection. Synthetic images plus the two genuine render previews."""
import glob
import hashlib
import os
import random
import struct
import time
import unittest
import zlib

from musitu_studio.studio.asset_intelligence import textures as tx

CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}
SIG = b'\x89PNG\r\n\x1a\n'
HERE = os.path.dirname(os.path.abspath(__file__))
EVIDENCE = os.path.normpath(os.path.join(HERE, '..', '..', 'msl_native', 'evidence'))


def chunk(kind, data=b'', crc=None):
    if crc is None:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', crc)


def ihdr(width, height, depth, colour, compression=0, filter_method=0, interlace=0):
    return chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, depth, colour, compression, filter_method, interlace))


def filter_row(kind, row, prev, bpp):
    """Forward PNG filter (reference implementation, independent of the decoder under test)."""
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


def make_rows(width, height, channels, depth, seed=1):
    rng = random.Random(seed)
    stride = width * channels * depth // 8
    return [bytes(rng.randrange(256) for _ in range(stride)) for _ in range(height)]


def build_png(rows, width, height, colour, depth, *, filters=(0,), level=6, split=None, before=(), after_idat=(),
              tail=b'', header=None, drop_iend=False):
    """Assemble a PNG. ``filters`` cycles per row; ``split`` gives IDAT piece sizes (cycled)."""
    bpp = CHANNELS[colour] * depth // 8
    prev = bytes(len(rows[0]))
    stream = b''
    for y, row in enumerate(rows):
        stream += filter_row(filters[y % len(filters)], row, prev, bpp)
        prev = row
    packed = zlib.compress(stream, level)
    pieces = []
    if split:
        pos, i = 0, 0
        while pos < len(packed):
            size = split[i % len(split)]
            pieces.append(packed[pos:pos + size])
            pos += size
            i += 1
    else:
        pieces = [packed]
    out = SIG + (header if header is not None else ihdr(width, height, depth, colour))
    out += b''.join(before)
    out += b''.join(chunk(b'IDAT', p) for p in pieces)
    out += b''.join(after_idat)
    if not drop_iend:
        out += chunk(b'IEND')
    return out + tail


def simple(colour=2, depth=8, width=5, height=4, seed=3, **kw):
    rows = make_rows(width, height, CHANNELS[colour], depth, seed)
    return build_png(rows, width, height, colour, depth, **kw), rows


def rejects(test, raw, code, **kw):
    with test.assertRaises(tx.PngRejected) as ctx:
        tx.decode_png(raw)
    test.assertEqual(ctx.exception.code, code)
    test.assertNotIn('\\x', str(ctx.exception))


def gamma(value):
    return chunk(b'gAMA', struct.pack('>I', value))


SRGB = chunk(b'sRGB', b'\x00')


def parts(raw):
    """Split a PNG into (offset, end, type) tuples."""
    pos, out = 8, []
    while pos < len(raw):
        n = struct.unpack_from('>I', raw, pos)[0]
        out.append((pos, pos + 12 + n, raw[pos + 4:pos + 8]))
        pos += 12 + n
    return out


def fix_crcs(raw):
    out = bytearray(raw)
    pos = 8
    while pos + 12 <= len(out):
        n = struct.unpack_from('>I', out, pos)[0]
        if pos + 12 + n > len(out):
            break
        struct.pack_into('>I', out, pos + 8 + n, zlib.crc32(bytes(out[pos + 4:pos + 8 + n])) & 0xFFFFFFFF)
        pos += 12 + n
    return bytes(out)


class TestDecodeProfile(unittest.TestCase):
    def test_every_colour_type_depth_and_filter(self):
        for colour in (0, 2, 4, 6):
            for depth in (8, 16):
                for kind in range(5):
                    with self.subTest(colour=colour, depth=depth, filter=kind):
                        raw, rows = simple(colour, depth, 7, 5, seed=colour * 10 + depth + kind, filters=(kind,))
                        d = tx.decode_png(raw)
                        self.assertEqual(d['rows'], rows)
                        self.assertEqual((d['width'], d['height'], d['channels'], d['bit_depth'], d['color_type']),
                                         (7, 5, CHANNELS[colour], depth, colour))

    def test_mixed_filters_per_row_and_one_pixel_wide(self):
        for colour in (0, 2, 4, 6):
            for depth in (8, 16):
                for width in (1, 2, 9):
                    raw, rows = simple(colour, depth, width, 10, seed=width, filters=(0, 1, 2, 3, 4, 4, 3, 2, 1, 0))
                    self.assertEqual(tx.decode_png(raw)['rows'], rows)

    def test_multiple_idat_chunks_including_empty_and_one_byte(self):
        for split in ((1,), (3, 7, 1), (50,), (5,), (4096,)):
            raw, rows = simple(2, 8, 12, 9, split=split, filters=(4, 1, 3))
            self.assertEqual(tx.decode_png(raw)['rows'], rows)
        # a genuine zero-length IDAT between data chunks is legal and accepted
        raw, rows = simple(6, 8, 4, 4)
        first = parts(raw)
        idat = [p for p in first if p[2] == b'IDAT'][0]
        empty = raw[:idat[0]] + chunk(b'IDAT') + raw[idat[0]:]
        self.assertEqual(tx.decode_png(empty)['rows'], rows)

    def test_ancillary_chunks_accepted_and_summarised(self):
        before = [gamma(45455), chunk(b'sRGB', b'\x02'), chunk(b'cHRM', bytes(32)), chunk(b'pHYs', bytes(9)),
                  chunk(b'oFFs', bytes(9)), chunk(b'sBIT', bytes([8, 8, 8])), chunk(b'eXIf', b'x' * 4096),
                  chunk(b'tEXt', b'Software\x00tool'), chunk(b'tEXt', b'a\x00')]
        raw, rows = simple(2, 8, before=before)
        d = tx.decode_png(raw)
        self.assertEqual(d['rows'], rows)
        self.assertEqual(d['ancillary']['srgb_intent'], 2)
        self.assertEqual(d['ancillary']['gamma'], 45455)
        self.assertEqual(d['ancillary']['text_chunks'], 2)
        self.assertEqual(d['ancillary']['chunk_types'][0], 'IHDR')
        self.assertEqual(d['ancillary']['chunk_types'][-1], 'IEND')
        plain = tx.decode_png(simple(2, 8)[0])
        self.assertEqual(plain['ancillary']['srgb_intent'], None)
        self.assertEqual(plain['ancillary']['gamma'], None)
        self.assertEqual(plain['ancillary']['text_chunks'], 0)

    def test_sixteen_bit_samples_are_big_endian_as_stored(self):
        row = struct.pack('>3H', 0x0102, 0xFFFE, 0x8000)
        raw = build_png([row], 1, 1, 2, 16)
        self.assertEqual(tx.decode_png(raw)['rows'], [row])

    def test_limits_boundary_accepted(self):
        raw, _ = simple(0, 8, 2048, 512)
        self.assertEqual(tx.decode_png(raw)['width'], 2048)
        raw, _ = simple(0, 8, 1, 2048)
        self.assertEqual(tx.decode_png(raw)['height'], 2048)
        raw, rows = simple(0, 8, 1024, 1024, seed=2)  # exactly 1 048 576 pixels
        self.assertEqual(len(tx.decode_png(raw)['rows']), 1024)

    def test_decode_is_deterministic(self):
        raw, _ = simple(6, 16, 6, 6)
        self.assertEqual(tx.decode_png(raw), tx.decode_png(raw))
        self.assertEqual(tx.inspect_png(raw, role='preview'), tx.inspect_png(raw, role='preview'))


class TestDigest(unittest.TestCase):
    def test_same_pixels_different_encoding_same_digest(self):
        for colour in (0, 2, 4, 6):
            for depth in (8, 16):
                rows = make_rows(9, 7, CHANNELS[colour], depth, seed=11)
                variants = [
                    build_png(rows, 9, 7, colour, depth, filters=(0,), level=0),
                    build_png(rows, 9, 7, colour, depth, filters=(1,), level=9),
                    build_png(rows, 9, 7, colour, depth, filters=(4, 2, 3, 1, 0), level=1, split=(5, 11)),
                    build_png(rows, 9, 7, colour, depth, filters=(3,), before=[gamma(45455), SRGB,
                              chunk(b'tEXt', b'k\x00v'), chunk(b'pHYs', bytes(9)), chunk(b'oFFs', bytes(9))]),
                ]
                digests = {tx.pixel_digest(tx.decode_png(v)) for v in variants}
                self.assertEqual(len(digests), 1, (colour, depth))
                self.assertEqual(len({hashlib.sha256(v).hexdigest() for v in variants}), 4)

    def test_digest_formula_is_typed_header_plus_scanlines(self):
        raw, rows = simple(2, 8, 3, 2)
        expected = hashlib.sha256(b'MUSITU-PIXELS\0' + struct.pack('<4I', 3, 2, 3, 8) + b''.join(rows)).hexdigest()
        self.assertEqual(tx.pixel_digest(tx.decode_png(raw)), expected)

    def test_digest_changes_with_pixels_shape_and_depth(self):
        rows = make_rows(4, 4, 1, 8, 5)
        base = tx.pixel_digest(tx.decode_png(build_png(rows, 4, 4, 0, 8)))
        changed = [bytes(r) for r in rows]
        changed[3] = changed[3][:-1] + bytes([changed[3][-1] ^ 1])
        self.assertNotEqual(base, tx.pixel_digest(tx.decode_png(build_png(changed, 4, 4, 0, 8))))
        # same bytes, different geometry: 2x8 vs 4x4 and 1 channel 8-bit vs 16-bit 2x... must not collide
        flat = b''.join(rows)
        a = tx.decode_png(build_png([flat[:8], flat[8:]], 8, 2, 0, 8))
        self.assertNotEqual(base, tx.pixel_digest(a))
        b = tx.decode_png(build_png([flat[:8], flat[8:]], 4, 2, 0, 16))
        self.assertNotEqual(tx.pixel_digest(a), tx.pixel_digest(b))
        # gray+alpha vs two-channel-looking data of another colour type cannot be confused: channel count in header
        c = tx.decode_png(build_png([flat[:8], flat[8:]], 2, 2, 4, 16))
        self.assertNotEqual(tx.pixel_digest(b), tx.pixel_digest(c))


class TestStatistics(unittest.TestCase):
    def test_known_values_8_bit(self):
        # 2x2 RGB: three pixels (10,20,30) and one (200,20,0)
        rows = [bytes([10, 20, 30, 10, 20, 30]), bytes([10, 20, 30, 200, 20, 0])]
        s = tx.image_statistics(tx.decode_png(build_png(rows, 2, 2, 2, 8)))
        self.assertEqual(s['pixel_count'], 4)
        self.assertEqual([c['min'] for c in s['channels']], [10, 20, 0])
        self.assertEqual([c['max'] for c in s['channels']], [200, 20, 30])
        self.assertEqual([c['mean_numerator'] for c in s['channels']], [230, 80, 90])
        self.assertEqual(s['most_common_pixel'], [10, 20, 30])
        self.assertEqual(s['most_common_count'], 3)
        self.assertEqual((s['differing_numerator'], s['differing_denominator']), (1, 4))
        self.assertFalse(s['uniform'])

    def test_known_values_16_bit_and_tie_break(self):
        rows = [struct.pack('>4H', 1, 65535, 7, 65535), struct.pack('>4H', 1000, 65535, 7, 65535)]
        s = tx.image_statistics(tx.decode_png(build_png(rows, 1, 2, 6, 16)))
        self.assertEqual([c['min'] for c in s['channels']], [1, 65535, 7, 65535])
        self.assertEqual([c['max'] for c in s['channels']], [1000, 65535, 7, 65535])
        self.assertEqual([c['mean_numerator'] for c in s['channels']], [1001, 131070, 14, 131070])
        self.assertEqual(s['pixel_count'], 2)
        # two distinct pixels tie one-one: the smaller stored value wins
        self.assertEqual(s['most_common_pixel'], [1, 65535, 7, 65535])
        tie = [struct.pack('>2H', 9, 9) * 1, struct.pack('>2H', 3, 3)]
        t = tx.image_statistics(tx.decode_png(build_png(tie, 1, 2, 4, 16)))
        self.assertEqual(t['most_common_pixel'], [3, 3])
        self.assertEqual((t['differing_numerator'], t['differing_denominator']), (1, 2))

    def test_uniform_image_and_no_floats(self):
        rows = [bytes([5, 6, 7, 255]) * 3] * 3
        s = tx.image_statistics(tx.decode_png(build_png(rows, 3, 3, 6, 8)))
        self.assertTrue(s['uniform'])
        self.assertEqual(s['differing_numerator'], 0)
        self.assertEqual(s['most_common_pixel'], [5, 6, 7, 255])

        def walk(v):
            if isinstance(v, dict):
                for x in v.values():
                    walk(x)
            elif isinstance(v, (list, tuple)):
                for x in v:
                    walk(x)
            else:
                self.assertIn(type(v), (int, bool, str, type(None)))
        walk(tx.inspect_png(build_png(rows, 3, 3, 6, 8), role='preview'))


def normal_rows(width, height, depth=8, bad=0, flip_z=False):
    top = (1 << depth) - 1
    pack = (lambda v: bytes([v])) if depth == 8 else (lambda v: struct.pack('>H', v))
    flat = b''.join(pack(round(top * 0.5)) for _ in range(2)) + pack(top)  # (0,0,1)
    if flip_z:
        flat = b''.join(pack(round(top * 0.5)) for _ in range(2)) + pack(0)
    rows = [flat * width for _ in range(height)]
    for k in range(bad):
        y, x = divmod(k, width)
        rows[y] = rows[y][:x * len(flat)] + pack(0) * 3 + rows[y][(x + 1) * len(flat):]
    return rows


class TestRoles(unittest.TestCase):
    def inspect(self, raw, role):
        return tx.inspect_png(raw, role=role)

    def test_record_fields_and_constants(self):
        raw, _ = simple(6, 8, 4, 4)
        r = self.inspect(raw, 'base_color')
        self.assertEqual(r['schema'], 'musitu.studio.texture-inspection.v1')
        self.assertEqual(r['status'], 'INSPECTED_QUARANTINED')
        self.assertEqual(r['native_import'], 'DISABLED')
        self.assertIs(r['execution_authorized'], False)
        self.assertIs(r['commercial_approved'], False)
        self.assertEqual(r['source_sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(r['byte_length'], len(raw))
        self.assertEqual((r['width'], r['height'], r['channels'], r['bit_depth']), (4, 4, 4, 8))
        self.assertEqual(r['pixel_digest'], tx.pixel_digest(tx.decode_png(raw)))
        self.assertEqual(r['statistics'], tx.image_statistics(tx.decode_png(raw)))
        self.assertTrue(r['power_of_two'])
        self.assertEqual(r['role'], 'base_color')

    def test_power_of_two_and_opaque_flags(self):
        raw, _ = simple(2, 8, 4, 3)
        r = self.inspect(raw, 'preview')
        self.assertFalse(r['power_of_two'])
        self.assertTrue(r['opaque'])  # no alpha channel
        rows = [bytes([1, 2, 3, 255]) * 4] * 4
        self.assertTrue(self.inspect(build_png(rows, 4, 4, 6, 8), 'preview')['opaque'])
        rows[2] = bytes([1, 2, 3, 255] * 3 + [1, 2, 3, 254])
        self.assertFalse(self.inspect(build_png(rows, 4, 4, 6, 8), 'preview')['opaque'])
        grey = [struct.pack('>2H', 9, 65535)] * 2
        self.assertTrue(self.inspect(build_png(grey, 1, 2, 4, 16), 'preview')['opaque'])
        grey[1] = struct.pack('>2H', 9, 65534)
        self.assertFalse(self.inspect(build_png(grey, 1, 2, 4, 16), 'preview')['opaque'])
        self.assertFalse(self.inspect(simple(0, 8, 5, 4)[0], 'preview')['power_of_two'])
        self.assertFalse(self.inspect(simple(0, 8, 4, 6)[0], 'preview')['power_of_two'])

    def test_colour_roles_accept_rgb_and_rgba_and_record_basis(self):
        for role in ('base_color', 'emission'):
            for colour in (2, 6):
                raw, _ = simple(colour, 8, 4, 4)
                r = self.inspect(raw, role)
                self.assertEqual(r['colour_space'], 'sRGB')
                self.assertEqual(r['colour_space_basis'], 'ASSUMED')
            self.assertEqual(self.inspect(simple(2, 8, before=[SRGB])[0], role)['colour_space_basis'], 'SRGB_CHUNK')
            self.assertEqual(self.inspect(simple(2, 8, before=[gamma(45455)])[0], role)['colour_space_basis'],
                             'GAMMA_45455')
            self.assertEqual(self.inspect(simple(2, 8, before=[gamma(100000)])[0], role)['colour_space_basis'],
                             'ASSUMED')
            self.assertEqual(self.inspect(simple(2, 16, before=[gamma(45455), SRGB])[0], role)['colour_space_basis'],
                             'SRGB_CHUNK')
            for colour in (0, 4):
                with self.assertRaises(tx.PngRejected) as ctx:
                    self.inspect(simple(colour, 8)[0], role)
                self.assertEqual(ctx.exception.code, 'PNG_ROLE_CHANNELS')

    def test_normal_map_accepts_flat_and_noisy_maps(self):
        for depth in (8, 16):
            raw = build_png(normal_rows(10, 10, depth), 10, 10, 2, depth)
            r = self.inspect(raw, 'normal')
            self.assertEqual(r['colour_space'], 'non-colour')
            self.assertEqual(r['role_check']['pixel_count'], 100)
            # exactly 1 percent bad pixels is still accepted; 2 percent is not
            self.assertEqual(self.inspect(build_png(normal_rows(10, 10, depth, bad=1), 10, 10, 2, depth),
                                          'normal')['role_check']['unit_length_pixels'], 99)
            with self.assertRaises(tx.PngRejected) as ctx:
                self.inspect(build_png(normal_rows(10, 10, depth, bad=2), 10, 10, 2, depth), 'normal')
            self.assertEqual(ctx.exception.code, 'PNG_NORMAL_MAP')

    def test_normal_map_rejections(self):
        cases = [
            (build_png(normal_rows(8, 8, flip_z=True), 8, 8, 2, 8), 'PNG_NORMAL_MAP'),  # z negative
            (simple(2, 8, 8, 8)[0], 'PNG_NORMAL_MAP'),  # random colours
            (build_png([bytes([0, 0, 0]) * 4] * 4, 4, 4, 2, 8), 'PNG_NORMAL_MAP'),  # zero length vectors
            (simple(6, 8)[0], 'PNG_ROLE_CHANNELS'),
            (simple(0, 8)[0], 'PNG_ROLE_CHANNELS'),
            (build_png(normal_rows(4, 4), 4, 4, 2, 8, before=[SRGB]), 'PNG_ROLE_SRGB'),
        ]
        for raw, code in cases:
            with self.assertRaises(tx.PngRejected) as ctx:
                self.inspect(raw, 'normal')
            self.assertEqual(ctx.exception.code, code)

    def test_normal_unit_length_tolerance_edges(self):
        # (x, y) ~ (0, 0); length is just under 0.9 at z=242 (outside) and just over at z=243 (inside)
        inside = bytes([128, 128, 243]) * 4
        outside = bytes([128, 128, 242]) * 4
        self.assertEqual(self.inspect(build_png([inside] * 4, 4, 4, 2, 8), 'normal')['role_check']['unit_length_pixels'], 16)
        with self.assertRaises(tx.PngRejected):
            self.inspect(build_png([outside] * 4, 4, 4, 2, 8), 'normal')

    def test_scalar_roles(self):
        for role in ('roughness', 'metallic', 'ambient_occlusion', 'height'):
            for depth in (8, 16):
                raw, _ = simple(0, depth, 6, 6)
                r = self.inspect(raw, role)
                self.assertEqual(r['colour_space'], 'non-colour')
                g = make_rows(6, 6, 1, depth, 4)
                tri = []
                for row in g:
                    step = depth // 8
                    tri.append(b''.join(row[i:i + step] * 3 for i in range(0, len(row), step)))
                self.assertEqual(self.inspect(build_png(tri, 6, 6, 2, depth), role)['channels'], 3)
                bad = [bytearray(r) for r in tri]
                bad[5][-1] ^= 1
                with self.assertRaises(tx.PngRejected) as ctx:
                    self.inspect(build_png([bytes(r) for r in bad], 6, 6, 2, depth), role)
                self.assertEqual(ctx.exception.code, 'PNG_ROLE_NOT_GRAY')
                for colour, code in ((4, 'PNG_ROLE_CHANNELS'), (6, 'PNG_ROLE_CHANNELS')):
                    with self.assertRaises(tx.PngRejected) as ctx:
                        self.inspect(simple(colour, depth)[0], role)
                    self.assertEqual(ctx.exception.code, code)
                with self.assertRaises(tx.PngRejected) as ctx:
                    self.inspect(simple(0, depth, before=[SRGB])[0], role)
                self.assertEqual(ctx.exception.code, 'PNG_ROLE_SRGB')

    def test_preview_accepts_everything_in_profile(self):
        for colour in (0, 2, 4, 6):
            for depth in (8, 16):
                r = self.inspect(simple(colour, depth, before=[SRGB])[0], 'preview')
                self.assertEqual(r['colour_space'], 'UNSPECIFIED')

    def test_role_is_closed_and_never_read_from_file(self):
        raw, _ = simple(2, 8)
        for bad in ('Preview', 'albedo', '', None, 3, b'preview', ('preview',)):
            with self.assertRaises(tx.PngRejected) as ctx:
                tx.inspect_png(raw, role=bad)
            self.assertEqual(ctx.exception.code, 'PNG_ROLE')
        with self.assertRaises(TypeError):
            tx.inspect_png(raw)
        # a tEXt chunk naming a role changes nothing
        tagged = simple(2, 8, seed=3, before=[chunk(b'tEXt', b'role\x00normal')])[0]
        self.assertEqual(self.inspect(tagged, 'preview')['role'], 'preview')
        with self.assertRaises(tx.PngRejected):
            self.inspect(tagged, 'normal')


class TestRejections(unittest.TestCase):
    def test_input_type_and_size(self):
        for bad in (b'', None, 'png', bytearray(SIG), memoryview(SIG), 5):
            with self.assertRaises(tx.PngRejected) as ctx:
                tx.decode_png(bad)
            self.assertEqual(ctx.exception.code, 'PNG_SIZE')
        rejects(self, SIG[:-1] + b'x' + b'\0' * 60, 'PNG_SIGNATURE')
        rejects(self, b'GIF89a' + b'\0' * 60, 'PNG_SIGNATURE')
        rejects(self, SIG[:5], 'PNG_TRUNCATED')
        rejects(self, b'\0' * (tx.MAX_BYTES + 1), 'PNG_SIZE')
        raw = simple(2, 8)[0]
        rejects(self, raw + b'\0' * (tx.MAX_BYTES), 'PNG_SIZE')

    def test_ihdr_rejections(self):
        def hdr(w=4, h=4, d=8, c=2, comp=0, flt=0, il=0):
            return ihdr(w, h, d, c, comp, flt, il)
        rows = make_rows(4, 4, 3, 8)
        good = build_png(rows, 4, 4, 2, 8)
        body = good[8 + 25:]
        matrix = [
            (hdr(w=0), 'PNG_DIMENSIONS'), (hdr(h=0), 'PNG_DIMENSIONS'), (hdr(w=2049), 'PNG_DIMENSIONS'),
            (hdr(h=2049), 'PNG_DIMENSIONS'), (hdr(w=2048, h=2048), 'PNG_DIMENSIONS'),
            (hdr(w=1025, h=1025), 'PNG_DIMENSIONS'), (hdr(w=0xFFFFFFFF, h=0xFFFFFFFF), 'PNG_DIMENSIONS'),
            (hdr(w=2 ** 31), 'PNG_DIMENSIONS'),
            (hdr(d=1), 'PNG_FORMAT'), (hdr(d=2), 'PNG_FORMAT'), (hdr(d=4), 'PNG_FORMAT'), (hdr(d=32), 'PNG_FORMAT'),
            (hdr(d=0), 'PNG_FORMAT'), (hdr(c=1), 'PNG_FORMAT'), (hdr(c=5), 'PNG_FORMAT'), (hdr(c=255), 'PNG_FORMAT'),
            (hdr(c=3), 'PNG_PALETTE'), (hdr(c=3, d=1), 'PNG_PALETTE'),
            (hdr(comp=1), 'PNG_COMPRESSION_METHOD'), (hdr(comp=255), 'PNG_COMPRESSION_METHOD'),
            (hdr(flt=1), 'PNG_FILTER_METHOD'), (hdr(flt=255), 'PNG_FILTER_METHOD'),
            (hdr(il=1), 'PNG_INTERLACE'), (hdr(il=2), 'PNG_INTERLACE'), (hdr(il=255), 'PNG_INTERLACE'),
            (chunk(b'IHDR', b'\0' * 12), 'PNG_IHDR'), (chunk(b'IHDR', b'\0' * 14), 'PNG_IHDR'),
            (chunk(b'IHDR', b''), 'PNG_IHDR'),
        ]
        for header, code in matrix:
            with self.subTest(code=code, header=header[8:]):
                rejects(self, SIG + header + body, code)

    def test_adam7_is_rejected_even_with_valid_looking_data(self):
        raw, _ = simple(2, 8, header=ihdr(5, 4, 8, 2, interlace=1))
        rejects(self, raw, 'PNG_INTERLACE')

    def test_ihdr_must_be_first_and_unique(self):
        raw, _ = simple(2, 8)
        ps = parts(raw)
        idat = raw[ps[1][0]:ps[1][1]]
        end = raw[ps[2][0]:ps[2][1]]
        rejects(self, SIG + idat + raw[ps[0][0]:ps[0][1]] + end, 'PNG_IHDR')
        rejects(self, SIG + chunk(b'gAMA', bytes(4)) + raw[ps[0][0]:ps[0][1]] + idat + end, 'PNG_IHDR')
        rejects(self, SIG + chunk(b'IEND'), 'PNG_IHDR')
        rejects(self, SIG + raw[ps[0][0]:ps[0][1]] * 2 + idat + end, 'PNG_DUPLICATE')
        rejects(self, SIG + raw[ps[0][0]:ps[0][1]] + gamma(1) + raw[ps[0][0]:ps[0][1]] + idat + end, 'PNG_DUPLICATE')

    def test_banned_chunks_each_with_their_own_code(self):
        banned = [(b'PLTE', bytes(3), 'PNG_PALETTE'), (b'tRNS', bytes(2), 'PNG_PALETTE'),
                  (b'iCCP', b'p\x00\x00' + zlib.compress(b'x'), 'PNG_ICC_PROFILE'),
                  (b'iTXt', b'k\x00\x00\x00\x00\x00v', 'PNG_ITXT'),
                  (b'zTXt', b'k\x00\x00' + zlib.compress(b'v'), 'PNG_ZTXT'),
                  (b'acTL', bytes(8), 'PNG_APNG'), (b'fcTL', bytes(26), 'PNG_APNG'), (b'fdAT', bytes(8), 'PNG_APNG'),
                  (b'bKGD', bytes(6), 'PNG_UNKNOWN_CHUNK'), (b'tIME', bytes(7), 'PNG_UNKNOWN_CHUNK'),
                  (b'hIST', bytes(4), 'PNG_UNKNOWN_CHUNK'), (b'sPLT', b'a\x00\x08', 'PNG_UNKNOWN_CHUNK'),
                  (b'cICP', bytes(4), 'PNG_UNKNOWN_CHUNK'), (b'mDCV', bytes(24), 'PNG_UNKNOWN_CHUNK'),
                  (b'vpAg', bytes(9), 'PNG_UNKNOWN_CHUNK'), (b'zzZz', b'', 'PNG_UNKNOWN_CHUNK'),
                  (b'ABCD', b'x', 'PNG_UNKNOWN_CHUNK'), (b'IDAx', b'', 'PNG_UNKNOWN_CHUNK'),
                  (b'gama', bytes(4), 'PNG_UNKNOWN_CHUNK'), (b'srgb', b'\0', 'PNG_UNKNOWN_CHUNK')]
        for kind, data, code in banned:
            for place in ('before', 'after'):
                with self.subTest(kind=kind, place=place):
                    c = chunk(kind, data)
                    raw, _ = simple(2, 8, **({'before': [c]} if place == 'before' else {'after_idat': [c]}))
                    rejects(self, raw, code)
        # chunk type containing a non-letter
        for kind in (b'ab1d', b'\0\0\0\0', b'IH D', b'\xff\xfe\xfd\xfc'):
            raw, _ = simple(2, 8, before=[chunk(kind, b'')])
            rejects(self, raw, 'PNG_CHUNK_TYPE')

    def test_apng_rejected_even_when_first_frame_is_plain(self):
        raw, _ = simple(6, 8, before=[chunk(b'acTL', struct.pack('>II', 2, 0))],
                        after_idat=[chunk(b'fcTL', bytes(26)), chunk(b'fdAT', bytes(8))])
        rejects(self, raw, 'PNG_APNG')

    def test_duplicates(self):
        for kind, data in ((b'sRGB', b'\0'), (b'gAMA', bytes(3) + b'\x01'), (b'cHRM', bytes(32)), (b'pHYs', bytes(9)),
                           (b'oFFs', bytes(9)), (b'sBIT', bytes([8, 8, 8])), (b'eXIf', b'x')):
            raw, _ = simple(2, 8, before=[chunk(kind, data)] * 2)
            rejects(self, raw, 'PNG_DUPLICATE')

    def test_ancillary_content_checks(self):
        bad = [
            (chunk(b'gAMA', bytes(3)), 'PNG_ANCILLARY'), (chunk(b'gAMA', bytes(5)), 'PNG_ANCILLARY'),
            (chunk(b'gAMA', bytes(4)), 'PNG_ANCILLARY'), (chunk(b'gAMA', b'\xff' * 4), 'PNG_ANCILLARY'),
            (chunk(b'sRGB', b''), 'PNG_ANCILLARY'), (chunk(b'sRGB', b'\x04'), 'PNG_ANCILLARY'),
            (chunk(b'sRGB', b'\0\0'), 'PNG_ANCILLARY'),
            (chunk(b'cHRM', bytes(31)), 'PNG_ANCILLARY'), (chunk(b'cHRM', bytes(33)), 'PNG_ANCILLARY'),
            (chunk(b'pHYs', bytes(8)), 'PNG_ANCILLARY'), (chunk(b'pHYs', bytes(8) + b'\x02'), 'PNG_ANCILLARY'),
            (chunk(b'oFFs', bytes(10)), 'PNG_ANCILLARY'), (chunk(b'oFFs', bytes(8) + b'\x05'), 'PNG_ANCILLARY'),
            (chunk(b'sBIT', bytes([8, 8])), 'PNG_ANCILLARY'), (chunk(b'sBIT', bytes([8, 8, 9])), 'PNG_ANCILLARY'),
            (chunk(b'sBIT', bytes([8, 0, 8])), 'PNG_ANCILLARY'),
            (chunk(b'eXIf', b'x' * 4097), 'PNG_EXIF_SIZE'), (chunk(b'eXIf', b'x' * 100000), 'PNG_EXIF_SIZE'),
            (chunk(b'tEXt', b'x' * 1025), 'PNG_TEXT_LIMIT'), (chunk(b'tEXt', b'k\x00' + b'v' * 1023), 'PNG_TEXT_LIMIT'),
            (chunk(b'tEXt', b''), 'PNG_ANCILLARY'), (chunk(b'tEXt', b'novalue'), 'PNG_ANCILLARY'),
            (chunk(b'tEXt', b'\x00v'), 'PNG_ANCILLARY'), (chunk(b'tEXt', b'k' * 80 + b'\x00v'), 'PNG_ANCILLARY'),
            (chunk(b'tEXt', b'k\x00v\x00w'), 'PNG_ANCILLARY'), (chunk(b'tEXt', b' k\x00v'), 'PNG_ANCILLARY'),
            (chunk(b'tEXt', b'k \x00v'), 'PNG_ANCILLARY'), (chunk(b'tEXt', b'k\x01\x00v'), 'PNG_ANCILLARY'),
            (chunk(b'tEXt', b'k\xe9\x00v'), 'PNG_ANCILLARY'),
        ]
        for c, code in bad:
            with self.subTest(code=code, chunk=c[4:8], size=len(c)):
                rejects(self, simple(2, 8, before=[c])[0], code)
        rejects(self, simple(0, 8, before=[chunk(b'sBIT', bytes([8, 8, 8]))])[0], 'PNG_ANCILLARY')
        rejects(self, simple(6, 16, before=[chunk(b'sBIT', bytes([8, 8, 8, 17]))])[0], 'PNG_ANCILLARY')
        # exactly at the limits is fine
        ok = [chunk(b'tEXt', b'k\x00' + b'v' * 1022)] * 16
        self.assertEqual(tx.decode_png(simple(2, 8, before=ok)[0])['ancillary']['text_chunks'], 16)
        rejects(self, simple(2, 8, before=ok + [chunk(b'tEXt', b'k\x00v')])[0], 'PNG_TEXT_LIMIT')

    def test_ancillary_after_idat_is_rejected(self):
        for c in (gamma(45455), SRGB, chunk(b'tEXt', b'k\x00v'), chunk(b'eXIf', b'x'), chunk(b'pHYs', bytes(9))):
            raw, _ = simple(2, 8, after_idat=[c])
            rejects(self, raw, 'PNG_CHUNK_ORDER')

    def test_idat_must_be_consecutive(self):
        raw, rows = simple(2, 8, 12, 9, split=(10, 10, 10, 10, 10, 10, 10))
        ps = parts(raw)
        idats = [p for p in ps if p[2] == b'IDAT']
        self.assertGreater(len(idats), 2)
        gap = raw[:idats[1][1]] + chunk(b'tEXt', b'k\x00v') + raw[idats[1][1]:]
        rejects(self, gap, 'PNG_CHUNK_ORDER')
        gap = raw[:idats[1][1]] + chunk(b'zzzz') + raw[idats[1][1]:]
        rejects(self, gap, 'PNG_UNKNOWN_CHUNK')

    def test_missing_idat_and_iend_problems(self):
        base = SIG + ihdr(4, 4, 8, 2)
        rejects(self, base + chunk(b'IEND'), 'PNG_NO_IDAT')
        rejects(self, base + chunk(b'gAMA', gamma(1)[8:12]) + chunk(b'IEND'), 'PNG_NO_IDAT')
        raw, _ = simple(2, 8)
        rejects(self, raw + b'\0', 'PNG_TRAILING')
        rejects(self, raw + chunk(b'IEND'), 'PNG_TRAILING')
        rejects(self, raw + b'junk', 'PNG_TRAILING')
        rejects(self, raw + SIG, 'PNG_TRAILING')
        rejects(self, raw + raw[8:], 'PNG_TRAILING')
        rejects(self, raw[:-12] + chunk(b'IEND', b'x'), 'PNG_CHUNK_LENGTH')
        no_end, _ = simple(2, 8, drop_iend=True)
        rejects(self, no_end, 'PNG_TRUNCATED')

    def test_crc_checked_on_every_chunk(self):
        raw, _ = simple(2, 8, before=[gamma(45455), chunk(b'tEXt', b'k\x00v')], split=(7,))
        for start, end, kind in parts(raw):
            for offset in (end - 1, end - 4, start + 4, start + 8 if end - start > 12 else end - 2):
                mutated = bytearray(raw)
                mutated[offset] ^= 0x01
                with self.subTest(kind=kind, offset=offset - start):
                    with self.assertRaises(tx.PngRejected) as ctx:
                        tx.decode_png(bytes(mutated))
                    self.assertIn(ctx.exception.code, ('PNG_CRC', 'PNG_CHUNK_LENGTH', 'PNG_TRUNCATED'))
        # a bad CRC is reported as such even when the chunk is otherwise valid
        bad = raw[:parts(raw)[0][1] - 4] + b'\0\0\0\0' + raw[parts(raw)[0][1]:]
        rejects(self, bad, 'PNG_CRC')
        bad_crc = SIG + chunk(b'IHDR', struct.pack('>IIBBBBB', 4, 4, 8, 2, 0, 0, 0), crc=0)
        rejects(self, bad_crc, 'PNG_CRC')
        # CRC of a banned chunk is checked first: a corrupted banned chunk is just a CRC failure
        c = chunk(b'zTXt', b'k\x00\x00x', crc=1)
        rejects(self, simple(2, 8, before=[c])[0], 'PNG_CRC')

    def test_chunk_length_bounds(self):
        raw, _ = simple(2, 8)
        ps = parts(raw)
        huge = bytearray(raw)
        struct.pack_into('>I', huge, ps[1][0], 0x80000000)
        rejects(self, bytes(huge), 'PNG_CHUNK_LENGTH')
        struct.pack_into('>I', huge, ps[1][0], 0x7FFFFFFF)
        rejects(self, bytes(huge), 'PNG_TRUNCATED')
        struct.pack_into('>I', huge, ps[1][0], 0xFFFFFFFF)
        rejects(self, bytes(huge), 'PNG_CHUNK_LENGTH')

    def test_chunk_count_is_bounded(self):
        raw, _ = simple(2, 8)
        ps = parts(raw)
        idat = raw[ps[1][0]:ps[1][1]]
        many = raw[:ps[1][0]] + chunk(b'IDAT') * (tx.MAX_CHUNKS + 5) + idat + raw[ps[1][1]:]
        t = time.time()
        rejects(self, many, 'PNG_CHUNK_COUNT')
        self.assertLess(time.time() - t, 5)

    def test_truncation_at_every_chunk_boundary_and_every_prefix(self):
        raw, _ = simple(6, 16, 5, 5, before=[gamma(45455), chunk(b'tEXt', b'k\x00v'), chunk(b'pHYs', bytes(9))],
                        split=(13,))
        boundaries = [8] + [end for _, end, _ in parts(raw)]
        self.assertEqual(boundaries[-1], len(raw))
        for cut in boundaries[:-1]:
            with self.subTest(cut=cut):
                code = 'PNG_TRUNCATED'
                with self.assertRaises(tx.PngRejected) as ctx:
                    tx.decode_png(raw[:cut])
                self.assertEqual(ctx.exception.code, code)
        for cut in range(1, len(raw)):
            with self.assertRaises(tx.PngRejected) as ctx:
                tx.decode_png(raw[:cut])
            self.assertEqual(ctx.exception.code, 'PNG_TRUNCATED', cut)
        # truncated inside a chunk's CRC, data and header
        for _, end, _ in parts(raw)[:3]:
            for back in (1, 3, 5, 13):
                rejects(self, raw[:end - back], 'PNG_TRUNCATED')
        self.assertEqual(tx.decode_png(raw)['width'], 5)

    def test_inflate_rejections(self):
        rows = make_rows(4, 4, 3, 8)
        good_stream = b''.join(filter_row(0, r, bytes(12), 3) for r in rows)

        def with_stream(stream_bytes):
            return SIG + ihdr(4, 4, 8, 2) + chunk(b'IDAT', stream_bytes) + chunk(b'IEND')
        packed = zlib.compress(good_stream)
        rejects(self, with_stream(packed[:-4]), 'PNG_INFLATE')            # missing adler32
        rejects(self, with_stream(packed[:-1]), 'PNG_INFLATE')
        rejects(self, with_stream(packed[:5]), 'PNG_INFLATE')
        rejects(self, with_stream(b''), 'PNG_INFLATE')
        rejects(self, with_stream(b'not zlib at all'), 'PNG_INFLATE')
        rejects(self, with_stream(packed + b'x'), 'PNG_INFLATE')          # unused data after the stream
        rejects(self, with_stream(packed + zlib.compress(b'')), 'PNG_INFLATE')
        corrupt = bytearray(packed)
        corrupt[-1] ^= 0xFF
        rejects(self, with_stream(bytes(corrupt)), 'PNG_INFLATE')         # adler mismatch
        corrupt = bytearray(packed)
        corrupt[0] = 0x00                                                  # invalid zlib header
        rejects(self, with_stream(bytes(corrupt)), 'PNG_INFLATE')
        zdict = zlib.compressobj(zdict=b'abc')
        rejects(self, with_stream(zdict.compress(good_stream) + zdict.flush()), 'PNG_INFLATE')  # preset dictionary
        rejects(self, with_stream(zlib.compress(good_stream[:-1])), 'PNG_INFLATE_SIZE')
        rejects(self, with_stream(zlib.compress(good_stream + b'\0')), 'PNG_INFLATE_SIZE')
        rejects(self, with_stream(zlib.compress(good_stream[:-13])), 'PNG_INFLATE_SIZE')
        rejects(self, with_stream(zlib.compress(b'')), 'PNG_INFLATE_SIZE')
        rejects(self, with_stream(zlib.compress(good_stream * 2)), 'PNG_INFLATE_SIZE')
        # raw deflate without zlib wrapper and a gzip wrapper are not zlib streams
        co = zlib.compressobj(wbits=-15)
        rejects(self, with_stream(co.compress(good_stream) + co.flush()), 'PNG_INFLATE')
        co = zlib.compressobj(wbits=31)
        rejects(self, with_stream(co.compress(good_stream) + co.flush()), 'PNG_INFLATE')
        # a sync-flushed stream that never finishes
        co = zlib.compressobj()
        rejects(self, with_stream(co.compress(good_stream) + co.flush(zlib.Z_SYNC_FLUSH)), 'PNG_INFLATE')

    def test_filter_type_rejected(self):
        rows = make_rows(4, 4, 3, 8)
        stream = bytearray(b''.join(filter_row(0, r, bytes(12), 3) for r in rows))
        for bad in (5, 6, 17, 255):
            for y in (0, 3):
                s = bytearray(stream)
                s[y * 13] = bad
                raw = SIG + ihdr(4, 4, 8, 2) + chunk(b'IDAT', zlib.compress(bytes(s))) + chunk(b'IEND')
                rejects(self, raw, 'PNG_FILTER_TYPE')

    def test_decompression_bomb_is_rejected_quickly_and_bounded(self):
        import tracemalloc
        co = zlib.compressobj(9)
        chunks = [co.compress(b'\0' * (1 << 20)) for _ in range(256)]  # 256 MiB of zeros, never held at once
        bomb = b''.join(chunks) + co.flush()
        self.assertLess(len(bomb), 1 << 20)
        raw = SIG + ihdr(4, 4, 8, 2) + chunk(b'IDAT', bomb) + chunk(b'IEND')
        self.assertLess(len(raw), 1 << 20)
        tracemalloc.start()
        started = time.time()
        rejects(self, raw, 'PNG_INFLATE_SIZE')
        elapsed = time.time() - started
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        self.assertLess(elapsed, 2.0)
        self.assertLess(peak, 1 << 20)  # nowhere near the 256 MiB the stream would inflate to
        # and with a maximal declared size it still cannot allocate beyond that size
        big = SIG + ihdr(2048, 512, 8, 0) + chunk(b'IDAT', bomb) + chunk(b'IEND')
        started = time.time()
        rejects(self, big, 'PNG_INFLATE_SIZE')
        self.assertLess(time.time() - started, 5.0)

    def test_pathological_but_valid_extremes_decode_in_reasonable_time(self):
        started = time.time()
        rows = [bytes(2048)] * 512
        raw = build_png(rows, 2048, 512, 0, 8, filters=(0,))
        d = tx.decode_png(raw)
        self.assertEqual(len(d['rows']), 512)
        tx.inspect_png(raw, role='preview')
        self.assertLess(time.time() - started, 60)


class TestRealPreviews(unittest.TestCase):
    def test_genuine_render_previews_are_accepted_and_not_uniform(self):
        paths = sorted(glob.glob(os.path.join(EVIDENCE, '*', 'artifacts', 'preview.png')))
        self.assertGreaterEqual(len(paths), 2, paths)
        for path in paths:
            with self.subTest(path=os.path.relpath(path, EVIDENCE)):
                with open(path, 'rb') as handle:
                    raw = handle.read()
                record = tx.inspect_png(raw, role='preview')
                self.assertEqual(record['status'], 'INSPECTED_QUARANTINED')
                self.assertFalse(record['statistics']['uniform'])
                self.assertGreater(record['statistics']['differing_numerator'], 0)
                self.assertEqual((record['width'], record['height']), (320, 200))
                self.assertEqual(record['source_sha256'], hashlib.sha256(raw).hexdigest())
                self.assertIs(record['execution_authorized'], False)
                self.assertIs(record['commercial_approved'], False)
                self.assertEqual(record, tx.inspect_png(raw, role='preview'))
                # the inspector must also be strict about the role: previews are RGB, so scalar roles are refused
                with self.assertRaises(tx.PngRejected):
                    tx.inspect_png(raw, role='normal')

    def test_real_previews_are_distinct_images(self):
        digests = set()
        for path in glob.glob(os.path.join(EVIDENCE, '*', 'artifacts', 'preview.png')):
            with open(path, 'rb') as handle:
                digests.add(tx.inspect_png(handle.read(), role='preview')['pixel_digest'])
        self.assertGreaterEqual(len(digests), 2)


class TestFuzz(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seeds = []
        for colour, depth, filters in ((0, 8, (0, 1)), (2, 8, (2, 3, 4)), (4, 16, (4,)), (6, 8, (1, 2, 3, 4, 0))):
            raw, _ = simple(colour, depth, 5, 4, seed=colour, filters=filters, split=(17,),
                            before=[gamma(45455), chunk(b'pHYs', bytes(9)), chunk(b'tEXt', b'k\x00v')])
            cls.seeds.append(raw)

    def run_one(self, data):
        try:
            record = tx.inspect_png(data, role='preview')
        except tx.PngRejected as error:
            self.assertIsInstance(error.code, str)
            self.assertTrue(error.code.startswith('PNG_'))
            return False
        self.assertEqual(record['status'], 'INSPECTED_QUARANTINED')
        self.assertIs(record['execution_authorized'], False)
        self.assertIs(record['commercial_approved'], False)
        self.assertEqual(len(record['pixel_digest']), 64)
        return True

    def test_seeded_byte_flips_raw(self):
        rng = random.Random(20241204)
        accepted = 0
        for i in range(2400):
            data = bytearray(self.seeds[i % len(self.seeds)])
            for _ in range(rng.choice((1, 1, 2, 3))):
                data[rng.randrange(len(data))] ^= 1 << rng.randrange(8)
            accepted += self.run_one(bytes(data))
        self.assertLess(accepted, 2400)

    def test_seeded_mutations_with_repaired_crcs_reach_deeper_checks(self):
        rng = random.Random(777)
        outcomes = {}
        for i in range(2400):
            data = bytearray(self.seeds[i % len(self.seeds)])
            mode = rng.randrange(4)
            if mode == 0:
                data[rng.randrange(8, len(data))] = rng.randrange(256)
            elif mode == 1:
                data[rng.randrange(8, len(data))] ^= 1 << rng.randrange(8)
                data[rng.randrange(8, len(data))] ^= 1 << rng.randrange(8)
            elif mode == 2:
                start = rng.randrange(8, len(data))
                data[start:start + rng.randrange(1, 8)] = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 10)))
            else:
                del data[rng.randrange(8, len(data)):][:rng.randrange(1, 6)]
            fixed = fix_crcs(bytes(data))
            try:
                tx.inspect_png(fixed, role='preview')
                outcomes['ok'] = outcomes.get('ok', 0) + 1
            except tx.PngRejected as error:
                outcomes[error.code] = outcomes.get(error.code, 0) + 1
        self.assertGreater(len(outcomes), 4, outcomes)  # the mutations reach several different checks

    def test_seeded_garbage_and_structured_garbage(self):
        rng = random.Random(99)
        for _ in range(300):
            self.run_one(bytes(rng.randrange(256) for _ in range(rng.randrange(0, 200))))
        for _ in range(300):
            body = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 100)))
            self.run_one(SIG + body)
            self.run_one(SIG + chunk(b'IHDR', body))

    def test_no_pycache_side_effects_and_no_input_in_messages(self):
        rng = random.Random(5)
        for _ in range(200):
            data = bytearray(self.seeds[1])
            data[rng.randrange(len(data))] = rng.randrange(256)
            try:
                tx.decode_png(bytes(data))
            except tx.PngRejected as error:
                self.assertEqual(str(error), error.code)


if __name__ == '__main__':
    unittest.main()
