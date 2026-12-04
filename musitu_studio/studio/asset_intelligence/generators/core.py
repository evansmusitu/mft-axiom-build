"""Shared machinery for reviewed procedural generators.

A generator is fixed, reviewed source that turns a closed, typed parameter set
into nodes of the EXISTING ``musitu.blender.scene.v2`` grammar (group, box,
cylinder, sphere, plane, torus, grid_instances). There are no new runtime
opcodes, no generated code and no dynamic registration; the canonical MSL
compiler stays the only authority that accepts the result.

Determinism: all randomness comes from SHA-256 streams keyed by the request
seed, the instance id and a role path. Lengths are authored in integer
millimetres and angles come from a closed table, so the emitted numbers do not
depend on the platform's math library. Node ids are hashes of the instance id
and a stable role path, so a seed, placement or parameter change keeps the ids
of every role that still exists.
"""
import hashlib
import math

from ...msl_v2.registry import GEOMETRY

LODS = ('impostor', 'proxy', 'detail')
CLASSES = ('solid', 'surface', 'detail')
IDENTITY = (0, 0, 0, 1)
MAX_SEED = 2 ** 32 - 1


class GeneratorRejected(ValueError):
    """Fail-closed generator refusal with a stable code."""

    def __init__(self, code, detail=''):
        super().__init__(code + (': ' + detail[:120] if detail else ''))
        self.code = code


def require(ok, code, detail=''):
    if not ok:
        raise GeneratorRejected(code, detail)


def ident(instance_id, role):
    """Stable MSL node id for one role of one generator instance."""
    return 'A_' + hashlib.sha256(('asset.v2:%s:%s' % (instance_id, role)).encode()).hexdigest()[:40]


def material_ident(asset_id):
    """One MSL material per material asset, shared by every instance in the scene."""
    return 'M_' + asset_id[:40]


class Stream:
    """Deterministic counter-mode SHA-256 stream. No process hash, no random module."""

    def __init__(self, seed, instance_id, *path):
        self._prefix = 'asset-seed.v2:%d:%s:%s:' % (seed, instance_id, '/'.join(str(p) for p in path))
        self._counter = 0

    def _word(self):
        digest = hashlib.sha256((self._prefix + str(self._counter)).encode()).digest()
        self._counter += 1
        return int.from_bytes(digest[:8], 'big')

    def integer(self, low, high):
        """Uniform integer in [low, high] by rejection sampling (no modulo bias)."""
        require(type(low) is int and type(high) is int and low <= high, 'GENERATOR_STREAM_RANGE')
        span = high - low + 1
        limit = (2 ** 64 // span) * span
        while True:
            word = self._word()
            if word < limit:
                return low + word % span

    def choice(self, options):
        return options[self.integer(0, len(options) - 1)]

    def chance(self, numerator, denominator):
        return self.integer(1, denominator) <= numerator

    def shuffled(self, items):
        out = list(items)
        for i in range(len(out) - 1, 0, -1):
            j = self.integer(0, i)
            out[i], out[j] = out[j], out[i]
        return out


def metres(millimetres):
    """One correctly rounded division; integral results become ints as MSL normalizes them."""
    value = millimetres / 1000
    return int(value) if value == int(value) else value


def _rounded(value):
    out = round(value, 12)
    return 0 if out == 0 else out


def quaternion(axis, degrees):
    """Unit quaternion (x, y, z, w) for a rotation about a principal axis by a table angle."""
    require(axis in ('x', 'y', 'z') and type(degrees) is int and degrees % 5 == 0 and -360 <= degrees <= 360,
            'GENERATOR_ANGLE_NOT_IN_TABLE')
    half = math.radians(degrees) / 2
    s, c = _rounded(math.sin(half)), _rounded(math.cos(half))
    return {'x': (s, 0, 0, c), 'y': (0, s, 0, c), 'z': (0, 0, s, c)}[axis]


def multiply(a, b):
    """Hamilton product a*b: apply b first, then a."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return tuple(_rounded(v) for v in (aw * bx + ax * bw + ay * bz - az * by,
                                       aw * by - ax * bz + ay * bw + az * bx,
                                       aw * bz + ax * by - ay * bx + az * bw,
                                       aw * bw - ax * bx - ay * by - az * bz))


def _matrix(q):
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w)
    x, y, z, w = x / n, y / n, z / n, w / n
    return ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
            (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
            (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))


def _apply(matrix, vector):
    return tuple(sum(matrix[r][c] * vector[c] for c in range(3)) for r in range(3))


def _compose(m1, m2):
    return tuple(tuple(sum(m1[r][k] * m2[k][c] for k in range(3)) for c in range(3)) for r in range(3))


class Frame:
    """World transform of a node: rotation/scale matrix plus origin. Used for bounds only."""

    def __init__(self, matrix=((1, 0, 0), (0, 1, 0), (0, 0, 1)), origin=(0.0, 0.0, 0.0)):
        self.matrix = matrix
        self.origin = origin

    def child(self, translation, rotation, scale):
        local = _matrix(rotation)
        scaled = tuple(tuple(local[r][c] * scale[c] for c in range(3)) for r in range(3))
        moved = _apply(self.matrix, translation)
        return Frame(_compose(self.matrix, scaled), tuple(o + m for o, m in zip(self.origin, moved)))

    def box(self, half):
        """World axis-aligned bounds of a local box with the given half extents."""
        reach = [sum(abs(self.matrix[r][c]) * half[c] for c in range(3)) for r in range(3)]
        return (tuple(o - e for o, e in zip(self.origin, reach)), tuple(o + e for o, e in zip(self.origin, reach)))


def overlap(a, b, tolerance=1e-6):
    """True if two axis-aligned boxes intersect with positive volume."""
    return all(a[0][i] < b[1][i] - tolerance and b[0][i] < a[1][i] - tolerance for i in range(3))


def union(boxes):
    boxes = list(boxes)
    require(boxes, 'GENERATOR_EMPTY')
    return (tuple(min(b[0][i] for b in boxes) for i in range(3)), tuple(max(b[1][i] for b in boxes) for i in range(3)))


class Builder:
    """Accumulates MSL nodes for one generator instance and accounts for every resource.

    All positions are parent-relative integer millimetres. The builder enforces
    the MSL field ranges early for clear error codes; the MSL compiler remains
    the canonical validator of the finished scene.
    """

    def __init__(self, *, instance_id, seed, lod, materials, origin_mm, yaw_quarter_turns=0, scale_permille=1000,
                 budget=None):
        require(lod in LODS, 'GENERATOR_LOD')
        require(type(seed) is int and 0 <= seed <= MAX_SEED, 'GENERATOR_SEED')
        require(type(yaw_quarter_turns) is int and 0 <= yaw_quarter_turns <= 3, 'GENERATOR_YAW')
        require(type(scale_permille) is int and 1 <= scale_permille <= 10000, 'GENERATOR_PLACEMENT_SCALE')
        self.instance_id = instance_id
        self.seed = seed
        self.lod = lod
        self.materials = dict(materials)
        self.budget = dict(budget or {})
        self.nodes = []
        self.parts = []
        self._frames = {}
        self._kinds = {}
        self._roles = set()
        self.cost = {'nodes': 0, 'instances': 0, 'triangles': 0, 'unique_meshes': 0}
        self.root = self.group('root', origin_mm, parent=None, rotation=quaternion('z', 90 * yaw_quarter_turns),
                               scale=metres(scale_permille))

    # ---- helpers -------------------------------------------------------
    def stream(self, *path):
        return Stream(self.seed, self.instance_id, *path)

    def detail(self):
        return self.lod == 'detail'

    def _node(self, role, op, at_mm, parent, rotation, scale, extra, *, half, cls, charge=None):
        """Validate everything, check the whole budget, and only then record the node."""
        require(type(role) is str and 0 < len(role) <= 96 and role not in self._roles, 'GENERATOR_ROLE', str(role))
        require(len(at_mm) == 3 and all(type(v) is int and abs(v) <= 1_000_000 for v in at_mm), 'GENERATOR_POSITION', role)
        require(len(scale) == 3 and all(type(v) in (int, float) and 0.001 <= v <= 10 for v in scale), 'GENERATOR_SCALE', role)
        require(parent is None or self._kinds.get(parent) == 'group.v1', 'GENERATOR_PARENT', role)
        amounts = dict(charge or {}, nodes=1)
        for key, amount in amounts.items():
            limit = self.budget.get(key)
            require(limit is None or self.cost[key] + amount <= limit, 'GENERATOR_BUDGET_EXCEEDED', key)
        for key, amount in amounts.items():
            self.cost[key] += amount
        self._roles.add(role)
        node_id = ident(self.instance_id, role)
        translation = [metres(v) for v in at_mm]
        node = {'id': node_id, 'op': op, 'parent': None if parent is None else ident(self.instance_id, parent),
                'translation_m': translation, 'rotation_xyzw': list(rotation), 'scale': list(scale), **extra}
        base = self._frames[parent] if parent is not None else Frame()
        frame = base.child(translation, rotation, scale)
        self._frames[role] = frame
        self._kinds[role] = op
        self.nodes.append(node)
        bounds = None if half is None else frame.box(half)
        self.parts.append({'role': role, 'id': node_id, 'op': op, 'class': cls, 'bounds_m': bounds})
        return role

    def _material(self, role):
        require(role in self.materials, 'GENERATOR_MATERIAL_ROLE', str(role))
        return self.materials[role]

    # ---- MSL operations ------------------------------------------------
    def group(self, role, at_mm, *, parent='root', rotation=IDENTITY, scale=1):
        require(type(scale) in (int, float), 'GENERATOR_GROUP_SCALE', role)
        return self._node(role, 'group.v1', at_mm, parent, rotation, (scale, scale, scale), {}, half=None, cls='detail')

    def _primitive(self, role, op, dims_mm, at_mm, material, parent, rotation, scale, cls):
        require(cls in CLASSES, 'GENERATOR_CLASS', role)
        require(all(type(v) is int and 1 <= v <= 100_000 for v in dims_mm), 'GENERATOR_DIMENSIONS', role)
        dims = [metres(v) for v in dims_mm]
        half = [d / 2 for d in dims] + ([0.0] if op == 'plane.v1' else [])
        return self._node(role, op, at_mm, parent, rotation, scale,
                          {'dimensions_m': dims, 'material': self._material(material)}, half=half, cls=cls,
                          charge={'instances': 1, 'triangles': GEOMETRY[op], 'unique_meshes': 1})

    def box(self, role, size_mm, at_mm, material, *, parent='root', rotation=IDENTITY, scale=(1, 1, 1), cls='solid'):
        require(len(size_mm) == 3, 'GENERATOR_DIMENSIONS', role)
        return self._primitive(role, 'box.v1', size_mm, at_mm, material, parent, rotation, scale, cls)

    def cylinder(self, role, size_mm, at_mm, material, *, parent='root', rotation=IDENTITY, scale=(1, 1, 1), cls='solid'):
        require(len(size_mm) == 3, 'GENERATOR_DIMENSIONS', role)
        return self._primitive(role, 'cylinder.v1', size_mm, at_mm, material, parent, rotation, scale, cls)

    def sphere(self, role, size_mm, at_mm, material, *, parent='root', rotation=IDENTITY, scale=(1, 1, 1), cls='solid'):
        require(len(size_mm) == 3, 'GENERATOR_DIMENSIONS', role)
        return self._primitive(role, 'sphere.v1', size_mm, at_mm, material, parent, rotation, scale, cls)

    def plane(self, role, size_mm, at_mm, material, *, parent='root', rotation=IDENTITY, scale=(1, 1, 1), cls='surface'):
        require(len(size_mm) == 2, 'GENERATOR_DIMENSIONS', role)
        return self._primitive(role, 'plane.v1', size_mm, at_mm, material, parent, rotation, scale, cls)

    def torus(self, role, major_mm, minor_mm, at_mm, material, *, parent='root', rotation=IDENTITY, scale=(1, 1, 1), cls='solid'):
        require(type(major_mm) is int and type(minor_mm) is int and 1 <= minor_mm < major_mm <= 100_000,
                'GENERATOR_DIMENSIONS', role)
        require(cls in CLASSES, 'GENERATOR_CLASS', role)
        outer = (major_mm + minor_mm) / 1000
        return self._node(role, 'torus.v1', at_mm, parent, rotation, scale,
                          {'major_radius_m': metres(major_mm), 'minor_radius_m': metres(minor_mm),
                           'material': self._material(material)}, half=[outer, outer, minor_mm / 1000], cls=cls,
                          charge={'instances': 1, 'triangles': GEOMETRY['torus.v1'], 'unique_meshes': 1})

    def grid(self, role, prototype, count_x, count_y, spacing_mm, at_mm, *, parent='root', rotation=IDENTITY, scale=1):
        """Linked copies of one primitive on a count_x by count_y lattice in this node's local XY plane.

        MSL semantics: every copy takes the prototype's LOCAL rotation, scale and
        mesh, not its translation. The prototype stays a visible entity.
        """
        op = self._kinds.get(prototype)
        require(op in GEOMETRY, 'GENERATOR_GRID_PROTOTYPE', role)
        require(type(count_x) is int and type(count_y) is int and 1 <= count_x <= 128 and 1 <= count_y <= 128,
                'GENERATOR_GRID_COUNT', role)
        require(len(spacing_mm) == 2 and all(type(v) is int and 1 <= v <= 100_000 for v in spacing_mm),
                'GENERATOR_GRID_SPACING', role)
        require(type(scale) in (int, float), 'GENERATOR_GROUP_SCALE', role)
        copies = count_x * count_y
        source = next(n for n in self.nodes if n['id'] == ident(self.instance_id, prototype))
        part = next(p for p in self.parts if p['role'] == prototype)
        out = self._node(role, 'grid_instances.v1', at_mm, parent, rotation, (scale, scale, scale),
                         {'prototype': source['id'], 'count_x': count_x, 'count_y': count_y,
                          'spacing_m': [metres(v) for v in spacing_mm]}, half=None, cls=part['class'],
                         charge={'instances': copies, 'triangles': copies * GEOMETRY[op]})
        # Bounds of the copies: prototype mesh half extents under the copy's own transform.
        frame = self._frames[out]
        if op == 'torus.v1':
            reach = source['major_radius_m'] + source['minor_radius_m']
            half = [reach, reach, source['minor_radius_m']]
        else:
            half = [d / 2 for d in source['dimensions_m']] + ([0.0] if op == 'plane.v1' else [])
        boxes = []
        for y in range(count_y):
            for x in range(count_x):
                copy = frame.child((x * spacing_mm[0] / 1000, y * spacing_mm[1] / 1000, 0),
                                   source['rotation_xyzw'], source['scale'])
                boxes.append(copy.box(half))
        self.parts[-1]['bounds_m'] = union(boxes)
        self.parts[-1]['copies'] = boxes
        return out

    # ---- results -------------------------------------------------------
    def bounds(self, classes=CLASSES):
        boxes = [p['bounds_m'] for p in self.parts if p['bounds_m'] is not None and p['class'] in classes]
        return union(boxes)

    def solid_boxes(self):
        """Every solid world box (grid copies individually), tagged with its role."""
        out = []
        for part in self.parts:
            if part['class'] != 'solid' or part['bounds_m'] is None:
                continue
            for box in part.get('copies', [part['bounds_m']]):
                out.append((part['role'], box))
        return out


def lattice_cover(cells, max_stride=128):
    """Cover a set of integer lattice cells with one prototype cell plus few stride rectangles.

    Returns (prototype_cell, [(i0, j0, count_i, count_j, stride_i, stride_j), ...]).
    Every cell is covered exactly once, so no copy coincides with the prototype
    or with another copy. Strides never exceed ``max_stride`` (the MSL grid
    spacing cap divided by the cell pitch). Greedy and fully deterministic.
    """
    remaining = sorted(set(cells), key=lambda c: (c[1], c[0]))
    require(remaining and all(type(i) is int and type(j) is int for i, j in remaining), 'GENERATOR_LATTICE')
    require(type(max_stride) is int and max_stride >= 1, 'GENERATOR_LATTICE')
    prototype = remaining.pop(0)
    left = set(remaining)
    grids = []
    while left:
        i0, j0 = min(left, key=lambda c: (c[1], c[0]))
        best = (1, 1, 1, 1)
        row = sorted(i for i, j in left if j == j0 and i > i0)
        for stride_i in sorted({i - i0 for i in row if i - i0 <= max_stride}) or [1]:
            count_i = 1
            while (i0 + count_i * stride_i, j0) in left:
                count_i += 1
            run = [(i0 + k * stride_i, j0) for k in range(count_i)]
            column = sorted(j for i, j in left if i == i0 and j > j0)
            for stride_j in sorted({j - j0 for j in column if j - j0 <= max_stride}) or [1]:
                count_j = 1
                while all((i, j0 + count_j * stride_j) in left for i, _ in run):
                    count_j += 1
                if count_i * count_j > best[0] * best[1]:
                    best = (count_i, count_j, stride_i, stride_j)
        count_i, count_j, stride_i, stride_j = best
        for a in range(count_i):
            for b in range(count_j):
                left.remove((i0 + a * stride_i, j0 + b * stride_j))
        grids.append((i0, j0, count_i, count_j, stride_i, stride_j))
    return prototype, grids


def closed_params(params, spec):
    """Validate a request's parameter object against a closed spec; every key is required."""
    require(type(params) is dict and set(params) == set(spec), 'GENERATOR_PARAMS')
    for key, rule in spec.items():
        value = params[key]
        if rule[0] == 'int':
            require(type(value) is int and rule[1] <= value <= rule[2], 'GENERATOR_PARAM_RANGE', key)
        elif rule[0] == 'enum':
            require(type(value) is str and value in rule[1], 'GENERATOR_PARAM_ENUM', key)
        elif rule[0] == 'bool':
            require(type(value) is bool, 'GENERATOR_PARAM_BOOL', key)
        else:
            raise GeneratorRejected('GENERATOR_SPEC')
    return params


def json_schema(spec):
    """Draft 2020-12 fragment for one closed parameter spec (publication only)."""
    properties = {}
    for key, rule in spec.items():
        if rule[0] == 'int':
            properties[key] = {'type': 'integer', 'minimum': rule[1], 'maximum': rule[2]}
        elif rule[0] == 'enum':
            properties[key] = {'enum': list(rule[1])}
        else:
            properties[key] = {'type': 'boolean'}
    return {'type': 'object', 'additionalProperties': False, 'required': sorted(spec), 'properties': properties}


def tall(length_mm, limit_mm=100_000):
    """Split a length beyond the MSL dimension cap into (dimension_mm, integer node scale).

    The built length ``dimension_mm * scale`` never exceeds ``length_mm`` (it may be up to
    ``scale - 1`` millimetres shorter). It used to be rounded up, which pushed a box centred on
    ``length // 2`` half a millimetre into its neighbours, below the ground or out of its footprint.
    """
    scale = -(-length_mm // limit_mm)
    require(1 <= scale <= 10, 'GENERATOR_DIMENSIONS')
    return length_mm // scale, scale

