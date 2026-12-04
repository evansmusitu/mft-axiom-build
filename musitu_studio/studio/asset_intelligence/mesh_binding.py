"""Executable mesh bindings: verified canonical meshes in place of box placeholders (offline rules).

MSL V2 has no mesh operation and its closed schema is unchanged. A scene stays a valid MSL V2
scene in which a ``box.v1`` node says where a mesh goes and how large it may be. A separate
binding document names, for such nodes, the verified canonical mesh that the trusted backend
builds there from typed arrays; no native importer ever sees the asset. The plan digest binds
the scene, the binding digest binds the geometry, and native verification checks the result
against both (triangle counts, bounds, signed volume, topology).

Only closed, outward-oriented, single-component solids can be bound, and only curated typed mesh
recipes of the library (``add_recipe('model', canonical record)``); external model bytes stay
QUARANTINED and cannot be bound, whatever receipts they carry. A binding is data: it authorizes nothing.
"""
import hashlib
import json
import math
import re
import struct

from . import mesh_convert
from .registry import sha, valid_id
from ..msl_v2.compile_plan import compile_scene
from ..msl_v2.normalize import canonical, digest

SCHEMA = 'musitu.blender.mesh-binding.v1'
MAX_BINDINGS = 4
MAX_BYTES = 6 * 1024 * 1024
PLAN_TRIANGLES = 100000
PLACEHOLDER = 'box.v1'
PLACEHOLDER_TRIANGLES = 12
KEYS = {'schema', 'plan_sha256', 'scene_sha256', 'nodes', 'estimated_triangles', 'execution_authorized', 'commercial_approved',
        'binding_sha256'}
ITEM = {'node', 'mesh_sha256', 'vertices', 'triangles', 'triangle_count', 'half_m', 'volume_m3', 'genus'}
DIGEST = re.compile(r'[0-9a-f]{64}')


class BindingRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(ok, code):
    if not ok:
        raise BindingRejected(code)


def fit(record, dimensions):
    """A verified mesh centred on its bounding box and uniformly scaled to fit inside ``dimensions``."""
    try:
        verified = mesh_convert.verify_mesh(record)
        low, high = verified['bounds_m']['min'], verified['bounds_m']['max']
        extent = [h - l for l, h in zip(low, high)]
        require(all(e > 1e-6 for e in extent), 'BINDING_MESH_DEGENERATE')
        scale = min(d / e for d, e in zip(dimensions, extent))
        centre = [(l + h) / 2 for l, h in zip(low, high)]
        vertices = [[round((v - c) * scale, 6) + 0.0 for v, c in zip(point, centre)] for point in verified['positions']]
        triangles = [list(verified['indices'][i:i + 3]) for i in range(0, len(verified['indices']), 3)]
    except BindingRejected:
        raise
    except (ValueError, TypeError, ArithmeticError, KeyError, IndexError):     # MeshRejected is a ValueError
        raise BindingRejected('BINDING_MESH_INVALID') from None
    return vertices, triangles


def _welded(vertices):
    ids = {}
    return [ids.setdefault(struct.pack('<3f', *v), len(ids)) for v in vertices]


def _vertex_manifold(vertices, triangles):
    """Every vertex has ONE fan of triangles around it (two shells pinched at a vertex have two)."""
    welded = _welded(vertices)
    links = {}
    for triangle in triangles:
        a, b, c = (welded[i] for i in triangle)
        for vertex, left, right in ((a, b, c), (b, c, a), (c, a, b)):
            links.setdefault(vertex, []).append((left, right))
    for edges in links.values():
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for left, right in edges:
            parent[find(left)] = find(right)
        if len({find(x) for x in list(parent)}) != 1:
            return False
    return True


def geometry_digest(vertices, triangles):
    """Order-independent identity of the oriented triangles in single precision (what the renderer stores)."""
    keys = [struct.pack('<3f', *[float(c) + 0.0 for c in v]) for v in vertices]
    soup = []
    for a, b, c in triangles:
        corners = [keys[a], keys[b], keys[c]]
        first = corners.index(min(corners))
        soup.append(b''.join(corners[first:] + corners[:first]))
    soup.sort()
    return hashlib.sha256(b'MUSITU-TRIANGLE-SOUP\0' + struct.pack('<I', len(soup)) + b''.join(soup)).hexdigest()


def _facts(vertices, triangles):
    topology = mesh_convert._topology([tuple(v) for v in vertices], [tuple(t) for t in triangles])
    require(topology['components'] == 1 and topology['oriented'] and topology['nonmanifold_edges'] == 0
            and topology['coincident_faces'] == 0 and topology['opposed_face_pairs'] == 0 and topology['watertight']
            and topology['orientation'] == 'outward' and type(topology['genus']) is int
            and _vertex_manifold(vertices, triangles), 'BINDING_MESH_NOT_A_CLOSED_SOLID')
    # A closed shell can still contain a sliver; the canonical mesh contract forbids it, so does a binding.
    welded = _welded(vertices)
    for a, b, c in triangles:
        require(len({welded[a], welded[b], welded[c]}) == 3, 'BINDING_MESH_DEGENERATE')
        u = [q - p for p, q in zip(vertices[a], vertices[b])]
        v = [q - p for p, q in zip(vertices[a], vertices[c])]
        normal = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
        require(math.sqrt(sum(x * x for x in normal)) > mesh_convert.MIN_DOUBLE_AREA, 'BINDING_MESH_DEGENERATE')
    # Facts have fixed types whatever number types the arrays use (an integer coordinate is the same geometry).
    return {'triangle_count': len(triangles), 'half_m': [float(max(abs(v[axis]) for v in vertices)) for axis in range(3)],
            'volume_m3': float(topology['signed_volume_m3']), 'genus': topology['genus']}


def _users(plan):
    """How many evaluated objects share each geometry node's mesh (the node itself plus its grid instances)."""
    users = {node['id']: 1 for node in plan['operations']}
    for node in plan['operations']:
        for instance in node.get('instances', ()):
            users[instance['prototype']] += 1
    return users


def bind(scene_bytes, meshes):
    """Binding document for ``{placeholder node id: verified canonical mesh record}``."""
    plan = compile_scene(scene_bytes)
    require(type(meshes) is dict and 1 <= len(meshes) <= MAX_BINDINGS, 'BINDING_COUNT')
    nodes = {node['id']: node for node in plan['operations']}
    users = _users(plan)
    items, estimate = [], plan['estimate']['triangles']
    for name in sorted(meshes):
        node = nodes.get(name)
        require(node is not None and node['op'] == PLACEHOLDER, 'BINDING_NODE')
        vertices, triangles = fit(meshes[name], node['dimensions_m'])
        items.append({'node': name, 'mesh_sha256': meshes[name]['mesh_sha256'], 'vertices': vertices, 'triangles': triangles,
                      **_facts(vertices, triangles)})
        estimate += users[name] * (len(triangles) - PLACEHOLDER_TRIANGLES)
    require(estimate <= PLAN_TRIANGLES, 'BINDING_TRIANGLE_BUDGET')
    document = {'schema': SCHEMA, 'plan_sha256': plan['plan_sha256'], 'scene_sha256': sha(scene_bytes), 'nodes': items,
                'estimated_triangles': estimate, 'execution_authorized': False, 'commercial_approved': False}
    document['binding_sha256'] = digest(document)
    check(scene_bytes, document)
    return document


def bind_assets(library, scene_bytes, assets):
    """Bind qualified library mesh assets. Quarantined, revoked or unconverted assets are refused."""
    require(type(assets) is dict and 1 <= len(assets) <= MAX_BINDINGS, 'BINDING_COUNT')
    meshes = {}
    for name, asset_id in assets.items():
        require(type(name) is str, 'BINDING_NODE')
        require(type(asset_id) is str and valid_id(asset_id), 'BINDING_ASSET_NOT_QUALIFIED')
        try:
            # A typed, curator-registered mesh recipe: re-validated with its whole dependency closure.
            # A quarantined external model (even with a conversion receipt) or a revoked asset is refused here.
            meshes[name] = library.resolve_recipe(asset_id, kind='model')
        except ValueError:
            raise BindingRejected('BINDING_ASSET_NOT_QUALIFIED') from None
    document = bind(scene_bytes, meshes)
    return {'binding': document, 'asset_ids': {name: assets[name] for name in sorted(assets)}}


def _same(stored, value):
    """Equal AND of the same type all the way down (False is not 0, 40.0 is not 40)."""
    if type(stored) is not type(value):
        return False
    if type(value) is list:
        return len(stored) == len(value) and all(_same(a, b) for a, b in zip(stored, value))
    return stored == value


def _coordinate(x):
    return (type(x) is float and math.isfinite(x) and abs(x) <= 100) or (type(x) is int and -100 <= x <= 100)


def check(scene_bytes, document):
    """Recompute everything a binding claims. Returns (expectations per node, effective triangle estimate).

    Raises only BindingRejected, whatever the document contains.
    """
    try:
        return _check(scene_bytes, document)
    except BindingRejected:
        raise
    except (ValueError, TypeError, ArithmeticError, KeyError, IndexError, RecursionError):
        raise BindingRejected('BINDING_SHAPE') from None


def _check(scene_bytes, document):
    require(type(document) is dict and set(document) == KEYS and document['schema'] == SCHEMA, 'BINDING_SHAPE')
    require(document['execution_authorized'] is False and document['commercial_approved'] is False, 'BINDING_AUTHORITY')
    try:
        encoded = canonical(document)
        body_digest = digest({key: value for key, value in document.items() if key != 'binding_sha256'})
    except (TypeError, ValueError):
        raise BindingRejected('BINDING_SHAPE') from None
    require(len(encoded) <= MAX_BYTES, 'BINDING_SIZE')
    require(body_digest == document['binding_sha256'], 'BINDING_DIGEST')
    try:
        plan = compile_scene(scene_bytes)
    except ValueError:
        raise BindingRejected('BINDING_PLAN') from None
    require(document['plan_sha256'] == plan['plan_sha256'] and document['scene_sha256'] == sha(scene_bytes), 'BINDING_PLAN')
    nodes = {node['id']: node for node in plan['operations']}
    users = _users(plan)
    items = document['nodes']
    require(type(items) is list and 1 <= len(items) <= MAX_BINDINGS and all(type(i) is dict and set(i) == ITEM for i in items),
            'BINDING_SHAPE')
    names = [item['node'] for item in items]
    require(all(type(n) is str for n in names) and names == sorted(set(names)), 'BINDING_NODE')
    bound, estimate = {}, plan['estimate']['triangles']
    for item in items:
        node = nodes.get(item['node'])
        require(node is not None and node['op'] == PLACEHOLDER, 'BINDING_NODE')
        vertices, triangles = item['vertices'], item['triangles']
        require(type(vertices) is list and 4 <= len(vertices) <= mesh_convert.MAX_VERTICES
                and type(triangles) is list and 4 <= len(triangles) <= mesh_convert.MAX_TRIANGLES, 'BINDING_GEOMETRY')
        require(all(type(v) is list and len(v) == 3 and all(_coordinate(x) for x in v) for v in vertices), 'BINDING_GEOMETRY')
        count = len(vertices)
        require(all(type(t) is list and len(t) == 3 and all(type(i) is int and 0 <= i < count for i in t)
                    for t in triangles), 'BINDING_GEOMETRY')
        facts = _facts(vertices, triangles)
        require(all(_same(item[key], value) for key, value in facts.items()), 'BINDING_FACTS')
        limit = [d / 2 for d in node['dimensions_m']]
        require(all(h <= l + 1e-6 for h, l in zip(facts['half_m'], limit))
                and any(abs(h - l) <= 1e-5 for h, l in zip(facts['half_m'], limit)), 'BINDING_FIT')
        require(type(item['mesh_sha256']) is str and DIGEST.fullmatch(item['mesh_sha256']) is not None, 'BINDING_SHAPE')
        bound[item['node']] = {'triangles': facts['triangle_count'], 'half': facts['half_m'], 'volume': facts['volume_m3'],
                               'genus': facts['genus'], 'mesh_sha256': item['mesh_sha256'],
                               'geometry_sha256': geometry_digest(vertices, triangles)}
        estimate += users[item['node']] * (facts['triangle_count'] - PLACEHOLDER_TRIANGLES)
    require(estimate <= PLAN_TRIANGLES and document['estimated_triangles'] == estimate, 'BINDING_TRIANGLE_BUDGET')
    return bound, estimate


def load(raw):
    """Strict JSON for a binding file: bounded size, no duplicate keys, no non-finite numbers."""
    require(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES, 'BINDING_SIZE')

    def pairs(items):
        keys = [key for key, _ in items]
        require(len(keys) == len(set(keys)), 'BINDING_SHAPE')
        return dict(items)

    def constant(_):
        raise BindingRejected('BINDING_SHAPE')

    def strict_float(text):
        value = float(text)
        require(math.isfinite(value), 'BINDING_SHAPE')        # 1e999 would otherwise become infinity
        return value

    def strict_int(text):
        require(len(text) <= 20, 'BINDING_SHAPE')
        return int(text)

    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant, parse_float=strict_float,
                          parse_int=strict_int)
    except BindingRejected:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise BindingRejected('BINDING_SHAPE') from None
