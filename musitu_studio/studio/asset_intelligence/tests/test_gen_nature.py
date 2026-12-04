"""Offline tests for the natural generators: terrain_tile.v1 and forest_stand.v1."""
import unittest

from musitu_studio.studio.asset_intelligence import production_v2
from musitu_studio.studio.asset_intelligence.generators import core, terrain, vegetation
from generator_contract import GeneratorContract

TERRAIN = {'landform': 'island', 'cells': 12, 'cell_m': 16, 'levels': 5, 'step_m': 6, 'water_level': 2, 'boulders': 3}
FOREST = {'stand_m': 80, 'density': 2, 'clearing_m': 20, 'conifer_zones': 2}


class TerrainContract(GeneratorContract, unittest.TestCase):
    OP = 'terrain_tile.v1'
    PRESENTATION_SCALE = 250
    CASES = [TERRAIN,
             {**TERRAIN, 'landform': 'hills', 'cells': 6, 'cell_m': 4, 'levels': 3, 'step_m': 1, 'water_level': 1, 'boulders': 0},
             {**TERRAIN, 'landform': 'ridge', 'cells': 9, 'cell_m': 10, 'levels': 4, 'water_level': 1, 'boulders': 1},
             {**TERRAIN, 'landform': 'valley', 'cells': 12, 'cell_m': 32, 'levels': 6, 'step_m': 10, 'water_level': 4, 'boulders': 4},
             {**TERRAIN, 'landform': 'hills', 'cells': 12, 'cell_m': 5, 'levels': 6, 'step_m': 3, 'water_level': 3, 'boulders': 2},
             {**TERRAIN, 'landform': 'valley', 'cells': 7, 'cell_m': 31, 'levels': 6, 'step_m': 7, 'water_level': 1}]
    BAD = [{**TERRAIN, 'water_level': 4}, {**TERRAIN, 'water_level': 0}, {**TERRAIN, 'levels': 3, 'water_level': 2},
           {**TERRAIN, 'cells': 5}, {**TERRAIN, 'cells': 13}, {**TERRAIN, 'cell_m': 3}, {**TERRAIN, 'cell_m': 33},
           {**TERRAIN, 'landform': 'dune'}, {**TERRAIN, 'levels': 2}, {**TERRAIN, 'levels': 7}, {**TERRAIN, 'step_m': 0},
           {**TERRAIN, 'step_m': 11}, {**TERRAIN, 'boulders': 5}, {**TERRAIN, 'cells': 12.0}, {**TERRAIN, 'boulders': True}]

    def cells(self, params, lod='detail', seed=2099):
        build, _ = self.ws.dry(params, lod=lod, seed=seed)
        q, _ = terrain.heightfield(build, params)
        return build, q

    def test_terraces_exactly_cover_the_quantized_heightfield(self):
        for params in self.CASES:
            for seed in (2099, 7, 123456):
                build, q = self.cells(params, seed=seed)
                n, cell, step = params['cells'], params['cell_m'], params['step_m']
                boxes = [p['bounds_m'] for p in build.parts if p['role'].startswith('terrace:')]
                expected_volume = 0
                for j in range(n):
                    for i in range(n):
                        x, y = (2 * i + 1 - n) * cell / 2, (2 * j + 1 - n) * cell / 2
                        stack = sorted((b[0][2], b[1][2]) for b in boxes
                                       if b[0][0] < x < b[1][0] and b[0][1] < y < b[1][1])
                        # no gaps and no overlaps: one terrace per level from the ground to the cell's top
                        self.assertEqual(stack, [(k * step, (k + 1) * step) for k in range(q[j][i] + 1)], (params, seed, i, j))
                        expected_volume += (q[j][i] + 1) * step * cell * cell
                # every terrace edge lies on the cell lattice, so no box covers part of a cell
                for lo, hi in boxes:
                    for axis in (0, 1):
                        for edge in (lo[axis], hi[axis]):
                            self.assertEqual((edge + n * cell / 2) % cell, 0, (params, seed))
                volume = sum((hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2]) for lo, hi in boxes)
                self.assertAlmostEqual(volume, expected_volume, places=3)
                self.assertEqual(min(min(r) for r in q), 0)
                self.assertEqual(max(max(r) for r in q), params['levels'] - 1)

    def test_water_never_sits_above_terrain(self):
        for params in self.CASES:
            for seed in (2099, 7, 99):
                build, q = self.cells(params, seed=seed)
                n, step, cell, water = params['cells'], params['step_m'], params['cell_m'], params['water_level']
                plane = next(p for p in build.parts if p['role'] == 'water')
                lo, hi = plane['bounds_m']
                surface = lo[2]
                self.assertEqual(lo[2], hi[2])
                self.assertEqual((hi[0] - lo[0], hi[1] - lo[1]), (n * cell, n * cell))
                self.assertEqual(plane['class'], 'surface')
                wet = dry = 0
                for row in q:
                    for value in row:
                        top = (value + 1) * step
                        if value < water:
                            wet += 1
                            self.assertLess(top, surface)        # submerged land is below the surface
                        else:
                            dry += 1
                            self.assertGreater(top, surface)     # dry land stands above it: the plane is hidden inside
                self.assertTrue(wet and dry, (params, seed))
                # the plane lies inside the lowest dry terrace, whose cells are the beach band
                self.assertGreater(surface, water * step)
                self.assertLess(surface, (water + 1) * step)

    def test_roles_follow_the_levels_and_the_beach_is_the_waterline_terrace(self):
        for params in self.CASES:
            build, q = self.cells(params)
            roles = {}
            for p in build.parts:
                if p['role'].startswith('terrace:'):
                    level = int(p['role'].split(':')[1])
                    roles.setdefault(level, set()).add(next(n['material'] for n in build.nodes if n['id'] == p['id']))
            water = params['water_level']
            for level, materials in roles.items():
                expected = 'M_' + terrain.level_role(level, params)
                self.assertEqual(materials, {expected})
            self.assertEqual(terrain.level_role(water, params), 'sand')
            self.assertTrue(all(terrain.level_role(k, params) == 'soil' for k in range(water)))
            self.assertIn('M_sand', {m for ms in roles.values() for m in ms})

    def test_node_budget_and_lod_shape(self):
        for params in self.CASES:
            for seed in (2099, 1, 2, 3):
                detail, _ = self.ws.dry(params, seed=seed)
                self.assertLessEqual(detail.cost['nodes'], 45, (params, seed))
                self.assertLessEqual(detail.cost['instances'], 100)
                self.assertLessEqual(detail.cost['triangles'], 60000)
                impostor, _ = self.ws.dry(params, lod='impostor', seed=seed)
                self.assertLessEqual(impostor.cost['nodes'], 24, (params, seed))
                self.assertTrue(all(p['role'].startswith(('massing:', 'water')) or p['role'] == 'root' for p in impostor.parts))
                proxy, _ = self.ws.dry(params, lod='proxy', seed=seed)
                self.assertFalse(any(p['role'].startswith('boulder') for p in proxy.parts))

    def test_boulders_rest_on_the_highest_terrace(self):
        build, q = self.cells(TERRAIN)
        n, cell, step, levels = TERRAIN['cells'], TERRAIN['cell_m'], TERRAIN['step_m'], TERRAIN['levels']
        boulders = [p for p in build.parts if p['role'].startswith('boulder')]
        self.assertEqual(len(boulders), 3)
        for p in boulders:
            lo, hi = p['bounds_m']
            self.assertEqual(lo[2], levels * step)
            i = int((lo[0] + n * cell / 2) // cell)
            j = int((lo[1] + n * cell / 2) // cell)
            self.assertEqual(q[j][i], levels - 1)
            self.assertEqual(int((hi[0] + n * cell / 2 - 1e-9) // cell), i)

    def test_landforms_have_their_shape(self):
        base = {**TERRAIN, 'cells': 12, 'levels': 6, 'water_level': 1}
        for seed in (2099, 5, 6, 7):
            _, island = self.cells({**base, 'landform': 'island'}, seed=seed)
            # an island is surrounded by lower land than its middle
            edge = sum(island[0]) + sum(island[-1]) + sum(r[0] + r[-1] for r in island)
            middle = sum(island[j][i] for j in range(4, 8) for i in range(4, 8))
            self.assertGreater(middle / 16, edge / 44, seed)
        spread = {tuple(map(tuple, self.cells({**base, 'landform': 'hills'}, seed=s)[1])) for s in range(8)}
        self.assertGreater(len(spread), 4)

    def test_noise_is_integer_and_seeded(self):
        build, _ = self.ws.dry(TERRAIN)
        field = terrain._noise(build, 'coarse', 12, 3)
        self.assertTrue(all(type(v) is int and 0 <= v <= 1023 for row in field for v in row))
        self.assertEqual(terrain._smooth(0), 0)
        self.assertEqual(terrain._smooth(1023) // 1, 1023 * 1023 * (3072 - 2046) // 1048576)


class RectangleTests(unittest.TestCase):
    def test_greedy_rectangles_partition_any_mask(self):
        masks = [[[True] * 5 for _ in range(4)],
                 [[(i * 3 + j * 5) % 7 < 3 for i in range(8)] for j in range(8)],
                 [[abs(i - 3) + abs(j - 3) <= 3 for i in range(7)] for j in range(7)]]
        for mask in masks:
            h, w = len(mask), len(mask[0])
            seen = [[0] * w for _ in range(h)]
            for i0, j0, i1, j1 in terrain._rects(mask, w, h):
                for j in range(j0, j1):
                    for i in range(i0, i1):
                        seen[j][i] += 1
            self.assertEqual(seen, [[1 if v else 0 for v in row] for row in mask])
        self.assertEqual(terrain._rects([[True] * 6 for _ in range(6)], 6, 6), [(0, 0, 6, 6)])


class ForestContract(GeneratorContract, unittest.TestCase):
    OP = 'forest_stand.v1'
    CASES = [FOREST,
             {**FOREST, 'stand_m': 40, 'density': 1, 'clearing_m': 0, 'conifer_zones': 1},
             {**FOREST, 'stand_m': 100, 'density': 3, 'clearing_m': 50, 'conifer_zones': 3},
             {**FOREST, 'stand_m': 100, 'density': 3, 'clearing_m': 0, 'conifer_zones': 3},
             {**FOREST, 'stand_m': 40, 'density': 3, 'clearing_m': 20, 'conifer_zones': 2},
             {**FOREST, 'stand_m': 61, 'density': 2, 'clearing_m': 8, 'conifer_zones': 1},
             {**FOREST, 'stand_m': 100, 'density': 1, 'clearing_m': 33, 'conifer_zones': 2}]
    BAD = [{**FOREST, 'clearing_m': 7}, {**FOREST, 'clearing_m': 41}, {**FOREST, 'stand_m': 40, 'clearing_m': 24},
           {**FOREST, 'stand_m': 39}, {**FOREST, 'stand_m': 101}, {**FOREST, 'density': 0}, {**FOREST, 'density': 4},
           {**FOREST, 'conifer_zones': 0}, {**FOREST, 'conifer_zones': 4}, {**FOREST, 'clearing_m': 20.0},
           {**FOREST, 'density': True}]

    def test_every_tree_stays_clear_of_every_other_and_of_the_clearing(self):
        for params in self.CASES:
            half = params['clearing_m'] / 2
            side = params['stand_m'] / 2
            for seed in (2099, 1, 2, 3, 4):
                for lod in ('impostor', 'proxy', 'detail'):
                    build, _ = self.ws.dry(params, seed=seed, lod=lod)
                    self.assertEqual(production_v2.solid_overlaps(build), [], (params, seed, lod))
                    for role, (lo, hi) in build.solid_boxes():
                        self.assertGreaterEqual(lo[0], -side)
                        self.assertLessEqual(hi[0], side)
                        self.assertGreaterEqual(lo[1], -side)
                        self.assertLessEqual(hi[1], side)
                        if half:
                            # the clearing square is empty: every solid box lies fully outside it
                            self.assertTrue(lo[0] >= half - 1e-9 or hi[0] <= -half + 1e-9 or lo[1] >= half - 1e-9
                                            or hi[1] <= -half + 1e-9, (params, seed, lod, role))

    def test_trunks_never_enter_the_clearing_either(self):
        for params in self.CASES:
            half = params['clearing_m'] / 2
            if not half:
                continue
            build, _ = self.ws.dry(params)
            for part in build.parts:
                if part['role'].endswith(('/trunk', '/trunk/copies')):
                    boxes = part.get('copies', [part['bounds_m']])
                    for lo, hi in boxes:
                        self.assertFalse(core.overlap((lo, hi), ((-half, -half, -1e6), (half, half, 1e6))), params)

    def test_two_species_rotated_lattices_and_counts(self):
        for params in self.CASES:
            for seed in (2099, 1, 2):
                build, stats = self.ws.dry(params, seed=seed)
                zones = vegetation.plan(build, params)
                self.assertEqual(len(zones), 4)
                self.assertEqual({z['species'] for z in zones}, {'conifer', 'broadleaf'})
                self.assertEqual(sum(z['species'] == 'conifer' for z in zones), params['conifer_zones'])
                self.assertEqual(len({z['angle'] for z in zones}), 4)       # four different table angles
                self.assertTrue(all(z['angle'] in vegetation.ANGLES and z['angle'] % 5 == 0 for z in zones))
                trees = sum(z['nx'] * z['ny'] + 1 for z in zones)
                self.assertEqual(stats['trees'], trees)
                self.assertEqual(stats['conifer_zones'], params['conifer_zones'])
                # crowns: one box per tree, counted from the emitted copies
                crowns = 0
                for part in build.parts:
                    if part['role'].endswith(('/tier1', '/crown')):
                        crowns += 1
                    if part['role'].endswith(('/tier1/copies', '/crown/copies')):
                        crowns += len(part['copies'])
                self.assertEqual(crowns, trees)
                # foliage roles are used by both species
                materials = {n.get('material') for n in build.nodes}
                self.assertLessEqual({'M_foliage', 'M_foliage_alt', 'M_trunk', 'M_ground'}, materials)
                self.assertGreaterEqual(trees, 8)

    def test_zones_tile_the_ring_around_the_clearing(self):
        for params in self.CASES:
            rects = vegetation.zone_rects(params)
            s, c = params['stand_m'] * 500, params['clearing_m'] * 500
            area = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in rects)
            self.assertEqual(area, (2 * s) ** 2 - (2 * c) ** 2)
            for n, a in enumerate(rects):
                for b in rects[n + 1:]:
                    self.assertFalse(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3])
                self.assertFalse(a[0] < c and -c < a[2] and a[1] < c and -c < a[3])

    def test_detail_budget_and_lod(self):
        for params in self.CASES:
            for seed in (2099, 1, 2, 3, 4, 5):
                detail, _ = self.ws.dry(params, seed=seed)
                self.assertLessEqual(detail.cost['nodes'], 45, (params, seed))
                self.assertLessEqual(detail.cost['instances'], 100, (params, seed))
                self.assertLessEqual(detail.cost['triangles'], 60000, (params, seed))
                impostor, _ = self.ws.dry(params, seed=seed, lod='impostor')
                self.assertLessEqual(impostor.cost['nodes'], 7)
                self.assertEqual(impostor.cost['instances'], 5)

    def test_density_adds_trees(self):
        counts = []
        for density in (1, 2, 3):
            _, stats = self.ws.dry({**FOREST, 'stand_m': 100, 'density': density, 'clearing_m': 0})
            counts.append(stats['trees'])
        self.assertLess(counts[0], counts[1])
        self.assertLess(counts[1], counts[2])

    def test_placement_math_is_integer_only(self):
        for angle in vegetation.ANGLES:
            x, y = vegetation._rotate(10_000, 0, angle)
            self.assertTrue(type(x) is int and type(y) is int)
            self.assertAlmostEqual(x * x + y * y, 10_000 ** 2, delta=10_000 * 3)
        self.assertEqual(vegetation._rotate(7000, -3000, 0), (7000, -3000))


if __name__ == '__main__':
    unittest.main()
