"""Contract and structural tests for water_body.v1 (offline: no renderer, no network, no provider)."""
import itertools
import unittest
from pathlib import Path

from musitu_studio.studio.asset_intelligence import production_v2
from musitu_studio.studio.asset_intelligence.generators import core, water
from generator_contract import GeneratorContract

TOL = 1e-6          # metres, the same tolerance as core.overlap
MM = 0.001

RIVER = {'kind': 'river', 'size_m': 80, 'depth_steps': 2, 'structures': 2, 'props': 4, 'state': 'choppy', 'edge': 'soft'}
LAKE = {'kind': 'lake', 'size_m': 80, 'depth_steps': 2, 'structures': 2, 'props': 4, 'state': 'choppy', 'edge': 'soft'}
COAST = {'kind': 'coast', 'size_m': 80, 'depth_steps': 3, 'structures': 2, 'props': 4, 'state': 'choppy', 'edge': 'soft'}
HARBOUR = {'kind': 'harbour', 'size_m': 80, 'depth_steps': 2, 'structures': 2, 'props': 5, 'state': 'choppy', 'edge': 'hard'}
BASES = {'river': RIVER, 'lake': LAKE, 'coast': COAST, 'harbour': HARBOUR}
MIN = {'size_m': 40, 'depth_steps': 1, 'structures': 0, 'props': 0, 'state': 'calm', 'edge': 'soft'}
MAX = {'size_m': 100, 'depth_steps': 4, 'structures': 3, 'props': 6, 'state': 'storm', 'edge': 'hard'}

BANK_ROLES = ('bank', 'shore', 'beach', 'dune', 'cliff', 'land', 'wall', 'mole', 'island')
SOLID_MATERIALS = {'M_' + r for r in ('bank', 'bed', 'sand', 'stone', 'structure', 'accent')}


def make_cases():
    cases = [dict(p) for p in BASES.values()]
    for kind in water.KINDS:
        cases.append({**BASES[kind], **MIN, 'kind': kind})
        cases.append({**BASES[kind], **MAX, 'kind': kind} if kind != 'river' else {**BASES[kind], **MAX, 'structures': 3, 'size_m': 100})
        for state in water.STATES:
            cases.append({**BASES[kind], 'state': state, 'edge': 'hard' if state == 'storm' else 'soft'})
    cases.append({**RIVER, 'size_m': 40, 'structures': 2, 'props': 6, 'depth_steps': 4})
    cases.append({**RIVER, 'size_m': 60, 'structures': 3, 'props': 1, 'depth_steps': 1, 'state': 'storm'})
    cases.append({**COAST, 'edge': 'hard', 'structures': 3, 'props': 6, 'depth_steps': 1})
    cases.append({**LAKE, 'size_m': 41, 'props': 1, 'structures': 1})              # odd size: units stay even
    cases.append({**HARBOUR, 'size_m': 43, 'structures': 1, 'props': 6, 'edge': 'soft'})
    cases.append({**HARBOUR, 'structures': 0, 'props': 1})
    unique = []
    for case in cases:
        if case not in unique:
            unique.append(case)
    return unique


def boxes(build, role):
    """World boxes of a role: the prototype plus every linked copy of its grids."""
    out = []
    for part in build.parts:
        if part['role'] == role and part['bounds_m'] is not None:
            out.append(part['bounds_m'])
        elif part['role'].startswith(role + '/copies'):
            out.extend(part['copies'])
    return out


def part(build, role):
    return next(p for p in build.parts if p['role'] == role)


def node_of(build, p):
    return next(n for n in build.nodes if n['id'] == p['id'])


def material(build, p):
    return node_of(build, p).get('material')


def first_roles(build, prefix):
    return [p for p in build.parts if p['role'].startswith(prefix)]


def horizontal_water(build):
    """(role, z in metres) of every horizontal water plane (the falls are vertical)."""
    out = []
    for p in build.parts:
        if p['op'] == 'plane.v1' and material(build, p) == 'M_water':
            lo, hi = p['bounds_m']
            if abs(hi[2] - lo[2]) < TOL:
                out.append((p['role'], lo[2]))
    return out


def bank_tops(build):
    return [(p['role'], p['bounds_m'][1][2]) for p in build.parts
            if p['class'] == 'solid' and p['role'].startswith(BANK_ROLES) and p['bounds_m'] is not None]


def crest_boxes(build):
    return boxes(build, 'crest')


def xy_overlap(a, b):
    return a[0][0] < b[1][0] - TOL and b[0][0] < a[1][0] - TOL and a[0][1] < b[1][1] - TOL and b[0][1] < a[1][1] - TOL


class WaterContract(GeneratorContract, unittest.TestCase):
    OP = 'water_body.v1'
    CASES = make_cases()
    BAD = [{**RIVER, 'kind': 'ocean'}, {**RIVER, 'state': 'tsunami'}, {**RIVER, 'edge': 'sandy'},
           {**RIVER, 'size_m': 39}, {**RIVER, 'size_m': 101}, {**RIVER, 'depth_steps': 0}, {**RIVER, 'depth_steps': 5},
           {**RIVER, 'structures': -1}, {**RIVER, 'structures': 4}, {**RIVER, 'props': 7}, {**RIVER, 'props': -1},
           {**RIVER, 'size_m': 40, 'structures': 3},       # three weirs need four reaches
           {**RIVER, 'size_m': 59, 'structures': 3},
           {**RIVER, 'size_m': 80.0}, {**RIVER, 'props': True}, {**RIVER, 'kind': None}, {**LAKE, 'props': 2.5},
           {**HARBOUR, 'depth_steps': '2'}, {**COAST, 'state': 'Calm'}]

    def dry(self, params, lod='detail', **kw):
        return self.ws.dry(params, lod=lod, **kw)[0]

    # ---- the water level ------------------------------------------------------------------------------
    def test_surface_is_above_the_bed_and_below_every_bank(self):
        for params in self.CASES:
            for lod in core.LODS:
                for seed in (2099, 5):
                    build = self.dry(params, lod, seed=seed)
                    bed_top = part(build, 'bed')['bounds_m'][1][2]
                    self.assertAlmostEqual(bed_top, water.BED_T * MM)
                    levels = horizontal_water(build)
                    tops = bank_tops(build)
                    self.assertTrue(levels and tops, (params, lod))
                    for role, z in levels:
                        self.assertGreater(z, bed_top + MM, (params, lod, role))
                    self.assertLess(max(z for _, z in levels), min(t for _, t in tops), (params, lod, seed))
                    # water planes are class surface, never solid
                    for p in build.parts:
                        if p['op'] == 'plane.v1' and material(build, p) == 'M_water':
                            self.assertEqual(p['class'], 'surface')

    def test_still_water_level_is_bed_plus_depth_steps(self):
        for params in self.CASES:
            if params['kind'] == 'river':
                continue
            build = self.dry(params)
            (role, z), = horizontal_water(build)
            self.assertEqual(role, 'water')
            self.assertAlmostEqual(z, (water.BED_T + params['depth_steps'] * water.STEP) * MM)
            self.assertEqual(water.surface_mm(params), water.BED_T + params['depth_steps'] * water.STEP)

    def test_deeper_water_stands_higher(self):
        for kind in water.KINDS:
            levels = [horizontal_water(self.dry({**BASES[kind], 'depth_steps': d, 'structures': 0}))[0][1] for d in (1, 2, 3, 4)]
            self.assertEqual(levels, sorted(set(levels)), kind)

    def test_river_reach_levels_step_down_at_each_weir(self):
        for params in self.CASES:
            if params['kind'] != 'river':
                continue
            for seed in (1, 2099, 77):
                build = self.dry(params, seed=seed)
                reaches = sorted((int(r.split(':')[1]), z) for r, z in horizontal_water(build) if r.startswith('water:'))
                self.assertEqual(len(reaches), water._reaches(params))
                zs = [z for _, z in reaches]
                drops = [round((a - b) / (water.DROP * MM)) for a, b in zip(zs, zs[1:])]
                self.assertTrue(all(d in (0, 1) for d in drops), (params, seed, drops))     # flows downhill, one step at a time
                self.assertEqual(sum(drops), params['structures'])
                self.assertEqual(len(first_roles(build, 'fall:')), params['structures'])
                low = min(zs)
                self.assertAlmostEqual(low, water.surface_mm(params) * MM)
                for k, z in reaches:
                    weirs = [p for p in build.parts if p['role'] == 'weir:%d' % k]
                    bed = (z - params['depth_steps'] * water.STEP * MM)
                    if weirs:
                        self.assertAlmostEqual(weirs[0]['bounds_m'][1][2], bed)
                    else:
                        self.assertAlmostEqual(bed, water.BED_T * MM)

    def test_falls_are_vertical_water_sheets_between_the_two_levels(self):
        build = self.dry({**RIVER, 'structures': 2, 'size_m': 100})
        levels = dict(horizontal_water(build))
        falls = first_roles(build, 'fall:')
        self.assertEqual(len(falls), 2)
        for p in falls:
            j = int(p['role'].split(':')[1])
            lo, hi = p['bounds_m']
            self.assertEqual(p['class'], 'surface')
            self.assertAlmostEqual(lo[2], levels['water:%d' % (j + 1)])
            self.assertAlmostEqual(hi[2], levels['water:%d' % j])
            self.assertLess(hi[0] - lo[0], 1e-9)         # a vertical sheet

    # ---- waves ----------------------------------------------------------------------------------------
    def test_crest_count_orders_calm_choppy_storm_for_every_kind(self):
        for kind in water.KINDS:
            for size, depth in ((40, 1), (80, 3), (100, 4)):
                counts = []
                for state in water.STATES:
                    params = {**BASES[kind], 'size_m': size, 'depth_steps': depth, 'state': state}
                    build = self.dry(params)
                    found = crest_boxes(build)
                    counts.append(len(found))
                    self.assertEqual(len(found), water.crest_count(params), params)
                self.assertLess(counts[0], counts[1], (kind, size))
                self.assertLess(counts[1], counts[2], (kind, size))
                self.assertGreater(min(counts), 0)

    def test_crest_height_follows_the_state_and_stays_above_the_bed(self):
        for params in self.CASES:
            build = self.dry(params)
            found = crest_boxes(build)
            self.assertTrue(found, params)
            levels = [z for _, z in horizontal_water(build)]
            height = water.CREST[params['state']] * MM
            for lo, hi in found:
                # The crown stands exactly `height` above one of the water levels of the feature.
                self.assertTrue(any(abs(hi[2] - (z + height)) < TOL for z in levels), (params, hi[2]))
                self.assertGreater(lo[2], water.BED_T * MM + MM, params)
        for kind in water.KINDS:
            crowns = []
            for state in water.STATES:
                build = self.dry({**BASES[kind], 'state': state})
                crowns.append(max(b[1][2] for b in crest_boxes(build)) - dict(horizontal_water(build)).get('water', 0))
            if kind != 'river':
                self.assertLess(crowns[0], crowns[1], kind)
                self.assertLess(crowns[1], crowns[2], kind)
        self.assertLess(water.CREST['storm'], water.STEP)      # a crest never reaches the bed

    def test_crests_exist_only_at_detail_level(self):
        for params in self.CASES:
            self.assertEqual(crest_boxes(self.dry(params, 'impostor')), [])
            self.assertEqual(crest_boxes(self.dry(params, 'proxy')), [])
            stats = self.ws.dry(params)[1]
            self.assertEqual(stats['crests'], len(crest_boxes(self.dry(params))))
            self.assertEqual(self.ws.dry(params, lod='proxy')[1]['crests'], 0)

    def test_coast_rows_close_up_towards_the_shore(self):
        for state, rows in (('calm', 3), ('choppy', 4), ('storm', 5)):
            for size in (40, 100):
                for seed in (1, 2099):
                    build = self.dry({**COAST, 'size_m': size, 'state': state}, seed=seed)
                    ys = sorted({round((lo[1] + hi[1]) / 2, 4) for lo, hi in crest_boxes(build)}, reverse=True)   # shore is at +Y
                    self.assertEqual(len(ys), rows, (state, size))
                    gaps = [a - b for a, b in zip(ys, ys[1:])]
                    self.assertTrue(all(g2 > g1 for g1, g2 in zip(gaps, gaps[1:])), (state, size, gaps))
                    shore = min(p['bounds_m'][0][1] for p in build.parts if p['role'] in ('beach:0', 'cliff:ledge'))
                    self.assertTrue(all(y < shore for y in ys))

    def test_crests_are_clean_of_solids_and_each_other(self):
        for params in self.CASES:
            for seed in (2099, 3):
                build = self.dry(params, seed=seed)
                found = crest_boxes(build)
                for a, b in itertools.combinations(found, 2):
                    self.assertFalse(core.overlap(a, b), (params, seed))
                for role, box in build.solid_boxes():
                    for crest in found:
                        self.assertFalse(core.overlap(crest, box), (params, seed, role))
                # and they lie on the water, inside the footprint
                width, depth = water.footprint_mm(params)
                for lo, hi in found:
                    self.assertGreaterEqual(lo[0] * 1000, -width / 2 - 1)
                    self.assertLessEqual(hi[0] * 1000, width / 2 + 1)
                    self.assertGreaterEqual(lo[1] * 1000, -depth / 2 - 1)
                    self.assertLessEqual(hi[1] * 1000, depth / 2 + 1)

    # ---- classes, roles and the footprint ---------------------------------------------------------------
    def test_part_classes_and_roles(self):
        for params in self.CASES:
            build = self.dry(params)
            for p in build.parts:
                if p['op'] == 'group.v1':
                    continue
                node = node_of(build, p) if p['op'] != 'grid_instances.v1' else None
                if node is None:
                    continue
                mat = node['material']
                if mat == 'M_water':
                    self.assertEqual((p['op'], p['class']), ('plane.v1', 'surface'), (params, p['role']))
                elif mat == 'M_foam':
                    self.assertEqual(p['class'], 'detail', (params, p['role']))
                else:
                    self.assertIn(mat, SOLID_MATERIALS, (params, p['role']))
                    self.assertEqual(p['class'], 'solid', (params, p['role']))
            for p in build.parts:       # a grid inherits the class of its prototype
                if p['op'] == 'grid_instances.v1':
                    proto = p['role'].split('/copies')[0]
                    self.assertEqual(p['class'], part(build, proto)['class'], p['role'])
            used = {material(build, p) for p in build.parts if p['op'] not in ('group.v1', 'grid_instances.v1')}
            self.assertTrue({'M_water', 'M_bed'} <= used)
            self.assertLessEqual(used, {'M_' + r for r in water.ROLES})

    def test_every_part_lies_inside_the_footprint_at_every_level(self):
        for params in self.CASES:
            width, depth = water.footprint_mm(params)
            for lod in core.LODS:
                build = self.dry(params, lod)
                lo, hi = build.bounds()
                self.assertGreaterEqual(lo[0] * 1000, -width / 2 - 1, (params, lod))
                self.assertLessEqual(hi[0] * 1000, width / 2 + 1, (params, lod))
                self.assertGreaterEqual(lo[1] * 1000, -depth / 2 - 1, (params, lod))
                self.assertLessEqual(hi[1] * 1000, depth / 2 + 1, (params, lod))
                self.assertAlmostEqual(lo[2], 0.0)
                self.assertLess(hi[2], 20.0)

    def test_footprint_formula(self):
        self.assertEqual(water.footprint_mm({**RIVER, 'size_m': 40}), (40000, 26600 // 200 * 200))
        self.assertEqual(water.footprint_mm({**RIVER, 'size_m': 100}), (100000, 66600 // 200 * 200))
        self.assertEqual(water.footprint_mm({**HARBOUR, 'size_m': 100}), (100000, 80000))
        for params in self.CASES:
            width, depth = water.footprint_mm(params)
            self.assertEqual(width, params['size_m'] * 1000)
            self.assertEqual(depth % 200, 0)

    # ---- levels of detail and budgets ---------------------------------------------------------------------
    def test_impostor_is_surface_plus_one_or_two_bank_volumes(self):
        for params in self.CASES:
            build = self.dry(params, 'impostor')
            solids = [p for p in build.parts if p['class'] == 'solid' and p['role'] != 'bed']
            self.assertIn(len(solids), (1, 2), (params, [p['role'] for p in solids]))
            planes = [p for p in build.parts if p['class'] == 'surface']
            self.assertEqual(len(planes), 1, params)
            self.assertLessEqual(build.cost['nodes'], 6, params)
            self.assertEqual(self.ws.dry(params, lod='impostor')[0].cost['instances'], 1 + 1 + len(solids))

    def test_proxy_drops_the_small_things_and_detail_adds_them_as_grids(self):
        for params in self.CASES:
            proxy, detail = self.dry(params, 'proxy'), self.dry(params)
            proxy_roles, detail_roles = {p['role'] for p in proxy.parts}, {p['role'] for p in detail.parts}
            self.assertLess(proxy_roles, detail_roles, params)
            extra = detail_roles - proxy_roles
            self.assertTrue(any(r.startswith('crest') for r in extra), params)
            self.assertTrue(any(r.startswith('foam') for r in extra), params)
            self.assertGreater(detail.cost['instances'], proxy.cost['instances'], params)
            self.assertGreater(proxy.cost['instances'], self.dry(params, 'impostor').cost['instances'], params)
            self.assertGreaterEqual(proxy.cost['triangles'], self.dry(params, 'impostor').cost['triangles'])

    def test_worst_case_stays_inside_60_nodes_and_110_instances(self):
        worst = [0, 0, 0]
        count = 0
        for kind, size, depth, structures, props, state, edge in itertools.product(
                water.KINDS, (40, 61, 100), (1, 4), (0, 1, 2, 3), (0, 1, 6), water.STATES, ('soft', 'hard')):
            params = {'kind': kind, 'size_m': size, 'depth_steps': depth, 'structures': structures, 'props': props,
                      'state': state, 'edge': edge}
            try:
                water.check(dict(params))
            except core.GeneratorRejected:
                continue
            for seed in (1, 2099):
                cost = self.dry(params, seed=seed).cost
                count += 1
                worst = [max(a, b) for a, b in zip(worst, (cost['nodes'], cost['instances'], cost['triangles']))]
                self.assertLessEqual(cost['nodes'], 60, params)
                self.assertLessEqual(cost['instances'], 110, params)
        self.assertGreater(count, 500)
        self.assertLessEqual(worst[2], 100_000 - 2000)

    def test_solids_never_interpenetrate_on_the_extreme_grid(self):
        count = 0
        for kind, size, depth, structures, props, state, edge in itertools.product(
                water.KINDS, (40, 63, 100), (1, 4), (0, 3), (0, 6), ('storm',), ('soft', 'hard')):
            params = {'kind': kind, 'size_m': size, 'depth_steps': depth, 'structures': structures, 'props': props,
                      'state': state, 'edge': edge}
            try:
                water.check(dict(params))
            except core.GeneratorRejected:
                continue
            for seed in (1, 2, 2099):
                for lod in ('proxy', 'detail'):
                    self.assertEqual(production_v2.solid_overlaps(self.dry(params, lod, seed=seed)), [], (params, lod, seed))
                    count += 1
        self.assertGreater(count, 100)

    # ---- features ------------------------------------------------------------------------------------------
    def test_feature_counts_follow_the_parameters(self):
        for n in range(0, 4):
            for props in (0, 1, 3, 6):
                river = self.dry({**RIVER, 'structures': n, 'props': props})
                self.assertEqual(len(first_roles(river, 'fall:')), n)
                self.assertEqual(len(boxes(river, 'stone')), props)
                lake = self.dry({**LAKE, 'structures': n, 'props': props})
                self.assertEqual(bool(first_roles(lake, 'island')), props > 0)
                self.assertEqual(bool(first_roles(lake, 'jetty:deck')), n > 0)
                self.assertEqual(len(boxes(lake, 'jetty:post')), 2 * (n + 1) if n else 0)
                coast = self.dry({**COAST, 'structures': n, 'props': props})
                self.assertEqual(len(boxes(coast, 'breakwater')), n)
                self.assertEqual(len(boxes(coast, 'buoy')), props)
                harbour = self.dry({**HARBOUR, 'structures': n, 'props': props})
                self.assertEqual(len(boxes(harbour, 'pier')), n)
                self.assertEqual(len(boxes(harbour, 'pier:pile')), 3 * n)
                self.assertEqual(len(boxes(harbour, 'boat:hull')), props)
                self.assertEqual(len(boxes(harbour, 'boat:cabin')), props)
                self.assertEqual(len(boxes(harbour, 'post')), 7)

    def test_stepping_stones_stand_in_the_channel_between_bed_and_air(self):
        build = self.dry({**RIVER, 'props': 6, 'structures': 1})
        stones = boxes(build, 'stone')
        self.assertEqual(len(stones), 6)
        levels = sorted(z for _, z in horizontal_water(build))
        for lo, hi in stones:
            self.assertTrue(any(abs(hi[2] - (z + 0.2)) < TOL for z in levels))     # 200 mm of dry top
        for a, b in itertools.combinations(stones, 2):
            self.assertFalse(core.overlap(a, b))

    def test_posts_and_piles_touch_what_they_carry(self):
        build = self.dry({**HARBOUR, 'structures': 3, 'props': 2})
        deck = boxes(build, 'pier')
        self.assertEqual(len(deck), 3)
        for lo, hi in boxes(build, 'pier:pile'):
            self.assertAlmostEqual(lo[2], water.BED_T * MM)
            self.assertAlmostEqual(hi[2], deck[0][0][2])
            self.assertTrue(any(d[0][0] < (lo[0] + hi[0]) / 2 < d[1][0] and d[0][1] < (lo[1] + hi[1]) / 2 < d[1][1] for d in deck))
        quay = part(build, 'land')['bounds_m'][1][2]
        for lo, hi in boxes(build, 'post'):
            self.assertAlmostEqual(lo[2], quay)
        lake = self.dry({**LAKE, 'structures': 3})
        deck = part(lake, 'jetty:deck')['bounds_m']
        for lo, hi in boxes(lake, 'jetty:post'):
            self.assertAlmostEqual(lo[2], water.BED_T * MM)
            self.assertAlmostEqual(hi[2], deck[0][2])

    def test_boats_float_between_the_piers(self):
        for seed in (1, 2, 3, 4, 2099):
            build = self.dry({**HARBOUR, 'structures': 3, 'props': 6}, seed=seed)
            levels = dict(horizontal_water(build))['water']
            hulls = boxes(build, 'boat:hull')
            self.assertEqual(len(hulls), 6)
            for lo, hi in hulls:
                self.assertLess(lo[2], levels)           # the hull sits in the water
                self.assertGreater(hi[2], levels)
                self.assertGreater(lo[2], water.BED_T * MM)
            self.assertEqual(production_v2.solid_overlaps(build), [])

    def test_stone_edge_changes_the_bank_material_not_the_shape(self):
        for kind in water.KINDS:
            soft = self.dry({**BASES[kind], 'edge': 'soft', 'structures': 0, 'props': 0})
            hard = self.dry({**BASES[kind], 'edge': 'hard', 'structures': 0, 'props': 0})
            mats_soft = {material(soft, p) for p in soft.parts if p['op'] == 'box.v1'}
            mats_hard = {material(hard, p) for p in hard.parts if p['op'] == 'box.v1'}
            self.assertNotIn('M_stone', mats_soft, kind)
            self.assertIn('M_stone', mats_hard, kind)
            if kind != 'coast':     # a cliff adds a grass cap; every other kind only swaps the material
                self.assertEqual([p['role'] for p in soft.parts], [p['role'] for p in hard.parts], kind)
        beach, cliff = self.dry({**COAST, 'edge': 'soft'}), self.dry({**COAST, 'edge': 'hard'})
        self.assertTrue(first_roles(beach, 'beach') and first_roles(beach, 'dune') and not first_roles(beach, 'cliff'))
        self.assertTrue(first_roles(cliff, 'cliff:cap') and not first_roles(cliff, 'beach'))
        self.assertGreater(max(b[1][2] for b in boxes(cliff, 'cliff:face')), max(b[1][2] for b in boxes(beach, 'dune')))

    # ---- the seed -------------------------------------------------------------------------------------------
    def test_seed_moves_the_layout_but_not_the_counts_or_levels(self):
        for kind in water.KINDS:
            params = {**BASES[kind], 'structures': 2, 'props': 5}       # 5 boats: four in a row and one behind
            layouts, shapes = set(), set()
            for seed in range(1, 13):
                build = self.dry(params, seed=seed)
                layouts.add(tuple(tuple(map(tuple, b)) for _, b in build.solid_boxes()))
                levels = sorted(round(z, 6) for _, z in horizontal_water(build))
                # A river's weirs move with the seed, so its node count and its level multiset may differ by a few
                # nodes; the crest count and the lowest and highest water level never do.
                shapes.add((len(crest_boxes(build)), levels[0], levels[-1]) if kind == 'river' else
                           (build.cost['nodes'], build.cost['instances'], len(crest_boxes(build)), tuple(levels)))
                self.assertLessEqual(build.cost['nodes'], 60)
            self.assertGreater(len(layouts), 1, kind)              # the seed does matter for every kind
            self.assertEqual(len(shapes), 1, (kind, shapes))

    def test_seed_changes_the_river_meander_and_the_weir_joints(self):
        joints, centres = set(), set()
        for seed in range(1, 30):
            build = self.dry({**RIVER, 'structures': 1, 'props': 0}, seed=seed)
            joints.add(tuple(sorted(p['role'] for p in build.parts if p['role'].startswith('fall:'))))
            centres.add(tuple(round((p['bounds_m'][0][1] + p['bounds_m'][1][1]) / 2, 3) for p in build.parts
                              if p['role'].startswith('water:') and not p['role'].startswith('water:fall')))
        self.assertGreater(len(joints), 1)
        self.assertGreater(len(centres), 1)

    def test_river_reaches_overlap_in_width_so_the_channel_is_connected(self):
        for params in (RIVER, {**RIVER, 'size_m': 100}, {**RIVER, 'size_m': 40, 'structures': 0, 'props': 0}):
            for seed in range(1, 10):
                build = self.dry(params, seed=seed)
                planes = sorted((p['bounds_m'] for p in build.parts if p['role'].startswith('water:') and p['op'] == 'plane.v1'
                                 and p['bounds_m'][1][0] - p['bounds_m'][0][0] > TOL),
                                key=lambda b: b[0][0])
                for a, b in zip(planes, planes[1:]):
                    self.assertAlmostEqual(a[1][0], b[0][0])                       # reaches abut along X
                    self.assertGreater(min(a[1][1], b[1][1]) - max(a[0][1], b[0][1]), 0.2 * (a[1][1] - a[0][1]))

    # ---- source hygiene --------------------------------------------------------------------------------------
    def test_source_uses_no_randomness_clock_floats_or_trigonometry(self):
        source = Path(water.__file__).read_text()
        for forbidden in ('import random', 'import time', 'hash(', 'math.', 'import math', 'uuid', 'os.', 'open('):
            self.assertNotIn(forbidden, source)
        self.assertEqual(water.OP, 'water_body.v1')
        self.assertEqual(water.LAYER, 'water')
        self.assertEqual(set(water.PREVIEW_PALETTE), set(water.ROLES))


if __name__ == '__main__':
    unittest.main()
