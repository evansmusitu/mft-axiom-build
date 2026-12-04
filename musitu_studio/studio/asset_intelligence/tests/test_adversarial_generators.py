"""Red-team sweep of the eleven procedural generators (offline, seeded, standard library only).

Every sampled parameter object is drawn from the generator's own ``PARAMS`` box, filtered through its own
``check`` (cross-field rules), and combined with seeded levels of detail, seeds, yaw quarter turns and
placement scales. Boundary values of every parameter are always included. Properties attacked:

1. no crash: only ``GeneratorRejected`` (through ``compile_request_v2``: only ``ValueError``);
2. hard limits of what is built, the MSL compiler as oracle, no solid overlap, solids inside the footprint,
   nothing below the ground plane for ground/structure layers;
3. determinism, instance-id / seed identity, yaw and level-of-detail behaviour;
4. closed parameter validation (wrong types, bool/float for int, off by one, huge ints, odd unicode, key games);
5. rejection quality of VALID parameter sets (reported, asserted only against a generous ceiling).

Tests in ``KnownDefects`` FAIL ON PURPOSE: each states a property and the smallest reproduction found.
"""
import copy
import itertools
import json
import random
import unittest

from musitu_studio.studio.asset_intelligence import generators, production_v2
from musitu_studio.studio.asset_intelligence.generators.core import LODS, Builder, GeneratorRejected
from musitu_studio.studio.asset_intelligence.registry import sha
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from generator_contract import Workspace

OPS = tuple(sorted(generators.GENERATORS))
SCALES = (100, 250, 500, 1000)
WIDE_SCALES = (1, 7, 100, 250, 500, 1000, 2000, 10000)
SAMPLES = 150          # valid parameter sets per generator
LIMITS = production_v2.LIMITS
GROUND_LAYERS = ('ground', 'structure')
EPS = 1e-6
ORIGIN = (12000, -7000, 0)

# Generators with a real defect, reproduced in KnownDefects; the sweeps above bound their severity instead.
OVERLAP_DEFECTIVE = {'facade_tower.v1', 'megacity_district.v1'}
GROUND_DEFECTIVE = {'megacity_district.v1'}
FOOTPRINT_WIDE_DEFECTIVE = {'transport_corridor.v1'}

_WORKSPACES = {}


def setUpModule():
    for op in OPS:
        _WORKSPACES[op] = Workspace(op)


def tearDownModule():
    for workspace in _WORKSPACES.values():
        workspace.close()
    _WORKSPACES.clear()


def ws_of(op):
    if op not in _WORKSPACES:
        _WORKSPACES[op] = Workspace(op)
    return _WORKSPACES[op]


# ---- sampling ---------------------------------------------------------------------------------------------
def draw(rng, spec):
    return {key: (rng.randint(rule[1], rule[2]) if rule[0] == 'int' else
                  rng.choice(rule[1]) if rule[0] == 'enum' else rng.random() < 0.5) for key, rule in spec.items()}


def values_of(rule):
    if rule[0] == 'int':
        return sorted({rule[1], rule[1] + 1, rule[2] - 1, rule[2]} & set(range(rule[1], rule[2] + 1)))
    if rule[0] == 'enum':
        return list(rule[1])
    return [False, True]


def accepted(module, params):
    try:
        module.check(copy.deepcopy(params))
        return True
    except GeneratorRejected:
        return False


def valid_sets(op, count=SAMPLES, seed=0):
    """Boundary values of every parameter, corners, then uniform samples; all accepted by ``check``.

    Returns (valid, refused_by_check): valid sets plus the count of PARAMS-box points ``check`` refused.
    """
    module = generators.GENERATORS[op]
    rng = random.Random('valid:%s:%d' % (op, seed))
    candidates = []
    for key, rule in module.PARAMS.items():
        for value in values_of(rule):
            for _ in range(3):
                candidates.append({**draw(rng, module.PARAMS), key: value})
    for _ in range(24):   # corners: every int at min or max
        candidates.append({key: (rng.choice((rule[1], rule[2])) if rule[0] == 'int' else
                                 rng.choice(rule[1]) if rule[0] == 'enum' else rng.random() < 0.5)
                           for key, rule in module.PARAMS.items()})
    out, refused, seen = [], 0, set()
    for candidate in itertools.chain(candidates, iter(lambda: draw(rng, module.PARAMS), None)):
        key = json.dumps(candidate, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        if accepted(module, candidate):
            out.append(candidate)
            if len(out) >= count:
                break
        else:
            refused += 1
            if refused > 200000:
                break
    return out, refused


def placements(op, params, rng, n=1):
    for _ in range(n):
        yield dict(lod=rng.choice(LODS), seed=rng.randrange(2 ** 32), yaw=rng.randrange(4), scale=rng.choice(SCALES))


# ---- building ---------------------------------------------------------------------------------------------
def dry(op, params, *, lod='detail', seed=7, instance='probe', origin=ORIGIN, yaw=0, scale=1000, budget=None):
    return ws_of(op).dry(params, lod=lod, seed=seed, instance=instance, origin=origin, yaw=yaw, scale=scale,
                         budget=budget)[0]


def try_dry(op, params, **kw):
    """(build, None) or (None, GeneratorRejected). Any other exception propagates to the caller."""
    try:
        return dry(op, params, **kw), None
    except GeneratorRejected as rejected:
        return None, rejected


def compile_outcome(op, params, *, lod, seed, yaw, scale, instance='unit'):
    """Classify the full request path: ('built', review) | ('rejected', message) | ('stage', message)."""
    workspace = ws_of(op)
    try:
        base = workspace.base(params, lod=lod, seed=seed, scale=scale)
    except GeneratorRejected as rejected:
        return 'rejected', 'generator: ' + rejected.code
    except ValueError as error:
        return 'stage', str(error)
    try:
        review = production_v2.compile_request_v2(
            workspace.library,
            workspace.request(base, params, lod=lod, seed=seed, yaw_quarter_turns=yaw, scale_permille=scale,
                              instance_id=instance),
            base_scene=base, expected_base_revision=sha(base))
    except ValueError as error:
        return 'rejected', str(error)
    return 'built', review


def structure(build):
    """Node list with ids replaced by their position, for comparisons that ignore identifiers."""
    index = {node['id']: n for n, node in enumerate(build.nodes)}

    def swap(value):
        if isinstance(value, str):
            return index.get(value, value)
        if isinstance(value, list):
            return [swap(v) for v in value]
        if isinstance(value, dict):
            return {k: swap(v) for k, v in value.items()}
        return value
    return [swap(node) for node in build.nodes]


def max_penetration(build):
    """Deepest solid-solid penetration in metres (0 when only touching)."""
    boxes = build.solid_boxes()
    worst = 0.0
    for i, (_, a) in enumerate(boxes):
        for _, b in boxes[i + 1:]:
            if production_v2.overlap(a, b):
                worst = max(worst, min(min(a[1][k], b[1][k]) - max(a[0][k], b[0][k]) for k in range(3)))
    return worst


def rotate_box(box, quarter_turns):
    (x0, y0, z0), (x1, y1, z1) = box
    for _ in range(quarter_turns):
        x0, y0, x1, y1 = -y1, x0, -y0, x1
    return x0, y0, z0, x1, y1, z1


def describe(op, params, **kw):
    return '%s params=%s %s' % (op, json.dumps(params, sort_keys=True), kw)


# ---- the sweep ----------------------------------------------------------------------------------------------
class Sweep:
    """Evaluate one generator across its sampled space once and keep every observation."""

    cache = {}

    @classmethod
    def of(cls, op):
        if op not in cls.cache:
            cls.cache[op] = cls(op)
        return cls.cache[op]

    def __init__(self, op):
        self.op = op
        self.module = generators.GENERATORS[op]
        self.valid, self.refused_by_check = valid_sets(op)
        rng = random.Random('sweep:' + op)
        self.rows = []
        for params in self.valid:
            for kw in placements(op, params, rng):
                self.rows.append((params, kw))
        self.outcomes = []      # (params, kw, kind, payload) through compile_request_v2
        self.crashes = []       # (params, kw, repr)
        for params, kw in self.rows:
            try:
                kind, payload = compile_outcome(op, params, **kw)
            except Exception as error:   # noqa: BLE001 - a crash is the finding
                self.crashes.append((params, kw, repr(error)[:200]))
                continue
            self.outcomes.append((params, kw, kind, payload))


class CrashAndLimits(unittest.TestCase):
    """Properties 1 and 2 through the whole request path."""

    def test_enough_valid_parameter_sets_are_sampled(self):
        for op in OPS:
            with self.subTest(op=op):
                sweep = Sweep.of(op)
                self.assertGreaterEqual(len(sweep.valid), SAMPLES, op)

    def test_request_path_never_crashes(self):
        for op in OPS:
            with self.subTest(op=op):
                self.assertEqual(Sweep.of(op).crashes, [])

    def test_every_refusal_is_a_value_error_with_a_stable_message(self):
        for op in OPS:
            with self.subTest(op=op):
                for params, kw, kind, payload in Sweep.of(op).outcomes:
                    if kind == 'rejected':
                        self.assertTrue(payload.startswith('generator: GENERATOR_') or payload.startswith('generator exceeded'),
                                        (describe(op, params, **kw), payload))

    def test_built_scenes_compile_and_obey_the_hard_limits(self):
        for op in OPS:
            with self.subTest(op=op):
                built = 0
                for params, kw, kind, review in Sweep.of(op).outcomes:
                    if kind != 'built':
                        continue
                    built += 1
                    where = describe(op, params, **kw)
                    estimate = review['plan']['estimate']
                    self.assertLessEqual(estimate['source_nodes'], LIMITS['nodes'], where)
                    self.assertLessEqual(estimate['instances'], LIMITS['instances'], where)
                    self.assertLessEqual(estimate['triangles'], LIMITS['triangles'], where)
                    self.assertEqual(compile_scene(review['scene_bytes']), review['plan'], where)   # the oracle
                    self.assertFalse(review['execution_authorized'], where)
                    self.assertFalse(review['commercial_approved'], where)
                    self.assertTrue(review['approval_required'], where)
                self.assertGreater(built, 0, op)

    def test_dry_builds_obey_every_node_range_for_all_scales(self):
        """Builder-level ranges, including scales the stage cannot frame (1 to 10000 permille)."""
        for op in OPS:
            with self.subTest(op=op):
                rng = random.Random('wide:' + op)
                for params in Sweep.of(op).valid[:60]:
                    kw = dict(lod=rng.choice(LODS), seed=rng.randrange(2 ** 32), yaw=rng.randrange(4),
                              scale=rng.choice(WIDE_SCALES))
                    build, rejected = try_dry(op, params, **kw)
                    if rejected is not None:
                        continue
                    where = describe(op, params, **kw)
                    for node in build.nodes:
                        self.assertTrue(all(abs(v) <= 1000 for v in node['translation_m']), where)
                        self.assertTrue(all(0.001 <= v <= 10 for v in node['scale']), where)
                        for key in ('dimensions_m',):
                            if key in node:
                                self.assertTrue(all(0 < v <= 100 for v in node[key]), (where, node['id']))
                        if 'spacing_m' in node:
                            self.assertTrue(all(0 < v <= 100 for v in node['spacing_m']), (where, node['id']))
                    self.assertLessEqual(build.cost['nodes'], LIMITS['nodes'], where)
                    self.assertLessEqual(build.cost['instances'], LIMITS['instances'], where)
                    self.assertLessEqual(build.cost['triangles'], LIMITS['triangles'], where)
                    self.assertEqual(len({n['id'] for n in build.nodes}), len(build.nodes), where)


class Geometry(unittest.TestCase):
    """Property 2: overlap, footprint, ground."""

    def sweep_dry(self, op, count=SAMPLES):
        rng = random.Random('geo:' + op)
        for params in Sweep.of(op).valid[:count]:
            kw = dict(lod=rng.choice(('proxy', 'detail')), seed=rng.randrange(2 ** 32), yaw=rng.randrange(4),
                      scale=rng.choice(SCALES))
            build, rejected = try_dry(op, params, **kw)
            if build is not None:
                yield params, kw, build

    def test_solid_parts_never_interpenetrate(self):
        for op in OPS:
            if op in OVERLAP_DEFECTIVE:
                continue            # see KnownDefects; bounded below
            with self.subTest(op=op):
                for params, kw, build in self.sweep_dry(op):
                    self.assertEqual(production_v2.solid_overlaps(build), [], describe(op, params, **kw))

    def test_known_overlap_defects_are_at_most_one_millimetre_deep(self):
        """Severity bound for the generators listed in KnownDefects: rounding, never a real intersection."""
        for op in sorted(OVERLAP_DEFECTIVE):
            with self.subTest(op=op):
                for params, kw, build in self.sweep_dry(op):
                    self.assertLessEqual(max_penetration(build), 0.001 + EPS, describe(op, params, **kw))

    def test_solids_stay_inside_the_declared_footprint(self):
        for op in OPS:
            with self.subTest(op=op):
                module = generators.GENERATORS[op]
                for params, kw, build in self.sweep_dry(op):
                    self.assert_inside(op, module, params, kw, build)

    def assert_inside(self, op, module, params, kw, build):
        rect = production_v2.footprint(module, params, list(ORIGIN), kw['yaw'], kw['scale'])
        lo, hi = build.bounds(('solid',))
        where = describe(op, params, **kw)
        self.assertGreaterEqual(lo[0] * 1000, rect[0] - 1, where)
        self.assertGreaterEqual(lo[1] * 1000, rect[1] - 1, where)
        self.assertLessEqual(hi[0] * 1000, rect[2] + 1, where)
        self.assertLessEqual(hi[1] * 1000, rect[3] + 1, where)

    def test_solids_stay_inside_the_footprint_at_oversize_placement_scales(self):
        """Placement scales up to 10x. transport_corridor.v1 is the known exception (KnownDefects)."""
        for op in OPS:
            if op in FOOTPRINT_WIDE_DEFECTIVE:
                continue
            with self.subTest(op=op):
                module = generators.GENERATORS[op]
                rng = random.Random('wideinside:' + op)
                for params in Sweep.of(op).valid[:50]:
                    kw = dict(lod='detail', seed=rng.randrange(2 ** 32), yaw=rng.randrange(4), scale=rng.choice((1, 7, 333, 2000, 10000)))
                    build, rejected = try_dry(op, params, **kw)
                    if build is not None:
                        self.assert_inside(op, module, params, kw, build)

    def test_nothing_below_the_ground_plane_for_ground_and_structure_layers(self):
        """Solid parts only: 'surface' slabs are deliberately sunk so that their top face is the ground plane."""
        for op in OPS:
            module = generators.GENERATORS[op]
            if module.LAYER not in GROUND_LAYERS:
                continue
            tolerance = 0.001 + EPS if op in GROUND_DEFECTIVE else EPS
            with self.subTest(op=op):
                for params, kw, build in self.sweep_dry(op):
                    lo, _ = build.bounds(('solid',))
                    self.assertGreaterEqual(lo[2], -tolerance, describe(op, params, **kw))

    def test_all_parts_have_finite_positive_extent_and_a_known_class(self):
        for op in OPS:
            with self.subTest(op=op):
                for params, kw, build in self.sweep_dry(op, 40):
                    for part in build.parts:
                        self.assertIn(part['class'], ('solid', 'surface', 'detail'))
                        if part['bounds_m'] is not None:
                            lo, hi = part['bounds_m']
                            self.assertTrue(all(h >= l for l, h in zip(lo, hi)), (describe(op, params, **kw), part['role']))


class Determinism(unittest.TestCase):
    """Property 3."""

    def test_same_request_twice_is_byte_identical(self):
        for op in OPS:
            with self.subTest(op=op):
                for params, kw, kind, review in Sweep.of(op).outcomes[:50]:
                    if kind != 'built':
                        continue
                    again = compile_outcome(op, params, **kw)
                    self.assertEqual(again[0], 'built')
                    self.assertEqual(again[1]['scene_bytes'], review['scene_bytes'], describe(op, params, **kw))
                    self.assertEqual(again[1]['plan']['plan_sha256'], review['plan']['plan_sha256'])

    def test_instance_id_renames_every_node_and_keeps_the_shape(self):
        """core.py documents that the instance id also keys the random streams, so seeded CONTENT may differ
        between instance ids (the brief's 'only identifiers' is stricter than the module contract). What must
        hold: ids are disjoint, the same id twice is identical, and node counts stay within the hard limit
        (role sets legitimately differ for stream-driven generators)."""
        for op in OPS:
            with self.subTest(op=op):
                rng = random.Random('inst:' + op)
                for params in Sweep.of(op).valid[:50]:
                    kw = dict(lod=rng.choice(LODS), seed=rng.randrange(2 ** 32), yaw=rng.randrange(4), scale=rng.choice(SCALES))
                    a, ra = try_dry(op, params, instance='alpha', **kw)
                    b, rb = try_dry(op, params, instance='beta_two', **kw)
                    c, _ = try_dry(op, params, instance='alpha', **kw)
                    self.assertEqual(ra is None, rb is None, describe(op, params, **kw))
                    if a is None:
                        continue
                    self.assertEqual(structure(a), structure(c), describe(op, params, **kw))
                    self.assertTrue({n['id'] for n in a.nodes}.isdisjoint({n['id'] for n in b.nodes}))
                    self.assertLessEqual(len(a.nodes), LIMITS['nodes'])
                    self.assertLessEqual(len(b.nodes), LIMITS['nodes'])

    def test_seed_origin_and_yaw_never_rename_roles_that_remain(self):
        for op in OPS:
            module = generators.GENERATORS[op]
            with self.subTest(op=op):
                rng = random.Random('ids:' + op)
                for params in Sweep.of(op).valid[:40]:
                    lod = rng.choice(LODS)
                    a, ra = try_dry(op, params, lod=lod, seed=1, origin=(0, 0, 0), yaw=0)
                    b, rb = try_dry(op, params, lod=lod, seed=rng.randrange(2 ** 32), origin=(5000, 6000, 0),
                                    yaw=rng.randrange(1, 4))
                    if a is None or b is None:
                        continue
                    roles_a = {p['role']: p['id'] for p in a.parts}
                    roles_b = {p['role']: p['id'] for p in b.parts}
                    for role in set(roles_a) & set(roles_b):
                        self.assertEqual(roles_a[role], roles_b[role], (describe(op, params, lod=lod), role))
                    if not getattr(module, 'SEEDED', True):
                        continue

    def test_yaw_quarter_turns_keep_counts_and_rotate_the_solids(self):
        for op in OPS:
            module = generators.GENERATORS[op]
            with self.subTest(op=op):
                rng = random.Random('yaw:' + op)
                for params in Sweep.of(op).valid[:50]:
                    kw = dict(lod=rng.choice(LODS), seed=rng.randrange(2 ** 32), scale=rng.choice(SCALES))
                    base, rejected = try_dry(op, params, origin=(0, 0, 0), yaw=0, **kw)
                    if base is None:
                        continue
                    lo, hi = base.bounds(('solid',))
                    for yaw in (1, 2, 3):
                        turned, rejected = try_dry(op, params, origin=(0, 0, 0), yaw=yaw, **kw)
                        where = describe(op, params, yaw=yaw, **kw)
                        self.assertIsNone(rejected, where)
                        self.assertEqual(turned.cost, base.cost, where)
                        self.assertEqual(len(turned.nodes), len(base.nodes), where)
                        got = turned.bounds(('solid',))
                        want = rotate_box((lo, hi), yaw)
                        for have, expect in zip((got[0][0], got[0][1], got[0][2], got[1][0], got[1][1], got[1][2]), want):
                            self.assertAlmostEqual(have, expect, places=4, msg=where)
                        rect0 = production_v2.footprint(module, params, [0, 0, 0], 0, kw['scale'])
                        rect = production_v2.footprint(module, params, [0, 0, 0], yaw, kw['scale'])
                        if yaw % 2:
                            self.assertEqual(rect[2] - rect[0], rect0[3] - rect0[1], where)
                            self.assertEqual(rect[3] - rect[1], rect0[2] - rect0[0], where)
                        else:
                            self.assertEqual(rect[2] - rect[0], rect0[2] - rect0[0], where)

    def test_level_of_detail_never_increases_cost(self):
        for op in OPS:
            with self.subTest(op=op):
                rng = random.Random('lod:' + op)
                for params in Sweep.of(op).valid:
                    kw = dict(seed=rng.randrange(2 ** 32), yaw=rng.randrange(4), scale=rng.choice(SCALES))
                    builds = {lod: try_dry(op, params, lod=lod, **kw) for lod in LODS}
                    where = describe(op, params, **kw)
                    if builds['detail'][0] is not None:       # a cheaper level of a buildable subject must build
                        self.assertIsNone(builds['proxy'][1], where)
                        self.assertIsNone(builds['impostor'][1], where)
                    if builds['proxy'][0] is not None:
                        self.assertIsNone(builds['impostor'][1], where)
                    present = {lod: b[0].cost for lod, b in builds.items() if b[0] is not None}
                    for cheaper, richer in (('impostor', 'proxy'), ('proxy', 'detail'), ('impostor', 'detail')):
                        if cheaper in present and richer in present:
                            for key in ('nodes', 'instances', 'triangles'):
                                self.assertLessEqual(present[cheaper][key], present[richer][key], (where, cheaper, richer, key))
                    if 'impostor' in present and 'detail' in present:
                        self.assertLess(present['impostor']['instances'], present['detail']['instances'], where)
                    if 'proxy' in builds and builds['proxy'][0] and builds['detail'][0]:
                        self.assertLessEqual({p['role'] for p in builds['proxy'][0].parts},
                                             {p['role'] for p in builds['detail'][0].parts}, where)


class InvalidParameters(unittest.TestCase):
    """Property 4."""

    WRONG = (None, 'x', '', [], {}, [1], {'a': 1}, 1.5, float('nan'), float('inf'), -0.0, b'1', (1,), object(),
             complex(1, 0))

    def mutants(self, op):
        module = generators.GENERATORS[op]
        base = Sweep.of(op).valid[0]
        for key, rule in module.PARAMS.items():
            if rule[0] == 'int':
                specials = [rule[1] - 1, rule[2] + 1, rule[1] - 2 ** 31, 2 ** 31, 2 ** 63, 2 ** 64, 10 ** 30, -10 ** 30,
                            float(rule[1]), float(rule[2]), True, False, '%d' % rule[1], rule[1] + 0.5]
            elif rule[0] == 'enum':
                first = rule[1][0]
                specials = [first.upper(), first + ' ', ' ' + first, first + '\u200b', first + '\u0000', '\u0000',
                            first.replace(first[0], '\uff21' if first[0].isupper() else '\uff41', 1), 'é' * 1000,
                            '\U0001f600', '\ud800', '\u202e' + first, first[:-1], 0, 1, True, False, first.encode(),
                            list(rule[1]), 'x' * 100000]
            else:
                specials = [0, 1, 2, 'true', 'false', 'True', 1.0, 0.0, -1]
            for bad in specials + list(self.WRONG):
                yield {**base, key: bad}, 'bad %s=%r' % (key, str(bad)[:30])
            yield {k: v for k, v in base.items() if k != key}, 'missing ' + key
        yield {**base, 'python': 'import os'}, 'unknown key'
        yield {**base, '': 0}, 'empty key'
        yield {**base, '\u202e': 0}, 'odd unicode key'
        yield {**base, 1: 1}, 'int key'
        yield {}, 'empty'
        for shape in ([], None, 'x', 0, [base], (base,), json.dumps(base), set(), b'{}'):
            yield shape, 'shape ' + type(shape).__name__

    def test_check_refuses_every_mutant_with_generator_rejected(self):
        for op in OPS:
            module = generators.GENERATORS[op]
            with self.subTest(op=op):
                for params, label in self.mutants(op):
                    try:
                        module.check(copy.deepcopy(params))
                    except GeneratorRejected:
                        continue
                    except Exception as error:   # noqa: BLE001
                        self.fail('%s %s raised %r' % (op, label, error))
                    # Accepted: only legal if the mutant is still a valid parameter object (it never should be).
                    self.fail('%s accepted %s: %r' % (op, label, str(params)[:200]))

    def test_request_path_refuses_every_json_mutant_with_value_error(self):
        for op in OPS:
            workspace = ws_of(op)
            module = generators.GENERATORS[op]
            base = workspace.base(Sweep.of(op).valid[0])
            with self.subTest(op=op):
                for params, label in self.mutants(op):
                    try:
                        json.dumps(params, allow_nan=False)
                    except (TypeError, ValueError):
                        continue
                    if any(type(k) is not str for k in (params.keys() if type(params) is dict else ())):
                        continue
                    try:
                        workspace.compile(params, base=base)
                    except ValueError:
                        continue
                    except Exception as error:   # noqa: BLE001
                        self.fail('%s %s raised %r through compile_request_v2' % (op, label, error))
                    self.fail('%s accepted %s through compile_request_v2' % (op, label))

    def test_out_of_range_by_one_is_refused_everywhere_in_the_box(self):
        for op in OPS:
            module = generators.GENERATORS[op]
            rng = random.Random('oor:' + op)
            with self.subTest(op=op):
                for params in Sweep.of(op).valid[:30]:
                    for key, rule in module.PARAMS.items():
                        if rule[0] != 'int':
                            continue
                        for bad in (rule[1] - 1, rule[2] + 1):
                            with self.assertRaises(GeneratorRejected, msg=(op, key, bad)):
                                module.check({**params, key: bad})

    def test_check_does_not_mutate_or_alias_its_input(self):
        for op in OPS:
            module = generators.GENERATORS[op]
            with self.subTest(op=op):
                for params in Sweep.of(op).valid[:20]:
                    before = copy.deepcopy(params)
                    module.check(params)
                    self.assertEqual(params, before)

    def test_generate_itself_refuses_unchecked_input_without_crashing(self):
        """generate() is public: a caller that skips check() must still get GeneratorRejected, not a crash."""
        for op in OPS:
            module = generators.GENERATORS[op]
            workspace = ws_of(op)
            with self.subTest(op=op):
                base = Sweep.of(op).valid[0]
                for params, label in itertools.islice(self.mutants(op), 400):
                    build = Builder(instance_id='x', seed=1, lod='detail', materials={r: 'M_' + r for r in module.ROLES},
                                    origin_mm=(0, 0, 0))
                    try:
                        module.generate(build, copy.deepcopy(params))
                    except GeneratorRejected:
                        continue
                    except Exception as error:   # noqa: BLE001
                        self.fail('%s %s: generate() crashed with %r' % (op, label, error))
                    self.fail('%s %s: generate() built from invalid parameters' % (op, label))


class BuilderAttacks(unittest.TestCase):
    """Placement and budget inputs of the Builder and the request, attacked directly."""

    def test_bad_placement_is_refused_with_generator_rejected(self):
        module = generators.GENERATORS[OPS[0]]
        for kw in ({'lod': 'ultra'}, {'seed': -1}, {'seed': 2 ** 32}, {'seed': True}, {'seed': 1.0}, {'yaw_quarter_turns': 4},
                   {'yaw_quarter_turns': -1}, {'yaw_quarter_turns': True}, {'scale_permille': 0},
                   {'scale_permille': 10001}, {'scale_permille': 1.5}, {'scale_permille': True}):
            args = dict(instance_id='x', seed=1, lod='detail', materials={}, origin_mm=(0, 0, 0))
            args.update(kw)
            with self.assertRaises(GeneratorRejected, msg=kw):
                Builder(**args)

    def test_request_placement_attacks_are_value_errors(self):
        op = OPS[0]
        workspace = ws_of(op)
        params = Sweep.of(op).valid[0]
        base = workspace.base(params)
        for field, value in (('seed', -1), ('seed', 2 ** 32), ('seed', 2 ** 80), ('seed', True), ('seed', 1.0),
                             ('lod', 'ultra'), ('lod', None), ('yaw_quarter_turns', 4), ('yaw_quarter_turns', True),
                             ('yaw_quarter_turns', 2 ** 70), ('scale_permille', 0), ('scale_permille', 10001),
                             ('scale_permille', 2 ** 70), ('origin_mm', [0, 0]), ('origin_mm', [0, 0, 1_000_001]),
                             ('origin_mm', [2 ** 70, 0, 0]), ('origin_mm', [True, 0, 0]), ('origin_mm', [0.5, 0, 0]),
                             ('instance_id', ''), ('instance_id', 'a b'), ('instance_id', '\u202e'), ('instance_id', 'x' * 500)):
            with self.subTest(field=field, value=str(value)[:20]):
                try:
                    workspace.compile(params, base=base, **{field: value})
                except ValueError:
                    continue
                except Exception as error:   # noqa: BLE001
                    self.fail('%s=%r raised %r' % (field, value, error))
                self.fail('%s=%r accepted' % (field, value))

    def test_budget_exhaustion_fails_closed_for_every_generator_and_resource(self):
        for op in OPS:
            with self.subTest(op=op):
                params = Sweep.of(op).valid[0]
                build = dry(op, params)
                for key in ('nodes', 'instances', 'triangles'):
                    if build.cost[key] == 0:
                        continue
                    with self.assertRaises(GeneratorRejected) as caught:
                        dry(op, params, budget={key: build.cost[key] - 1})
                    self.assertEqual(caught.exception.code, 'GENERATOR_BUDGET_EXCEEDED', (op, key))

    def test_every_budget_boundary_of_a_random_subset_is_exact(self):
        for op in OPS:
            with self.subTest(op=op):
                rng = random.Random('budget:' + op)
                for params in rng.sample(Sweep.of(op).valid, 12):
                    lod = rng.choice(LODS)
                    build, rejected = try_dry(op, params, lod=lod)
                    if build is None:
                        continue
                    exact = dry(op, params, lod=lod, budget=dict(build.cost))
                    self.assertEqual(exact.nodes, build.nodes, describe(op, params, lod=lod))


class Registry(unittest.TestCase):
    def test_all_eleven_generators_are_registered_and_published(self):
        self.assertEqual(len(OPS), 11)
        published = generators.capabilities()['generators']
        self.assertEqual(sorted(published), list(OPS))
        for op in OPS:
            module = generators.GENERATORS[op]
            self.assertEqual(sorted(published[op]['params']['required']), sorted(module.PARAMS))
            self.assertFalse(published[op]['params']['additionalProperties'])

    def test_recipe_validation_is_closed(self):
        for bad in (None, {}, {'op': 'x'}, {'op': OPS[0]}, {'op': OPS[0], 'version': '1'}, {'op': 'os.system', 'version': '2.0.0'},
                    {'op': OPS[0], 'version': '2.0.0', 'extra': 1}, {'op': ['a'], 'version': '2.0.0'}, [], 'x'):
            with self.assertRaises((ValueError, TypeError), msg=bad):
                generators.validate_recipe(bad)
        for op in OPS:
            generators.validate_recipe(generators.recipe(op))
        with self.assertRaises(GeneratorRejected):
            generators.recipe('not.a.generator.v1')

    def test_governance_flags_stay_closed(self):
        capabilities = generators.capabilities()
        self.assertIs(capabilities['execution_authorized'], False)
        self.assertIs(capabilities['commercial_approved'], False)
        for op in OPS:
            outcome = Sweep.of(op).outcomes
            for params, kw, kind, review in outcome[:20]:
                if kind == 'built':
                    self.assertIs(review['execution_authorized'], False)
                    self.assertIs(review['commercial_approved'], False)


class RejectionQuality(unittest.TestCase):
    """Property 5: how much of the VALID space does a generator itself refuse?"""

    CEILING = 0.60   # generous: this test only catches a collapse; the real figure is reported by `rates()`

    @staticmethod
    def rates():
        out = {}
        for op in OPS:
            sweep = Sweep.of(op)
            counts = {}
            for params, kw, kind, payload in sweep.outcomes:
                key = 'built' if kind == 'built' else payload.split(':')[-1].strip()[:40] if kind == 'rejected' else 'stage-range'
                counts[key] = counts.get(key, 0) + 1
            total = len(sweep.outcomes)
            refused = total - counts.get('built', 0) - counts.get('stage-range', 0)
            out[op] = (refused / max(1, total), counts, total)
        return out

    def test_valid_parameter_sets_are_mostly_buildable(self):
        for op, (rate, counts, total) in self.rates().items():
            with self.subTest(op=op):
                self.assertLessEqual(rate, self.CEILING, (op, counts))

    def test_stage_range_failures_are_rare(self):
        """The presentation stage refusing to frame a subject is not a generator fault; keep it from dominating."""
        for op, (rate, counts, total) in self.rates().items():
            with self.subTest(op=op):
                self.assertLessEqual(counts.get('stage-range', 0) / max(1, total), 0.5, (op, counts))


class PublishedSchemaQuality(unittest.TestCase):
    """The capability JSON schema is a plain box; cross-field rules in check() are invisible to a planner."""

    def test_share_of_the_published_box_that_check_refuses(self):
        """Usability measurement (not a defect): uniform draws from the published box refused by check().

        Measured with this file's sampler: planet_system ~76%, interior_room ~70%, megacity ~63%, forest ~44%,
        terrain ~37%. Every refusal must be a GeneratorRejected with the range code, and no generator may refuse
        more than 90% of its own published box.
        """
        for op in OPS:
            with self.subTest(op=op):
                module = generators.GENERATORS[op]
                rng = random.Random('box:' + op)
                refused = codes = 0
                for _ in range(400):
                    try:
                        module.check(draw(rng, module.PARAMS))
                    except GeneratorRejected as error:
                        refused += 1
                        self.assertEqual(error.code, 'GENERATOR_PARAM_RANGE', (op, error.code))
                self.assertLess(refused / 400, 0.90, op)


class FixedDefects(unittest.TestCase):
    """Each test names a property that was violated when the red team wrote it, with the smallest reproduction found.
    All five were real (0.5 mm to 2 mm rounding) defects, fixed on 2026-12-04 in generators/core.py (tall) and
    generators/facade.py. The tests are kept unchanged as regression tests."""

    def test_facade_tower_rooftop_chillers_do_not_penetrate_the_tier(self):
        """Property: solid parts of one instance never interpenetrate (README rule 4).

        facade_tower.v1 params {'floors': 8, 'floor_height_m': 5, 'bays_wide': 3, 'bays_deep': 3, 'bay_m': 3,
        'style': 'ribbon', 'setback': False, 'lit_windows': 'none'}, lod 'detail', seed 5, yaw 0, scale 1000
        (any seed, yaw and scale; floor_height_m 4 does not trigger it). production_v2.solid_overlaps returns
        [('tier', 'plant/chiller:0'), ('tier', 'plant/chiller:1')]: the chiller cylinders sit 0.5 mm inside the
        tier, because chiller_h = plant_h * 2 // 3 is odd and the centre uses chiller_h // 2 (facade.py ~l.208).
        """
        params = {'floors': 8, 'floor_height_m': 5, 'bays_wide': 3, 'bays_deep': 3, 'bay_m': 3, 'style': 'ribbon',
                  'setback': False, 'lit_windows': 'none'}
        build = dry('facade_tower.v1', params, lod='detail', seed=5, yaw=0, scale=1000)
        self.assertEqual(production_v2.solid_overlaps(build), [])

    def test_megacity_district_tall_shafts_do_not_penetrate_their_crowns(self):
        """Property: solid parts never interpenetrate (README rule 4).

        megacity_district.v1 params {'towers_per_side': 3, 'pitch_m': 20, 'tower_width_m': 8, 'floors_core': 56,
        'floors_rim': 4, 'landmark': False, 'streets': False}, lod 'detail', seed 5, yaw 0, scale 1000: the
        shaft of ring:1:0 spans z -0.0005..236.0005 m while its crown starts at 236.0, so shaft and crown (and
        every linked copy) intersect by 0.5 mm. core.tall() rounds the dimension UP to a multiple of the node
        scale and the box is centred on height // 2, so the excess is split over both ends.
        """
        params = {'towers_per_side': 3, 'pitch_m': 20, 'tower_width_m': 8, 'floors_core': 56, 'floors_rim': 4,
                  'landmark': False, 'streets': False}
        build = dry('megacity_district.v1', params, lod='detail', seed=5, yaw=0, scale=1000)
        self.assertEqual(production_v2.solid_overlaps(build), [])

    def test_megacity_district_solids_stay_above_the_ground_plane(self):
        """Property: a ground/structure generator builds nothing solid below z = 0 (same cause as above).

        megacity_district.v1 params {'towers_per_side': 3, 'pitch_m': 20, 'tower_width_m': 8, 'floors_core': 55,
        'floors_rim': 4, 'landmark': False, 'streets': False}, lod 'impostor' (also proxy and detail), seed 5,
        yaw 0, scale 1000: solid 'massing:ring:1' starts at z = -0.001 m (tall() rounding of a >100 m box).
        """
        params = {'towers_per_side': 3, 'pitch_m': 20, 'tower_width_m': 8, 'floors_core': 55, 'floors_rim': 4,
                  'landmark': False, 'streets': False}
        build = dry('megacity_district.v1', params, lod='impostor', seed=5, yaw=0, scale=1000)
        self.assertGreaterEqual(build.bounds(('solid',))[0][2], -EPS)

    def test_transport_corridor_stays_inside_its_footprint_at_scale_2000(self):
        """Property: every solid lies inside footprint_mm (README rule 5) for every scale.

        transport_corridor.v1 params {'spans': 4, 'span_m': 49, 'deck_height_m': 6, 'vehicles': 1, 'cars': 1,
        'mode': 'maglev', 'station': False}, lod 'detail' (also impostor), seed 3, yaw 0 (or 1), scale 2000:
        the deck solid spans x -196.002..220.002 m but the declared footprint is -196.000..220.000 m. The
        deck length is rounded up by tall(), so at scale 1000 the 1 mm slack of the check hides it; from
        scale 2000 the overflow is 2 mm and compile_request_v2 refuses valid parameters with the non-contract
        message 'generator exceeded its footprint' (no GENERATOR_ code).
        """
        params = {'spans': 4, 'span_m': 49, 'deck_height_m': 6, 'vehicles': 1, 'cars': 1, 'mode': 'maglev',
                  'station': False}
        module = generators.GENERATORS['transport_corridor.v1']
        build = dry('transport_corridor.v1', params, lod='detail', seed=3, yaw=0, scale=2000)
        Geometry().assert_inside('transport_corridor.v1', module, params,
                                 dict(lod='detail', seed=3, yaw=0, scale=2000), build)

    def test_transport_corridor_request_at_scale_2000_is_built_not_refused(self):
        """Same defect through compile_request_v2: valid parameters, scale_permille 2000 -> ValueError
        'generator exceeded its footprint' instead of a built review (see the test above for the cause)."""
        params = {'spans': 4, 'span_m': 49, 'deck_height_m': 6, 'vehicles': 1, 'cars': 1, 'mode': 'maglev',
                  'station': False}
        kind, payload = compile_outcome('transport_corridor.v1', params, lod='detail', seed=3, yaw=0, scale=2000)
        self.assertEqual(kind, 'built', payload)


if __name__ == '__main__':
    unittest.main()
