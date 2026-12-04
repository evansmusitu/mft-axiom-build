"""Bounded conversion of an inspected static-mesh GLB into the canonical Studio mesh.

Pure, deterministic and offline: no file or network I/O, no decompression, no
external reference resolution, no native importer and no approval. The input is
untrusted bytes; the output is inert typed data that stays QUARANTINED. Nothing
here authorizes execution, commercial use or a native Blender import.

Accepted profile (``musitu.studio.glb-mesh-profile.v2``): GLB 2.0, exactly one
JSON chunk and one BIN chunk, one buffer, one scene, one untransformed node, one
mesh, one indexed TRIANGLES primitive with float32 POSITION and optionally
float32 NORMAL and float32 TEXCOORD_0. Buffer views are tightly packed, in
accessor order and cover the whole buffer. Everything else is rejected:
extensions, extras, URIs, images, textures, materials, samplers, skins,
animations, cameras, morph targets, sparse or normalized accessors, interleaved
views, node transforms and unknown attributes.

Coordinates: glTF is right-handed, +Y up, metres. Studio/MSL space is
right-handed, +Z up, metres. The conversion ``(x, y, z) -> (x, -z, y)`` is a
proper rotation, so handedness and triangle winding are preserved and it is
applied exactly once. A trusted caller may declare the authoring unit from a
closed allowlist; it is never read from the asset.

Identity: ``mesh_sha256`` is SHA-256 over a fixed little-endian typed layout of
the canonical geometry, so it does not depend on JSON number formatting. The
canonical form is invariant under vertex renumbering, triangle reordering and
triangle rotation, and exact-duplicate vertices are welded, so the same geometry
exported twice deduplicates to one identity.
"""
import hashlib
import json
import math
import struct

from ..msl_v2.parse import parse_scene

PROFILE = 'musitu.studio.glb-mesh-profile.v2'
SCHEMA = 'musitu.studio.canonical-mesh.v1'
CONVERTER = 'glb-mesh-convert/1'
# Closed set of bounded source parsers that may feed the canonical mesh contract. The mesh identity
# (mesh_sha256) is independent of the source format; the record states which parser produced it.
SOURCE_PROFILES = (PROFILE, 'musitu.studio.obj-mesh-profile.v1', 'musitu.studio.stl-mesh-profile.v1')
AXIS_CONVERSION = 'gltf(x,y,z)->msl(x,-z,y)'

MAX_BYTES = 2 * 1024 * 1024
MAX_JSON_BYTES = 65536
MAX_VERTICES = 20000
MAX_TRIANGLES = 20000
MAX_COORDINATE_M = 1000.0
MAX_UV = 64.0
NORMAL_UNIT_TOLERANCE = 0.01
MIN_DOUBLE_AREA = 1e-12
MAX_NAME = 128

# Exact rational metres-per-unit. The unit is a trusted curator declaration.
UNIT_SCALES = {'m': (1, 1), 'cm': (1, 100), 'mm': (1, 1000), 'in': (254, 10000), 'ft': (3048, 10000)}

_MAGIC = b'MUSITU-MESH\x00'
_LAYOUT_VERSION = 1
_FLAG_NORMAL = 1
_FLAG_UV0 = 2
_JSON = 0x4E4F534A
_BIN = 0x004E4942
_FLOAT = 5126
_INDEX_TYPES = {5123: ('<H', 2, 'u16'), 5125: ('<I', 4, 'u32')}
_ATTRIBUTES = ('POSITION', 'NORMAL', 'TEXCOORD_0')


class MeshRejected(ValueError):
    """Fail-closed rejection with a stable reason code; never includes input bytes."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def require(ok, code):
    if not ok:
        raise MeshRejected(code)


def _f32(value):
    """Round a finite Python float to the nearest IEEE-754 binary32 value."""
    try:
        out = struct.unpack('<f', struct.pack('<f', value))[0]
    except (OverflowError, struct.error):
        raise MeshRejected('GLB_NUMBER_RANGE') from None
    require(math.isfinite(out), 'GLB_NUMBER_RANGE')
    return 0.0 if out == 0 else out


def _closed(value, required, optional=(), code='GLB_UNSUPPORTED_FIELDS'):
    require(type(value) is dict and set(required) <= value.keys() <= set(required) | set(optional), code)
    return value


def _one(value, code):
    require(type(value) is list and len(value) == 1, code)
    return value[0]


def _uint(value, lo, hi, code):
    require(type(value) is int and lo <= value <= hi, code)
    return value


def _name(holder):
    """Optional inert label. Bounded and printable; never interpreted or emitted."""
    if 'name' in holder:
        text = holder['name']
        require(type(text) is str and len(text) <= MAX_NAME and text.isprintable(), 'GLB_NAME')


def _container(raw):
    require(type(raw) is bytes and 28 <= len(raw) <= MAX_BYTES, 'GLB_SIZE')
    magic, version, total = struct.unpack_from('<4sII', raw, 0)
    require(magic == b'glTF' and version == 2 and total == len(raw), 'GLB_HEADER')
    json_len, json_kind = struct.unpack_from('<II', raw, 12)
    require(json_kind == _JSON and 0 < json_len <= MAX_JSON_BYTES and json_len % 4 == 0
            and 20 + json_len + 8 <= len(raw), 'GLB_JSON_CHUNK')
    bin_len, bin_kind = struct.unpack_from('<II', raw, 20 + json_len)
    require(bin_kind == _BIN and bin_len > 0 and bin_len % 4 == 0
            and 28 + json_len + bin_len == len(raw), 'GLB_BIN_CHUNK')
    try:
        document = parse_scene(raw[20:20 + json_len])
    except MeshRejected:
        raise
    except ValueError:
        raise MeshRejected('GLB_JSON') from None
    return document, raw[28 + json_len:]


def _extrema(accessor, columns, exact_int=False):
    """Declared min/max must equal the actual data in its stored representation."""
    for key, pick in (('min', min), ('max', max)):
        if key not in accessor:
            continue
        declared = accessor[key]
        require(type(declared) is list and len(declared) == len(columns), 'GLB_ACCESSOR_EXTREMA')
        for value, column in zip(declared, columns):
            actual = pick(column)
            if exact_int:
                require(type(value) is int and value == actual, 'GLB_ACCESSOR_EXTREMA')
            else:
                require(type(value) in (int, float) and math.isfinite(value) and abs(value) < 3.5e38
                        and _f32(value) == actual, 'GLB_ACCESSOR_EXTREMA')


def _decode(raw):
    document, binary = _container(raw)
    _closed(document, ('asset', 'buffers', 'bufferViews', 'accessors', 'meshes', 'nodes', 'scenes', 'scene'))
    asset = _closed(document['asset'], ('version',), ('generator', 'copyright', 'minVersion'))
    require(asset['version'] == '2.0' and asset.get('minVersion', '2.0') == '2.0', 'GLB_VERSION')
    for key, cap in (('generator', 256), ('copyright', 512)):
        if key in asset:
            require(type(asset[key]) is str and len(asset[key]) <= cap and asset[key].isprintable(), 'GLB_ASSET_METADATA')

    _uint(document['scene'], 0, 0, 'GLB_SCENE')
    scene = _closed(_one(document['scenes'], 'GLB_SCENE'), ('nodes',), ('name',))
    _name(scene)
    _uint(_one(scene['nodes'], 'GLB_SCENE'), 0, 0, 'GLB_SCENE')
    node = _closed(_one(document['nodes'], 'GLB_NODE'), ('mesh',), ('name',), 'GLB_NODE')
    _name(node)
    _uint(node['mesh'], 0, 0, 'GLB_NODE')
    mesh = _closed(_one(document['meshes'], 'GLB_MESH'), ('primitives',), ('name',), 'GLB_MESH')
    _name(mesh)
    primitive = _closed(_one(mesh['primitives'], 'GLB_PRIMITIVE'), ('attributes', 'indices'), ('mode',), 'GLB_PRIMITIVE')
    _uint(primitive.get('mode', 4), 4, 4, 'GLB_PRIMITIVE_MODE')
    attributes = primitive['attributes']
    require(type(attributes) is dict and 'POSITION' in attributes and set(attributes) <= set(_ATTRIBUTES),
            'GLB_UNSUPPORTED_ATTRIBUTE')
    present = [name for name in _ATTRIBUTES if name in attributes]
    for slot, name in enumerate(present):
        _uint(attributes[name], slot, slot, 'GLB_ACCESSOR_ORDER')
    _uint(primitive['indices'], len(present), len(present), 'GLB_ACCESSOR_ORDER')

    buffer = _closed(_one(document['buffers'], 'GLB_BUFFER'), ('byteLength',), ('name',), 'GLB_BUFFER')
    _name(buffer)
    length = _uint(buffer['byteLength'], 1, len(binary), 'GLB_BUFFER')
    require(len(binary) - length <= 3 and not any(binary[length:]), 'GLB_BUFFER_PADDING')

    views = document['bufferViews']
    accessors = document['accessors']
    slots = len(present) + 1
    require(type(views) is list and type(accessors) is list and len(views) == slots and len(accessors) == slots,
            'GLB_ACCESSOR_ORDER')

    cursor = 0
    columns_out = {}
    vertex_count = None
    index_values = None
    index_label = None
    for slot in range(slots):
        view = _closed(views[slot], ('buffer', 'byteLength'), ('byteOffset', 'target', 'name'), 'GLB_VIEW')
        _name(view)
        _uint(view['buffer'], 0, 0, 'GLB_VIEW')
        is_index = slot == slots - 1
        if 'target' in view:
            _uint(view['target'], 34963 if is_index else 34962, 34963 if is_index else 34962, 'GLB_VIEW_TARGET')
        offset = _uint(view.get('byteOffset', 0), 0, length, 'GLB_VIEW_RANGE')
        size = _uint(view['byteLength'], 1, length, 'GLB_VIEW_RANGE')
        # Tightly packed, in order, no gaps: no hidden or overlapping buffer data.
        require(offset == cursor and offset % 4 == 0 and offset + size <= length, 'GLB_VIEW_LAYOUT')
        accessor = _closed(accessors[slot], ('bufferView', 'componentType', 'count', 'type'),
                           ('byteOffset', 'min', 'max', 'normalized', 'name'), 'GLB_ACCESSOR')
        _name(accessor)
        _uint(accessor['bufferView'], slot, slot, 'GLB_ACCESSOR_ORDER')
        _uint(accessor.get('byteOffset', 0), 0, 0, 'GLB_ACCESSOR_OFFSET')
        require(accessor.get('normalized', False) is False, 'GLB_ACCESSOR_NORMALIZED')
        component = accessor['componentType']
        require(type(component) is int, 'GLB_ACCESSOR_TYPE')
        data = binary[offset:offset + size]
        if is_index:
            require(component in _INDEX_TYPES and accessor['type'] == 'SCALAR', 'GLB_INDEX_TYPE')
            fmt, width, index_label = _INDEX_TYPES[component]
            count = _uint(accessor['count'], 3, 3 * MAX_TRIANGLES, 'GLB_INDEX_COUNT')
            require(count % 3 == 0 and size == count * width, 'GLB_INDEX_COUNT')
            index_values = [item[0] for item in struct.iter_unpack(fmt, data)]
            _extrema(accessor, [index_values], exact_int=True)
        else:
            name = present[slot]
            width = 2 if name == 'TEXCOORD_0' else 3
            require(component == _FLOAT and accessor['type'] == ('VEC2' if width == 2 else 'VEC3'), 'GLB_ACCESSOR_TYPE')
            count = _uint(accessor['count'], 3, MAX_VERTICES, 'GLB_VERTEX_COUNT')
            require(size == count * width * 4, 'GLB_ACCESSOR_SIZE')
            if vertex_count is None:
                vertex_count = count
            require(count == vertex_count, 'GLB_ATTRIBUTE_COUNT')
            rows = list(struct.iter_unpack('<%df' % width, data))
            require(all(math.isfinite(x) for row in rows for x in row), 'GLB_NONFINITE')
            if name == 'POSITION':
                require('min' in accessor and 'max' in accessor, 'GLB_POSITION_EXTREMA_REQUIRED')
            _extrema(accessor, list(zip(*rows)))
            columns_out[name] = rows
        cursor = offset + size
    require(cursor == length, 'GLB_VIEW_LAYOUT')
    require(all(i < vertex_count for i in index_values), 'GLB_INDEX_RANGE')
    return columns_out, index_values, index_label, {'generator': asset.get('generator'), 'copyright': asset.get('copyright')}


def _cross(u, v):
    return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _topology(positions, triangles):
    """Geometric topology on position-welded vertices (attribute seams ignored)."""
    ids = {}
    topo = []
    for p in positions:
        key = struct.pack('<3f', *p)
        topo.append(ids.setdefault(key, len(ids)))
    parent = list(range(len(ids)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    edges = {}
    area = 0.0
    volume = 0.0
    faces = {}
    for a, b, c in triangles:
        ta, tb, tc = topo[a], topo[b], topo[c]
        for x, y in ((ta, tb), (tb, tc), (tc, ta)):
            entry = edges.setdefault((x, y) if x < y else (y, x), [0, 0])
            entry[0 if x < y else 1] += 1
            rx, ry = find(x), find(y)
            if rx != ry:
                parent[max(rx, ry)] = min(rx, ry)
        low = min(ta, tb, tc)
        face = (ta, tb, tc) if low == ta else (tb, tc, ta) if low == tb else (tc, ta, tb)
        faces[face] = faces.get(face, 0) + 1
        pa, pb, pc = positions[a], positions[b], positions[c]
        normal = _cross(_sub(pb, pa), _sub(pc, pa))
        area += math.sqrt(_dot(normal, normal)) / 2
        volume += _dot(pa, _cross(pb, pc)) / 6
    # Same positions and winding but different attributes: coincident surface copies.
    coincident = sum(n - 1 for n in faces.values())
    # Same positions, opposite winding: double-sided pairs.
    opposed_pairs = sum(min(n, faces.get((f[0], f[2], f[1]), 0)) for f, n in faces.items() if f[1] < f[2])
    boundary = sum(1 for f, r in edges.values() if f + r == 1)
    nonmanifold = sum(1 for f, r in edges.values() if f + r > 2)
    inconsistent = sum(1 for f, r in edges.values() if f + r == 2 and f != r)
    components = len({find(i) for i in range(len(ids))})
    closed = boundary == 0 and nonmanifold == 0
    oriented = inconsistent == 0 and nonmanifold == 0
    euler = len(ids) - len(edges) + len(triangles)
    genus = None
    if closed and oriented and components == 1 and (2 - euler) % 2 == 0 and euler <= 2:
        genus = (2 - euler) // 2
    if closed and oriented and volume > 0:
        orientation = 'outward'
    elif closed and oriented and volume < 0:
        orientation = 'inward'
    else:
        orientation = 'undetermined'
    return {
        'position_vertices': len(ids), 'edges': len(edges), 'faces': len(triangles),
        'boundary_edges': boundary, 'nonmanifold_edges': nonmanifold, 'inconsistent_edges': inconsistent,
        'opposed_face_pairs': opposed_pairs, 'coincident_faces': coincident, 'components': components, 'euler_characteristic': euler,
        'closed': closed, 'oriented': oriented, 'watertight': closed and oriented, 'genus': genus,
        'orientation': orientation, 'surface_area_m2': area,
        'signed_volume_m3': volume if closed and oriented else None,
    }


def _canonicalize(positions, normals, uvs, indices):
    """Weld exact duplicates, order triangles and vertices canonically."""
    count = len(positions)
    keys = []
    for i in range(count):
        key = struct.pack('<3f', *positions[i])
        if normals is not None:
            key += struct.pack('<3f', *normals[i])
        if uvs is not None:
            key += struct.pack('<2f', *uvs[i])
        keys.append(key)
    welded = {}
    remap = []
    unique = []
    for i, key in enumerate(keys):
        slot = welded.get(key)
        if slot is None:
            slot = welded[key] = len(unique)
            unique.append(i)
        remap.append(slot)
    order = sorted(range(len(unique)), key=lambda slot: keys[unique[slot]])
    rank = [0] * len(unique)
    for position, slot in enumerate(order):
        rank[slot] = position
    triangles = []
    for a, b, c in zip(indices[0::3], indices[1::3], indices[2::3]):
        ra, rb, rc = rank[remap[a]], rank[remap[b]], rank[remap[c]]
        require(ra != rb and rb != rc and ra != rc, 'MESH_DEGENERATE_TRIANGLE')
        low = min(ra, rb, rc)
        triangles.append((ra, rb, rc) if low == ra else (rb, rc, ra) if low == rb else (rc, ra, rb))
    triangles.sort()
    require(all(x != y for x, y in zip(triangles, triangles[1:])), 'MESH_DUPLICATE_TRIANGLE')
    final = {}
    source = []
    out = []
    for triangle in triangles:
        for r in triangle:
            slot = final.get(r)
            if slot is None:
                slot = final[r] = len(source)
                source.append(unique[order[r]])
            out.append(slot)
    return source, out, count - len(unique), len(unique) - len(source)


def _typed_buffer(positions, normals, uvs, indices):
    flags = (_FLAG_NORMAL if normals is not None else 0) | (_FLAG_UV0 if uvs is not None else 0)
    parts = [_MAGIC, struct.pack('<IIII', _LAYOUT_VERSION, len(positions), len(indices) // 3, flags)]
    parts.append(struct.pack('<%df' % (3 * len(positions)), *[x for p in positions for x in p]))
    if normals is not None:
        parts.append(struct.pack('<%df' % (3 * len(normals)), *[x for n in normals for x in n]))
    if uvs is not None:
        parts.append(struct.pack('<%df' % (2 * len(uvs)), *[x for t in uvs for x in t]))
    parts.append(struct.pack('<%dI' % len(indices), *indices))
    return b''.join(parts)


def _measure(positions, normals, uvs, indices):
    """Validate canonical arrays and derive bounds, topology and attribute metrics."""
    triangles = list(zip(indices[0::3], indices[1::3], indices[2::3]))
    for a, b, c in triangles:
        normal = _cross(_sub(positions[b], positions[a]), _sub(positions[c], positions[a]))
        require(math.sqrt(_dot(normal, normal)) > MIN_DOUBLE_AREA, 'MESH_DEGENERATE_TRIANGLE')
    columns = list(zip(*positions))
    lo = [min(c) for c in columns]
    hi = [max(c) for c in columns]
    require(all(abs(x) <= MAX_COORDINATE_M for x in lo + hi), 'MESH_COORDINATE_BOUNDS')
    report = {
        'bounds_m': {'min': lo, 'max': hi},
        'dimensions_m': [h - l for l, h in zip(lo, hi)],
        'radius_m': max(math.sqrt(_dot(p, p)) for p in positions),
        'topology': _topology(positions, triangles),
    }
    if normals is not None:
        worst = 0.0
        for n in normals:
            worst = max(worst, abs(math.sqrt(_dot(n, n)) - 1))
        require(worst <= NORMAL_UNIT_TOLERANCE, 'MESH_NORMAL_NOT_UNIT')
        agree = 0
        for a, b, c in triangles:
            face = _cross(_sub(positions[b], positions[a]), _sub(positions[c], positions[a]))
            agree += sum(1 for i in (a, b, c) if _dot(face, normals[i]) > 0)
        report['normal_report'] = {'max_unit_error': worst, 'corners_following_winding': agree,
                             'corners': 3 * len(triangles), 'follow_winding': agree == 3 * len(triangles)}
    if uvs is not None:
        require(all(abs(x) <= MAX_UV for t in uvs for x in t), 'MESH_UV_BOUNDS')
        ucol, vcol = zip(*uvs)
        bounds = {'min': [min(ucol), min(vcol)], 'max': [max(ucol), max(vcol)]}
        report['uv0_report'] = {'bounds': bounds, 'in_unit_square': bounds['min'][0] >= 0 and bounds['min'][1] >= 0
                         and bounds['max'][0] <= 1 and bounds['max'][1] <= 1}
    return report


def _record(positions, normals, uvs, indices, *, source_sha256, unit, welding, declared, profile=PROFILE):
    report = _measure(positions, normals, uvs, indices)
    buffer = _typed_buffer(positions, normals, uvs, indices)
    attributes = {'position': {'component': 'f32', 'width': 3}}
    if normals is not None:
        attributes['normal'] = {'component': 'f32', 'width': 3}
    if uvs is not None:
        attributes['uv0'] = {'component': 'f32', 'width': 2}
    num, den = UNIT_SCALES[unit]
    record = {
        'schema': SCHEMA, 'converter': CONVERTER, 'source_profile': profile, 'source_sha256': source_sha256,
        'space': {'handedness': 'right', 'up': '+Z', 'forward': '+Y', 'unit': 'm',
                  'axis_conversion': AXIS_CONVERSION, 'source_unit': unit, 'metres_per_source_unit': [num, den]},
        'vertex_count': len(positions), 'triangle_count': len(indices) // 3,
        'attributes': attributes, 'index_component': 'u32',
        'positions': [list(p) for p in positions],
        'normals': None if normals is None else [list(n) for n in normals],
        'uvs': None if uvs is None else [list(t) for t in uvs],
        'indices': list(indices),
        'welding': welding, 'declared_metadata': declared,
        'typed_buffer_bytes': len(buffer), 'mesh_sha256': hashlib.sha256(buffer).hexdigest(),
        'status': 'CONVERTED_QUARANTINED', 'native_import': 'DISABLED',
        'execution_authorized': False, 'commercial_approved': False,
        **report,
    }
    return record


def canonical_mesh(positions, indices, normals=None, uvs=None, *, source_sha256, unit='m', declared=None,
                   index_label='u32', profile=PROFILE):
    """Canonical record from decoded glTF-space arrays (rows of finite numbers).

    Shared by GLB ingestion and by native artifact verification, so an asset
    and an exported delivery mesh with the same geometry get the same identity.
    """
    require(type(unit) is str and unit in UNIT_SCALES, 'MESH_UNIT_UNSUPPORTED')
    require(type(profile) is str and profile in SOURCE_PROFILES, 'MESH_PROFILE_UNSUPPORTED')
    require(index_label in ('u16', 'u32'), 'GLB_INDEX_TYPE')
    count = len(positions)
    require(3 <= count <= MAX_VERTICES and len(indices) % 3 == 0 and 3 <= len(indices) <= 3 * MAX_TRIANGLES,
            'MESH_RECORD_COUNTS')
    require(all(type(i) is int and 0 <= i < count for i in indices), 'GLB_INDEX_RANGE')
    require((normals is None or len(normals) == count) and (uvs is None or len(uvs) == count), 'GLB_ATTRIBUTE_COUNT')
    num, den = UNIT_SCALES[unit]

    def place(row):
        x, y, z = row
        out = (_f32(x * num / den), _f32(-z * num / den), _f32(y * num / den))
        require(all(abs(v) <= MAX_COORDINATE_M for v in out), 'MESH_COORDINATE_BOUNDS')
        return out

    placed = [place(row) for row in positions]
    placed_normals = None if normals is None else [(_f32(x), _f32(-z), _f32(y)) for x, y, z in normals]
    placed_uvs = None if uvs is None else [(_f32(u), _f32(v)) for u, v in uvs]
    source, canonical_indices, welded, unreferenced = _canonicalize(placed, placed_normals, placed_uvs, list(indices))
    placed = [placed[i] for i in source]
    placed_normals = None if placed_normals is None else [placed_normals[i] for i in source]
    placed_uvs = None if placed_uvs is None else [placed_uvs[i] for i in source]
    welding = {'source_vertices': count, 'duplicate_vertices_welded': welded,
               'unreferenced_vertices_removed': unreferenced, 'canonical_vertices': len(placed),
               'source_index_component': index_label}
    return _record(placed, placed_normals, placed_uvs, canonical_indices, source_sha256=source_sha256, unit=unit,
                   welding=welding, declared=declared or {'generator': None, 'copyright': None}, profile=profile)


def convert_glb(raw, *, unit='m'):
    """Convert untrusted GLB bytes to the canonical mesh record or raise MeshRejected."""
    require(type(unit) is str and unit in UNIT_SCALES, 'MESH_UNIT_UNSUPPORTED')
    columns, indices, index_label, declared = _decode(raw)
    return canonical_mesh(columns['POSITION'], indices, columns.get('NORMAL'), columns.get('TEXCOORD_0'),
                          source_sha256=hashlib.sha256(raw).hexdigest(), unit=unit, declared=declared,
                          index_label=index_label)


def _rows(value, width, count, code):
    require(type(value) is list and len(value) == count, code)
    out = []
    for row in value:
        require(type(row) is list and len(row) == width
                and all(type(x) is float and math.isfinite(x) for x in row), code)
        fixed = tuple(_f32(x) for x in row)
        # Stored values must already be exact binary32 values: no silent rounding.
        require(fixed == tuple(row), code)
        out.append(fixed)
    return out


def _metadata(record):
    """Source-descriptive fields cannot be re-derived from geometry; bound their shape."""
    source = record.get('source_sha256')
    require(type(source) is str and len(source) == 64 and all(c in '0123456789abcdef' for c in source),
            'MESH_RECORD_SOURCE')
    space = record.get('space')
    require(type(space) is dict and space.get('source_unit') in UNIT_SCALES, 'MESH_RECORD_SPACE')
    welding = record.get('welding')
    counters = ('source_vertices', 'duplicate_vertices_welded', 'unreferenced_vertices_removed', 'canonical_vertices')
    require(type(welding) is dict and set(welding) == set(counters) | {'source_index_component'}
            and all(type(welding[k]) is int and 0 <= welding[k] <= MAX_VERTICES for k in counters)
            and welding['source_index_component'] in ('u16', 'u32')
            and welding['source_vertices'] - welding['duplicate_vertices_welded']
            - welding['unreferenced_vertices_removed'] == welding['canonical_vertices'], 'MESH_RECORD_WELDING')
    declared = record.get('declared_metadata')
    require(type(declared) is dict and set(declared) == {'generator', 'copyright'}
            and all(v is None or (type(v) is str and len(v) <= 512 and v.isprintable()) for v in declared.values()),
            'MESH_RECORD_METADATA')
    return source, space['source_unit'], welding, declared


def _same(a, b):
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


def verify_mesh(record):
    """Independently re-derive a canonical record from its arrays; trusts no stored digest. Raises only MeshRejected."""
    try:
        return _verify_mesh(record)
    except MeshRejected:
        raise
    except (ValueError, TypeError, ArithmeticError, KeyError, IndexError, RecursionError):
        raise MeshRejected('MESH_RECORD_MISMATCH') from None


def _verify_mesh(record):
    require(type(record) is dict and record.get('schema') == SCHEMA and record.get('converter') == CONVERTER
            and type(record.get('source_profile')) is str and record['source_profile'] in SOURCE_PROFILES, 'MESH_RECORD_SCHEMA')
    count = record.get('vertex_count')
    triangles = record.get('triangle_count')
    require(type(count) is int and 3 <= count <= MAX_VERTICES and type(triangles) is int
            and 1 <= triangles <= MAX_TRIANGLES, 'MESH_RECORD_COUNTS')
    positions = _rows(record.get('positions'), 3, count, 'MESH_RECORD_POSITIONS')
    normals = None if record.get('normals') is None else _rows(record['normals'], 3, count, 'MESH_RECORD_NORMALS')
    uvs = None if record.get('uvs') is None else _rows(record['uvs'], 2, count, 'MESH_RECORD_UVS')
    indices = record.get('indices')
    require(type(indices) is list and len(indices) == 3 * triangles
            and all(type(i) is int and 0 <= i < count for i in indices), 'MESH_RECORD_INDICES')
    source, unit, welding, declared = _metadata(record)
    require(welding['canonical_vertices'] == count, 'MESH_RECORD_WELDING')
    # The stored arrays must already be in canonical form.
    again, canonical_indices, welded, unreferenced = _canonicalize(positions, normals, uvs, indices)
    require(again == list(range(count)) and canonical_indices == indices and welded == 0 and unreferenced == 0,
            'MESH_RECORD_NOT_CANONICAL')
    expected = _record(positions, normals, uvs, indices, source_sha256=source, unit=unit,
                       welding=welding, declared=declared, profile=record['source_profile'])
    require(_same(expected, record), 'MESH_RECORD_MISMATCH')
    return expected


def encode_mesh(record):
    """Typed little-endian buffer whose SHA-256 is the mesh identity."""
    verified = verify_mesh(record)
    normals = None if verified['normals'] is None else [tuple(n) for n in verified['normals']]
    uvs = None if verified['uvs'] is None else [tuple(t) for t in verified['uvs']]
    return _typed_buffer([tuple(p) for p in verified['positions']], normals, uvs, verified['indices'])


_ARRAYS = ('positions', 'normals', 'uvs', 'indices')


def describe(record):
    """Array-free descriptor of a verified mesh for receipts, discovery and review."""
    verified = verify_mesh(record)
    out = {key: value for key, value in verified.items() if key not in _ARRAYS}
    out['schema'] = 'musitu.studio.mesh-asset.v1'
    return out


def decode_mesh(buffer, descriptor):
    """Rebuild the full canonical record from its typed buffer and stored descriptor.

    Every geometric fact in the descriptor is recomputed from the bytes and must
    match exactly, so a tampered buffer or descriptor is rejected.
    """
    header = len(_MAGIC) + 16
    require(type(buffer) is bytes and header < len(buffer) <= len(_MAGIC) + 16 + MAX_VERTICES * 32 + MAX_TRIANGLES * 12
            and buffer[:len(_MAGIC)] == _MAGIC, 'MESH_BUFFER_HEADER')
    version, count, triangles, flags = struct.unpack_from('<IIII', buffer, len(_MAGIC))
    require(version == _LAYOUT_VERSION and 3 <= count <= MAX_VERTICES and 1 <= triangles <= MAX_TRIANGLES
            and flags & ~(_FLAG_NORMAL | _FLAG_UV0) == 0, 'MESH_BUFFER_HEADER')
    has_normal = bool(flags & _FLAG_NORMAL)
    has_uv = bool(flags & _FLAG_UV0)
    expected = header + count * 12 + (count * 12 if has_normal else 0) + (count * 8 if has_uv else 0) + triangles * 12
    require(len(buffer) == expected, 'MESH_BUFFER_SIZE')
    cursor = header

    def floats(width):
        nonlocal cursor
        flat = struct.unpack_from('<%df' % (width * count), buffer, cursor)
        cursor += 4 * width * count
        require(all(math.isfinite(x) for x in flat), 'MESH_BUFFER_NONFINITE')
        # Canonical buffers never contain negative zero; compare via repr to detect it.
        require(all(x != 0 or math.copysign(1, x) > 0 for x in flat), 'MESH_BUFFER_NEGATIVE_ZERO')
        return [list(flat[i:i + width]) for i in range(0, len(flat), width)]

    positions = floats(3)
    normals = floats(3) if has_normal else None
    uvs = floats(2) if has_uv else None
    indices = list(struct.unpack_from('<%dI' % (3 * triangles), buffer, cursor))
    require(type(descriptor) is dict and descriptor.get('schema') == 'musitu.studio.mesh-asset.v1'
            and not set(descriptor) & set(_ARRAYS), 'MESH_DESCRIPTOR_SCHEMA')
    record = {**descriptor, 'schema': SCHEMA, 'positions': positions, 'normals': normals, 'uvs': uvs,
              'indices': indices}
    verified = verify_mesh(record)
    require(verified['mesh_sha256'] == hashlib.sha256(buffer).hexdigest(), 'MESH_BUFFER_IDENTITY')
    return verified


def to_mesh_only_glb(record):
    """Deterministic positions+indices GLB in glTF space for the V2.1 mesh-only profile.

    Normals and UVs are intentionally not carried: the V2.1 contract has no
    channel for them. They remain in the canonical record; this is a declared
    loss, never a silent mapping. The inverse axis mapping is exact.
    """
    verified = verify_mesh(record)
    positions = [(x, z, _f32(-y)) for x, y, z in verified['positions']]
    indices = verified['indices']
    wide = len(positions) > 65535
    pos_bytes = struct.pack('<%df' % (3 * len(positions)), *[v for p in positions for v in p])
    idx_bytes = struct.pack('<%d%s' % (len(indices), 'I' if wide else 'H'), *indices)
    length = len(pos_bytes) + len(idx_bytes)
    binary = pos_bytes + idx_bytes + b'\0' * (-length % 4)
    columns = list(zip(*positions))
    document = {
        'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0]}], 'nodes': [{'mesh': 0}],
        'meshes': [{'primitives': [{'attributes': {'POSITION': 0}, 'indices': 1}]}],
        'buffers': [{'byteLength': length}],
        'bufferViews': [{'buffer': 0, 'byteLength': len(pos_bytes), 'target': 34962},
                        {'buffer': 0, 'byteOffset': len(pos_bytes), 'byteLength': len(idx_bytes), 'target': 34963}],
        'accessors': [{'bufferView': 0, 'componentType': _FLOAT, 'count': len(positions), 'type': 'VEC3',
                       'min': [min(c) for c in columns], 'max': [max(c) for c in columns]},
                      {'bufferView': 1, 'componentType': 5125 if wide else 5123, 'count': len(indices), 'type': 'SCALAR'}],
    }
    text = json.dumps(document, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    text += b' ' * (-len(text) % 4)
    total = 28 + len(text) + len(binary)
    return (struct.pack('<4sII', b'glTF', 2, total) + struct.pack('<II', len(text), _JSON) + text
            + struct.pack('<II', len(binary), _BIN) + binary)


def lossy_channels(record):
    """Channels present in the canonical mesh that the V2.1 mesh-only contract cannot carry."""
    verified = verify_mesh(record)
    return [name for name, key in (('normal', 'normals'), ('uv0', 'uvs')) if verified[key] is not None]
