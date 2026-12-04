"""Bounded inspection of PNG texture images.

Pure, deterministic and offline: no file or network I/O, no external reference
resolution, no native importer and no approval. The input is untrusted bytes;
the output is inert typed data that stays QUARANTINED. Nothing here authorizes
execution, commercial use or a native Blender import.

Accepted profile (``musitu.studio.png-profile.v1``): PNG signature; IHDR first
with width and height 1..2048 and at most 1 048 576 pixels, bit depth 8 or 16,
colour type 0, 2, 4 or 6, compression 0, filter method 0, interlace 0; IDAT
chunks consecutive; IEND last with nothing after it; every chunk CRC verified;
input at most 16 MiB. Ancillary chunks before IDAT are limited to gAMA, sRGB,
cHRM, pHYs, sBIT, oFFs, eXIf (at most 4096 bytes, never parsed) and tEXt (at
most 16 chunks of at most 1024 bytes, never interpreted or emitted). Palettes,
tRNS, iCCP, iTXt, zTXt, APNG chunks and every unknown chunk are rejected, each
with its own code.

Decompression: the inflated size must equal exactly ``height * (1 + row bytes)``.
Inflation is capped at that size plus one byte, so a bomb can never allocate
more than the expected size, and the zlib stream must end cleanly with no
unused data. Scanline filters 0..4 only.

Identity: ``pixel_digest`` is SHA-256 over a fixed typed header and the
unfiltered scanlines, so it depends on neither PNG compression, filters nor
metadata. Statistics use exact integers; no floats appear in any record.

Roles come from a trusted curator and are never read from the file.
"""
import hashlib
import itertools
import struct
import zlib

SCHEMA = 'musitu.studio.texture-inspection.v1'
PROFILE = 'musitu.studio.png-profile.v1'
INSPECTOR = 'png-inspect/1'

MAX_BYTES = 16 * 1024 * 1024
MAX_DIMENSION = 2048
MAX_PIXELS = 1048576
MAX_CHUNKS = 65536
MAX_EXIF_BYTES = 4096
MAX_TEXT_CHUNKS = 16
MAX_TEXT_BYTES = 1024
GAMMA_SRGB = 45455
NORMAL_UNIT_PERCENT = 99

ROLES = ('base_color', 'emission', 'normal', 'roughness', 'metallic', 'ambient_occlusion', 'height', 'preview')
_COLOUR_ROLES = ('base_color', 'emission')
_SCALAR_ROLES = ('roughness', 'metallic', 'ambient_occlusion', 'height')

_SIGNATURE = b'\x89PNG\r\n\x1a\n'
_PIXEL_MAGIC = b'MUSITU-PIXELS\x00'
_CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}
_ANCILLARY = (b'gAMA', b'sRGB', b'cHRM', b'pHYs', b'sBIT', b'oFFs', b'eXIf', b'tEXt')
_REJECTED = {
    b'PLTE': 'PNG_PALETTE', b'tRNS': 'PNG_PALETTE', b'iCCP': 'PNG_ICC_PROFILE',
    b'iTXt': 'PNG_ITXT', b'zTXt': 'PNG_ZTXT',
    b'acTL': 'PNG_APNG', b'fcTL': 'PNG_APNG', b'fdAT': 'PNG_APNG',
}


class PngRejected(ValueError):
    """Fail-closed rejection with a stable reason code; never includes input bytes."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def require(ok, code):
    if not ok:
        raise PngRejected(code)


# --------------------------------------------------------------------------- chunks

def _ihdr(data):
    require(len(data) == 13, 'PNG_IHDR')
    width, height, depth, colour, compression, filter_method, interlace = struct.unpack('>IIBBBBB', data)
    require(1 <= width <= MAX_DIMENSION and 1 <= height <= MAX_DIMENSION and width * height <= MAX_PIXELS,
            'PNG_DIMENSIONS')
    require(colour != 3, 'PNG_PALETTE')
    require(colour in _CHANNELS and depth in (8, 16), 'PNG_FORMAT')
    require(compression == 0, 'PNG_COMPRESSION_METHOD')
    require(filter_method == 0, 'PNG_FILTER_METHOD')
    require(interlace == 0, 'PNG_INTERLACE')
    return width, height, depth, colour


def _text_chunk(data):
    require(len(data) <= MAX_TEXT_BYTES, 'PNG_TEXT_LIMIT')
    split = data.find(b'\x00')
    require(1 <= split <= 79, 'PNG_ANCILLARY')
    keyword = data[:split]
    require(all(32 <= b <= 126 for b in keyword) and keyword[0] != 32 and keyword[-1] != 32
            and b'  ' not in keyword, 'PNG_ANCILLARY')
    require(b'\x00' not in data[split + 1:], 'PNG_ANCILLARY')


def _ancillary(kind, data, depth, colour, state):
    """Validate the fixed shape of an allowed ancillary chunk. Content is never interpreted further."""
    if kind == b'gAMA':
        require(len(data) == 4, 'PNG_ANCILLARY')
        gamma = struct.unpack('>I', data)[0]
        require(1 <= gamma <= 0x7FFFFFFF, 'PNG_ANCILLARY')
        state['gamma'] = gamma
    elif kind == b'sRGB':
        require(len(data) == 1 and data[0] <= 3, 'PNG_ANCILLARY')
        state['srgb'] = data[0]
    elif kind == b'cHRM':
        require(len(data) == 32, 'PNG_ANCILLARY')
    elif kind in (b'pHYs', b'oFFs'):
        require(len(data) == 9 and data[8] <= 1, 'PNG_ANCILLARY')
    elif kind == b'sBIT':
        require(len(data) == _CHANNELS[colour] and all(1 <= b <= depth for b in data), 'PNG_ANCILLARY')
    elif kind == b'eXIf':
        require(len(data) <= MAX_EXIF_BYTES, 'PNG_EXIF_SIZE')
    else:  # tEXt
        state['text'] += 1
        require(state['text'] <= MAX_TEXT_CHUNKS, 'PNG_TEXT_LIMIT')
        _text_chunk(data)


def _chunks(raw):
    """Walk and validate the chunk structure; return IHDR fields, ancillary summary and concatenated IDAT."""
    require(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES, 'PNG_SIZE')
    require(raw[:8] == _SIGNATURE[:len(raw)], 'PNG_SIGNATURE')
    require(len(raw) >= 8, 'PNG_TRUNCATED')
    pos = 8
    header = None
    seen = set()
    state = {'srgb': None, 'gamma': None, 'text': 0}
    order = []
    idat = []
    idat_bytes = 0
    idat_started = False
    count = 0
    while True:
        require(pos + 8 <= len(raw), 'PNG_TRUNCATED')
        length, kind = struct.unpack_from('>I4s', raw, pos)
        require(length <= 0x7FFFFFFF, 'PNG_CHUNK_LENGTH')
        require(pos + 12 + length <= len(raw), 'PNG_TRUNCATED')
        count += 1
        require(count <= MAX_CHUNKS, 'PNG_CHUNK_COUNT')
        data = raw[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack_from('>I', raw, pos + 8 + length)
        require(zlib.crc32(raw[pos + 4:pos + 8 + length]) & 0xFFFFFFFF == crc, 'PNG_CRC')
        pos += 12 + length
        require(all(65 <= b <= 90 or 97 <= b <= 122 for b in kind), 'PNG_CHUNK_TYPE')
        if header is None:
            require(kind == b'IHDR', 'PNG_IHDR')
            header = _ihdr(data)
            seen.add(kind)
            order.append('IHDR')
            continue
        if kind == b'IHDR':
            raise PngRejected('PNG_DUPLICATE')
        if kind in _REJECTED:
            raise PngRejected(_REJECTED[kind])
        if kind == b'IDAT':
            # Any other chunk after the first IDAT is rejected below, so IDAT chunks are consecutive.
            idat_started = True
            idat_bytes += length
            idat.append(data)
            if order[-1] != 'IDAT':
                order.append('IDAT')
            continue
        if kind == b'IEND':
            require(length == 0, 'PNG_CHUNK_LENGTH')
            require(idat_started, 'PNG_NO_IDAT')
            require(pos == len(raw), 'PNG_TRAILING')
            order.append('IEND')
            break
        require(kind in _ANCILLARY, 'PNG_UNKNOWN_CHUNK')
        require(kind not in seen or kind == b'tEXt', 'PNG_DUPLICATE')
        require(not idat_started, 'PNG_CHUNK_ORDER')
        seen.add(kind)
        _ancillary(kind, data, header[2], header[3], state)
        order.append(kind.decode('ascii'))
    return header, state, order, b''.join(idat)


# ---------------------------------------------------------------------- unfiltering

def _add_rows(a, b):
    """Bytewise addition modulo 256 of two equal-length byte strings (SWAR on big integers)."""
    n = len(a)
    x = int.from_bytes(a, 'little')
    y = int.from_bytes(b, 'little')
    low = int.from_bytes(b'\x7f' * n, 'little')
    high = int.from_bytes(b'\x80' * n, 'little')
    return (((x & low) + (y & low)) ^ ((x ^ y) & high)).to_bytes(n, 'little')


def _unfilter_row(kind, cur, prev, bpp):
    if kind == 0:
        return bytes(cur)
    if kind == 2:
        return _add_rows(cur, prev)
    if kind == 1:
        out = bytearray(len(cur))
        for c in range(bpp):
            out[c::bpp] = bytes(v & 255 for v in itertools.accumulate(cur[c::bpp]))
        return bytes(out)
    out = bytearray(cur)
    n = len(cur)
    if kind == 3:
        for i in range(min(bpp, n)):
            out[i] = (cur[i] + (prev[i] >> 1)) & 255
        for i in range(bpp, n):
            out[i] = (cur[i] + ((out[i - bpp] + prev[i]) >> 1)) & 255
        return bytes(out)
    for i in range(min(bpp, n)):
        out[i] = (cur[i] + prev[i]) & 255
    for i in range(bpp, n):
        a = out[i - bpp]
        b = prev[i]
        c = prev[i - bpp]
        pa = b - c
        pb = a - c
        pc = pa + pb
        if pa < 0:
            pa = -pa
        if pb < 0:
            pb = -pb
        if pc < 0:
            pc = -pc
        if pa <= pb and pa <= pc:
            pred = a
        elif pb <= pc:
            pred = b
        else:
            pred = c
        out[i] = (cur[i] + pred) & 255
    return bytes(out)


def decode_png(raw):
    """Decode a PNG inside the closed profile to unfiltered scanlines. Raises only PngRejected."""
    (width, height, depth, colour), state, order, compressed = _chunks(raw)
    channels = _CHANNELS[colour]
    bpp = channels * depth // 8
    stride = width * bpp
    expected = height * (1 + stride)
    inflater = zlib.decompressobj()
    try:
        data = inflater.decompress(compressed, expected + 1)
    except zlib.error:
        raise PngRejected('PNG_INFLATE') from None
    require(len(data) <= expected, 'PNG_INFLATE_SIZE')
    require(inflater.eof and not inflater.unused_data and not inflater.unconsumed_tail, 'PNG_INFLATE')
    require(len(data) == expected, 'PNG_INFLATE_SIZE')
    rows = []
    prev = bytes(stride)
    for y in range(height):
        base = y * (1 + stride)
        kind = data[base]
        require(kind <= 4, 'PNG_FILTER_TYPE')
        prev = _unfilter_row(kind, data[base + 1:base + 1 + stride], prev, bpp)
        rows.append(prev)
    return {
        'width': width, 'height': height, 'channels': channels, 'bit_depth': depth, 'color_type': colour,
        'rows': rows,
        'ancillary': {'srgb_intent': state['srgb'], 'gamma': state['gamma'], 'text_chunks': state['text'],
                      'chunk_types': order},
    }


# ----------------------------------------------------------------- identity and stats

def _decoded(value):
    """A decoded image as produced by ``decode_png``; anything else is refused with the module's own rejection."""
    ok = (type(value) is dict and all(type(value.get(key)) is int for key in ('width', 'height', 'channels', 'bit_depth'))
          and value['bit_depth'] in (8, 16) and 1 <= value['channels'] <= 4 and value['width'] >= 1 and value['height'] >= 1
          and type(value.get('rows')) is list and len(value['rows']) == value['height'])
    if ok:
        stride = value['width'] * value['channels'] * value['bit_depth'] // 8
        ok = all(type(row) is bytes and len(row) == stride for row in value['rows'])
    if not ok:
        raise PngRejected('PNG_DECODED_SHAPE')
    return value


def pixel_digest(decoded):
    """SHA-256 over a fixed typed header and every scanline; independent of PNG encoding choices."""
    decoded = _decoded(decoded)
    h = hashlib.sha256()
    h.update(_PIXEL_MAGIC)
    h.update(struct.pack('<4I', decoded['width'], decoded['height'], decoded['channels'], decoded['bit_depth']))
    for row in decoded['rows']:
        h.update(row)
    return h.hexdigest()


def _samples(decoded, row):
    """One row as a list of integer samples (big-endian for 16-bit)."""
    if decoded['bit_depth'] == 8:
        return row
    return struct.unpack('>%dH' % (len(row) // 2), row)


def image_statistics(decoded):
    """Exact integer statistics: per-channel min/max/mean numerator, mode pixel and coverage."""
    decoded = _decoded(decoded)
    channels = decoded['channels']
    width, height = decoded['width'], decoded['height']
    pixel_bytes = channels * decoded['bit_depth'] // 8
    count = width * height
    lows = [None] * channels
    highs = [None] * channels
    sums = [0] * channels
    pixels = []
    for row in decoded['rows']:
        samples = _samples(decoded, row)
        for c in range(channels):
            column = samples[c::channels]
            lo, hi = min(column), max(column)
            lows[c] = lo if lows[c] is None or lo < lows[c] else lows[c]
            highs[c] = hi if highs[c] is None or hi > highs[c] else highs[c]
            sums[c] += sum(column)
        pixels.extend(int.from_bytes(row[i:i + pixel_bytes], 'big') for i in range(0, len(row), pixel_bytes))
    pixels.sort()
    best_value, best_count = 0, 0
    for value, group in itertools.groupby(pixels):
        n = sum(1 for _ in group)
        if n > best_count:  # ascending order, so ties keep the smallest value
            best_value, best_count = value, n
    packed = best_value.to_bytes(pixel_bytes, 'big')
    mode = list(_samples(decoded, packed))
    return {
        'pixel_count': count,
        'channels': [{'min': lows[c], 'max': highs[c], 'mean_numerator': sums[c]} for c in range(channels)],
        'most_common_pixel': mode,
        'most_common_count': best_count,
        'differing_numerator': count - best_count,
        'differing_denominator': count,
        'uniform': all(lows[c] == highs[c] for c in range(channels)),
    }


# --------------------------------------------------------------------------- roles

def _check_normal(decoded):
    """Decode n = 2*s/max - 1 exactly in integers: unit length within 0.1, positive mean z."""
    require(decoded['channels'] == 3, 'PNG_ROLE_CHANNELS')
    top = (1 << decoded['bit_depth']) - 1
    low_sq, high_sq = 81 * top * top, 121 * top * top
    ok = 0
    z_sum = 0
    for row in decoded['rows']:
        samples = _samples(decoded, row)
        xs = [2 * v - top for v in samples[0::3]]
        ys = [2 * v - top for v in samples[1::3]]
        zs = [2 * v - top for v in samples[2::3]]
        z_sum += sum(zs)
        for x, y, z in zip(xs, ys, zs):
            if low_sq <= 100 * (x * x + y * y + z * z) <= high_sq:
                ok += 1
    total = decoded['width'] * decoded['height']
    require(ok * 100 >= NORMAL_UNIT_PERCENT * total, 'PNG_NORMAL_MAP')
    require(z_sum > 0, 'PNG_NORMAL_MAP')
    return {'unit_length_pixels': ok, 'pixel_count': total, 'mean_z_positive': True}


def _check_scalar(decoded):
    require(decoded['channels'] in (1, 3), 'PNG_ROLE_CHANNELS')
    if decoded['channels'] == 3:
        for row in decoded['rows']:
            samples = _samples(decoded, row)
            require(samples[0::3] == samples[1::3] == samples[2::3], 'PNG_ROLE_NOT_GRAY')
    return {'gray_equivalent': True}


def _is_opaque(decoded, stats):
    colour = decoded['color_type']
    if colour in (4, 6):
        return stats['channels'][-1]['min'] == (1 << decoded['bit_depth']) - 1
    return True


def inspect_png(raw, *, role):
    """Inspect PNG bytes for a trusted curator-supplied role. Evidence only: never an approval."""
    require(type(role) is str and role in ROLES, 'PNG_ROLE')
    decoded = decode_png(raw)
    ancillary = decoded['ancillary']
    channels = decoded['channels']
    basis = None
    if role in _COLOUR_ROLES:
        require(channels in (3, 4), 'PNG_ROLE_CHANNELS')
        space = 'sRGB'
        if ancillary['srgb_intent'] is not None:
            basis = 'SRGB_CHUNK'
        elif ancillary['gamma'] == GAMMA_SRGB:
            basis = 'GAMMA_45455'
        else:
            basis = 'ASSUMED'
        check = None
    elif role == 'preview':
        space, basis, check = 'UNSPECIFIED', 'NOT_APPLICABLE', None
    else:
        require(ancillary['srgb_intent'] is None, 'PNG_ROLE_SRGB')
        space, basis = 'non-colour', 'ROLE'
        check = _check_normal(decoded) if role == 'normal' else _check_scalar(decoded)
    stats = image_statistics(decoded)
    return {
        'schema': SCHEMA,
        'profile': PROFILE,
        'inspector': INSPECTOR,
        'role': role,
        'colour_space': space,
        'colour_space_basis': basis,
        'role_check': check,
        'source_sha256': hashlib.sha256(raw).hexdigest(),
        'byte_length': len(raw),
        'width': decoded['width'],
        'height': decoded['height'],
        'channels': channels,
        'bit_depth': decoded['bit_depth'],
        'color_type': decoded['color_type'],
        'pixel_digest': pixel_digest(decoded),
        'statistics': stats,
        'ancillary': ancillary,
        'power_of_two': all(v & (v - 1) == 0 for v in (decoded['width'], decoded['height'])),
        'opaque': _is_opaque(decoded, stats),
        'status': 'INSPECTED_QUARANTINED',
        'native_import': 'DISABLED',
        'execution_authorized': False,
        'commercial_approved': False,
    }
