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
import json
import math

from . import mesh_convert
from .registry import sha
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
    except mesh_convert.MeshRejected:
        raise BindingRejected('BINDING_MESH_INVALID') from None
    low, high = verified['bounds_m']['min'], verified['bounds_m']['max']
    extent = [h - l for l, h in zip(low, high)]
    require(all(e > 1e-6 for e in extent), 'BINDING_MESH_DEGENERATE')
    scale = min(d / e for d, e in zip(dimensions, extent))
    centre = [(l + h) / 2 for l, h in zip(low, high)]
    vertices = [[round((v - c) * scale, 6) + 0.0 for v, c in zip(point, centre)] for point in verified['positions']]
    triangles = [list(verified['indices'][i:i + 3]) for i in range(0, len(verified['indices']), 3)]
    return vertices, triangles


def _facts(vertices, triangles):
    topology = mesh_convert._topology([tuple(v) for v in vertices], [tuple(t) for t in triangles])
    require(topology['components'] == 1 and topology['oriented'] and topology['nonmanifold_edges'] == 0
            and topology['coincident_faces'] == 0 and topology['opposed_face_pairs'] == 0 and topology['watertight']
            and topology['orientation'] == 'outward', 'BINDING_MESH_NOT_A_CLOSED_SOLID')
    return {'triangle_count': len(triangles), 'half_m': [max(abs(v[axis]) for v in vertices) for axis in range(3)],
            'volume_m3': topology['signed_volume_m3'], 'genus': topology['genus']}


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
        try:
            # A typed, curator-registered mesh recipe: re-validated with its whole dependency closure.
            # A quarantined external model (even with a conversion receipt) or a revoked asset is refused here.
            meshes[name] = library.resolve_recipe(asset_id, kind='model')
        except ValueError:
            raise BindingRejected('BINDING_ASSET_NOT_QUALIFIED') from None
    document = bind(scene_bytes, meshes)
    return {'binding': document, 'asset_ids': {name: assets[name] for name in sorted(assets)}}


def check(scene_bytes, document):
    """Recompute everything a binding claims. Returns (expectations per node, effective triangle estimate)."""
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
        require(all(type(v) is list and len(v) == 3 and all(type(x) in (int, float) and type(x) is not bool and math.isfinite(x)
                                                           and abs(x) <= 100 for x in v) for v in vertices), 'BINDING_GEOMETRY')
        count = len(vertices)
        require(all(type(t) is list and len(t) == 3 and all(type(i) is int and type(i) is not bool and 0 <= i < count for i in t)
                    for t in triangles), 'BINDING_GEOMETRY')
        facts = _facts(vertices, triangles)
        require(all(item[key] == value for key, value in facts.items()), 'BINDING_FACTS')
        limit = [d / 2 for d in node['dimensions_m']]
        require(all(h <= l + 1e-6 for h, l in zip(facts['half_m'], limit))
                and any(abs(h - l) <= 1e-5 for h, l in zip(facts['half_m'], limit)), 'BINDING_FIT')
        require(type(item['mesh_sha256']) is str and len(item['mesh_sha256']) == 64, 'BINDING_SHAPE')
        bound[item['node']] = {'triangles': facts['triangle_count'], 'half': facts['half_m'], 'volume': facts['volume_m3'],
                               'genus': facts['genus'], 'mesh_sha256': item['mesh_sha256']}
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

    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise BindingRejected('BINDING_SHAPE') from None
