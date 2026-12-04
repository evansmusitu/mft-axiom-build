"""Red-team tests of executable mesh bindings (offline, seeded, no Blender, no network, no provider).

Everything here attacks the path by which a verified canonical mesh replaces a ``box.v1`` placeholder:
the binding rules (``mesh_binding``), the typed-recipe qualification (``library``), the production draft
(``pipeline``), the host-side native verification (``msl_native.verify``) and the worker's offline refusals.
Committed evidence is only ever read; every mutated run is a copy in a temporary directory.

Tests in ``KnownDefects`` are real, currently failing properties (each docstring states the property and a
one-line reproduction). They are kept failing on purpose: do not skip or weaken them.
"""
import copy
import functools
import hashlib
import json
import math
import random
import shutil
import struct
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from musitu_studio.gates56.mix_connector import ConnectionClosed
from musitu_studio.mix.engine import Job
from musitu_studio.studio.asset_intelligence import benchmark_suite, mesh_binding, mesh_convert, pipeline
from musitu_studio.studio.asset_intelligence.library import AssetLibrary
from musitu_studio.studio.asset_intelligence.registry import LICENSE, sha
from musitu_studio.studio.msl_native import verify, worker
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from musitu_studio.studio.msl_v2.normalize import canonical, digest
from generator_contract import Workspace, fixture_material
from test_pipeline import PipelineCase

STUDIO = Path(__file__).resolve().parents[2]
RUN = STUDIO / 'msl_native' / 'evidence' / 'mesh_showcase'
ORBIT = STUDIO / 'msl_native' / 'evidence' / 'orbit_reveal'
CONFORMANCE = STUDIO / 'msl_native' / 'fixtures' / 'conformance_all_ops.json'
SEED = 20261204
REFERENCE = hashlib.sha256(b'synthetic adversarial test reference, not an owner authorization').hexdigest()
HALF_TOLERANCE = 1e-6          # mesh_binding.check: bound half extents may exceed the placeholder by at most this


# ---------------------------------------------------------------------------- shared fixtures and helpers

@functools.lru_cache(maxsize=None)
def showcase():
    return benchmark_suite.mesh_showcase()


@functools.lru_cache(maxsize=None)
def star():
    return benchmark_suite.star_mesh()


def scene_bytes():
    return showcase()['scene_bytes']


def binding():
    return copy.deepcopy(showcase()['binding'])


def reseal(document):
    """What an adversary does after editing a binding: recompute its digest so that only the rules can refuse it."""
    document['binding_sha256'] = digest({k: v for k, v in document.items() if k != 'binding_sha256'})
    return document


def scene_with(dims=None, mutate=None, base=None):
    scene = json.loads(scene_bytes() if base is None else base)
    for node in scene['nodes']:
        if dims and node['id'] in dims:
            node['dimensions_m'] = dims[node['id']]
    if mutate:
        mutate(scene)
    return canonical(scene)


def forge(scene, items, hashes=None):
    """A self-consistent, resealed binding for arbitrary ``{node: (vertices, triangles)}`` (facts recomputed)."""
    plan = compile_scene(scene)
    users = mesh_binding._users(plan)
    estimate, out = plan['estimate']['triangles'], []
    for name in sorted(items):
        vertices, triangles = items[name]
        facts = mesh_binding._facts(vertices, triangles)
        out.append({'node': name, 'mesh_sha256': (hashes or {}).get(name, 'a' * 64), 'vertices': copy.deepcopy(vertices),
                    'triangles': copy.deepcopy(triangles), **facts})
        estimate += users[name] * (len(triangles) - mesh_binding.PLACEHOLDER_TRIANGLES)
    document = {'schema': mesh_binding.SCHEMA, 'plan_sha256': plan['plan_sha256'], 'scene_sha256': sha(scene), 'nodes': out,
                'estimated_triangles': estimate, 'execution_authorized': False, 'commercial_approved': False}
    return reseal(document)


def retarget(document, scene):
    """The same arrays declared for another scene (resealed): only the geometry rules can refuse this."""
    plan = compile_scene(scene)
    document = copy.deepcopy(document)
    document['plan_sha256'], document['scene_sha256'] = plan['plan_sha256'], sha(scene)
    return reseal(document)


def box_mesh(hx, hy, hz):
    corners = [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]
    triangles = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6],
                 [3, 0, 4], [3, 4, 7]]
    return [[x * hx, y * hy, z * hz] for x, y, z in corners], [list(t) for t in triangles]


def cube(low=0.0, high=1.0):
    vertices, triangles = box_mesh(1, 1, 1)
    scale, shift = (high - low) / 2, (high + low) / 2
    return [[x * scale + shift for x in v] for v in vertices], triangles


def bipyramid(m, radius=1.0, height=1.0):
    """Closed outward double cone with exactly ``2 * m`` triangles and ``m + 2`` vertices."""
    vertices = [[0.0, 0.0, height], [0.0, 0.0, -height]]
    vertices += [[round(radius * math.cos(2 * math.pi * k / m), 7), round(radius * math.sin(2 * math.pi * k / m), 7), 0.0]
                 for k in range(m)]
    triangles = []
    for k in range(m):
        a, b = 2 + k, 2 + (k + 1) % m
        triangles += [[0, a, b], [1, b, a]]
    return vertices, triangles


def record_of(vertices, triangles):
    return mesh_convert.canonical_mesh([tuple(v) for v in vertices], [i for t in triangles for i in t], source_sha256='0' * 64)


@functools.lru_cache(maxsize=None)
def big_record(m):
    return record_of(*bipyramid(m))


def torus(major=12, minor=8, ring=0.7, tube=0.3):
    vertices = [[round((ring + tube * math.cos(2 * math.pi * j / minor)) * math.cos(2 * math.pi * i / major), 6),
                 round((ring + tube * math.cos(2 * math.pi * j / minor)) * math.sin(2 * math.pi * i / major), 6),
                 round(tube * math.sin(2 * math.pi * j / minor), 6)] for i in range(major) for j in range(minor)]
    triangles = []
    for i in range(major):
        for j in range(minor):
            a, b = i * minor + j, ((i + 1) % major) * minor + j
            c, d = ((i + 1) % major) * minor + (j + 1) % minor, i * minor + (j + 1) % minor
            triangles += [[a, b, c], [a, c, d]]
    return vertices, triangles


class Refuses(unittest.TestCase):
    def refuses(self, call, code=None, error=mesh_binding.BindingRejected):
        """``call`` must raise exactly the stable refusal type (and code), never another exception and never succeed."""
        try:
            call()
        except error as caught:
            if code is not None:
                self.assertEqual(getattr(caught, 'code', None), code)
            return caught
        except BaseException as caught:
            self.fail('raised %s(%s) instead of %s' % (type(caught).__name__, str(caught)[:80], error.__name__))
        self.fail('accepted although it must be refused')

    def binding_code(self, document, scene=None):
        return self.refuses(lambda: mesh_binding.check(scene_bytes() if scene is None else scene, document)).code


# ---------------------------------------------------------------------------- 1. geometry containment

class GeometryContainment(Refuses):
    def setUp(self):
        self.scene = scene_with({'star': [2, 2, 2]})            # a plain 2 m cube placeholder at node ``star``

    def forged(self, vertices, triangles):
        return forge(self.scene, {'star': (vertices, triangles)})

    def test_half_extent_boundary_is_exact_per_axis(self):
        for axis in range(3):
            for excess, accepted in ((0.0, True), (0.5 * HALF_TOLERANCE, True), (2.0 * HALF_TOLERANCE, False), (1e-3, False)):
                half = [1.0, 1.0, 1.0]
                half[axis] += excess
                document = self.forged(*box_mesh(*half))
                with self.subTest(axis=axis, excess=excess):
                    if accepted:
                        mesh_binding.check(self.scene, document)
                    else:
                        self.assertEqual(self.binding_code(document, self.scene), 'BINDING_FIT')

    def test_a_mesh_that_does_not_use_its_placeholder_is_refused_as_not_fitted(self):
        for half in ([0.9, 0.9, 0.9], [1 - 2e-5, 1 - 2e-5, 1 - 2e-5], [0.5, 0.5, 0.5], [0.999, 0.5, 0.2]):
            with self.subTest(half=half):
                self.assertEqual(self.binding_code(self.forged(*box_mesh(*half)), self.scene), 'BINDING_FIT')
        for half in ([1.0, 0.5, 0.5], [0.5, 1.0, 0.5], [0.5, 0.5, 1.0], [1 - 5e-6, 0.5, 0.5]):    # touching ONE axis is the rule
            with self.subTest(half=half):
                mesh_binding.check(self.scene, self.forged(*box_mesh(*half)))

    def test_absolute_coordinate_bound_is_checked_before_fit(self):
        scene = scene_with({'star': [100, 100, 100]})
        self.assertEqual(self.binding_code(forge(scene, {'star': box_mesh(100.0, 100.0, 100.0)}), scene), 'BINDING_FIT')
        document = binding()
        document['nodes'][0]['vertices'][0][0] = 100.000001
        self.assertEqual(self.binding_code(reseal(document)), 'BINDING_GEOMETRY')

    def test_non_finite_and_foreign_numbers_never_pass(self):
        for label, value in (('nan', float('nan')), ('inf', float('inf')), ('-inf', float('-inf')), ('bool', True), ('false', False),
                             ('none', None), ('string', '0.5'), ('list', [0.5]), ('dict', {'x': 0.5}), ('huge float', 1e308),
                             ('huge int', 10 ** 300), ('over bound', 100.5), ('negative huge', -1e308)):
            for seal in (True, False):
                document = binding()
                document['nodes'][0]['vertices'][3][1] = value
                if seal and isinstance(value, float) and not math.isfinite(value):
                    with self.assertRaises(ValueError):             # not even a digest can be computed over a non-finite number
                        reseal(document)
                    continue
                with self.subTest(label=label, seal=seal):
                    code = self.binding_code(reseal(document) if seal else document)
                    self.assertIn(code, ('BINDING_SHAPE', 'BINDING_GEOMETRY', 'BINDING_DIGEST'))
                    if not seal and isinstance(value, float) and not math.isfinite(value):
                        self.assertEqual(code, 'BINDING_SHAPE')

    def test_negative_zero_and_integers_are_equivalent_geometry_not_a_bypass(self):
        plain = self.forged(*cube(-1, 1))
        flipped = copy.deepcopy(plain)
        for vertex in flipped['nodes'][0]['vertices']:
            vertex[:] = [int(x) for x in vertex]                  # integers where floats are expected
        reseal(flipped)
        a, _ = mesh_binding.check(self.scene, plain)
        b, _ = mesh_binding.check(self.scene, flipped)
        self.assertEqual(a['star']['half'], b['star']['half'])
        self.assertNotEqual(plain['binding_sha256'], flipped['binding_sha256'])
        # A vertex stored as -0.0 where the star has a 0.0 coordinate is the same geometry and is not a second vertex.
        negative = binding()
        centre = negative['nodes'][0]['vertices'][0]
        self.assertEqual(centre[0], 0.0)
        centre[0] = -0.0
        reseal(negative)
        before, _ = mesh_binding.check(scene_bytes(), binding())
        after, _ = mesh_binding.check(scene_bytes(), negative)
        self.assertEqual(before['star'], after['star'])
        self.assertEqual(mesh_binding.load(json.dumps(negative).encode()), negative)

    def test_negative_zero_twin_cannot_weld_or_split_a_shell(self):
        low, high = cube(-1, 0), cube(0, 1)
        twin = [list(v) for v in high[0]]
        twin[0] = [-0.0, -0.0, -0.0]                             # the touching corner, spelled -0.0
        vertices = low[0] + twin
        triangles = low[1] + [[i + 8 for i in t] for t in high[1]]
        self.refuses(lambda: forge(self.scene, {'star': (vertices, triangles)}), 'BINDING_MESH_NOT_A_CLOSED_SOLID')

    def test_every_malformed_topology_class_is_refused(self):
        vertices, triangles = cube(-1, 1)
        far, far_triangles = cube(5, 6)
        duplicate_vertices = vertices + [list(vertices[0])]
        cases = {
            'duplicate triangle': (vertices, triangles + [triangles[0]]),
            'opposed triangle pair': (vertices, triangles + [triangles[0][::-1]]),
            'open mesh': (vertices, triangles[:-1]),
            'inside-out': (vertices, [t[::-1] for t in triangles]),
            'two disjoint shells': (vertices + far, triangles + [[i + 8 for i in t] for t in far_triangles]),
            'repeated index': (vertices, triangles[:-1] + [[0, 0, 1]]),
            'unreferenced far vertex': (vertices + [[9.0, 9.0, 9.0]], triangles),
            'duplicate vertex used by one triangle only': (duplicate_vertices, triangles[:-1] + [[8, 4, 3]]),
        }
        for label, (v, t) in cases.items():
            with self.subTest(label=label):
                self.refuses(lambda: mesh_binding._facts(v, t), 'BINDING_MESH_NOT_A_CLOSED_SOLID')
        a, b = cube(0, 1), cube(1, 2)               # two cubes sharing a whole edge: four faces on one edge
        shared = a[0] + [v for k, v in enumerate(b[0])]
        shared_triangles = a[1] + [[i + 8 for i in t] for t in b[1]]
        shifted = [[x, y, z] for x, y, z in shared]
        for k in range(8, 16):                      # move the second cube to x,y in [1,2], z in [0,1]
            shifted[k] = [shared[k][0], shared[k][1], shared[k][2] - 1]
        self.refuses(lambda: mesh_binding._facts(shifted, shared_triangles), 'BINDING_MESH_NOT_A_CLOSED_SOLID')

    def test_non_manifold_edge_by_a_third_face(self):
        vertices, triangles = cube(-1, 1)
        vertices = vertices + [[0.0, 0.0, 2.0]]
        self.refuses(lambda: mesh_binding._facts(vertices, triangles + [[0, 1, 8]]), 'BINDING_MESH_NOT_A_CLOSED_SOLID')

    def test_genus_one_solid_is_the_only_handle_allowed_and_stays_contained(self):
        scene = scene_with({'star': [2, 2, 0.6]})
        vertices, triangles = torus()
        record = record_of(vertices, triangles)
        document = mesh_binding.bind(scene, {'star': record})
        item = document['nodes'][0]
        self.assertEqual(item['genus'], 1)
        limit = [1.0, 1.0, 0.3]
        self.assertTrue(all(h <= l + HALF_TOLERANCE for h, l in zip(item['half_m'], limit)))
        self.assertTrue(all(abs(c) <= l + HALF_TOLERANCE for v in item['vertices'] for c, l in zip(v, limit)))

    def test_triangle_and_vertex_count_limits_are_exact(self):
        scene = scene_with({'star': [2, 2, 2]})
        top = big_record(mesh_convert.MAX_TRIANGLES // 2)                         # exactly 20000 triangles
        self.assertEqual(top['triangle_count'], mesh_convert.MAX_TRIANGLES)
        document = mesh_binding.bind(scene, {'star': top})
        self.assertEqual(len(document['nodes'][0]['triangles']), mesh_convert.MAX_TRIANGLES)
        mesh_binding.check(scene, document)
        # One pair more is not a valid canonical mesh at all.
        over = bipyramid(mesh_convert.MAX_TRIANGLES // 2 + 1)
        self.refuses(lambda: record_of(*over), error=mesh_convert.MeshRejected)
        # A hand-built binding of 20002 triangles: the vertex/triangle bounds refuse it before any geometry is trusted.
        document = forge(scene, {'star': over})
        self.assertEqual(self.binding_code(document, scene), 'BINDING_GEOMETRY')
        # And 20001 vertices (padding with duplicates of a used position) is over the vertex limit; 20000 is not.
        vertices, triangles = cube(-1, 1)
        at_limit = vertices + [list(vertices[0])] * (mesh_convert.MAX_VERTICES - 8)
        self.assertEqual(len(at_limit), mesh_convert.MAX_VERTICES)
        forged = forge(scene, {'star': (at_limit, triangles)})
        result, _ = mesh_binding.check(scene, forged)
        self.assertEqual(result['star']['triangles'], 12)
        beyond = forge(scene, {'star': (at_limit + [list(vertices[0])], triangles)})
        self.assertEqual(self.binding_code(beyond, scene), 'BINDING_GEOMETRY')

    def test_minimum_sizes(self):
        vertices, triangles = cube(-1, 1)
        for v, t in ((vertices[:3], triangles[:1]), (vertices, triangles[:3]), ([], []), (vertices[:3], triangles)):
            document = forge(self.scene, {'star': (vertices, triangles)})
            document['nodes'][0]['vertices'], document['nodes'][0]['triangles'] = v, t
            with self.subTest(vertices=len(v), triangles=len(t)):
                self.assertEqual(self.binding_code(reseal(document), self.scene), 'BINDING_GEOMETRY')

    def test_index_adversaries(self):
        vertices, triangles = cube(-1, 1)
        for label, bad in (('negative', -1), ('equal to count', 8), ('bool', True), ('float', 1.0), ('string', '1'), ('none', None),
                           ('huge', 10 ** 18), ('list', [1])):
            document = forge(self.scene, {'star': (vertices, triangles)})
            document['nodes'][0]['triangles'][0][0] = bad
            with self.subTest(label=label):
                self.assertEqual(self.binding_code(reseal(document), self.scene), 'BINDING_GEOMETRY')
        for label, bad in (('short triangle', [0, 1]), ('long triangle', [0, 1, 2, 3]), ('flat', 7), ('nested', [[0], [1], [2]])):
            document = forge(self.scene, {'star': (vertices, triangles)})
            document['nodes'][0]['triangles'][0] = bad
            with self.subTest(label=label):
                self.assertEqual(self.binding_code(reseal(document), self.scene), 'BINDING_GEOMETRY')

    def test_stored_facts_that_contradict_the_arrays_are_refused(self):
        for key, value in (('triangle_count', 13), ('half_m', [1.0, 1.0, 0.5]), ('volume_m3', 7.0), ('genus', 1), ('genus', None),
                           ('half_m', [1.0, 1.0]), ('volume_m3', -8.0)):
            document = self.forged(*cube(-1, 1))
            document['nodes'][0][key] = value
            with self.subTest(key=key, value=value):
                self.assertIn(self.binding_code(reseal(document), self.scene), ('BINDING_FACTS', 'BINDING_SHAPE'))
        for key in mesh_binding.ITEM - {'node'}:
            document = self.forged(*cube(-1, 1))
            del document['nodes'][0][key]
            with self.subTest(missing=key):
                self.assertEqual(self.binding_code(reseal(document), self.scene), 'BINDING_SHAPE')

    def test_mesh_records_that_are_not_closed_outward_solids_are_never_bound(self):
        vertices, triangles = cube(-1, 1)
        inside_out = record_of(vertices, [t[::-1] for t in triangles])
        self.refuses(lambda: mesh_binding.bind(self.scene, {'star': inside_out}), 'BINDING_MESH_NOT_A_CLOSED_SOLID')
        two = record_of(vertices + cube(5, 6)[0], triangles + [[i + 8 for i in t] for t in cube(5, 6)[1]])
        self.refuses(lambda: mesh_binding.bind(self.scene, {'star': two}), 'BINDING_MESH_NOT_A_CLOSED_SOLID')
        flat = record_of([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]], [[0, 1, 2], [1, 3, 2]])
        self.refuses(lambda: mesh_binding.bind(self.scene, {'star': flat}), 'BINDING_MESH_DEGENERATE')

    def test_a_placeholder_cannot_be_bound_to_a_mesh_thinner_than_the_rounding_grid(self):
        thin_vertices, thin_triangles = box_mesh(1.0, 1.0, 1e-5)
        thin = record_of(thin_vertices, thin_triangles)
        tiny_box = scene_with({'star': [0.001, 0.001, 0.001]})
        try:
            document = mesh_binding.bind(tiny_box, {'star': thin})
        except mesh_binding.BindingRejected:
            return
        # If it is accepted, the accepted arrays must genuinely be a contained, non-collapsed solid.
        item = document['nodes'][0]
        self.assertGreater(item['volume_m3'], 0)
        self.assertTrue(all(h <= 0.0005 + HALF_TOLERANCE for h in item['half_m']))
        self.assertGreater(min(item['half_m']), 0)

    def test_random_fit_always_contains_and_touches_the_placeholder(self):
        rng = random.Random(SEED)
        source = star()
        for case in range(40):
            dims = [round(rng.uniform(0.05, 40.0), 3) for _ in range(3)]
            scene = scene_with({'star': dims})
            theta = rng.uniform(0, 2 * math.pi)
            c, s = math.cos(theta), math.sin(theta)
            rotated = [(c * x - s * y, s * x + c * y, z) for x, y, z in source['positions']]
            record = mesh_convert.canonical_mesh([(x, z, -y) for x, y, z in rotated], source['indices'], source_sha256='0' * 64)
            with self.subTest(case=case, dims=dims):
                document = mesh_binding.bind(scene, {'star': record})
                item = document['nodes'][0]
                for axis in range(3):
                    limit = dims[axis] / 2
                    self.assertLessEqual(max(abs(v[axis]) for v in item['vertices']), limit + HALF_TOLERANCE)
                self.assertTrue(any(abs(h - d / 2) <= 1e-5 for h, d in zip(item['half_m'], dims)))
                self.assertGreater(item['volume_m3'], 0)


# ---------------------------------------------------------------------------- 1b. budgets, instances, size limits

class Budgets(Refuses):
    @staticmethod
    def budget_scene(planes):
        def add(scene):
            ground = next(n for n in scene['nodes'] if n['id'] == 'ground')
            for k in range(planes):
                scene['nodes'].append({**copy.deepcopy(ground), 'id': 'filler_%d' % k})
        return scene_with(base=CONFORMANCE.read_bytes(), mutate=add)

    def test_plan_triangle_limit_is_exact_for_an_instanced_prototype(self):
        plain = compile_scene(self.budget_scene(0))['estimate']['triangles']
        self.assertEqual(plain, 3462)
        users = mesh_binding._users(compile_scene(self.budget_scene(0)))['tile']
        self.assertEqual(users, 10)
        triangles = 9664
        fillers = (mesh_binding.PLAN_TRIANGLES - plain - users * (triangles - 12)) // 2
        self.assertEqual(plain + 2 * fillers + users * (triangles - 12), mesh_binding.PLAN_TRIANGLES)
        at_limit, over = self.budget_scene(fillers), self.budget_scene(fillers + 1)
        record = big_record(triangles // 2)
        document = mesh_binding.bind(at_limit, {'tile': record})
        self.assertEqual(document['estimated_triangles'], mesh_binding.PLAN_TRIANGLES)
        mesh_binding.check(at_limit, document)
        self.refuses(lambda: mesh_binding.bind(over, {'tile': record}), 'BINDING_TRIANGLE_BUDGET')
        forged = retarget(document, over)
        forged['estimated_triangles'] = mesh_binding.PLAN_TRIANGLES + 2
        self.assertEqual(self.binding_code(reseal(forged), over), 'BINDING_TRIANGLE_BUDGET')

    def test_under_counting_the_instances_is_refused(self):
        scene = CONFORMANCE.read_bytes()
        vertices, triangles = bipyramid(7500, radius=0.45, height=0.05)          # 15000 triangles, exactly the tile's box
        self.refuses(lambda: mesh_binding.bind(scene, {'tile': big_record(7500)}), 'BINDING_TRIANGLE_BUDGET')
        plan = compile_scene(scene)
        honest_if_alone = plan['estimate']['triangles'] + (len(triangles) - 12)       # counts the prototype once
        self.assertLessEqual(honest_if_alone, mesh_binding.PLAN_TRIANGLES)
        facts = mesh_binding._facts(vertices, triangles)
        forged = {'schema': mesh_binding.SCHEMA, 'plan_sha256': plan['plan_sha256'], 'scene_sha256': sha(scene),
                  'nodes': [{'node': 'tile', 'mesh_sha256': 'b' * 64, 'vertices': vertices, 'triangles': triangles, **facts}],
                  'estimated_triangles': honest_if_alone, 'execution_authorized': False, 'commercial_approved': False}
        self.assertEqual(self.binding_code(reseal(forged), scene), 'BINDING_TRIANGLE_BUDGET')

    def test_expectations_count_every_instance_of_a_bound_prototype(self):
        scene = CONFORMANCE.read_bytes()
        plan = compile_scene(scene)
        document = mesh_binding.bind(scene, {'tile': star()})
        bound, estimate = mesh_binding.check(scene, document)
        expected = verify.expectations(plan, bound)
        owners = [n for n in expected['nodes'].values() if n.get('mesh_owner') == 'tile']
        self.assertEqual((len(owners), {n['triangles'] for n in owners}), (10, {40}))
        self.assertEqual(expected['bound_extra_triangles'], 10 * 28)
        self.assertEqual(estimate, plan['estimate']['triangles'] + expected['bound_extra_triangles'])
        self.assertEqual(expected['triangles'], verify.expectations(plan, None)['triangles'] + expected['bound_extra_triangles'])
        self.assertLessEqual(expected['triangles'], estimate)

    def test_binding_count_limit(self):
        def extra(scene):
            scene['nodes'].append({**copy.deepcopy(next(n for n in scene['nodes'] if n['id'] == 'pedestal')), 'id': 'fifth'})
        scene = scene_with(mutate=extra)
        names = ['pedestal', 'star', 'star_left', 'star_right']
        self.assertEqual(len(mesh_binding.bind(scene, {n: star() for n in names})['nodes']), mesh_binding.MAX_BINDINGS)
        self.refuses(lambda: mesh_binding.bind(scene, {**{n: star() for n in names}, 'fifth': star()}), 'BINDING_COUNT')
        self.refuses(lambda: mesh_binding.bind(scene, {}), 'BINDING_COUNT')
        self.refuses(lambda: mesh_binding.bind(scene, [('star', star())]), 'BINDING_COUNT')
        five = forge(scene, {n: box_mesh(1, 1, 1) for n in names + ['fifth']})
        self.assertEqual(self.binding_code(five, scene), 'BINDING_SHAPE')
        empty = binding()
        empty['nodes'] = []
        self.assertEqual(self.binding_code(reseal(empty)), 'BINDING_SHAPE')

    def test_document_byte_limit_is_exact(self):
        limit = mesh_binding.MAX_BYTES
        base = binding()
        row = [0, 0, 0]

        def sized(rows, last=None):
            document = copy.deepcopy(base)
            document['nodes'][0]['vertices'] = [row] * rows + ([last] if last else [])
            return document

        start = len(canonical(sized(1)))                              # every further [0,0,0] row adds exactly 8 bytes
        rows = (limit - start - 8) // 8 + 1
        remaining = limit - (start + 8 * (rows - 1))
        self.assertTrue(8 <= remaining <= 15, remaining)
        digits = remaining - 7                                        # the last row ",[<digits>,1,1]" adds 7 + digits bytes
        last = [10 ** (digits - 1), 1, 1]
        candidate = sized(rows, last)
        self.assertEqual(len(canonical(candidate)), limit)
        self.assertNotEqual(self.binding_code(candidate), 'BINDING_SIZE')            # at the limit: it is the digest that fails
        over = sized(rows, [10 * last[0], 1, 1])
        self.assertEqual(len(canonical(over)), limit + 1)
        self.assertEqual(self.binding_code(over), 'BINDING_SIZE')

    def test_oversize_estimated_triangles_field_alone_cannot_pass(self):
        document = binding()
        for value in (136 + 1, 135, 0, -1, 10 ** 12, None, '136', [136]):
            changed = copy.deepcopy(document)
            changed['estimated_triangles'] = value
            with self.subTest(value=value):
                self.assertEqual(self.binding_code(reseal(changed)), 'BINDING_TRIANGLE_BUDGET')


# ---------------------------------------------------------------------------- 2. binding integrity and loading

class BindingIntegrity(Refuses):
    def test_binding_is_refused_for_every_other_scene_even_when_semantically_equal(self):
        original = json.loads(scene_bytes())
        variants = {
            'other seed': lambda s: s.__setitem__('seed', s['seed'] + 1),
            'renamed material': lambda s: [n.__setitem__('material', 'showcase_cyan') for n in s['nodes'] if n['id'] == 'pedestal'],
            'extra light': None,
            'node renamed': lambda s: [n.__setitem__('id', 'star_renamed') for n in s['nodes'] if n['id'] == 'star'],
            'dims changed': lambda s: [n.__setitem__('dimensions_m', [2.1, 0.6, 2]) for n in s['nodes'] if n['id'] == 'star'],
        }
        for label, mutate in variants.items():
            if mutate is None:
                continue
            scene = copy.deepcopy(original)
            mutate(scene)
            with self.subTest(label=label):
                self.assertEqual(self.binding_code(binding(), canonical(scene)), 'BINDING_PLAN')
        reformatted = json.dumps(original, indent=1, sort_keys=True).encode()       # same scene, other bytes
        self.assertEqual(compile_scene(reformatted)['plan_sha256'], compile_scene(scene_bytes())['plan_sha256'])
        self.assertEqual(self.binding_code(binding(), reformatted), 'BINDING_PLAN')
        for other in (CONFORMANCE.read_bytes(), showcase()['base_scene_bytes'], (STUDIO / 'msl_v2' / 'fixtures' / 'orbit_reveal.json').read_bytes()):
            self.assertEqual(self.binding_code(binding(), other), 'BINDING_PLAN')
        for junk in (b'', b'{}', b'[]', b'not json', b'\xff\xfe'):
            self.assertEqual(self.binding_code(binding(), junk), 'BINDING_PLAN')

    def test_retargeted_arrays_must_still_fit_the_node_set_of_the_new_scene(self):
        def rename(scene):
            for n in scene['nodes']:
                if n['id'] == 'star':
                    n['id'] = 'star_renamed'

        def cylinder(scene):
            for n in scene['nodes']:
                if n['id'] == 'star':
                    n['op'] = 'cylinder.v1'

        def unrelated(scene):
            for n in scene['nodes']:
                if n['id'] == 'pedestal':
                    n['material'] = 'showcase_gold'
        expect = {'renamed node': (rename, 'BINDING_NODE'), 'now a cylinder': (cylinder, 'BINDING_NODE'),
                  'bigger box': (lambda s: [n.__setitem__('dimensions_m', [4, 1.2, 4]) for n in s['nodes'] if n['id'] == 'star'],
                                 'BINDING_FIT'),
                  'smaller box': (lambda s: [n.__setitem__('dimensions_m', [1.5, 0.6, 2]) for n in s['nodes'] if n['id'] == 'star'],
                                  'BINDING_FIT'),
                  'unrelated edit (control: arrays still fit)': (unrelated, None)}
        for label, (mutate, code) in expect.items():
            scene = scene_with(mutate=mutate)
            moved = retarget(binding(), scene)
            with self.subTest(label=label):
                if code is None:
                    mesh_binding.check(scene, moved)
                else:
                    self.assertEqual(self.binding_code(moved, scene), code)

    def test_items_cannot_be_reordered_duplicated_renamed_or_swapped(self):
        mutations = {
            'reversed': lambda d: d['nodes'].reverse(),
            'duplicated item': lambda d: d['nodes'].append(copy.deepcopy(d['nodes'][0])),
            'duplicated name': lambda d: d['nodes'][1].__setitem__('node', d['nodes'][0]['node']),
            'renamed to a plane': lambda d: d['nodes'][0].__setitem__('node', 'stage_floor'),
            'renamed to unknown': lambda d: d['nodes'][0].__setitem__('node', 'nope'),
            'renamed to non-string': lambda d: d['nodes'][0].__setitem__('node', 7),
            'renamed to list': lambda d: d['nodes'][0].__setitem__('node', ['star']),
            'renamed to None': lambda d: d['nodes'][0].__setitem__('node', None),
            'unsorted names': lambda d: d['nodes'].insert(0, d['nodes'].pop(1)),
        }
        for label, mutate in mutations.items():
            document = binding()
            mutate(document)
            with self.subTest(label=label):
                self.assertIn(self.binding_code(reseal(document)), ('BINDING_NODE', 'BINDING_SHAPE'))
        swapped = binding()
        names = [item['node'] for item in swapped['nodes']]
        self.assertEqual(names, ['star', 'star_left', 'star_right'])
        swapped['nodes'][0]['node'], swapped['nodes'][1]['node'] = 'star_left', 'star'      # big arrays under the small box
        swapped['nodes'].sort(key=lambda item: item['node'])
        self.assertEqual(self.binding_code(reseal(swapped)), 'BINDING_FIT')
        pedestal = binding()
        pedestal['nodes'][0]['node'] = 'pedestal'               # the star arrays under the 1.6 x 1 x 0.4 pedestal
        pedestal['nodes'].sort(key=lambda item: item['node'])
        self.assertEqual(self.binding_code(reseal(pedestal)), 'BINDING_FIT')

    def test_every_authority_flag_and_extra_key_is_refused(self):
        for flag in ('execution_authorized', 'commercial_approved'):
            for value in (True, 1, 'false', 'False', None, 0, [], {}, 1.0):
                document = binding()
                document[flag] = value
                with self.subTest(flag=flag, value=value):
                    self.assertEqual(self.binding_code(reseal(document)), 'BINDING_AUTHORITY')
            document = binding()
            del document[flag]
            self.assertEqual(self.binding_code(reseal(document)), 'BINDING_SHAPE')
        for key in ('approved', 'dispatch_authorized', 'execution_authorised', 'gate5_accepted', 'native_import', 'approval'):
            document = binding()
            document[key] = True
            self.assertEqual(self.binding_code(reseal(document)), 'BINDING_SHAPE')
            item = binding()
            item['nodes'][0][key] = True
            self.assertEqual(self.binding_code(reseal(item)), 'BINDING_SHAPE')
        self.assertEqual(self.binding_code([binding()]), 'BINDING_SHAPE')
        self.assertEqual(self.binding_code(None), 'BINDING_SHAPE')
        self.assertEqual(self.binding_code(json.dumps(binding())), 'BINDING_SHAPE')

    def test_unsealed_edits_of_any_field_fail_the_digest(self):
        rng = random.Random(SEED + 1)
        document = binding()
        for item in document['nodes']:
            item['mesh_sha256'] = '%064x' % rng.getrandbits(256)
        document = reseal(document)
        mesh_binding.check(scene_bytes(), document)
        edits = 0
        for index, item in enumerate(document['nodes']):
            for key in ('mesh_sha256', 'triangle_count', 'volume_m3', 'genus', 'half_m'):
                changed = copy.deepcopy(document)
                value = changed['nodes'][index][key]
                changed['nodes'][index][key] = [value[0] + 1e-3] + value[1:] if key == 'half_m' else (
                    '0' * 64 if key == 'mesh_sha256' else value + 1)
                with self.subTest(item=index, key=key):
                    self.assertEqual(self.binding_code(changed), 'BINDING_DIGEST')
                edits += 1
        self.assertEqual(edits, 15)
        for key in ('plan_sha256', 'scene_sha256'):
            changed = copy.deepcopy(document)
            changed[key] = '0' * 64
            self.assertEqual(self.binding_code(changed), 'BINDING_DIGEST')

    def test_json_round_trips_preserve_the_digest_and_acceptance(self):
        document = binding()
        for encoded in (json.dumps(document), json.dumps(document, indent=2, sort_keys=True), json.dumps(document, separators=(',', ':')),
                        json.dumps(document, ensure_ascii=False)):
            loaded = mesh_binding.load(encoded.encode())
            self.assertEqual(loaded, document)
            self.assertEqual(digest({k: v for k, v in loaded.items() if k != 'binding_sha256'}), document['binding_sha256'])
            mesh_binding.check(scene_bytes(), loaded)
        self.assertEqual(mesh_binding.load(canonical(document)), document)
        self.assertEqual(json.loads((RUN / 'mesh_binding.json').read_text()), document)
        # Rebuilding from a JSON round-tripped mesh gives the identical binding.
        again = mesh_binding.bind(scene_bytes(), {n: json.loads(json.dumps(star())) for n in ('star', 'star_left', 'star_right')})
        self.assertEqual(again, document)
        self.assertEqual(mesh_binding.bind(scene_bytes(), {n: star() for n in ('star_right', 'star', 'star_left')}), document)

    def test_load_rejects_every_malformed_document_with_the_stable_code(self):
        good = canonical(binding())
        bad = {
            'empty': b'', 'whitespace': b'  \n', 'text not bytes': good.decode(), 'bytearray': bytearray(good), 'none': None,
            'duplicate top key': b'{"schema":"a","schema":"b"}', 'duplicate nested key': b'{"nodes":[{"x":1,"x":2}]}',
            'duplicate with equal value': b'{"a":1,"a":1}', 'nan': b'[NaN]', 'infinity': b'[Infinity]', '-infinity': b'{"a":-Infinity}',
            'invalid utf8': b'\xff', 'truncated utf8': b'["\xe2\x82"]', 'bom': b'\xef\xbb\xbf{}', 'lone surrogate': b'["\xed\xa0\x80"]',
            'trailing garbage': good + b' x', 'two documents': good + good, 'truncated': good[:-1], 'single quotes': b"{'a': 1}",
            'oversize': b' ' * mesh_binding.MAX_BYTES + b'{}', 'deep nesting': b'[' * 200000 + b']' * 200000,
            'comments': b'{} // x', 'trailing comma': b'[1,]',
        }
        for label, raw in bad.items():
            with self.subTest(label=label):
                self.refuses(lambda: mesh_binding.load(raw))
        exact = b' ' * (mesh_binding.MAX_BYTES - 2) + b'{}'
        self.assertEqual(len(exact), mesh_binding.MAX_BYTES)
        self.assertEqual(mesh_binding.load(exact), {})

    def test_loaded_adversarial_json_never_passes_the_check(self):
        document = binding()
        encoded = json.dumps(document)
        for label, text in {
            'huge exponent': encoded.replace('0.262865', '1e308', 1), 'small exponent': encoded.replace('0.262865', '1e-400', 1),
            'negative exponent': encoded.replace('0.262865', '-1E+2', 1), 'string number': encoded.replace('0.262865', '"0.2"', 1),
            'null number': encoded.replace('0.262865', 'null', 1), 'nested list number': encoded.replace('0.262865', '[[0.2]]', 1),
        }.items():
            if text == encoded:
                continue
            with self.subTest(label=label):
                loaded = mesh_binding.load(text.encode())
                self.refuses(lambda: mesh_binding.check(scene_bytes(), loaded))

    def test_binding_authority_is_never_granted_by_a_valid_binding(self):
        document = binding()
        self.assertIs(document['execution_authorized'], False)
        self.assertIs(document['commercial_approved'], False)
        text = json.dumps(document)
        for forbidden in ('"execution_authorized": true', '"commercial_approved": true'):
            self.assertNotIn(forbidden, text)
        committed = json.loads((RUN / 'worker_receipt.json').read_text())
        self.assertEqual((committed['gate5_accepted'], committed['gate6_accepted'], committed['independent_approvals'],
                          committed['commercial_release']), (False, False, '0/12', 'NO_GO'))


# ---------------------------------------------------------------------------- 3. qualification

class Qualification(Refuses):
    def setUp(self):
        self.ws = Workspace('megacity_district.v1')
        self.addCleanup(self.ws.close)
        self.library = self.ws.library
        self.asset = self.library.add_recipe('model', star(), tags=['star'], dependencies=[], curator_authorized=True)['asset_id']
        self.nodes = {'star': self.asset}

    def bind(self, value, library=None, name='star'):
        return mesh_binding.bind_assets(library or self.library, scene_bytes(), {name: value})

    def external(self, library=None, convert=True, payload=None):
        library = library or self.library
        asset = library.add('model', payload or mesh_convert.to_mesh_only_glb(star()), source='external file', license_id='CC0-1.0',
                            license_evidence=b'claim only', tags=[], dependencies=[])['asset_id']
        if convert:
            library.convert_model(asset, curator_authorized=True)
        return asset

    def test_the_curated_recipe_binds_and_reports_its_qualification(self):
        bound = self.bind(self.asset)
        self.assertEqual(self.library.status(self.asset), 'OFFLINE_RECIPE_QUALIFIED')
        self.assertEqual(bound['binding']['nodes'][0]['mesh_sha256'], star()['mesh_sha256'])
        self.assertEqual(bound['asset_ids'], {'star': self.asset})
        self.assertEqual((bound['binding']['execution_authorized'], bound['binding']['commercial_approved']), (False, False))

    def test_external_model_bytes_are_never_bindable_with_or_without_a_conversion_receipt(self):
        for convert in (False, True):
            library_tmp = tempfile.TemporaryDirectory()
            self.addCleanup(library_tmp.cleanup)
            library = AssetLibrary(Path(library_tmp.name) / 'x.db', 'tenant_x')
            self.addCleanup(library.close)
            asset = self.external(library, convert=convert)
            self.assertEqual(library.status(asset), 'QUARANTINED')
            with self.subTest(convert=convert):
                self.assertEqual(self.refuses(lambda: self.bind(asset, library)).code, 'BINDING_ASSET_NOT_QUALIFIED')
        # The same geometry as canonical JSON bytes (not a typed recipe) is quarantined too.
        asset = self.library.add('model', canonical(star()), source='json bytes', license_id='CC0-1.0', license_evidence=b'claim',
                                 tags=[], dependencies=[])['asset_id']
        self.assertEqual(self.library.status(asset), 'QUARANTINED')
        self.assertEqual(self.refuses(lambda: self.bind(asset)).code, 'BINDING_ASSET_NOT_QUALIFIED')
        self.refuses(lambda: self.library.add('model', canonical(star()), source='s', license_id=LICENSE, license_evidence=b'x', tags=[],
                                              dependencies=[], synthetic=True), error=ValueError)

    def test_non_mesh_assets_and_unknown_ids_are_refused(self):
        material = next(iter(self.ws.materials.values()))
        refused = {'legacy material': material, 'generator recipe': self.ws.generator, 'unknown valid id': 'f' * 64, 'upper-case id': 'F' * 64,
                   'short id': 'abc', 'empty id': '', 'None': None, 'int': 5, 'bytes': b'x' * 64, 'path-like': '../' * 20}
        for label, value in refused.items():
            with self.subTest(label=label):
                self.assertEqual(self.refuses(lambda: self.bind(value)).code, 'BINDING_ASSET_NOT_QUALIFIED')
        self.assertEqual(self.library.resolve_recipe(self.asset, kind='model')['mesh_sha256'], star()['mesh_sha256'])
        for kind in ('generator', 'material', 'texture', ''):
            self.refuses(lambda: self.library.resolve_recipe(self.asset, kind=kind), error=ValueError)

    def test_recipe_of_another_tenant_on_the_same_database_file_is_refused(self):
        other = AssetLibrary(Path(self.ws.tmp.name) / 'library.db', 'tenant_b')
        self.addCleanup(other.close)
        foreign = other.add_recipe('model', star(), tags=['star'], dependencies=[], curator_authorized=True)['asset_id']
        self.assertNotEqual(foreign, self.asset)                       # ids are tenant-scoped
        self.assertEqual(self.refuses(lambda: self.bind(foreign)).code, 'BINDING_ASSET_NOT_QUALIFIED')
        self.assertEqual(self.refuses(lambda: self.bind(self.asset, other)).code, 'BINDING_ASSET_NOT_QUALIFIED')
        self.assertEqual(self.bind(foreign, other)['binding']['nodes'][0]['mesh_sha256'], star()['mesh_sha256'])
        # Revoking in one tenant never revokes or un-revokes the other.
        other.revoke(foreign, reason='withdrawn', curator_authorized=True)
        self.refuses(lambda: self.bind(foreign, other))
        self.assertEqual(self.bind(self.asset)['binding']['nodes'][0]['mesh_sha256'], star()['mesh_sha256'])

    def test_revocation_by_any_handle_closes_the_recipe_and_its_dependents(self):
        dependency = next(iter(self.ws.materials.values()))
        dependent = self.library.add_recipe('model', star(), tags=['dep'], dependencies=[dependency], curator_authorized=True)['asset_id']
        self.assertEqual(self.bind(dependent)['binding']['nodes'][0]['mesh_sha256'], star()['mesh_sha256'])
        second = AssetLibrary(Path(self.ws.tmp.name) / 'library.db', 'tenant_a')
        self.addCleanup(second.close)
        second.revoke(dependency, reason='withdrawn', curator_authorized=True)       # another handle revokes the dependency
        self.assertEqual(self.refuses(lambda: self.bind(dependent)).code, 'BINDING_ASSET_NOT_QUALIFIED')
        self.bind(self.asset)                                                           # the unrelated recipe is unaffected
        second.revoke(self.asset, reason='withdrawn', curator_authorized=True)
        self.assertEqual(self.refuses(lambda: self.bind(self.asset)).code, 'BINDING_ASSET_NOT_QUALIFIED')

    def test_a_typed_mesh_recipe_must_be_a_valid_canonical_mesh(self):
        record = star()
        broken = {
            'triangle count': {**record, 'triangle_count': 41}, 'vertex count': {**record, 'vertex_count': 21},
            'moved vertex': {**record, 'positions': [[p[0] + 1e-3] + p[1:] if k == 3 else p for k, p in enumerate(record['positions'])]},
            'wrong schema': {**record, 'schema': 'musitu.studio.canonical-mesh.v2'}, 'wrong converter': {**record, 'converter': 'x'},
            'authorized': {**record, 'execution_authorized': True}, 'commercial': {**record, 'commercial_approved': True},
            'native import enabled': {**record, 'native_import': 'ENABLED'}, 'extra key': {**record, 'extra': 1},
            'status': {**record, 'status': 'APPROVED'}, 'mesh identity': {**record, 'mesh_sha256': '0' * 64},
            'index out of range': {**record, 'indices': record['indices'][:-1] + [22]},
            'reordered triangles': {**record, 'indices': record['indices'][3:] + record['indices'][:3]},
            'rounding not float32': {**record, 'positions': [[p[0] + 1e-12] + p[1:] if k == 0 else p for k, p in enumerate(record['positions'])]},
            'ints for floats': {**record, 'positions': [[int(x) for x in p] for p in record['positions']]},
            'missing positions': {k: v for k, v in record.items() if k != 'positions'},
            'not a dict': [record], 'not a mesh at all': {'op': 'probe.v1'}, 'generator recipe': {'op': 'megacity_district.v1'},
        }
        for label, data in broken.items():
            with self.subTest(label=label):
                self.refuses(lambda: self.library.add_recipe('model', data, tags=[], dependencies=[], curator_authorized=True),
                             error=ValueError)
        self.assertEqual(len(self.library.asset_ids()), len(self.ws.materials) + 2)

    def test_recipe_size_limit_and_curator_role_are_enforced(self):
        vertices, triangles = bipyramid(2000)                          # a valid canonical mesh, about 135 KiB of JSON
        large = record_of(vertices, triangles)
        self.assertGreater(len(canonical(large)), 65536)
        self.refuses(lambda: self.library.add_recipe('model', large, tags=[], dependencies=[], curator_authorized=True), error=ValueError)
        for flag in (False, None, 1, 'yes', 'True', [True]):
            with self.subTest(flag=flag):
                self.refuses(lambda: self.library.add_recipe('model', star(), tags=[], dependencies=[], curator_authorized=flag),
                             error=ValueError)
        self.refuses(lambda: self.library.add_recipe('model', star(), tags=[], dependencies=['0' * 64], curator_authorized=True),
                     error=ValueError)

    def test_a_valid_recipe_that_is_not_a_closed_solid_registers_but_can_never_be_bound(self):
        open_box = record_of(*box_mesh(1, 1, 1)[:1], box_mesh(1, 1, 1)[1][:-1])
        asset = self.library.add_recipe('model', open_box, tags=['open'], dependencies=[], curator_authorized=True)['asset_id']
        self.assertEqual(self.library.status(asset), 'OFFLINE_RECIPE_QUALIFIED')
        self.assertEqual(self.refuses(lambda: self.bind(asset)).code, 'BINDING_MESH_NOT_A_CLOSED_SOLID')

    def test_pipeline_draft_enforces_the_same_qualification(self):
        # Library-level counterpart of the pipeline refusals: bind_assets is the only qualification gate draft() uses.
        for bad in (None, {}, [], 'star', 5, {'star': None}, {'nope': self.asset}, {'stage_floor': self.asset}):
            with self.subTest(bad=repr(bad)):
                self.refuses(lambda: mesh_binding.bind_assets(self.library, scene_bytes(), bad))

    def test_integer_and_bool_keys_and_values_are_not_node_names_or_assets(self):
        self.refuses(lambda: mesh_binding.bind_assets(self.library, scene_bytes(), {1: self.asset}), 'BINDING_NODE')
        self.refuses(lambda: mesh_binding.bind_assets(self.library, scene_bytes(), {True: self.asset}), 'BINDING_NODE')
        self.refuses(lambda: mesh_binding.bind_assets(self.library, scene_bytes(), {'star': True}), 'BINDING_ASSET_NOT_QUALIFIED')


# ---------------------------------------------------------------------------- 4. native verification

def read_json(path):
    return json.loads(Path(path).read_text())


def write_json(path, value):
    Path(path).write_text(json.dumps(value))


def glb_parts(raw):
    size, _ = struct.unpack_from('<II', raw, 12)
    return json.loads(raw[20:20 + size]), raw[20 + size:]


def glb_pack(document, tail):
    text = json.dumps(document, separators=(',', ':')).encode()
    text += b' ' * (-len(text) % 4)
    return (struct.pack('<4sII', b'glTF', 2, 20 + len(text) + len(tail)) + struct.pack('<II', len(text), 0x4E4F534A) + text + tail)


class RunCase(Refuses):
    @classmethod
    def setUpClass(cls):
        cls.profile = worker.load_profile()
        cls.committed_receipt = read_json(RUN / 'worker_receipt.json')

    def fresh(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        run = Path(tmp.name) / 'run'
        shutil.copytree(RUN, run)
        return run

    @staticmethod
    def redigest(run):
        """Refresh the evidence's file digests (and the reopen's blend binding), as a forger of artifacts would."""
        files = {}
        for name in verify.EXPECTED_FILES:
            data = (run / 'artifacts' / name).read_bytes()
            files[name] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        evidence = read_json(run / 'evidence.json')
        evidence['files'] = files
        write_json(run / 'evidence.json', evidence)
        reopen = read_json(run / 'reopen.json')
        reopen['blend_sha256'] = files['scene.blend']['sha256']
        write_json(run / 'reopen.json', reopen)

    def verdict(self, run, bound='true', scene=None):
        try:
            verify.verify_run(run, scene_bytes() if scene is None else scene, self.profile, binding=binding() if bound == 'true' else bound)
        except verify.NativeMismatch as mismatch:
            return mismatch.code
        except BaseException as other:
            self.fail('verify_run raised %s instead of NativeMismatch' % type(other).__name__)
        return 'PASS'

    def edit(self, name, mutate):
        run = self.fresh()
        data = read_json(run / name)
        mutate(data)
        write_json(run / name, data)
        return self.verdict(run)


class VerificationBinding(RunCase):
    def test_the_committed_run_verifies_from_a_copy_and_matches_its_receipt(self):
        run = self.fresh()
        self.assertEqual(self.verdict(run), 'PASS')
        result = verify.verify_run(run, scene_bytes(), self.profile, binding=binding())
        self.assertEqual(result, self.committed_receipt['verification'])
        self.assertEqual(self.committed_receipt['mesh_binding_sha256'], binding()['binding_sha256'])

    def test_no_binding_and_other_bindings_never_verify_the_run(self):
        run = self.fresh()
        self.assertEqual(self.verdict(run, None), 'EVIDENCE_MESH_BINDING')
        only_star = mesh_binding.bind(scene_bytes(), {'star': star()})
        self.assertEqual(self.verdict(run, only_star), 'EVIDENCE_MESH_BINDING')
        vertices, triangles = bipyramid(20)
        other_mesh = mesh_binding.bind(scene_bytes(), {n: record_of(vertices, triangles) for n in ('star', 'star_left', 'star_right')})
        self.assertEqual(self.verdict(run, other_mesh), 'EVIDENCE_MESH_BINDING')
        for wrong in (binding() | {'binding_sha256': '0' * 64}, {}, [], 'x', 5, False):
            self.assertEqual(self.verdict(run, wrong), 'MESH_BINDING_INVALID')
        forged = binding()
        forged['nodes'][0]['vertices'][0][0] += 0.25
        self.assertEqual(self.verdict(run, forged), 'MESH_BINDING_INVALID')
        self.assertEqual(self.verdict(run, reseal(forged)), 'EVIDENCE_MESH_BINDING')      # resealed: valid, but not what ran
        other_scene = mesh_binding.bind(CONFORMANCE.read_bytes(), {'tile': star()})
        self.assertEqual(self.verdict(run, other_scene), 'MESH_BINDING_INVALID')

    def test_evidence_that_drops_or_changes_its_binding_claim_is_refused(self):
        self.assertEqual(self.edit('evidence.json', lambda e: e.pop('mesh_binding_sha256')), 'EVIDENCE_MESH_BINDING')
        for value in ('0' * 64, None, '', binding()['binding_sha256'].upper(), [binding()['binding_sha256']], 1):
            self.assertEqual(self.edit('evidence.json', lambda e: e.__setitem__('mesh_binding_sha256', value)), 'EVIDENCE_MESH_BINDING')

    def test_evidence_claiming_other_triangle_counts_is_refused(self):
        self.assertEqual(self.edit('evidence.json', lambda e: e['measured'].__setitem__('evaluated_triangles', 72)), 'EVIDENCE_TRIANGLES')
        self.assertEqual(self.edit('evidence.json', lambda e: e['measured'].__setitem__('evaluated_triangles', 124)), 'EVIDENCE_TRIANGLES')
        self.assertEqual(self.edit('evidence.json', lambda e: e['measured'].__setitem__('evaluated_triangles', 137)), 'EVIDENCE_TRIANGLES')
        self.assertEqual(self.edit('evidence.json', lambda e: e['measured']['triangles_by_id'].__setitem__('star', 12)),
                         'EVIDENCE_TRIANGLES_BY_ID')
        self.assertEqual(self.edit('evidence.json', lambda e: e['measured']['triangles_by_id'].pop('star_left')),
                         'EVIDENCE_TRIANGLES_BY_ID')
        self.assertEqual(self.edit('evidence.json', lambda e: e['estimate'].__setitem__('triangles', 136)), 'EVIDENCE_ESTIMATE')
        self.assertEqual(self.edit('evidence.json', lambda e: e['measured'].__setitem__('unique_mesh_datablocks', 5)),
                         'EVIDENCE_UNIQUE_MESHES')
        self.assertEqual(self.edit('evidence.json', lambda e: e['measured'].__setitem__('mesh_objects', 7)), 'EVIDENCE_MESH_OBJECTS')
        self.assertEqual(self.edit('evidence.json', lambda e: e.__setitem__('result', 'FAIL')), 'EVIDENCE_RESULT')

    def test_reopen_records_claiming_other_triangles_bounds_or_sharing_are_refused(self):
        def star_object(data):
            return next(o for o in data['objects'] if o['msl_id'] == 'star')

        self.assertEqual(self.edit('reopen.json', lambda r: star_object(r)['mesh'].__setitem__('triangles', 12)), 'REOPEN_TRIANGLES')
        self.assertEqual(self.edit('reopen.json', lambda r: star_object(r)['mesh'].__setitem__('triangles', 41)), 'REOPEN_TRIANGLES')
        self.assertEqual(self.edit('reopen.json', lambda r: star_object(r)['mesh'].__setitem__('bounds_max', [2, 1, 1])), 'REOPEN_DIMENSIONS')
        self.assertEqual(self.edit('reopen.json', lambda r: star_object(r)['mesh'].__setitem__('bounds_min', [-0.5, -0.1, -0.5])),
                         'REOPEN_DIMENSIONS')
        self.assertEqual(self.edit('reopen.json', lambda r: star_object(r)['mesh'].__setitem__('bounds_max', [1.001, 0.262865, 0.951056])),
                         'REOPEN_DIMENSIONS')
        self.assertEqual(self.edit('reopen.json', lambda r: star_object(r)['mesh'].__setitem__('users', 2)), 'REOPEN_LINKED_MESH_USERS')
        self.assertEqual(self.edit('reopen.json', lambda r: r['counts'].__setitem__('meshes', 5)), 'REOPEN_COUNTS')

        def share_data(reopen):
            for obj in reopen['objects']:
                if obj['msl_id'] in ('star_left', 'star_right'):
                    obj['data'] = 'star'
        self.assertEqual(self.edit('reopen.json', share_data), 'REOPEN_MESH_SHARING')

        def share_everything(reopen):                   # claims linked meshes with consistent counts and users
            share_data(reopen)
            for obj in reopen['objects']:
                if obj['msl_id'] in ('star', 'star_left', 'star_right'):
                    obj['mesh']['users'] = 3
            reopen['counts']['meshes'] = 4
        self.assertIn(self.edit('reopen.json', share_everything), ('REOPEN_COUNTS', 'REOPEN_MESH_SHARING', 'REOPEN_LINKED_MESH_USERS'))
        self.assertEqual(self.edit('reopen.json', lambda r: r.__setitem__('blend_sha256', '0' * 64)), 'REOPEN_FILE_BINDING')
        self.assertEqual(self.edit('reopen.json', lambda r: r['objects'].pop()), 'REOPEN_OBJECT_COUNT')
        self.assertEqual(self.edit('reopen.json', lambda r: star_object(r).__setitem__('modifiers', 1)), 'REOPEN_OBJECT_FLAGS')

    def test_numeric_tolerance_is_tight_and_not_a_loophole(self):
        def nudge(delta):
            def mutate(reopen):
                star_obj = next(o for o in reopen['objects'] if o['msl_id'] == 'star')
                star_obj['mesh']['bounds_max'] = [star_obj['mesh']['bounds_max'][0] + delta] + star_obj['mesh']['bounds_max'][1:]
            return mutate
        self.assertEqual(self.edit('reopen.json', nudge(1e-5)), 'PASS')
        for delta in (5e-4, -5e-4, 1e-2, -1e-2, 0.5):
            self.assertEqual(self.edit('reopen.json', nudge(delta)), 'REOPEN_DIMENSIONS')

    def test_a_glb_swapped_for_another_runs_glb_is_refused_twice(self):
        run = self.fresh()
        (run / 'artifacts' / 'scene.glb').write_bytes((ORBIT / 'artifacts' / 'scene.glb').read_bytes())
        self.assertEqual(self.verdict(run), 'EVIDENCE_FILE_DIGESTS')
        self.redigest(run)                                # a forger who also refreshes the evidence digests still fails on content
        self.assertEqual(self.verdict(run), 'GLB_NODE_SET')
        for name in ('scene.blend', 'preview.png'):
            other = self.fresh()
            (other / 'artifacts' / name).write_bytes((ORBIT / 'artifacts' / name).read_bytes())
            self.assertEqual(self.verdict(other), 'EVIDENCE_FILE_DIGESTS')

    def test_tampered_glb_content_is_refused_even_with_refreshed_digests(self):
        document, tail = glb_parts((RUN / 'artifacts' / 'scene.glb').read_bytes())
        names = [n['name'] for n in document['nodes']]
        node = document['nodes'][names.index('star')]
        primitive = document['meshes'][node['mesh']]['primitives'][0]
        position = document['accessors'][primitive['attributes']['POSITION']]
        view = document['bufferViews'][position['bufferView']]
        binary = tail[8:]
        rows = [list(struct.unpack_from('<3f', binary, view['byteOffset'] + 12 * k)) for k in range(position['count'])]

        def verdict_of(doc, data):
            run = self.fresh()
            (run / 'artifacts' / 'scene.glb').write_bytes(glb_pack(doc, tail[:8] + bytes(data)))
            self.redigest(run)
            return self.verdict(run)

        tip = max(range(len(rows)), key=lambda k: rows[k][0])
        pushed = bytearray(binary)
        struct.pack_into('<f', pushed, view['byteOffset'] + 12 * tip, rows[tip][0] * 1.5)
        self.assertNotEqual(verdict_of(document, pushed), 'PASS')                                # vertex outside the box, stale min/max
        widened = copy.deepcopy(document)
        widened['accessors'][primitive['attributes']['POSITION']]['max'][0] = rows[tip][0] * 1.5
        self.assertEqual(verdict_of(widened, pushed), 'GLB_DIMENSIONS')                           # ... and with min/max updated too
        fewer = copy.deepcopy(document)
        fewer['accessors'][primitive['indices']]['count'] -= 3
        self.assertEqual(verdict_of(fewer, binary), 'GLB_TRIANGLES')
        renamed = copy.deepcopy(document)
        renamed['nodes'][names.index('star')]['name'] = 'star_x'
        self.assertEqual(verdict_of(renamed, binary), 'GLB_NODE_SET')
        cube_instead = copy.deepcopy(document)
        cube_instead['nodes'][names.index('star')]['mesh'] = document['nodes'][names.index('pedestal')]['mesh']
        self.assertEqual(verdict_of(cube_instead, binary), 'GLB_TRIANGLES')

    def test_the_run_directory_binding_file_is_not_trusted_by_the_verifier(self):
        """verify_run never reads ``mesh_binding.json``: only the binding argument and the evidence's claimed digest count."""
        other = mesh_binding.bind(scene_bytes(), {'star': star()})
        run = self.fresh()
        (run / 'mesh_binding.json').write_bytes(b'garbage that is not json')
        self.assertEqual(self.verdict(run), 'PASS')
        (run / 'mesh_binding.json').write_text(json.dumps(other))
        self.assertEqual(self.verdict(run), 'PASS')                             # the file says "other"; the argument decides
        self.assertEqual(self.verdict(run, other), 'EVIDENCE_MESH_BINDING')     # and a file that matches the argument does not help
        (run / 'mesh_binding.json').unlink()
        self.assertEqual(self.verdict(run), 'PASS')

    def test_artifact_set_and_files_are_exact(self):
        run = self.fresh()
        (run / 'artifacts' / 'extra.bin').write_bytes(b'x')
        self.assertEqual(self.verdict(run), 'ARTIFACT_SET')
        (run / 'artifacts' / 'extra.bin').unlink()
        (run / 'artifacts' / 'preview.png').unlink()
        self.assertEqual(self.verdict(run), 'ARTIFACT_SET')
        run = self.fresh()
        (run / 'artifacts' / 'scene.glb').unlink()
        (run / 'artifacts' / 'scene.glb').symlink_to(ORBIT / 'artifacts' / 'scene.glb')
        self.assertEqual(self.verdict(run), 'ARTIFACT_FILE')
        run = self.fresh()
        (run / 'evidence.json').write_text('{"a":')
        self.assertEqual(self.verdict(run), 'REPORT_JSON')
        run = self.fresh()
        (run / 'reopen.json').unlink()
        self.assertEqual(self.verdict(run), 'REPORT_FILE')

    def test_expectations_refuse_bound_nodes_that_are_not_box_placeholders(self):
        plan = compile_scene(scene_bytes())
        facts = {'triangles': 40, 'half': [1.0, 0.2, 0.9], 'volume': 0.7, 'genus': 0, 'mesh_sha256': '0' * 64}
        for name in ('stage_floor', 'stage_softbox', 'stage_camera', 'stage_key', 'nope', ''):
            with self.subTest(name=name):
                with self.assertRaises(verify.NativeMismatch) as caught:
                    verify.expectations(plan, {name: facts})
                self.assertEqual(caught.exception.code, 'MESH_BINDING_NODE')
        conformance = compile_scene(CONFORMANCE.read_bytes())
        for name in ('fence', 'floor_tiles', 'post', 'orb', 'halo', 'rig'):                 # grids, groups and non-box primitives
            with self.subTest(name=name):
                with self.assertRaises(verify.NativeMismatch):
                    verify.expectations(conformance, {name: facts})
        plain = verify.expectations(plan, None)
        self.assertEqual((plain['nodes']['star']['triangles'], plain['bound_extra_triangles']), (12, 0))
        self.assertEqual(verify.expectations(plan, {}), plain)

    def test_native_checks_reject_the_committed_artifacts_under_another_binding(self):
        plan = compile_scene(scene_bytes())
        run = RUN
        scene = scene_bytes()
        bound, _ = mesh_binding.check(scene, binding())
        evidence = read_json(run / 'evidence.json')
        reopen = read_json(run / 'reopen.json')
        glb = (run / 'artifacts' / 'scene.glb').read_bytes()
        blend_sha = hashlib.sha256((run / 'artifacts' / 'scene.blend').read_bytes()).hexdigest()
        input_sha = sha(scene)
        verify.check_evidence(plan, input_sha, evidence, self.profile, bound, binding()['binding_sha256'])
        verify.check_reopen(plan, reopen, blend_sha, self.profile, bound)
        verify.check_glb(plan, glb, bound)
        only_star, _ = mesh_binding.check(scene, mesh_binding.bind(scene, {'star': star()}))
        vertices, triangles = bipyramid(20)
        other = mesh_binding.bind(scene, {n: record_of(vertices, triangles) for n in ('star', 'star_left', 'star_right')})
        other_bound, _ = mesh_binding.check(scene, other)
        for label, claim in (('none', None), ('only star', only_star), ('another mesh', other_bound)):
            with self.subTest(label=label):
                with self.assertRaises(verify.NativeMismatch):
                    verify.check_glb(plan, glb, claim)
                with self.assertRaises(verify.NativeMismatch):
                    verify.check_reopen(plan, reopen, blend_sha, self.profile, claim)
        with self.assertRaises(verify.NativeMismatch) as caught:        # a plain-plan check of bound evidence: the claim is not None
            verify.check_evidence(plan, input_sha, evidence, self.profile, None, None)
        self.assertEqual(caught.exception.code, 'EVIDENCE_MESH_BINDING')


# ---------------------------------------------------------------------------- 5. pipeline

def rechain(draft):
    """Make every digest of the trace consistent again, so that only a real disagreement can refuse the draft."""
    draft['asset_manifest_sha256'] = digest(draft['asset_manifest'])
    previous = None
    for stage in draft['trace']:
        if stage['stage'] == 'asset_qualification':
            stage['asset_manifest_sha256'] = draft['asset_manifest_sha256']
        stage['previous'] = previous
        stage.pop('stage_sha256', None)
        stage['stage_sha256'] = digest(stage)
        previous = stage['stage_sha256']
    return draft


def stage_of(draft, name):
    return next(s for s in draft['trace'] if s['stage'] == name)


class PipelineFixture(PipelineCase):
    """A bound and a plain draft of the showcase scene over a temporary tenant library. Holds helpers, no tests."""

    def setUp(self):
        super().setUp()
        self.show = showcase()
        self.library = self.ws.library
        self.asset = self.library.add_recipe('model', star(), tags=['star'], dependencies=[], curator_authorized=True)['asset_id']
        self.mesh_base = self.show['base_scene_bytes']
        self.proposal = canonical({'schema': 'musitu.studio.scene-proposal.v2', 'base_revision_digest': sha(self.mesh_base),
                                   'scene': json.loads(self.show['scene_bytes'])})
        self.nodes = {'star': self.asset, 'star_left': self.asset, 'star_right': self.asset}
        self.bound = self.make(self.nodes)
        self.plain = self.make(None)
        self.receipt = json.loads((RUN / 'worker_receipt.json').read_text())
        self.other_binding = mesh_binding.bind(self.show['scene_bytes'], {'star': star()})

    def make(self, mesh_assets, library=None):
        return pipeline.draft(library or self.library, self.proposal, base_scene=self.mesh_base, mix_job=self.job, mesh_assets=mesh_assets)

    def admit_with(self, draft, connector):
        return pipeline.admit(self.library, connector, draft, principal='owner', tenant='studio-tenant', studio_project='scene-project',
                              submission_key='flow-1', mix_job=self.job, demand=self.demand)

    def admit_keyed(self, draft, key):
        """Admission through the real connector with its own idempotency key (a key is single-use per plan)."""
        return pipeline.admit(self.library, self.connector, draft, principal='owner', tenant='studio-tenant', studio_project='scene-project',
                              submission_key=key, mix_job=Job('scene_planning', key, 300, 300), demand=self.demand)

    @staticmethod
    def spy():
        """A connector that records every call and returns a harmless planning record: it must not be reached."""
        connector = mock.Mock()
        connector.prepare_plan.return_value = {'state': 'PLANNED_NO_DISPATCH', 'model': 'none', 'tokens_held': 0, 'cost_held_microusd': 0}
        return connector

    def assert_closed(self, forged, label=''):
        """Refused by the draft check, by admission before the connector is touched, and before evidence is bound."""
        try:
            pipeline._checked(forged)
        except ValueError:
            pass
        except BaseException as other:
            self.fail('%s: _checked raised %s instead of ValueError' % (label, type(other).__name__))
        else:
            self.fail('%s: _checked accepted the draft' % label)
        connector = self.spy()
        with self.assertRaises(ValueError):
            self.admit_with(forged, connector)
        self.assertEqual(connector.method_calls, [], label + ': connector touched')
        with mock.patch.object(verify, 'verify_run', side_effect=AssertionError('verification started')) as verifier:
            with self.assertRaises(ValueError):
                pipeline.bind_native_evidence(forged, self.receipt, run_directory=RUN)
            verifier.assert_not_called()

    @staticmethod
    def follow(draft, document):
        draft['mesh_binding'] = document
        draft['asset_manifest']['mesh_binding_sha256'] = document['binding_sha256']
        stage_of(draft, 'mesh_binding')['binding_sha256'] = document['binding_sha256']


class PipelineAdversarial(PipelineFixture):
    def test_bound_draft_declares_its_binding_in_exactly_three_consistent_places(self):
        draft = self.bound
        digest_value = self.show['binding']['binding_sha256']
        self.assertEqual(draft['mesh_binding']['binding_sha256'], digest_value)
        self.assertEqual(draft['asset_manifest']['mesh_binding_sha256'], digest_value)
        self.assertEqual(stage_of(draft, 'mesh_binding')['binding_sha256'], digest_value)
        self.assertEqual([s['stage'] for s in draft['trace']].count('mesh_binding'), 1)
        self.assertEqual((draft['approval_required'], draft['execution_authorized'], draft['commercial_approved']), (True, False, False))
        self.assertNotIn('mesh_binding', self.plain)
        self.assertNotIn('mesh_binding_sha256', self.plain['asset_manifest'])
        pipeline._checked(draft)
        pipeline._checked(self.plain)

    def test_any_disagreement_between_the_three_declarations_is_refused(self):
        other = self.other_binding
        variants = {
            'binding removed from the draft': lambda d: d.pop('mesh_binding'),
            'binding set to None': lambda d: d.__setitem__('mesh_binding', None),
            'stage removed': lambda d: d.__setitem__('trace', [s for s in d['trace'] if s['stage'] != 'mesh_binding']),
            'manifest declaration removed': lambda d: d['asset_manifest'].pop('mesh_binding_sha256'),
            'manifest declares another binding': lambda d: d['asset_manifest'].__setitem__('mesh_binding_sha256', other['binding_sha256']),
            'manifest declares garbage': lambda d: d['asset_manifest'].__setitem__('mesh_binding_sha256', 'zz'),
            'stage declares another binding': lambda d: stage_of(d, 'mesh_binding').__setitem__('binding_sha256', other['binding_sha256']),
            'stage declares nothing': lambda d: stage_of(d, 'mesh_binding').pop('binding_sha256'),
            'second stage': lambda d: d['trace'].insert(-1, copy.deepcopy(stage_of(d, 'mesh_binding'))),
            'draft carries another binding': lambda d: d.__setitem__('mesh_binding', other),
            'draft carries another binding, manifest follows': lambda d: (
                d.__setitem__('mesh_binding', other), d['asset_manifest'].__setitem__('mesh_binding_sha256', other['binding_sha256'])),
            'draft carries another binding, stage follows': lambda d: (
                d.__setitem__('mesh_binding', other), stage_of(d, 'mesh_binding').__setitem__('binding_sha256', other['binding_sha256'])),
            'binding for another scene, all declarations follow': lambda d: self.follow(d, mesh_binding.bind(
                CONFORMANCE.read_bytes(), {'tile': star()})),
            'authority flag in an otherwise consistent binding': lambda d: self.follow(d, reseal({**d['mesh_binding'],
                                                                                                'execution_authorized': True})),
            'commercial flag in an otherwise consistent binding': lambda d: self.follow(d, reseal({**d['mesh_binding'],
                                                                                                  'commercial_approved': True})),
            'geometry edited in an otherwise consistent binding': lambda d: self.follow(d, self.edited_geometry(d['mesh_binding'])),
            'falsy empty dict': lambda d: d.__setitem__('mesh_binding', {}),
            'falsy empty list': lambda d: d.__setitem__('mesh_binding', []),
            'falsy zero': lambda d: d.__setitem__('mesh_binding', 0),
            'falsy false': lambda d: d.__setitem__('mesh_binding', False),
            'falsy empty string': lambda d: d.__setitem__('mesh_binding', ''),
        }
        for label, mutate in variants.items():
            forged = copy.deepcopy(self.bound)
            mutate(forged)
            rechain(forged)
            with self.subTest(label=label):
                self.assert_closed(forged, label)

    @staticmethod
    def edited_geometry(document):
        document = copy.deepcopy(document)
        document['nodes'][0]['vertices'][3][0] += 0.01
        return reseal(document)

    def test_a_binding_cannot_be_injected_into_a_plain_draft(self):
        document = self.show['binding']
        variants = {
            'draft key only': lambda d: d.__setitem__('mesh_binding', document),
            'manifest key only': lambda d: d['asset_manifest'].__setitem__('mesh_binding_sha256', document['binding_sha256']),
            'stage only': lambda d: d['trace'].insert(-1, {'stage': 'mesh_binding', 'binding_sha256': document['binding_sha256'],
                                                           'nodes': {}, 'estimated_triangles': document['estimated_triangles']}),
            'draft key and manifest': lambda d: (d.__setitem__('mesh_binding', document),
                                                 d['asset_manifest'].__setitem__('mesh_binding_sha256', document['binding_sha256'])),
            'draft key and stage': lambda d: (d.__setitem__('mesh_binding', document), d['trace'].insert(-1, {
                'stage': 'mesh_binding', 'binding_sha256': document['binding_sha256'], 'nodes': {},
                'estimated_triangles': document['estimated_triangles']})),
            'null declaration in the manifest does not make it bound': lambda d: d.__setitem__('mesh_binding', document),
        }
        for label, mutate in variants.items():
            forged = copy.deepcopy(self.plain)
            mutate(forged)
            rechain(forged)
            with self.subTest(label=label):
                self.assert_closed(forged, label)

    def test_a_null_manifest_declaration_on_a_plain_draft_cannot_be_admitted(self):
        forged = copy.deepcopy(self.plain)
        forged['asset_manifest']['mesh_binding_sha256'] = None
        rechain(forged)
        connector = self.spy()
        with self.assertRaises(ValueError):
            self.admit_with(forged, connector)
        self.assertEqual(connector.method_calls, [])

    def test_a_receipt_that_executed_another_binding_or_none_is_refused_before_artifacts_are_read(self):
        def receipt_with(**changes):
            receipt = copy.deepcopy(self.receipt)
            for key, value in changes.items():
                if value is KeyError:
                    receipt.pop(key, None)
                else:
                    receipt[key] = value
            return receipt
        wrong = {
            'another binding': receipt_with(mesh_binding_sha256=self.other_binding['binding_sha256']),
            'no binding recorded': receipt_with(mesh_binding_sha256=None),
            'binding key missing': receipt_with(mesh_binding_sha256=KeyError),
            'garbage binding': receipt_with(mesh_binding_sha256='0' * 64),
            'upper-case digest': receipt_with(mesh_binding_sha256=self.show['binding']['binding_sha256'].upper()),
            'not verified': receipt_with(state='FAILED'),
            'render not verified': receipt_with(native_render_verified=False),
            'other plan': receipt_with(plan_sha256='0' * 64),
            'other scene file': receipt_with(scene_file_sha256='0' * 64),
            'gate 5 claimed': receipt_with(gate5_accepted=True),
            'gate 6 claimed': receipt_with(gate6_accepted=True),
            'gpu mode': receipt_with(execution_mode='GPU'),
        }
        for label, receipt in wrong.items():
            with self.subTest(label=label):
                with mock.patch.object(verify, 'verify_run', side_effect=AssertionError('verification started')) as verifier:
                    with self.assertRaises(ValueError):
                        pipeline.bind_native_evidence(self.bound, receipt, run_directory=RUN)
                    with self.assertRaises(ValueError):
                        pipeline.bind_native_evidence(self.bound, receipt)
                    verifier.assert_not_called()
        # A receipt of the bound run is never evidence for the plain draft, and a receipt that drops the claim
        # (to look plain) is refused when the artifacts are re-verified against the plain plan.
        for run_directory in (None, RUN):
            with self.assertRaises(ValueError):
                pipeline.bind_native_evidence(self.plain, self.receipt, run_directory=run_directory)
        stripped = receipt_with(mesh_binding_sha256=None)
        with self.assertRaisesRegex(ValueError, 'EVIDENCE_MESH_BINDING'):
            pipeline.bind_native_evidence(self.plain, stripped, run_directory=RUN)

    def test_receipt_and_artifacts_must_agree_with_each_other(self):
        record = pipeline.bind_native_evidence(self.bound, self.receipt, run_directory=RUN)
        self.assertTrue(record['reverified_from_files'])
        self.assertEqual((record['gate5_accepted'], record['gate6_accepted'], record['independent_approvals'],
                          record['commercial_release']), (False, False, '0/12', 'NO_GO'))
        lying = copy.deepcopy(self.receipt)
        lying['verification']['checks']['glb']['verified_triangles'] = 999
        with self.assertRaisesRegex(ValueError, 'does not match its artifacts'):
            pipeline.bind_native_evidence(self.bound, lying, run_directory=RUN)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        run = Path(tmp.name) / 'run'
        shutil.copytree(RUN, run)
        evidence = read_json(run / 'evidence.json')
        evidence['measured']['evaluated_triangles'] = 72
        write_json(run / 'evidence.json', evidence)
        with self.assertRaisesRegex(ValueError, 'EVIDENCE_TRIANGLES'):
            pipeline.bind_native_evidence(self.bound, self.receipt, run_directory=run)

    def test_approval_of_the_plain_plan_never_admits_the_bound_draft_and_vice_versa(self):
        self.assertEqual(self.plain['plan_sha256'], self.bound['plan_sha256'])
        self.assertNotEqual(self.plain['asset_manifest_sha256'], self.bound['asset_manifest_sha256'])
        subset = self.make({'star': self.asset})
        self.assertNotEqual(subset['asset_manifest_sha256'], self.bound['asset_manifest_sha256'])
        self.assertEqual(subset['mesh_binding'], self.other_binding)
        self.approved.add((self.plain['plan_sha256'], self.plain['asset_manifest_sha256']))
        for draft in (self.bound, subset):
            with self.assertRaisesRegex(ConnectionClosed, 'PLAN_NOT_APPROVED'):
                self.admit(draft)
        self.assertEqual(self.admit_keyed(self.plain, 'flow-plain')['planning']['state'], 'PLANNED_NO_DISPATCH')
        self.approved.clear()
        self.approved.add((self.bound['plan_sha256'], self.bound['asset_manifest_sha256']))
        for draft in (self.plain, subset):
            with self.assertRaisesRegex(ConnectionClosed, 'PLAN_NOT_APPROVED'):
                self.admit(draft)
        planned = self.admit_keyed(self.bound, 'flow-bound')
        self.assertEqual((planned['planning']['state'], planned['planning']['cost_held_microusd'], planned['dispatch_authorized'],
                          planned['execution_authorized']), ('PLANNED_NO_DISPATCH', 0, False, False))
        self.assertNotIn('mix_hold', [s['stage'] for s in self.bound['trace']])           # admission never edits the draft

    def test_draft_refuses_unqualified_mesh_assets_before_anything_is_built(self):
        other = AssetLibrary(Path(self.ws.tmp.name) / 'library.db', 'tenant_b')
        self.addCleanup(other.close)
        foreign = other.add_recipe('model', star(), tags=['star'], dependencies=[], curator_authorized=True)['asset_id']
        external = self.library.add('model', mesh_convert.to_mesh_only_glb(star()), source='external file', license_id='CC0-1.0',
                                    license_evidence=b'claim', tags=[], dependencies=[])['asset_id']
        unconverted = self.library.add('model', mesh_convert.to_mesh_only_glb(star()) + b'', source='again', license_id='CC0-1.0',
                                       license_evidence=b'other claim', tags=['u'], dependencies=[])['asset_id']
        self.library.convert_model(external, curator_authorized=True)
        material = next(iter(self.ws.materials.values()))
        revoked = self.library.add_recipe('model', record_of(*box_mesh(1, 1, 1)), tags=['r'], dependencies=[],
                                          curator_authorized=True)['asset_id']
        self.library.revoke(revoked, reason='withdrawn', curator_authorized=True)
        bad = {'external converted': external, 'external unconverted': unconverted, 'revoked recipe': revoked, 'other tenant': foreign,
               'material': material, 'generator recipe': self.ws.generator, 'unknown id': 'e' * 64}
        for label, asset in bad.items():
            with self.subTest(label=label):
                with self.assertRaisesRegex(ValueError, 'mesh binding: BINDING_ASSET_NOT_QUALIFIED'):
                    self.make({'star': asset})
        for label, assets in {'empty mapping': {}, 'list': [('star', self.asset)], 'string': 'star', 'unknown node': {'nope': self.asset},
                              'plane node': {'stage_floor': self.asset}, 'too many': {str(k): self.asset for k in range(5)}}.items():
            with self.subTest(label=label):
                with self.assertRaisesRegex(ValueError, 'mesh binding: BINDING_(COUNT|NODE)'):
                    self.make(assets)
        with self.assertRaises(ValueError):
            self.make({'star': self.asset}, library=other)
        # An asset of this tenant but another tenant's draft library: the foreign library cannot resolve it either.
        self.assertEqual(other.status(foreign), 'OFFLINE_RECIPE_QUALIFIED')

    def test_revocation_after_the_draft_closes_admission_before_the_connector_is_touched(self):
        self.approved.add((self.bound['plan_sha256'], self.bound['asset_manifest_sha256']))
        self.admit_keyed(self.bound, 'flow-before-revocation')                  # works while the recipe is qualified
        second = AssetLibrary(Path(self.ws.tmp.name) / 'library.db', 'tenant_a')
        self.addCleanup(second.close)
        second.revoke(self.asset, reason='withdrawn after review', curator_authorized=True)
        connector = self.spy()
        with self.assertRaises(ValueError):
            self.admit_with(self.bound, connector)
        self.assertEqual(connector.method_calls, [])
        with self.assertRaises(ValueError):
            self.admit_keyed(self.bound, 'flow-after-revocation')
        with self.assertRaises(ValueError):
            self.make(self.nodes)                                                   # nor can a new draft be made from it

    def test_tampered_draft_fields_that_are_not_declarations_are_refused_too(self):
        for label, mutate in {'scene bytes': lambda d: d.__setitem__('scene_bytes', d['scene_bytes'] + b' '),
                              'scene digest': lambda d: d.__setitem__('scene_sha256', '0' * 64),
                              'plan digest': lambda d: d.__setitem__('plan_sha256', '0' * 64),
                              'schema': lambda d: d.__setitem__('schema', 'musitu.studio.production-draft.v2'),
                              'asset removed from the manifest': lambda d: d['asset_manifest'].__setitem__('assets', []),
                              'trace truncated': lambda d: d.__setitem__('trace', d['trace'][:-1]),
                              'trace reversed': lambda d: d['trace'].reverse()}.items():
            forged = copy.deepcopy(self.bound)
            mutate(forged)
            with self.subTest(label=label):
                self.assert_closed(forged, label)


# ---------------------------------------------------------------------------- 6. worker, offline refusals

class WorkerOffline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / 'out'
        self.out.mkdir()
        self.scene_file = self.root / 'scene.json'
        self.scene_file.write_bytes(scene_bytes())
        self.sha = sha(scene_bytes())
        self.authorization = worker.authorization(REFERENCE)
        for target in ('Popen', 'run'):
            patcher = mock.patch.object(worker.subprocess, target, side_effect=AssertionError('process started'))
            patcher.start()
            self.addCleanup(patcher.stop)

    def execute(self, mesh_binding_value, **overrides):
        args = dict(scene_path=self.scene_file, expected_sha256=self.sha, output_root=self.out, blender_root=self.root / 'no-blender',
                    authorization=self.authorization, mesh_binding=mesh_binding_value)
        args.update(overrides)
        return worker.execute(args.pop('scene_path'), args.pop('expected_sha256'), args.pop('output_root'), args.pop('blender_root'), **args)

    def refused(self, mesh_binding_value, reason='MESH_BINDING_INVALID', **overrides):
        try:
            self.execute(mesh_binding_value, **overrides)
        except worker.NativeClosed as closed:
            self.assertEqual(str(closed), reason)
        except BaseException as other:
            self.fail('raised %s instead of NativeClosed(%s)' % (type(other).__name__, reason))
        else:
            self.fail('execute returned')
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertFalse((self.out / 'mesh_showcase').exists())

    def test_invalid_bindings_are_refused_before_the_binary_the_output_root_or_any_directory(self):
        document = binding()
        variants = {
            'execution flag': reseal({**document, 'execution_authorized': True}),
            'commercial flag': reseal({**document, 'commercial_approved': True}),
            'bad digest': {**document, 'binding_sha256': '0' * 64},
            'edited arrays, old digest': {**document, 'nodes': [{**document['nodes'][0], 'vertices': document['nodes'][0]['vertices'][:-1]}]},
            'for another scene': mesh_binding.bind(CONFORMANCE.read_bytes(), {'tile': star()}),
            'for the base scene': {**document, 'plan_sha256': compile_scene(showcase()['base_scene_bytes'])['plan_sha256']},
            'empty dict': {}, 'list': [document], 'string': 'binding', 'integer': 5, 'bool': True, 'bytes': canonical(document),
            'extra key': reseal({**document, 'approved': True}),
            'empty nodes': reseal({**document, 'nodes': []}),
        }
        for label, value in variants.items():
            with self.subTest(label=label):
                self.refused(value)
        self.refused(document | {'execution_authorized': True}, blender_root=self.root / 'missing', output_root=self.root / 'missing-out')

    def test_a_valid_binding_passes_the_gate_and_stops_only_at_the_later_preconditions(self):
        self.refused(binding(), 'BLENDER_BINARY_INVALID')
        self.refused(binding(), 'BLENDER_BINARY_INVALID', output_root=self.root / 'missing-out')

    def test_the_other_preconditions_still_come_first_for_a_forged_binding(self):
        forged = reseal({**binding(), 'execution_authorized': True})
        self.refused(forged, 'NATIVE_EXECUTION_NOT_AUTHORIZED', authorization={})
        self.refused(forged, 'SCENE_DIGEST_MISMATCH', expected_sha256='0' * 64)
        self.refused(forged, 'SCENE_FILE_INVALID', scene_path=self.root / 'missing.json')
        self.refused(forged, 'NATIVE_TIMEOUT_INVALID', timeout_seconds=0)

    def test_plain_execution_without_a_binding_is_not_confused_with_a_bound_one(self):
        self.refused(None, 'BLENDER_BINARY_INVALID')


# ---------------------------------------------------------------------------- 7. seeded structural fuzz

POOL = [None, True, False, 0, 1, -1, 2, 2 ** 31, 2 ** 63, 10 ** 30, 1e308, -1e308, 1e-320, 0.0, -0.0, 0.5, -0.5, 1e-9, 100.0, 100.5,
        float('nan'), float('inf'), float('-inf'), '', 'x', 'x' * 64, '0' * 64, '\x00', 'star', [], {}, [[]], [0, 0, 0], [[0, 0, 0]] * 3,
        {'a': 1}, [None], [0, 0], [0, 0, 0, 0], 'schema']


FINITE_POOL = [x for x in POOL if not (type(x) is float and not math.isfinite(x))]     # see KnownDefects: NaN in a mesh record


def locations(value, path=()):
    yield path
    if isinstance(value, dict):
        for key in value:
            yield from locations(value[key], path + (key,))
    elif isinstance(value, list):
        for index in range(len(value)):
            yield from locations(value[index], path + (index,))


def fetch(document, path):
    for step in path:
        document = document[step]
    return document


def mutate_once(document, rng, pool=None):
    """One random structural mutation, applied in place. Returns a label."""
    paths = [p for p in locations(document) if p]
    shallow = [p for p in paths if len(p) <= 2]
    pool = POOL if pool is None else pool
    path = rng.choice(shallow if rng.random() < 0.4 else paths)
    parent, key = fetch(document, path[:-1]), path[-1]
    kind = rng.choice(('replace', 'replace', 'replace', 'nudge', 'delete', 'duplicate', 'swap', 'truncate', 'reverse', 'insert', 'index',
                       'negate'))
    value = parent[key]
    if kind == 'replace':
        parent[key] = copy.deepcopy(rng.choice(pool))
    elif kind == 'nudge' and type(value) in (int, float) and type(value) is not bool:
        parent[key] = value + rng.choice((1e-9, -1e-9, 1e-6, -1e-6, 1e-3, -1e-3, 0.5, -0.5, 1))
    elif kind == 'negate' and type(value) in (int, float) and type(value) is not bool:
        parent[key] = -value
    elif kind == 'index' and type(value) is int and type(value) is not bool:
        parent[key] = rng.choice((value + 1, value - 1, 0, 21, 22, 10 ** 6, -1))
    elif kind == 'delete':
        if isinstance(parent, dict):
            del parent[key]
        else:
            parent.pop(key)
    elif kind == 'duplicate' and isinstance(parent, list):
        parent.insert(key, copy.deepcopy(value))
    elif kind == 'swap' and isinstance(parent, list) and len(parent) > 1:
        other = rng.randrange(len(parent))
        parent[key], parent[other] = parent[other], parent[key]
    elif kind == 'truncate' and isinstance(value, list) and value:
        del value[rng.randrange(len(value)):]
    elif kind == 'reverse' and isinstance(value, list):
        value.reverse()
    elif kind == 'insert' and isinstance(value, dict):
        value[rng.choice(('extra', 'approved', 'execution_authorized', 'node'))] = copy.deepcopy(rng.choice(pool))
    else:
        parent[key] = copy.deepcopy(rng.choice(pool))
    return kind


def numbers_equal(a, b):
    if type(a) in (int, float) and type(b) in (int, float):
        return a == b
    if type(a) is list and type(b) is list:
        return len(a) == len(b) and all(numbers_equal(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def independent_solid(item, half_limit):
    """A separate implementation of the solid rules, used as an oracle for accepted mutated geometry."""
    vertices, triangles = item['vertices'], item['triangles']
    if not (type(vertices) is list and type(triangles) is list and 4 <= len(vertices) and 4 <= len(triangles)):
        return False
    for v in vertices:
        if not (type(v) is list and len(v) == 3 and all(type(x) in (int, float) and not isinstance(x, bool) and math.isfinite(x)
                                                       and abs(x) <= 100 for x in v)):
            return False
    count = len(vertices)
    for t in triangles:
        if not (type(t) is list and len(t) == 3 and all(type(i) is int and 0 <= i < count for i in t) and len(set(t)) == 3):
            return False
    welded, ids = {}, []
    for v in vertices:
        ids.append(welded.setdefault(tuple(struct.pack('<f', x) for x in v), len(welded)))
    tri = [tuple(ids[i] for i in t) for t in triangles]
    if any(len(set(t)) < 3 for t in tri):
        return False
    directed = Counter()
    for a, b, c in tri:
        directed.update(((a, b), (b, c), (c, a)))
    if any(n != 1 or directed.get((y, x), 0) != 1 for (x, y), n in directed.items()):
        return False
    link = {}
    for a, b, c in tri:
        for v, nxt, prev in ((a, b, c), (b, c, a), (c, a, b)):
            link.setdefault(v, []).append((nxt, prev))
    for v, edges in link.items():             # every vertex has one closed fan: no pinched vertex
        successor = dict(edges)
        if len(successor) != len(edges):
            return False
        start = edges[0][0]
        cursor, seen = start, 0
        while True:
            cursor = successor.get(cursor)
            seen += 1
            if cursor is None or seen > len(edges):
                return False
            if cursor == start:
                break
        if seen != len(edges):
            return False
    parent = list(range(len(welded)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for a, b, c in tri:
        parent[find(a)] = find(b)
        parent[find(b)] = find(c)
    if len({find(i) for i in range(len(welded))}) != 1:
        return False
    volume = 0.0
    for a, b, c in triangles:
        pa, pb, pc = vertices[a], vertices[b], vertices[c]
        u = [pb[k] - pa[k] for k in range(3)]
        w = [pc[k] - pa[k] for k in range(3)]
        cross = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
        if math.sqrt(sum(x * x for x in cross)) <= 1e-12:
            return False
        volume += sum(pa[k] * (pb[(k + 1) % 3] * pc[(k + 2) % 3] - pb[(k + 2) % 3] * pc[(k + 1) % 3]) for k in range(3)) / 6
    if volume <= 0:
        return False
    return all(max(abs(v[k]) for v in vertices) <= half_limit[k] + HALF_TOLERANCE for k in range(3))


class StructuralFuzz(Refuses):
    MUTATIONS = 1600

    def run_fuzz(self, seal, seed):
        rng = random.Random(seed)
        base = binding()
        scene = scene_bytes()
        limits = {n['id']: [d / 2 for d in n['dimensions_m']] for n in compile_scene(scene)['operations'] if n['op'] == 'box.v1'}
        outcomes = Counter()
        for number in range(self.MUTATIONS // 2):
            document = copy.deepcopy(base)
            labels = [mutate_once(document, rng) for _ in range(rng.choice((1, 1, 1, 2, 3)))]
            if seal:
                try:
                    reseal(document)
                except (TypeError, ValueError, RecursionError):
                    pass
            try:
                bound, _ = mesh_binding.check(scene, document)
            except mesh_binding.BindingRejected as rejected:
                outcomes[rejected.code] += 1
                continue
            except BaseException as other:
                self.fail('mutation %d %s raised %s(%s) instead of BindingRejected' % (number, labels, type(other).__name__, str(other)[:60]))
            outcomes['ACCEPTED'] += 1
            # Success is only allowed for the same geometry, or for a mutated one that an independent oracle also accepts.
            same = (len(document['nodes']) == len(base['nodes']) and all(
                numbers_equal(a['vertices'], b['vertices']) and numbers_equal(a['triangles'], b['triangles']) and a['node'] == b['node']
                for a, b in zip(document['nodes'], base['nodes'])))
            if not same:
                self.assertTrue(seal, 'unsealed mutation %d %s changed the geometry yet verified' % (number, labels))
                for item in document['nodes']:
                    self.assertTrue(independent_solid(item, limits[item['node']]),
                                    'mutation %d %s verified geometry that is not a contained closed solid' % (number, labels))
            self.assertEqual(sorted(bound), sorted(item['node'] for item in document['nodes']))
        return outcomes

    def test_the_independent_oracle_is_not_vacuous(self):
        limits = {n['id']: [d / 2 for d in n['dimensions_m']] for n in compile_scene(scene_bytes())['operations'] if n['op'] == 'box.v1'}
        for item in binding()['nodes']:
            self.assertTrue(independent_solid(item, limits[item['node']]))
        half = [1.0, 1.0, 1.0]
        vertices, triangles = cube(-1, 1)
        low, high = cube(-1, 0), cube(0, 1)
        pinched = (low[0] + high[0][1:], low[1] + [[6 if i == 0 else i + 7 for i in t] for t in high[1]])
        sliver = (vertices + [[0.0, -1.0, -1.0]], [t for t in triangles if t != [0, 1, 5]] + [[0, 8, 5], [8, 1, 5], [1, 8, 0]])
        far = cube(5, 6)
        bad = {'plain cube is fine (control)': None, 'pinched shells': pinched, 'sliver': sliver, 'open': (vertices, triangles[:-1]),
               'inside-out': (vertices, [t[::-1] for t in triangles]),
               'two shells': (vertices + far[0], triangles + [[i + 8 for i in t] for t in far[1]]),
               'outside the box': box_mesh(1.1, 1.0, 1.0), 'bool index': (vertices, [[True, 1, 2]] + triangles[1:])}
        self.assertTrue(independent_solid({'vertices': vertices, 'triangles': triangles}, half))
        for label, mesh in bad.items():
            if mesh is not None:
                with self.subTest(label=label):
                    self.assertFalse(independent_solid({'vertices': mesh[0], 'triangles': mesh[1]}, half))

    def test_sealed_mutations_only_ever_raise_binding_rejected(self):
        outcomes = self.run_fuzz(True, SEED + 10)
        self.assertGreater(sum(outcomes.values()), self.MUTATIONS // 2 - 1)
        self.assertGreaterEqual(len(outcomes), 5)          # the mutations really reach several different rules

    def test_unsealed_mutations_never_verify_a_changed_document(self):
        outcomes = self.run_fuzz(False, SEED + 11)
        self.assertGreater(outcomes['BINDING_DIGEST'], 100)
        self.assertLessEqual(outcomes['ACCEPTED'], 40)       # only no-op mutations (same value written back) can succeed

    def test_mutated_mesh_records_only_ever_raise_binding_rejected_and_never_bind_other_geometry(self):
        rng = random.Random(SEED + 12)
        base = star()
        scene = scene_bytes()
        reference = mesh_binding.bind(scene, {'star': base})
        outcomes = Counter()
        for number in range(400):
            record = copy.deepcopy(base)
            labels = [mutate_once(record, rng, FINITE_POOL) for _ in range(rng.choice((1, 1, 2)))]
            try:
                document = mesh_binding.bind(scene, {'star': record})
            except mesh_binding.BindingRejected as rejected:
                outcomes[rejected.code] += 1
                continue
            except BaseException as other:
                self.fail('record mutation %d %s raised %s(%s)' % (number, labels, type(other).__name__, str(other)[:60]))
            outcomes['ACCEPTED'] += 1
            self.assertEqual(document['nodes'][0]['vertices'], reference['nodes'][0]['vertices'],
                             'record mutation %d %s bound different geometry' % (number, labels))
            self.assertEqual(document['nodes'][0]['triangles'], reference['nodes'][0]['triangles'])
        self.assertGreater(outcomes['BINDING_MESH_INVALID'], 250)

    def test_byte_level_mutations_of_a_binding_file_never_escape_the_stable_errors(self):
        rng = random.Random(SEED + 13)
        raw = bytearray(canonical(binding()))
        scene = scene_bytes()
        outcomes = Counter()
        for number in range(400):
            data = bytearray(raw)
            for _ in range(rng.choice((1, 1, 2, 4))):
                position = rng.randrange(len(data))
                choice = rng.choice(('flip', 'delete', 'insert', 'digit'))
                if choice == 'flip':
                    data[position] ^= 1 << rng.randrange(8)
                elif choice == 'delete':
                    del data[position]
                elif choice == 'insert':
                    data.insert(position, rng.choice(b'{}[]",:0-.eE '))
                else:
                    data[position] = rng.choice(b'0123456789')
            try:
                document = mesh_binding.load(bytes(data))
                mesh_binding.check(scene, document)
            except mesh_binding.BindingRejected as rejected:
                outcomes[rejected.code] += 1
            except BaseException as other:
                self.fail('byte mutation %d raised %s(%s)' % (number, type(other).__name__, str(other)[:60]))
            else:
                outcomes['ACCEPTED'] += 1
                self.assertEqual(canonical(document), bytes(raw), 'a changed file verified: mutation %d' % number)
        self.assertGreater(outcomes['BINDING_SHAPE'] + outcomes['BINDING_DIGEST'], 300)


# ---------------------------------------------------------------------------- real defects (kept failing on purpose)

class FixedDefects(PipelineFixture, RunCase):
    """Each test states a containment, integrity, qualification or verification property that the code violated when
    the red team wrote it. All fifteen were real defects, fixed on 2026-12-04 (mesh_binding.py, mesh_convert.py,
    pipeline.py, msl_native/verify.py and worker.py). The tests are kept unchanged as regression tests."""

    def test_two_shells_touching_at_one_vertex_must_not_be_bound_as_one_closed_solid(self):
        """Property: a bound mesh is a single closed manifold solid. Two cubes that share one corner vertex are pinched
        (a non-manifold vertex: every edge has two faces, so the edge test passes, ``components == 1`` and ``genus`` is None).
        Repro: ``mesh_binding.bind(scene, {'star': record_of(<cube [-1,0]^3 + cube [0,1]^3 welded at the origin>)})`` succeeds."""
        scene = scene_with({'star': [2, 2, 2]})
        low, high = cube(-1, 0), cube(0, 1)
        vertices = low[0] + [v for k, v in enumerate(high[0]) if k != 0]
        triangles = low[1] + [[6 if i == 0 else i + 7 for i in t] for t in high[1]]
        record = record_of(vertices, triangles)
        self.assertEqual(record['topology']['components'], 1)
        self.refuses(lambda: mesh_binding.bind(scene, {'star': record}))

    def test_a_zero_area_triangle_must_not_be_bound(self):
        """Property: bound geometry has no degenerate triangle (the canonical mesh itself rejects MESH_DEGENERATE_TRIANGLE).
        Repro: a cube with a sliver (1, M, 0) over an edge midpoint M is a closed oriented 14-triangle mesh that
        ``mesh_binding.check`` accepts although ``mesh_convert.canonical_mesh`` of the same arrays raises."""
        scene = scene_with({'star': [2, 2, 2]})
        vertices, triangles = cube(-1, 1)
        vertices = vertices + [[0.0, -1.0, -1.0]]
        triangles = [t for t in triangles if t != [0, 1, 5]] + [[0, 8, 5], [8, 1, 5], [1, 8, 0]]
        self.refuses(lambda: record_of(vertices, triangles), error=mesh_convert.MeshRejected)
        self.refuses(lambda: mesh_binding.check(scene, forge(scene, {'star': (vertices, triangles)})))

    def test_check_must_only_raise_binding_rejected_for_an_integer_beyond_float_range(self):
        """Property: ``mesh_binding.check`` raises only BindingRejected. Repro: set ``vertices[0][0] = 10**400`` in a
        resealed binding: ``math.isfinite`` raises OverflowError (not caught by check, nor by pipeline._checked)."""
        document = binding()
        document['nodes'][0]['vertices'][0][0] = 10 ** 400
        self.refuses(lambda: mesh_binding.check(scene_bytes(), reseal(document)))

    def test_worker_must_refuse_an_integer_beyond_float_range_with_the_stable_code(self):
        """Property: an invalid binding is refused with ``NativeClosed('MESH_BINDING_INVALID')`` before anything starts.
        Repro: the OverflowError of ``mesh_binding.check`` escapes ``worker.execute`` (it only catches ValueError, TypeError)."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'scene.json').write_bytes(scene_bytes())
        document = binding()
        document['nodes'][0]['vertices'][0][0] = 10 ** 400
        for target in ('Popen', 'run'):
            patcher = mock.patch.object(worker.subprocess, target, side_effect=AssertionError('process started'))
            patcher.start()
            self.addCleanup(patcher.stop)
        try:
            worker.execute(root / 'scene.json', sha(scene_bytes()), root, root, authorization=worker.authorization(REFERENCE),
                           mesh_binding=reseal(document))
        except worker.NativeClosed as closed:
            self.assertEqual(str(closed), 'MESH_BINDING_INVALID')
        except BaseException as other:
            self.fail('raised %s instead of NativeClosed' % type(other).__name__)
        else:
            self.fail('execute returned')

    def test_verify_run_must_refuse_an_integer_beyond_float_range_as_a_native_mismatch(self):
        """Property: ``verify_run`` raises only NativeMismatch. Repro: ``verify_run(run, scene, profile, binding=<resealed
        binding with vertices[0][0] = 10**400>)`` raises OverflowError."""
        document = binding()
        document['nodes'][0]['vertices'][0][0] = 10 ** 400
        self.assertEqual(self.verdict(self.fresh(), reseal(document)), 'MESH_BINDING_INVALID')

    def test_load_must_reject_non_finite_numbers_written_as_overflowing_literals(self):
        """Property: ``load`` rejects non-finite numbers (its docstring). Repro: ``load(b'[1e999]')`` returns ``[inf]``."""
        self.refuses(lambda: mesh_binding.load(b'{"x":[1e999]}'), 'BINDING_SHAPE')

    def test_load_must_raise_the_stable_code_for_an_oversized_integer_literal(self):
        """Property: ``load`` raises only BindingRejected. Repro: ``load(b'[' + b'9' * 5000 + b']')`` raises a plain ValueError
        (Python's integer digit limit), which is not a BindingRejected."""
        self.refuses(lambda: mesh_binding.load(b'[' + b'9' * 5000 + b']'), 'BINDING_SHAPE')

    def test_stored_facts_must_have_the_exact_types_of_the_recomputed_facts(self):
        """Property: stored facts are not merely numerically equal but of the recomputed type. Repro: ``genus: False`` for 0 and
        ``triangle_count: 40.0`` for 40 in a resealed binding are accepted (``False == 0`` and ``40.0 == 40``)."""
        for key, value in (('genus', False), ('triangle_count', 40.0)):
            document = binding()
            document['nodes'][0][key] = value
            with self.subTest(key=key):
                self.refuses(lambda: mesh_binding.check(scene_bytes(), reseal(document)))

    def test_mesh_identity_must_be_a_lowercase_sha256_hex_string(self):
        """Property: ``mesh_sha256`` (copied into the trace and the native verification) is a 64-digit lowercase hex digest.
        Repro: ``mesh_sha256 = 'Z' * 64`` or 64 spaces in a resealed binding is accepted (only the length is checked)."""
        for junk in ('Z' * 64, ' ' * 64, 'A' * 64):
            document = binding()
            document['nodes'][0]['mesh_sha256'] = junk
            with self.subTest(junk=junk[:2]):
                self.refuses(lambda: mesh_binding.check(scene_bytes(), reseal(document)))

    def test_bind_assets_must_refuse_an_unhashable_asset_id_with_the_stable_code(self):
        """Property: qualification refuses every non-id with BINDING_ASSET_NOT_QUALIFIED. Repro:
        ``mesh_binding.bind_assets(library, scene, {'star': []})`` raises TypeError (unhashable list) from resolve_recipe."""
        ws = Workspace('megacity_district.v1')
        self.addCleanup(ws.close)
        for bad in ([], {}, ['a' * 64]):
            with self.subTest(bad=repr(bad)):
                self.refuses(lambda: mesh_binding.bind_assets(ws.library, scene_bytes(), {'star': bad}), 'BINDING_ASSET_NOT_QUALIFIED')

    def test_bind_must_refuse_a_mesh_record_with_a_non_finite_number_in_a_derived_field(self):
        """Property: ``verify_mesh`` raises only MeshRejected, so ``bind`` raises only BindingRejected. Repro:
        ``record['topology']['position_vertices'] = float('nan')`` (a derived field that is compared, not validated first):
        ``json.dumps(..., allow_nan=False)`` inside ``mesh_convert._same`` raises a plain ValueError."""
        for value in (float('nan'), float('inf'), float('-inf')):
            record = copy.deepcopy(star())
            record['topology']['position_vertices'] = value
            with self.subTest(value=value):
                self.refuses(lambda: mesh_binding.bind(scene_bytes(), {'star': record}), 'BINDING_MESH_INVALID')
        record = copy.deepcopy(star())
        record['topology']['surface_area_m2'] = float('nan')
        self.refuses(lambda: mesh_convert.verify_mesh(record), error=mesh_convert.MeshRejected)

    def test_native_geometry_that_differs_from_the_bound_arrays_must_not_verify(self):
        """Property: a verified run built the bound geometry. ``verify_run`` compares only triangle counts, bounds, signed volume,
        genus and topology. Repro: in the committed ``scene.glb`` move the star's top-centre vertex 0.1 m inside its own
        face plane (counts, bounds, volume and topology are unchanged), refresh the evidence digests: verification passes."""
        document, tail = glb_parts((RUN / 'artifacts' / 'scene.glb').read_bytes())
        names = [n['name'] for n in document['nodes']]
        primitive = document['meshes'][document['nodes'][names.index('star')]['mesh']]['primitives'][0]
        position = document['accessors'][primitive['attributes']['POSITION']]
        view = document['bufferViews'][position['bufferView']]
        binary = bytearray(tail[8:])
        rows = [struct.unpack_from('<3f', binary, view['byteOffset'] + 12 * k) for k in range(position['count'])]
        counts = Counter(rows)
        centre = [k for k, p in enumerate(rows) if abs(p[0]) < 1e-6 and p[2] > 0.26 and counts[p] == 1]
        self.assertEqual(len(centre), 1)
        struct.pack_into('<f', binary, view['byteOffset'] + 12 * centre[0], rows[centre[0]][0] + 0.1)
        run = self.fresh()
        (run / 'artifacts' / 'scene.glb').write_bytes(glb_pack(document, tail[:8] + bytes(binary)))
        self.redigest(run)
        self.assertNotEqual(self.verdict(run), 'PASS')

    def test_draft_must_not_admit_a_binding_whose_meshes_belong_to_no_manifest_asset(self):
        """Property: geometry that will execute derives from the qualified assets the owner approved. ``admit`` re-qualifies the
        manifest assets but never re-derives or even cross-checks the binding. Repro: take a bound draft, replace its binding by
        a hand-made cube labelled ``mesh_sha256 = 'f' * 64`` (or the star's hash), update manifest, stage and chain: the
        connector's ``prepare_plan`` is reached."""
        case = self
        scene = scene_bytes()
        hand_made = forge(scene, {'star': box_mesh(1.0, 0.3, 1.0)}, hashes={'star': 'f' * 64})
        forged = copy.deepcopy(case.bound)
        self.follow(forged, hand_made)
        rechain(forged)
        connector = case.spy()
        try:
            case.admit_with(forged, connector)
        except ValueError:
            pass
        self.assertEqual(connector.method_calls, [], 'a binding of unqualified geometry reached the connector')

    def test_a_plain_draft_with_no_assets_must_not_carry_a_binding_declared_consistently_everywhere(self):
        """Property: a binding needs the qualified mesh assets it was derived from. Repro: inject the showcase binding into a
        plain draft (no assets in the manifest) and make draft, manifest and trace agree: ``pipeline._checked`` accepts it."""
        case = self
        forged = copy.deepcopy(case.plain)
        document = case.show['binding']
        forged['mesh_binding'] = document
        forged['asset_manifest']['mesh_binding_sha256'] = document['binding_sha256']
        forged['trace'].insert(-1, {'stage': 'mesh_binding', 'binding_sha256': document['binding_sha256'], 'nodes': {},
                                    'estimated_triangles': document['estimated_triangles']})
        rechain(forged)
        self.refuses(lambda: pipeline._checked(forged), error=ValueError)

    def test_the_trace_stage_facts_must_agree_with_the_binding(self):
        """Property: the audit trail does not lie about the binding. ``_checked`` compares only ``binding_sha256`` of the
        ``mesh_binding`` trace stage; its ``nodes`` and ``estimated_triangles`` can be rewritten (and re-chained)
        without notice. Repro: set the stage's ``estimated_triangles`` to 1 and ``nodes`` to {} and re-chain."""
        case = self
        for label, change in (('estimate', {'estimated_triangles': 1}), ('nodes', {'nodes': {}}),
                              ('mesh hashes', {'nodes': {'star': 'f' * 64, 'star_left': 'f' * 64, 'star_right': 'f' * 64}})):
            forged = copy.deepcopy(case.bound)
            stage_of(forged, 'mesh_binding').update(change)
            rechain(forged)
            with self.subTest(label=label):
                self.refuses(lambda: pipeline._checked(forged), error=ValueError)


if __name__ == '__main__':
    unittest.main()
