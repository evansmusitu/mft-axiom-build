"""Bounded inspection of a skinned, animated binary glTF (GLB) into an inert, quarantined record.

Pure, deterministic and offline: no file or network I/O, no external reference is ever followed, nothing
is executed, decompressed, imported, retargeted or approved. The input is untrusted bytes. The output is
evidence only: it always carries ``status: INSPECTED_QUARANTINED``, ``native_import: DISABLED``,
``retargeting: NOT_IMPLEMENTED``, ``execution_authorized: False`` and ``commercial_approved: False``.

Closed profile ``musitu.studio.glb-rig-profile.v1``
  Container: GLB 2.0, at most 4 MiB, exactly one JSON chunk (first, at most 512 KiB) and one BIN chunk,
  one embedded buffer without ``uri``. The JSON is parsed with duplicate keys, NaN/Infinity, big numbers,
  invalid Unicode and nesting deeper than 10 refused (a local variant of ``msl_v2.parse``: that parser's
  fixed 64 KiB cap is too small for 16 animations of 128 channels).
  Refused outright: images, textures, samplers, materials, cameras, any ``extensions`` key,
  non-empty ``extensionsUsed``/``extensionsRequired``, ``extras``, sparse accessors, morph targets,
  ``matrix`` nodes, ``byteStride``, normalized accessors, unknown fields, ``JOINTS_1``/``WEIGHTS_1``.
  Nodes: 1..256, a forest (one parent each, acyclic) at most 64 levels deep, optional bounded names,
  TRS only with finite float32-representable values, unit rotations (|norm-1| <= 1e-4) and non-zero
  scale. The scene, when present, lists exactly the root nodes.
  Skin: exactly one. 1..128 unique joints; every joint's direct parent is a joint, except one joint root
  (so a single connected joint tree without hidden intermediate transforms); optional ``skeleton`` is
  that root or one of its ancestors; ``inverseBindMatrices`` is a required MAT4 float accessor with one
  matrix per joint, each finite, affine (column-major last row 0 0 0 1) and invertible
  (|det| >= 1e-9, entries <= 1e6).
  Meshes: optional (<= 16 meshes, <= 16 primitives each, TRIANGLES only, <= 20000 vertices in total).
  A primitive with ``JOINTS_0`` must also have ``WEIGHTS_0`` (and the mesh node must reference the skin):
  JOINTS_0 is VEC4 unsigned byte or short with every index below the joint count; WEIGHTS_0 is VEC4
  float, each weight in 0..1 and each row summing to 1 within 1e-3.
  Counted warnings (not rejections): a zero weight whose joint index is not 0
  (``ZERO_WEIGHT_NONZERO_JOINT_INDEX``) and a joint listed twice with non-zero weights in one vertex
  (``DUPLICATE_JOINT_INFLUENCE``).
  Animations: <= 16, each with 1..128 channels and samplers (every sampler used). A channel targets a
  joint with translation, rotation or scale, one channel per (node, path), LINEAR or STEP (CUBICSPLINE
  and ``weights`` have their own codes). Input: SCALAR float, strictly increasing, first key >= 0, 1..2000
  keys, last key <= 600 s. Output: same count, VEC3 (translation, scale) or unit VEC4 (rotation).
  Accessors and views: strict bounds inside the declared buffer, 4-byte alignment, ranges may overlap,
  declared min/max must equal the data, padding after ``byteLength`` is at most 3 zero bytes. Decoded
  values are budgeted (2 Mi) so aliased accessors cannot amplify work.

Identity (typed little-endian digests, never dependent on JSON formatting; -0.0 is normalized to 0.0):
  ``skeleton_sha256`` covers, in skin order, the parent joint index, rest translation, rotation, scale
  (float32) and inverse bind matrix (float32). It does not depend on names, meshes or animations.
  ``motion_sha256`` covers the animation's channels sorted by (joint, path): joint index in skin order,
  path, interpolation, key count, float32 times and values. It does not depend on names, channel order
  or sampler sharing. Quaternion sign (q vs -q) is not canonicalized.
``key_count`` of an animation is the total of keys over its channels; ``duration_s`` is the largest last
key time over its channels.
Not checked (limitation): that the inverse bind matrices equal the inverse of the rest-pose world
matrices, skinning weight quality, and anything about the visual mesh beyond bounds and counts.
"""
import hashlib
import json
import math
import re
import struct

SCHEMA = 'musitu.studio.rig-inspection.v1'
PROFILE = 'musitu.studio.glb-rig-profile.v1'

MAX_BYTES = 4 * 1024 * 1024
MAX_JSON_BYTES = 512 * 1024
MAX_JSON_DEPTH = 10
MAX_NAME = 128
MAX_NODES = 256
MAX_NODE_DEPTH = 64
MAX_JOINTS = 128
MAX_MESHES = 16
MAX_PRIMITIVES = 16
MAX_VERTICES = 20000
MAX_INDICES = 60000
MAX_ANIMATIONS = 16
MAX_CHANNELS = 128
MAX_KEYS = 2000
MAX_DURATION_S = 600.0
MAX_TABLE = 4096
MAX_DECODED_VALUES = 2 * 1024 * 1024
MAX_ABS = 1e6
ROTATION_TOLERANCE = 1e-4
WEIGHT_SUM_TOLERANCE = 1e-3
MIN_DETERMINANT = 1e-9

_JSON = 0x4E4F534A
_BIN = 0x004E4942
_COMPONENTS = {5121: ('B', 1), 5123: ('H', 2), 5125: ('I', 4), 5126: ('f', 4)}
_FLOAT = 5126
_TYPES = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}
_PATHS = {'translation': 0, 'rotation': 1, 'scale': 2}
_INTERPOLATIONS = {'LINEAR': 0, 'STEP': 1}
_ATTRIBUTES = ('POSITION', 'NORMAL', 'TEXCOORD_0', 'JOINTS_0', 'WEIGHTS_0')
_EXTRA_SET = re.compile(r'(JOINTS|WEIGHTS)_[0-9]+')
_FORBIDDEN_TABLES = ('images', 'textures', 'samplers', 'materials', 'cameras')
_SKELETON_MAGIC = b'MUSITU-RIG-SKELETON\x00'
_MOTION_MAGIC = b'MUSITU-RIG-MOTION\x00'
_LAYOUT_VERSION = 1


class RigRejected(ValueError):
    """Fail-closed rejection with a stable reason code; never includes input bytes."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _req(ok, code):
    if not ok:
        raise RigRejected(code)


def _closed(value, required, optional=(), code='RIG_FIELDS'):
    _req(type(value) is dict, code)
    _req('uri' not in value, 'RIG_EXTERNAL_URI')
    _req('extensions' not in value, 'RIG_EXTENSION')
    _req(set(required) <= value.keys() <= set(required) | set(optional), code)
    return value


def _int(value, lo, hi, code):
    _req(type(value) is int and lo <= value <= hi, code)
    return value


def _sequence(value, lo, hi, code):
    _req(type(value) is list and lo <= len(value) <= hi, code)
    return value


def _name(holder):
    """Optional inert label: bounded printable text, never interpreted."""
    if 'name' in holder:
        text = holder['name']
        _req(type(text) is str and len(text) <= MAX_NAME and text.isprintable(), 'RIG_NAME')
        return text
    return None


def _f32(value, code='RIG_NUMBER_RANGE', limit=MAX_ABS):
    """Nearest finite float32 of a JSON number; -0.0 becomes 0.0."""
    _req(type(value) in (int, float), 'RIG_NUMBER')
    try:
        out = struct.unpack('<f', struct.pack('<f', value))[0]
    except (OverflowError, struct.error):
        raise RigRejected(code) from None
    _req(math.isfinite(out) and abs(out) <= limit, code)
    return out + 0.0


# --------------------------------------------------------------------------------------------- container

def _container(raw):
    _req(type(raw) is bytes and 28 <= len(raw) <= MAX_BYTES, 'RIG_SIZE')
    magic, version, total = struct.unpack_from('<4sII', raw, 0)
    _req(magic == b'glTF' and version == 2 and total == len(raw), 'RIG_HEADER')
    cursor = 12
    json_chunk = bin_chunk = None
    count = 0
    while cursor < len(raw):
        count += 1
        _req(count <= 2, 'RIG_CHUNK')
        _req(len(raw) - cursor >= 8, 'RIG_CHUNK')
        length, kind = struct.unpack_from('<II', raw, cursor)
        _req(0 < length and length % 4 == 0 and cursor + 8 + length <= len(raw), 'RIG_CHUNK')
        body = raw[cursor + 8:cursor + 8 + length]
        cursor += 8 + length
        if count == 1:
            _req(kind == _JSON and length <= MAX_JSON_BYTES, 'RIG_JSON_CHUNK')
            json_chunk = body
        else:
            _req(kind != _JSON, 'RIG_JSON_CHUNK')
            _req(kind == _BIN, 'RIG_CHUNK')
            bin_chunk = body
    _req(json_chunk is not None, 'RIG_JSON_CHUNK')
    _req(bin_chunk is not None, 'RIG_BIN_CHUNK')
    return _json(json_chunk), bin_chunk


def _json(data):
    try:
        text = data.decode('utf-8', 'strict')
    except UnicodeError:
        raise RigRejected('RIG_JSON') from None
    depth = 0
    quoted = escape = False
    for char in text:
        if quoted:
            if escape:
                escape = False
            elif char == '\\':
                escape = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            _req(depth <= MAX_JSON_DEPTH, 'RIG_JSON')
        elif char in ']}':
            depth -= 1

    def pairs(items):
        out = {}
        for key, value in items:
            _req(key not in out, 'RIG_JSON')
            out[key] = value
        return out

    def integer(token):
        _req(len(token) <= 17 and abs(int(token)) <= 2 ** 53 - 1, 'RIG_JSON')
        return int(token)

    def real(token):
        _req(len(token) <= 64, 'RIG_JSON')
        value = float(token)
        _req(math.isfinite(value) and abs(value) <= 2 ** 53 - 1, 'RIG_JSON')
        return value

    def constant(_token):
        raise RigRejected('RIG_JSON')

    try:
        document = json.loads(text, object_pairs_hook=pairs, parse_int=integer, parse_float=real,
                              parse_constant=constant)
        json.dumps(document, ensure_ascii=False, allow_nan=False).encode('utf-8', 'strict')
    except RigRejected:
        raise
    except (ValueError, RecursionError):  # includes UnicodeError and JSONDecodeError
        raise RigRejected('RIG_JSON') from None
    _req(type(document) is dict, 'RIG_JSON')
    return document


# ------------------------------------------------------------------------------------ accessor reading

def _to_f32_exact(value):
    _req(type(value) in (int, float) and math.isfinite(value), 'RIG_ACCESSOR_EXTREMA')
    try:
        return struct.unpack('<f', struct.pack('<f', value))[0]
    except (OverflowError, struct.error):
        raise RigRejected('RIG_ACCESSOR_EXTREMA') from None


def _extrema(accessor, values, ncomp, is_float):
    """Declared min/max, when present, must equal the data in its stored representation."""
    for key, pick in (('min', min), ('max', max)):
        if key not in accessor:
            continue
        declared = accessor[key]
        _req(type(declared) is list and len(declared) == ncomp, 'RIG_ACCESSOR_EXTREMA')
        for slot, item in enumerate(declared):
            actual = pick(values[slot::ncomp])
            if is_float:
                _req(_to_f32_exact(item) == actual, 'RIG_ACCESSOR_EXTREMA')
            else:
                _req(type(item) is int and item == actual, 'RIG_ACCESSOR_EXTREMA')


def _pack_f32(values):
    """Canonical little-endian float32 bytes; -0.0 normalized to 0.0."""
    return struct.pack('<%df' % len(values), *[v + 0.0 for v in values])


class _Source:
    """Validated buffer, buffer views and accessor table with budgeted, cached accessor decoding."""

    def __init__(self, document, binary):
        buffers = _sequence(document.get('buffers'), 1, 1, 'RIG_BUFFER')
        buffer = _closed(buffers[0], ('byteLength',), ('name',), 'RIG_BUFFER')
        _name(buffer)
        length = _int(buffer['byteLength'], 1, len(binary), 'RIG_BUFFER')
        _req(len(binary) - length <= 3 and not any(binary[length:]), 'RIG_BUFFER_PADDING')
        self.binary = binary
        self.length = length
        views = _sequence(document.get('bufferViews'), 1, MAX_TABLE, 'RIG_VIEW')
        self.views = []
        for view in views:
            _closed(view, ('buffer', 'byteLength'), ('byteOffset', 'target', 'name'), 'RIG_VIEW')
            _name(view)
            _int(view['buffer'], 0, 0, 'RIG_VIEW')
            if 'target' in view:
                _req(view['target'] in (34962, 34963) and type(view['target']) is int, 'RIG_VIEW')
            offset = _int(view.get('byteOffset', 0), 0, length, 'RIG_VIEW_RANGE')
            size = _int(view['byteLength'], 1, length, 'RIG_VIEW_RANGE')
            _req(offset + size <= length and offset % 4 == 0, 'RIG_VIEW_RANGE')
            self.views.append((offset, size))
        self.accessors = _sequence(document.get('accessors'), 1, MAX_TABLE, 'RIG_ACCESSOR')
        self.cache = {}
        self.decoded = 0

    def read(self, index, components, kind, lo, hi, count_code, role, check=None):
        """Decode one accessor in a closed shape. Returns a dict with ``count`` and flat ``values``."""
        _req(type(index) is int and 0 <= index < len(self.accessors), 'RIG_ACCESSOR')
        key = (index, role)
        if key in self.cache:
            return self.cache[key]
        accessor = self.accessors[index]
        _req(type(accessor) is dict, 'RIG_ACCESSOR')
        _req('sparse' not in accessor, 'RIG_ACCESSOR_SPARSE')
        _closed(accessor, ('bufferView', 'componentType', 'count', 'type'),
                ('byteOffset', 'min', 'max', 'normalized', 'name'), 'RIG_ACCESSOR')
        _name(accessor)
        _req(accessor.get('normalized', False) is False, 'RIG_ACCESSOR_NORMALIZED')
        component = accessor['componentType']
        _req(type(component) is int and component in components and accessor['type'] == kind, 'RIG_ACCESSOR_TYPE')
        count = _int(accessor['count'], lo, hi, count_code)
        view_index = accessor['bufferView']
        _req(type(view_index) is int and 0 <= view_index < len(self.views), 'RIG_ACCESSOR')
        view_offset, view_size = self.views[view_index]
        offset = _int(accessor.get('byteOffset', 0), 0, view_size, 'RIG_ACCESSOR_RANGE')
        fmt, width = _COMPONENTS[component]
        ncomp = _TYPES[kind]
        _req(offset + count * ncomp * width <= view_size, 'RIG_ACCESSOR_RANGE')
        start = view_offset + offset
        _req(start % (width if role == 'index' else 4) == 0, 'RIG_ACCESSOR_ALIGN')
        self.decoded += count * ncomp
        _req(self.decoded <= MAX_DECODED_VALUES, 'RIG_BUDGET')
        values = struct.unpack_from('<%d%s' % (count * ncomp, fmt), self.binary, start)
        is_float = component == _FLOAT
        if is_float:
            _req(all(map(math.isfinite, values)), 'RIG_NONFINITE')
        _extrema(accessor, values, ncomp, is_float)
        entry = {'count': count, 'values': values}
        if check is not None:
            check(values, count)
        self.cache[key] = entry
        return entry


# ------------------------------------------------------------------------------------------ role checks

def _check_ibm(values, count):
    for slot in range(count):
        m = values[16 * slot:16 * slot + 16]
        _req(all(abs(x) <= MAX_ABS for x in m), 'RIG_IBM_RANGE')
        _req(m[3] == 0 and m[7] == 0 and m[11] == 0 and m[15] == 1, 'RIG_IBM_AFFINE')
        a, b, c = m[0:3], m[4:7], m[8:11]
        det = (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
               + a[2] * (b[0] * c[1] - b[1] * c[0]))
        _req(abs(det) >= MIN_DETERMINANT, 'RIG_IBM_SINGULAR')


def _check_times(values, count):
    _req(values[0] >= 0, 'RIG_KEYS')
    _req(all(values[i] < values[i + 1] for i in range(count - 1)), 'RIG_KEYS')
    _req(values[-1] <= MAX_DURATION_S, 'RIG_DURATION')


def _check_bounded(values, _count):
    _req(all(abs(x) <= MAX_ABS for x in values), 'RIG_NUMBER_RANGE')


def _check_quaternions(values, count):
    for slot in range(count):
        q = values[4 * slot:4 * slot + 4]
        _req(abs(math.sqrt(sum(x * x for x in q)) - 1.0) <= ROTATION_TOLERANCE, 'RIG_ROTATION')


# ---------------------------------------------------------------------------------------- nodes / skin

def _nodes(document):
    raw_nodes = _sequence(document.get('nodes'), 1, MAX_NODES, 'RIG_NODE_COUNT')
    count = len(raw_nodes)
    nodes = []
    parents = [None] * count
    for index, node in enumerate(raw_nodes):
        _req(type(node) is dict, 'RIG_NODE_FIELD')
        _req('matrix' not in node, 'RIG_MATRIX')
        _req('camera' not in node, 'RIG_FORBIDDEN_RESOURCE')
        _req('weights' not in node, 'RIG_MORPH_TARGETS')
        _closed(node, (), ('name', 'children', 'translation', 'rotation', 'scale', 'mesh', 'skin'), 'RIG_NODE_FIELD')
        name = _name(node)
        translation = _vector(node, 'translation', 3, (0.0, 0.0, 0.0))
        rotation = _vector(node, 'rotation', 4, (0.0, 0.0, 0.0, 1.0))
        scale = _vector(node, 'scale', 3, (1.0, 1.0, 1.0))
        _req(abs(math.sqrt(sum(x * x for x in rotation)) - 1.0) <= ROTATION_TOLERANCE, 'RIG_ROTATION')
        _req(all(x != 0 for x in scale), 'RIG_SCALE')
        if 'children' in node:
            for child in _sequence(node['children'], 1, MAX_NODES, 'RIG_CHILDREN'):
                _int(child, 0, count - 1, 'RIG_CHILDREN')
                _req(child != index, 'RIG_HIERARCHY_CYCLE')
                _req(parents[child] is None, 'RIG_MULTIPLE_PARENTS')
                parents[child] = index
        if 'mesh' in node:
            _int(node['mesh'], 0, MAX_MESHES - 1, 'RIG_NODE_FIELD')
        if 'skin' in node:
            _int(node['skin'], 0, 0, 'RIG_NODE_FIELD')
            _req('mesh' in node, 'RIG_NODE_FIELD')
        nodes.append({'name': name, 'translation': translation, 'rotation': rotation, 'scale': scale,
                      'mesh': node.get('mesh'), 'skin': node.get('skin')})
    depth = [0] * count
    frontier = [i for i in range(count) if parents[i] is None]
    roots = list(frontier)
    seen = 0
    level = 0
    children_of = [[] for _ in range(count)]
    for child, parent in enumerate(parents):
        if parent is not None:
            children_of[parent].append(child)
    while frontier:
        level += 1
        _req(level <= MAX_NODE_DEPTH, 'RIG_DEPTH')
        seen += len(frontier)
        nxt = []
        for index in frontier:
            depth[index] = level
            nxt.extend(children_of[index])
        frontier = nxt
    _req(seen == count, 'RIG_HIERARCHY_CYCLE')
    if 'scenes' in document or 'scene' in document:
        scenes = _sequence(document.get('scenes'), 1, 1, 'RIG_SCENE')
        if 'scene' in document:
            _int(document['scene'], 0, 0, 'RIG_SCENE')
        scene = _closed(scenes[0], ('nodes',), ('name',), 'RIG_SCENE')
        _name(scene)
        listed = _sequence(scene['nodes'], 1, MAX_NODES, 'RIG_SCENE')
        for item in listed:
            _int(item, 0, count - 1, 'RIG_SCENE')
        _req(len(set(listed)) == len(listed) and set(listed) == set(roots), 'RIG_SCENE')
    return nodes, parents, level


def _vector(node, key, size, default):
    if key not in node:
        return default
    value = _sequence(node[key], size, size, 'RIG_TRS')
    return tuple(_f32(x) for x in value)


def _skin(document, nodes, parents, source):
    skins = _sequence(document.get('skins'), 1, 1, 'RIG_SKIN_COUNT')
    skin = _closed(skins[0], ('joints', 'inverseBindMatrices'), ('skeleton', 'name'), 'RIG_SKIN')
    name = _name(skin)
    joint_nodes = _sequence(skin['joints'], 1, MAX_JOINTS, 'RIG_JOINTS')
    for item in joint_nodes:
        _int(item, 0, len(nodes) - 1, 'RIG_JOINTS')
    _req(len(set(joint_nodes)) == len(joint_nodes), 'RIG_JOINTS')
    position = {node: slot for slot, node in enumerate(joint_nodes)}
    joint_parent = []
    for node in joint_nodes:
        parent = parents[node]
        joint_parent.append(position[parent] if parent in position else None)
    roots = [slot for slot, parent in enumerate(joint_parent) if parent is None]
    _req(len(roots) == 1, 'RIG_JOINT_TREE')
    if 'skeleton' in skin:
        top = _int(skin['skeleton'], 0, len(nodes) - 1, 'RIG_SKELETON_ROOT')
        walk = joint_nodes[roots[0]]
        while walk is not None and walk != top:
            walk = parents[walk]
        _req(walk == top, 'RIG_SKELETON_ROOT')
    ibm = source.read(skin['inverseBindMatrices'], (_FLOAT,), 'MAT4', len(joint_nodes), len(joint_nodes),
                      'RIG_IBM_COUNT', 'ibm', _check_ibm)
    depths = []
    for slot in range(len(joint_nodes)):
        level = 1
        walk = joint_parent[slot]
        while walk is not None:
            level += 1
            walk = joint_parent[walk]
        depths.append(level)
    return name, joint_nodes, joint_parent, ibm['values'], max(depths), 'skeleton' in skin


def _skeleton_digest(joint_nodes, joint_parent, nodes, ibm):
    digest = hashlib.sha256()
    digest.update(_SKELETON_MAGIC + struct.pack('<II', _LAYOUT_VERSION, len(joint_nodes)))
    for slot, node in enumerate(joint_nodes):
        n = nodes[node]
        parent = -1 if joint_parent[slot] is None else joint_parent[slot]
        digest.update(struct.pack('<i', parent))
        digest.update(_pack_f32(n['translation'] + n['rotation'] + n['scale']))
        digest.update(_pack_f32(ibm[16 * slot:16 * slot + 16]))
    return digest.hexdigest()


# --------------------------------------------------------------------------------------------- meshes

def _meshes(document, nodes, source, joint_count):
    out = {'skinned_vertices': 0, 'max_influences': 0, 'zero_weight_index': 0, 'duplicate_joint': 0,
           'vertices': 0}
    skinned_meshes = set()
    if 'meshes' in document:
        meshes = _sequence(document['meshes'], 1, MAX_MESHES, 'RIG_MESH')
        for mesh_index, mesh in enumerate(meshes):
            _req(type(mesh) is dict and 'weights' not in mesh, 'RIG_MORPH_TARGETS' if type(mesh) is dict else 'RIG_MESH')
            _closed(mesh, ('primitives',), ('name',), 'RIG_MESH')
            _name(mesh)
            for primitive in _sequence(mesh['primitives'], 1, MAX_PRIMITIVES, 'RIG_PRIMITIVE'):
                if _primitive(primitive, source, joint_count, out):
                    skinned_meshes.add(mesh_index)
    mesh_count = len(document['meshes']) if 'meshes' in document else 0
    for node in nodes:
        if node['mesh'] is not None:
            _req(node['mesh'] < mesh_count, 'RIG_NODE_FIELD')
            _req(node['mesh'] not in skinned_meshes or node['skin'] == 0, 'RIG_MESH_SKIN')
    return out


def _primitive(primitive, source, joint_count, out):
    _req(type(primitive) is dict, 'RIG_PRIMITIVE')
    _req('targets' not in primitive, 'RIG_MORPH_TARGETS')
    _req('material' not in primitive, 'RIG_FORBIDDEN_RESOURCE')
    _closed(primitive, ('attributes',), ('indices', 'mode'), 'RIG_PRIMITIVE')
    _int(primitive.get('mode', 4), 4, 4, 'RIG_PRIMITIVE_MODE')
    attributes = primitive['attributes']
    _req(type(attributes) is dict and len(attributes) <= 16, 'RIG_ATTRIBUTE')
    for key in attributes:
        _req(not _EXTRA_SET.fullmatch(key) or key in _ATTRIBUTES, 'RIG_SKIN_SET')
        _req(key in _ATTRIBUTES, 'RIG_ATTRIBUTE')
    _req('POSITION' in attributes, 'RIG_ATTRIBUTE')
    _req(('JOINTS_0' in attributes) == ('WEIGHTS_0' in attributes), 'RIG_SKIN_ATTRIBUTE')
    position = source.read(attributes['POSITION'], (_FLOAT,), 'VEC3', 1, MAX_VERTICES, 'RIG_VERTEX_COUNT',
                           'position', _check_bounded)
    count = position['count']
    out['vertices'] += count
    _req(out['vertices'] <= MAX_VERTICES, 'RIG_VERTEX_COUNT')
    if 'NORMAL' in attributes:
        normal = source.read(attributes['NORMAL'], (_FLOAT,), 'VEC3', 1, MAX_VERTICES, 'RIG_VERTEX_COUNT', 'normal')
        _req(normal['count'] == count, 'RIG_ATTRIBUTE_COUNT')
    if 'TEXCOORD_0' in attributes:
        uv = source.read(attributes['TEXCOORD_0'], (_FLOAT,), 'VEC2', 1, MAX_VERTICES, 'RIG_VERTEX_COUNT', 'uv')
        _req(uv['count'] == count, 'RIG_ATTRIBUTE_COUNT')
    if 'indices' in primitive:
        indices = source.read(primitive['indices'], (5123, 5125), 'SCALAR', 3, MAX_INDICES, 'RIG_INDEX_COUNT', 'index')
        _req(indices['count'] % 3 == 0, 'RIG_INDEX_COUNT')
        _req(max(indices['values']) < count, 'RIG_INDEX_RANGE')
    if 'JOINTS_0' not in attributes:
        return False
    joints = source.read(attributes['JOINTS_0'], (5121, 5123), 'VEC4', count, count, 'RIG_ATTRIBUTE_COUNT', 'joints')
    weights = source.read(attributes['WEIGHTS_0'], (_FLOAT,), 'VEC4', count, count, 'RIG_ATTRIBUTE_COUNT', 'weights')
    jv, wv = joints['values'], weights['values']
    _req(max(jv) < joint_count, 'RIG_JOINT_INDEX')
    for row in range(count):
        w = wv[4 * row:4 * row + 4]
        j = jv[4 * row:4 * row + 4]
        _req(all(0.0 <= x <= 1.0 for x in w), 'RIG_WEIGHT_RANGE')
        _req(abs(sum(w) - 1.0) <= WEIGHT_SUM_TOLERANCE, 'RIG_WEIGHT_SUM')
        used = [slot for slot in range(4) if w[slot] > 0]
        out['max_influences'] = max(out['max_influences'], len(used))
        out['zero_weight_index'] += sum(1 for slot in range(4) if w[slot] == 0 and j[slot] != 0)
        out['duplicate_joint'] += len(used) - len({j[slot] for slot in used})
    out['skinned_vertices'] += count
    return True


# ------------------------------------------------------------------------------------------ animations

def _animations(document, joint_position, source):
    if 'animations' not in document:
        return []
    animations = _sequence(document['animations'], 1, MAX_ANIMATIONS, 'RIG_ANIMATION_COUNT')
    out = []
    for animation in animations:
        _closed(animation, ('channels', 'samplers'), ('name',), 'RIG_ANIMATION')
        name = _name(animation)
        channels = _sequence(animation['channels'], 1, MAX_CHANNELS, 'RIG_CHANNEL')
        samplers = _sequence(animation['samplers'], 1, MAX_CHANNELS, 'RIG_SAMPLER')
        parsed_samplers = []
        for sampler in samplers:
            _closed(sampler, ('input', 'output'), ('interpolation',), 'RIG_SAMPLER')
            mode = sampler.get('interpolation', 'LINEAR')
            _req(type(mode) is str, 'RIG_INTERPOLATION')
            _req(mode != 'CUBICSPLINE', 'RIG_CUBICSPLINE')
            _req(mode in _INTERPOLATIONS, 'RIG_INTERPOLATION')
            times = source.read(sampler['input'], (_FLOAT,), 'SCALAR', 1, MAX_KEYS, 'RIG_KEYS', 'time', _check_times)
            parsed_samplers.append((times, sampler['output'], _INTERPOLATIONS[mode]))
        used = set()
        targets = set()
        records = []
        for channel in channels:
            _closed(channel, ('sampler', 'target'), (), 'RIG_CHANNEL')
            target = _closed(channel['target'], ('node', 'path'), (), 'RIG_CHANNEL')
            slot = _int(channel['sampler'], 0, len(samplers) - 1, 'RIG_CHANNEL')
            used.add(slot)
            path = target['path']
            _req(type(path) is str, 'RIG_CHANNEL_PATH')
            _req(path != 'weights', 'RIG_WEIGHTS_PATH')
            _req(path in _PATHS, 'RIG_CHANNEL_PATH')
            node = target['node']
            _req(type(node) is int and node in joint_position, 'RIG_CHANNEL_TARGET')
            _req((node, path) not in targets, 'RIG_DUPLICATE_CHANNEL')
            targets.add((node, path))
            times, output_index, mode = parsed_samplers[slot]
            kind, check, role = (('VEC4', _check_quaternions, 'quat') if path == 'rotation'
                                 else ('VEC3', _check_bounded, 'vec3'))
            values = source.read(output_index, (_FLOAT,), kind, 1, MAX_KEYS, 'RIG_KEYS', role, check)
            _req(values['count'] == times['count'], 'RIG_OUTPUT_COUNT')
            records.append((joint_position[node], _PATHS[path], mode, times, values))
        _req(used == set(range(len(samplers))), 'RIG_SAMPLER')
        records.sort(key=lambda r: (r[0], r[1]))
        digest = hashlib.sha256()
        digest.update(_MOTION_MAGIC + struct.pack('<II', _LAYOUT_VERSION, len(records)))
        keys = 0
        duration = 0.0
        for joint, path, mode, times, values in records:
            digest.update(struct.pack('<IIII', joint, path, mode, times['count']))
            digest.update(_pack_f32(times['values']))
            digest.update(_pack_f32(values['values']))
            keys += times['count']
            duration = max(duration, times['values'][-1])
        out.append({'name': name, 'channel_count': len(records), 'key_count': keys,
                    'duration_s': duration + 0.0, 'motion_sha256': digest.hexdigest()})
    return out


# -------------------------------------------------------------------------------------------- public

def inspect_rig(raw):
    """Inspect untrusted GLB bytes into a quarantined rig record or raise RigRejected."""
    document, binary = _container(raw)
    for table in _FORBIDDEN_TABLES:
        _req(table not in document, 'RIG_FORBIDDEN_RESOURCE')
    _req('extensions' not in document, 'RIG_EXTENSION')
    for key in ('extensionsUsed', 'extensionsRequired'):
        if key in document:
            _req(type(document[key]) is list, 'RIG_EXTENSION')
            _req(not document[key], 'RIG_EXTENSION')
    _req(type(document.get('asset')) is dict, 'RIG_FIELDS')
    _closed(document, ('asset',), ('scene', 'scenes', 'nodes', 'skins', 'meshes', 'animations', 'buffers',
                                   'bufferViews', 'accessors', 'extensionsUsed', 'extensionsRequired'))
    asset = _closed(document['asset'], ('version',), ('generator', 'copyright', 'minVersion'))
    _req(asset['version'] == '2.0' and asset.get('minVersion', '2.0') == '2.0', 'RIG_VERSION')
    for key, cap in (('generator', 256), ('copyright', 512)):
        if key in asset:
            _req(type(asset[key]) is str and len(asset[key]) <= cap and asset[key].isprintable(), 'RIG_ASSET')

    source = _Source(document, binary)
    nodes, parents, node_depth = _nodes(document)
    _name_, joint_nodes, joint_parent, ibm, joint_depth, skeleton_declared = _skin(document, nodes, parents, source)
    joint_position = {node: slot for slot, node in enumerate(joint_nodes)}
    mesh = _meshes(document, nodes, source, len(joint_nodes))
    animations = _animations(document, joint_position, source)

    joints = []
    for slot, node in enumerate(joint_nodes):
        n = nodes[node]
        joints.append({'index': slot, 'name': n['name'], 'parent': joint_parent[slot],
                       'translation': list(n['translation']), 'rotation': list(n['rotation']),
                       'scale': list(n['scale'])})
    warnings = []
    for code, key in (('DUPLICATE_JOINT_INFLUENCE', 'duplicate_joint'),
                      ('ZERO_WEIGHT_NONZERO_JOINT_INDEX', 'zero_weight_index')):
        if mesh[key]:
            warnings.append({'code': code, 'count': mesh[key]})
    return {
        'schema': SCHEMA, 'profile': PROFILE, 'source_sha256': hashlib.sha256(raw).hexdigest(),
        'source_bytes': len(raw), 'joints': joints, 'joint_count': len(joints),
        'hierarchy_depth': joint_depth, 'node_count': len(nodes), 'node_hierarchy_depth': node_depth,
        'skeleton_declared': skeleton_declared,
        'skeleton_sha256': _skeleton_digest(joint_nodes, joint_parent, nodes, ibm),
        'animations': animations, 'animation_count': len(animations),
        'skinned_vertex_count': mesh['skinned_vertices'], 'max_influences': mesh['max_influences'],
        'warnings': warnings,
        'status': 'INSPECTED_QUARANTINED', 'native_import': 'DISABLED', 'retargeting': 'NOT_IMPLEMENTED',
        'execution_authorized': False, 'commercial_approved': False,
    }
