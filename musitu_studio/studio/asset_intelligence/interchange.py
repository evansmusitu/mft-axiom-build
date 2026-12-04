"""Bounded static-geometry interchange: Wavefront OBJ and binary STL -> canonical mesh.

Pure, deterministic and offline: no file or network I/O, no external reference
(``mtllib``, ``call``, ``csh`` and friends are rejected, never resolved), no
execution and no approval. Inputs are untrusted bytes. Both converters hand the
parsed arrays to ``mesh_convert.canonical_mesh`` so the same geometry from GLB,
OBJ or STL has the same ``mesh_sha256``. The resulting record stays quarantined
(``execution_authorized: False``, ``commercial_approved: False``).

Axes: ``canonical_mesh`` takes glTF space (right-handed, +Y up). ``up='y'``
passes points through; ``up='z'`` maps each point and normal (x, y, z) to
(x, z, -y), a proper rotation that keeps handedness and winding.

OBJ profile: ASCII, at most 2 MiB, lines at most 1024 bytes, at most 20000 ``v``,
20000 ``vn``, 20000 ``vt`` and 20000 triangles after triangulation. Statements:
``#`` comments (to end of line), ``v x y z``, ``vn x y z``, ``vt u v``,
``f`` with 3 or 4 corners (a quad a b c d becomes a b c and a c d) in one
corner form for the whole file (``v``, ``v/vt``, ``v//vn``, ``v/vt/vn``) with
positive 1-based indices in range of the whole file, and the inert labels
``o``, ``g``, ``s``, ``usemtl`` (at most 1024, each token at most 128 bytes).
Unused ``vt``/``vn`` are ignored. Every other statement is rejected.

STL profile: binary only, exactly 84 + 50 n bytes with 1 <= n <= 20000, zero
attribute byte count, finite numbers. Vertices are welded by exact value; stored
facet normals must be finite but are ignored (the winding is the orientation).
"""
import hashlib
import math
import re
import struct

from . import mesh_convert

OBJ_MAX_BYTES = 2 * 1024 * 1024
OBJ_MAX_LINE_BYTES = 1024
OBJ_MAX_VERTICES = 20000
OBJ_MAX_NORMALS = 20000
OBJ_MAX_UVS = 20000
OBJ_MAX_TRIANGLES = 20000
OBJ_MAX_LABELS = 1024
OBJ_MAX_LABEL_TOKENS = 16
OBJ_MAX_LABEL_BYTES = 128
MAX_NUMBER_CHARS = 40

STL_HEADER_BYTES = 84
STL_FACET_BYTES = 50
STL_MAX_TRIANGLES = 20000
STL_MAX_BYTES = STL_HEADER_BYTES + STL_FACET_BYTES * STL_MAX_TRIANGLES
STL_MAX_VERTICES = 20000

_NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?')
_INDEX = re.compile(r'[1-9][0-9]{0,5}')
_BAD_BYTE = re.compile(rb'[^\t\n\r\x20-\x7e]')

_EXTERNAL = frozenset(('mtllib', 'maplib', 'usemap', 'call', 'shadow_obj', 'trace_obj'))
_COMMAND = frozenset(('csh',))
_FREEFORM = frozenset(('vp', 'curv', 'curv2', 'surf', 'cstype', 'deg', 'parm', 'trim', 'hole', 'scrv', 'sp', 'end'))
_LINES_POINTS = frozenset(('l', 'p'))
_LABELS = frozenset(('o', 'g', 's', 'usemtl'))


class InterchangeRejected(ValueError):
    """Fail-closed rejection with a stable reason code; never includes input bytes."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _require(ok, code):
    if not ok:
        raise InterchangeRejected(code)


def _check_options(unit, up):
    _require(type(unit) is str and unit in mesh_convert.UNIT_SCALES, 'MESH_UNIT_UNSUPPORTED')
    _require(type(up) is str and up in ('y', 'z'), 'INTERCHANGE_UP_UNSUPPORTED')


def _to_gltf(row, up):
    x, y, z = row
    return (x, y, z) if up == 'y' else (x, z, -y)


OBJ_PROFILE = 'musitu.studio.obj-mesh-profile.v1'
STL_PROFILE = 'musitu.studio.stl-mesh-profile.v1'


def _canonical(positions, indices, normals, uvs, raw, unit, index_label='u32', profile=OBJ_PROFILE):
    try:
        return mesh_convert.canonical_mesh(positions, indices, normals, uvs,
                                           source_sha256=hashlib.sha256(raw).hexdigest(), unit=unit,
                                           index_label=index_label, profile=profile)
    except mesh_convert.MeshRejected as error:
        raise InterchangeRejected(error.code) from None


def _number(token, code):
    _require(len(token) <= MAX_NUMBER_CHARS and _NUMBER.fullmatch(token) is not None, code)
    value = float(token)
    _require(math.isfinite(value), code)
    return value + 0.0


def _row(tokens, width, code):
    _require(len(tokens) == width + 1, code)
    return tuple(_number(t, code) for t in tokens[1:])


# ---------------------------------------------------------------- OBJ

def _obj_lines(raw):
    _require(type(raw) is bytes and 0 < len(raw) <= OBJ_MAX_BYTES, 'OBJ_SIZE')
    bad = _BAD_BYTE.search(raw)
    if bad is not None:
        raise InterchangeRejected('OBJ_NOT_ASCII' if raw[bad.start()] >= 0x80 else 'OBJ_CONTROL_CHARACTER')
    for line in raw.split(b'\n'):
        if line.endswith(b'\r'):          # the terminator is not part of the line: CRLF and LF files have the same limit
            line = line[:-1]
        _require(len(line) <= OBJ_MAX_LINE_BYTES, 'OBJ_LINE_TOO_LONG')
        _require(b'\r' not in line, 'OBJ_CONTROL_CHARACTER')
        text = line.decode('ascii').split('#', 1)[0]
        tokens = text.split()
        if tokens:
            yield tokens


def _corner(token):
    """(v, vt|None, vn|None) and the form name, from one face corner token."""
    parts = token.split('/')
    _require(1 <= len(parts) <= 3, 'OBJ_FACE_SYNTAX')
    for part in parts:
        _require(not part.startswith(('-', '0')) or part == '', 'OBJ_INDEX_NONPOSITIVE')
    if len(parts) == 1:
        form, wanted = 'v', (0,)
    elif len(parts) == 2:
        form, wanted = 'v/vt', (0, 1)
    elif parts[1] == '':
        form, wanted = 'v//vn', (0, 2)
    else:
        form, wanted = 'v/vt/vn', (0, 1, 2)
    values = [None, None, None]
    for slot in wanted:
        _require(_INDEX.fullmatch(parts[slot]) is not None, 'OBJ_FACE_SYNTAX')
        values[slot] = int(parts[slot])
    return form, tuple(values)


def convert_obj(raw, *, unit='m', up='y'):
    """Convert untrusted OBJ bytes to the canonical mesh record or raise InterchangeRejected."""
    _check_options(unit, up)
    positions, normals, uvs = [], [], []
    faces = []
    triangle_count = 0
    labels = 0
    form = None
    for tokens in _obj_lines(raw):
        key = tokens[0]
        if key == 'v':
            _require(len(positions) < OBJ_MAX_VERTICES, 'OBJ_VERTEX_LIMIT')
            positions.append(_row(tokens, 3, 'OBJ_VERTEX_SYNTAX'))
        elif key == 'vn':
            _require(len(normals) < OBJ_MAX_NORMALS, 'OBJ_NORMAL_LIMIT')
            normals.append(_row(tokens, 3, 'OBJ_NORMAL_SYNTAX'))
        elif key == 'vt':
            _require(len(uvs) < OBJ_MAX_UVS, 'OBJ_UV_LIMIT')
            uvs.append(_row(tokens, 2, 'OBJ_UV_SYNTAX'))
        elif key == 'f':
            corners = tokens[1:]
            _require(len(corners) >= 3, 'OBJ_FACE_CORNERS')
            _require(len(corners) <= 4, 'OBJ_FACE_TOO_MANY_CORNERS')
            parsed = [_corner(c) for c in corners]
            for kind, _ in parsed:
                if form is None:
                    form = kind
                _require(kind == form, 'OBJ_FACE_FORM_MIXED')
            cells = [c for _, c in parsed]
            triangles = [(0, 1, 2)] if len(cells) == 3 else [(0, 1, 2), (0, 2, 3)]
            triangle_count += len(triangles)
            _require(triangle_count <= OBJ_MAX_TRIANGLES, 'OBJ_TRIANGLE_LIMIT')
            for a, b, c in triangles:
                faces.append((cells[a], cells[b], cells[c]))
        elif key in _LABELS:
            labels += 1
            _require(labels <= OBJ_MAX_LABELS and len(tokens) <= 1 + OBJ_MAX_LABEL_TOKENS
                     and all(len(t) <= OBJ_MAX_LABEL_BYTES for t in tokens), 'OBJ_LABEL_LIMIT')
        elif key in _EXTERNAL:
            raise InterchangeRejected('OBJ_EXTERNAL_REFERENCE')
        elif key in _COMMAND:
            raise InterchangeRejected('OBJ_COMMAND_STATEMENT')
        elif key in _FREEFORM:
            raise InterchangeRejected('OBJ_FREEFORM_UNSUPPORTED')
        elif key in _LINES_POINTS:
            raise InterchangeRejected('OBJ_LINES_POINTS_UNSUPPORTED')
        else:
            raise InterchangeRejected('OBJ_UNKNOWN_STATEMENT')
    _require(faces, 'OBJ_NO_FACES')
    _require(len(positions) >= 3, 'OBJ_VERTEX_COUNT')

    use_uv = form in ('v/vt', 'v/vt/vn')
    use_normal = form in ('v//vn', 'v/vt/vn')
    slots = {}
    out_positions, out_normals, out_uvs, indices = [], [], [], []
    if not use_uv and not use_normal:
        for cells in faces:
            for v, _, _ in cells:
                _require(v <= len(positions), 'OBJ_INDEX_RANGE')
                indices.append(v - 1)
        out_positions = [_to_gltf(p, up) for p in positions]
    else:
        for cells in faces:
            for cell in cells:
                slot = slots.get(cell)
                if slot is None:
                    v, vt, vn = cell
                    _require(v <= len(positions) and (vt is None or vt <= len(uvs))
                             and (vn is None or vn <= len(normals)), 'OBJ_INDEX_RANGE')
                    _require(len(slots) < OBJ_MAX_VERTICES, 'OBJ_VERTEX_LIMIT')
                    slot = slots[cell] = len(slots)
                    out_positions.append(_to_gltf(positions[v - 1], up))
                    if use_uv:
                        out_uvs.append(uvs[vt - 1])
                    if use_normal:
                        out_normals.append(_to_gltf(normals[vn - 1], up))
                indices.append(slot)
    return _canonical(out_positions, indices, out_normals if use_normal else None, out_uvs if use_uv else None,
                      raw, unit)


# ---------------------------------------------------------------- STL

def convert_stl(raw, *, unit='m', up='z'):
    """Convert untrusted binary STL bytes to the canonical mesh record or raise InterchangeRejected."""
    _check_options(unit, up)
    _require(type(raw) is bytes and len(raw) <= STL_MAX_BYTES, 'STL_SIZE')
    count = struct.unpack_from('<I', raw, 80)[0] if len(raw) >= STL_HEADER_BYTES else None
    exact = count is not None and len(raw) == STL_HEADER_BYTES + STL_FACET_BYTES * count
    _require(exact or not raw.startswith(b'solid'), 'STL_ASCII_UNSUPPORTED')
    _require(count is not None, 'STL_SIZE')
    _require(1 <= count <= STL_MAX_TRIANGLES, 'STL_TRIANGLE_COUNT')
    _require(exact, 'STL_LENGTH')
    welded = {}
    positions, indices = [], []
    for facet in struct.iter_unpack('<12fH', raw[STL_HEADER_BYTES:]):
        _require(facet[12] == 0, 'STL_ATTRIBUTE_NONZERO')
        _require(all(math.isfinite(x) for x in facet[:12]), 'STL_NONFINITE')
        for k in (3, 6, 9):
            point = (facet[k] + 0.0, facet[k + 1] + 0.0, facet[k + 2] + 0.0)
            slot = welded.get(point)
            if slot is None:
                _require(len(positions) < STL_MAX_VERTICES, 'STL_VERTEX_LIMIT')
                slot = welded[point] = len(positions)
                positions.append(_to_gltf(point, up))
            indices.append(slot)
    return _canonical(positions, indices, None, None, raw, unit, profile=STL_PROFILE)
