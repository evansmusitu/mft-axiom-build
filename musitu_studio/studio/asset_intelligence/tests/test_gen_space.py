"""Offline tests for the planet_system.v1 and spacecraft.v1 generators."""
import math
import unittest

from musitu_studio.studio.asset_intelligence.generators import core, planet, spacecraft
from musitu_studio.studio.asset_intelligence.generators.core import GeneratorRejected
from generator_contract import GeneratorContract

PLANET = {'planet_radius_m': 40, 'style': 'gas', 'ring': 'double', 'moon_count': 3, 'axial_tilt_deg': 25,
          'glow': 'polar', 'orbit_paths': True}
SHIP = {'ship_class': 'explorer', 'hull_segments': 4, 'segment_length_m': 20, 'beam_m': 12, 'engine_rows': 2,
        'engine_cols': 3, 'panel_pairs': 2, 'habitat': True, 'antenna': True}


def parts(build, prefix):
    return [p for p in build.parts if p['role'] == prefix or p['role'].startswith(prefix + '/copies')]


def instance_boxes(build, prefix):
    """Every world box of a lattice role: the prototype and all linked copies."""
    out = []
    for part in parts(build, prefix):
        out.extend(part.get('copies', [part['bounds_m']]))
    return out


def centre(box):
    return tuple((a + b) / 2 for a, b in zip(*box))


class PlanetContract(GeneratorContract, unittest.TestCase):
    OP = 'planet_system.v1'
    PRESENTATION_SCALE = 100
    CASES = [PLANET,
             {**PLANET, 'planet_radius_m': 10, 'style': 'rocky', 'ring': 'none', 'moon_count': 0, 'axial_tilt_deg': 0,
              'glow': 'none', 'orbit_paths': False},
             {**PLANET, 'planet_radius_m': 60, 'moon_count': 4, 'axial_tilt_deg': 45, 'glow': 'equatorial'},
             {**PLANET, 'style': 'ice', 'ring': 'single', 'moon_count': 1, 'axial_tilt_deg': 5},
             {**PLANET, 'style': 'rocky', 'ring': 'single', 'moon_count': 4, 'planet_radius_m': 10, 'glow': 'polar'},
             {**PLANET, 'style': 'ice', 'ring': 'double', 'moon_count': 4, 'planet_radius_m': 60, 'orbit_paths': False}]
    BAD = [{**PLANET, 'planet_radius_m': 9}, {**PLANET, 'planet_radius_m': 61}, {**PLANET, 'moon_count': 5},
           {**PLANET, 'axial_tilt_deg': 46}, {**PLANET, 'axial_tilt_deg': 22}, {**PLANET, 'axial_tilt_deg': -5},
           {**PLANET, 'style': 'lava'}, {**PLANET, 'ring': 'triple'}, {**PLANET, 'glow': 'full'},
           {**PLANET, 'orbit_paths': 1}, {**PLANET, 'moon_count': 2.0}, {**PLANET, 'planet_radius_m': True}]

    def test_declared_interface(self):
        self.assertEqual((planet.LAYER, planet.STAGE_FLOOR), ('orbit', False))
        self.assertEqual(set(planet.PREVIEW_PALETTE), set(planet.ROLES))

    def test_only_planet_and_moons_are_solid(self):
        for params in self.CASES:
            build, stats = self.ws.dry(params)
            self.assertEqual(stats, {'moons': params['moon_count'], 'rings': {'none': 0, 'single': 1, 'double': 2}[params['ring']]})
            solid = sorted(p['role'] for p in build.parts if p['class'] == 'solid')
            self.assertEqual(solid, sorted(['planet'] + ['moon:%d' % i for i in range(params['moon_count'])]))

    def test_moons_are_exact_cubes_on_separated_orbits_outside_the_rings(self):
        for params in self.CASES:
            build, _ = self.ws.dry(params)
            radius, rings, moons, _ = planet._layout(params)
            self.assertEqual(len(moons), params['moon_count'])
            previous = max([ring[1] for ring in rings] + [radius])
            for index, (orbit, size) in enumerate(moons):
                box = next(p['bounds_m'] for p in build.parts if p['role'] == 'moon:%d' % index)
                self.assertTrue(all(abs((hi - lo) * 1000 - 2 * size) < 0.01 for lo, hi in zip(*box)), (params, index))
                self.assertAlmostEqual(math.dist((0, 0, 0), centre(box)) * 1000, orbit, delta=1)
                self.assertGreater(orbit - size, previous, (params, index))
                previous = orbit + size
            planet_box = next(p['bounds_m'] for p in build.parts if p['role'] == 'planet')
            self.assertTrue(all(abs(hi + lo) < 1e-6 and abs(hi - lo - 2 * radius / 1000) < 1e-6 for lo, hi in zip(*planet_box)))

    def test_orbits_do_not_depend_on_the_seed_but_phase_and_inclination_do(self):
        a, _ = self.ws.dry(PLANET, seed=1)
        b, _ = self.ws.dry(PLANET, seed=2)
        for index in range(3):
            ba = next(p['bounds_m'] for p in a.parts if p['role'] == 'moon:%d' % index)
            bb = next(p['bounds_m'] for p in b.parts if p['role'] == 'moon:%d' % index)
            self.assertAlmostEqual(math.dist((0, 0, 0), centre(ba)), math.dist((0, 0, 0), centre(bb)), places=6)
        moon_ids = {core.ident('unit', 'moon:%d/pivot' % i) for i in range(3)}
        self.assertNotEqual([n for n in a.nodes if n['id'] in moon_ids], [n for n in b.nodes if n['id'] in moon_ids])
        self.assertNotEqual(a.nodes, b.nodes)

    def test_axial_tilt_uses_the_angle_table_and_rings_are_flat(self):
        for tilt in (0, 5, 25, 45):
            build, _ = self.ws.dry({**PLANET, 'axial_tilt_deg': tilt})
            node = next(n for n in build.nodes if n['id'] == core.ident('unit', 'tilt'))
            self.assertEqual(tuple(node['rotation_xyzw']), core.quaternion('x', tilt))
        build, _ = self.ws.dry({**PLANET, 'planet_radius_m': 60})
        for index in range(2):
            ring = next(n for n in build.nodes if n['id'] == core.ident('unit', 'ring:%d' % index))
            self.assertEqual(ring['scale'][0], ring['scale'][1])
            self.assertLess(ring['scale'][2], ring['scale'][0] / 10)
            self.assertLess(ring['minor_radius_m'], ring['major_radius_m'])
        self.assertEqual(next(n for n in build.nodes if n['id'] == core.ident('unit', 'planet'))['scale'], [2, 2, 2])

    def test_rings_stay_clear_of_the_planet_and_of_each_other(self):
        for params in self.CASES:
            radius, rings, _, _ = planet._layout(params)
            floor = radius
            for inner, outer in rings:
                self.assertGreater(inner, floor)
                floor = outer

    def test_glow_decoration_by_level_of_detail(self):
        expected = {'none': 0, 'polar': 2, 'equatorial': 1}
        for glow, count in expected.items():
            for lod in ('impostor', 'proxy', 'detail'):
                build, _ = self.ws.dry({**PLANET, 'glow': glow}, lod=lod)
                found = [p for p in build.parts if p['role'].startswith('glow:')]
                self.assertEqual(len(found), 0 if lod == 'impostor' else count, (glow, lod))
                self.assertTrue(all(p['class'] == 'detail' for p in found))

    def test_orbit_paths_and_surface_features_only_at_detail(self):
        for lod in ('impostor', 'proxy'):
            build, _ = self.ws.dry(PLANET, lod=lod)
            self.assertFalse(any('/path' in p['role'] or p['role'].startswith('band') for p in build.parts), lod)
        build, _ = self.ws.dry(PLANET)
        self.assertEqual(len([p for p in build.parts if p['role'].endswith('/path')]), 3)
        self.assertEqual(len([p for p in build.parts if p['role'].startswith('band:')]), 4)
        none, _ = self.ws.dry({**PLANET, 'orbit_paths': False})
        self.assertFalse(any(p['role'].endswith('/path') for p in none.parts))
        counts = {'gas': 'band:', 'ice': 'cap:', 'rocky': 'continent:'}
        for style, prefix in counts.items():
            build, _ = self.ws.dry({**PLANET, 'style': style})
            self.assertTrue(any(p['role'].startswith(prefix) for p in build.parts), style)
            others = [v for k, v in counts.items() if k != style]
            self.assertFalse(any(p['role'].startswith(o) for p in build.parts for o in others), style)

    def test_moon_orbit_inclination_comes_from_the_table(self):
        for seed in (0, 1, 2, 3, 4):
            build, _ = self.ws.dry(PLANET, seed=seed)
            for index in range(3):
                node = next(n for n in build.nodes if n['id'] == core.ident('unit', 'moon:%d/pivot' % index))
                inverse = next(n for n in build.nodes if n['id'] == core.ident('unit', 'moon:%d' % index))['rotation_xyzw']
                turn = node['rotation_xyzw']
                self.assertEqual([round(v, 9) for v in inverse], [-round(turn[0], 9) or 0, -round(turn[1], 9) or 0,
                                                                  -round(turn[2], 9) or 0, round(turn[3], 9)])

    def test_footprint_is_square_and_covers_every_moon(self):
        for params in self.CASES:
            width, depth = planet.footprint_mm(params)
            self.assertEqual(width, depth)
            self.assertGreaterEqual(width, 2 * params['planet_radius_m'] * 1000)
        self.assertGreater(planet.footprint_mm(PLANET)[0], planet.footprint_mm({**PLANET, 'moon_count': 0})[0])


class SpacecraftContract(GeneratorContract, unittest.TestCase):
    OP = 'spacecraft.v1'
    PRESENTATION_SCALE = 50
    CASES = [SHIP,
             {**SHIP, 'ship_class': 'freighter'},
             {**SHIP, 'ship_class': 'carrier', 'engine_rows': 3, 'engine_cols': 4, 'panel_pairs': 3},
             {**SHIP, 'hull_segments': 2, 'segment_length_m': 10, 'beam_m': 6, 'engine_rows': 1, 'engine_cols': 1,
              'panel_pairs': 0, 'habitat': False, 'antenna': False},
             {**SHIP, 'hull_segments': 6, 'segment_length_m': 30, 'beam_m': 16, 'ship_class': 'carrier', 'panel_pairs': 3},
             {**SHIP, 'hull_segments': 6, 'segment_length_m': 30, 'beam_m': 16, 'ship_class': 'freighter', 'engine_rows': 3,
              'engine_cols': 4},
             {**SHIP, 'hull_segments': 3, 'segment_length_m': 10, 'beam_m': 6, 'ship_class': 'carrier', 'engine_rows': 3,
              'engine_cols': 4, 'panel_pairs': 3},
             {**SHIP, 'hull_segments': 5, 'ship_class': 'explorer', 'panel_pairs': 1, 'habitat': False}]
    BAD = [{**SHIP, 'ship_class': 'yacht'}, {**SHIP, 'hull_segments': 1}, {**SHIP, 'hull_segments': 7},
           {**SHIP, 'segment_length_m': 9}, {**SHIP, 'segment_length_m': 31}, {**SHIP, 'beam_m': 5}, {**SHIP, 'beam_m': 17},
           {**SHIP, 'engine_rows': 4}, {**SHIP, 'engine_cols': 0}, {**SHIP, 'panel_pairs': 4},
           {**SHIP, 'hull_segments': 2, 'panel_pairs': 3, 'habitat': False},
           {**SHIP, 'hull_segments': 2, 'panel_pairs': 0, 'habitat': True},
           {**SHIP, 'habitat': 'yes'}, {**SHIP, 'antenna': 0}, {**SHIP, 'beam_m': 12.0}]

    def test_declared_interface(self):
        self.assertEqual((spacecraft.LAYER, spacecraft.STAGE_FLOOR), ('air', False))
        self.assertEqual(set(spacecraft.PREVIEW_PALETTE), set(spacecraft.ROLES))

    def test_hull_segments_tile_the_axis_without_gaps(self):
        for params in self.CASES:
            build, _ = self.ws.dry(params)
            boxes = instance_boxes(build, 'seg:hull') + instance_boxes(build, 'seg:accent')
            self.assertEqual(len(boxes), params['hull_segments'], params)
            boxes.sort(key=lambda b: b[0][0])
            for left, right in zip(boxes, boxes[1:]):
                self.assertAlmostEqual(left[1][0], right[0][0], places=6)
            self.assertAlmostEqual(boxes[-1][1][0] - boxes[0][0][0], params['hull_segments'] * params['segment_length_m'], places=6)
            roles = [bool(instance_boxes(build, r)) for r in ('seg:hull', 'seg:accent')]
            self.assertEqual(roles, [True, True])

    def test_engine_grid_has_one_lit_nozzle_per_engine_behind_the_hull(self):
        for params in self.CASES:
            for lod in ('proxy', 'detail'):
                build, _ = self.ws.dry(params, lod=lod)
                engines = instance_boxes(build, 'engine')
                nozzles = instance_boxes(build, 'nozzle')
                self.assertEqual(len(engines), params['engine_rows'] * params['engine_cols'], (params, lod))
                self.assertEqual(len(nozzles), len(engines))
                self.assertEqual(len({(round(c[1], 6), round(c[2], 6)) for c in map(centre, engines)}), len(engines))
                key = lambda box: (round(centre(box)[1], 6), round(centre(box)[2], 6))
                self.assertEqual(sorted(map(key, engines)), sorted(map(key, nozzles)))
                hull_min = min(b[0][0] for r in ('seg:hull', 'seg:accent') for b in instance_boxes(build, r))
                self.assertTrue(all(e[1][0] <= hull_min + 1e-6 for e in engines))
                self.assertTrue(all(z[1][0] <= e[0][0] + 1e-6 for z, e in zip(sorted(nozzles, key=key), sorted(engines, key=key))))
                roles = {p['role']: next(n for n in build.nodes if n['id'] == p['id'])['material']
                         for p in build.parts if p['role'] in ('engine', 'nozzle')}
                self.assertEqual(roles, {'engine': 'M_engine', 'nozzle': 'M_light'})

    def test_engine_cluster_fits_inside_the_hull_cross_section(self):
        for params in self.CASES:
            build, _ = self.ws.dry(params)
            hull = [b for r in ('seg:hull', 'seg:accent') for b in instance_boxes(build, r)]
            lo = [min(b[0][i] for b in hull) for i in (1, 2)]
            hi = [max(b[1][i] for b in hull) for i in (1, 2)]
            for box in instance_boxes(build, 'engine') + instance_boxes(build, 'nozzle'):
                for k, axis in enumerate((1, 2)):
                    self.assertGreaterEqual(box[0][axis], lo[k] - 1e-6, params)
                    self.assertLessEqual(box[1][axis], hi[k] + 1e-6, params)

    def test_panels_are_mirrored_pairs_on_both_flanks(self):
        for params in self.CASES:
            build, _ = self.ws.dry(params)
            boxes = instance_boxes(build, 'panel')
            self.assertEqual(len(boxes), 2 * params['panel_pairs'], params)
            left = sorted((round(centre(b)[0], 6), round(centre(b)[2], 6)) for b in boxes if centre(b)[1] < 0)
            right = sorted((round(centre(b)[0], 6), round(centre(b)[2], 6)) for b in boxes if centre(b)[1] > 0)
            self.assertEqual(left, right)
            hull = [b for r in ('seg:hull', 'seg:accent') for b in instance_boxes(build, r)]
            half = max(b[1][1] for b in hull)
            for b in boxes:
                self.assertGreaterEqual(abs(centre(b)[1]) - (b[1][1] - b[0][1]) / 2, half - 1e-6)

    def test_class_specific_bridge_and_surface_detail(self):
        roles = {}
        for kind in ('freighter', 'explorer', 'carrier'):
            build, _ = self.ws.dry({**SHIP, 'ship_class': kind})
            roles[kind] = {p['role'] for p in build.parts}
        self.assertIn('bridge/cabin', roles['freighter'])
        self.assertIn('cargo', roles['freighter'])
        self.assertIn('bridge/dome', roles['explorer'])
        self.assertNotIn('cargo', roles['explorer'] | roles['carrier'])
        self.assertTrue({'bridge/island', 'bridge/mast', 'deck', 'deck:lights'} <= roles['carrier'])
        self.assertFalse({'bridge/cabin', 'bridge/dome'} & roles['carrier'])
        for lod in ('impostor', 'proxy'):
            build, _ = self.ws.dry({**SHIP, 'ship_class': 'carrier'}, lod=lod)
            names = {p['role'] for p in build.parts}
            self.assertFalse({'deck', 'deck:lights', 'portholes'} & names, lod)
            self.assertIn('bridge/island', names)

    def test_explorer_dome_is_the_bow_and_the_engines_are_the_stern(self):
        build, _ = self.ws.dry(SHIP)
        lo, hi = build.bounds(('solid',))
        dome = next(p['bounds_m'] for p in build.parts if p['role'] == 'bridge/dome')
        self.assertAlmostEqual(dome[1][0], hi[0], places=6)
        nozzles = instance_boxes(build, 'nozzle')
        self.assertAlmostEqual(min(b[0][0] for b in nozzles), lo[0], places=6)
        self.assertAlmostEqual(lo[0] + hi[0], 0, delta=0.002)

    def test_habitat_and_antenna_switches(self):
        for habitat, antenna in ((False, False), (True, False), (False, True), (True, True)):
            build, _ = self.ws.dry({**SHIP, 'habitat': habitat, 'antenna': antenna})
            names = {p['role'] for p in build.parts}
            self.assertEqual({'habitat/ring', 'habitat/spoke:y', 'habitat/spoke:z'} <= names, habitat)
            self.assertEqual({'antenna/mast', 'antenna/dish'} <= names, antenna)
            for p in build.parts:
                if p['role'].startswith('habitat/'):
                    self.assertEqual(p['class'], 'detail')
        build, _ = self.ws.dry(SHIP, lod='impostor')
        self.assertFalse({p['role'] for p in build.parts if p['role'].startswith(('habitat', 'antenna'))})

    def test_dish_sits_on_its_mast_and_mast_on_the_hull(self):
        for params in self.CASES:
            if not params['antenna']:
                continue
            build, _ = self.ws.dry(params)
            mast = next(p['bounds_m'] for p in build.parts if p['role'] == 'antenna/mast')
            dish = next(p['bounds_m'] for p in build.parts if p['role'] == 'antenna/dish')
            top = max(b[1][2] for r in ('seg:hull', 'seg:accent') for b in instance_boxes(build, r))
            self.assertAlmostEqual(mast[0][2], top, places=6)
            self.assertAlmostEqual(dish[0][2], mast[1][2], places=6)

    def test_seed_changes_content_but_never_the_role_set(self):
        names = None
        for seed in range(6):
            build, _ = self.ws.dry(SHIP, seed=seed)
            current = {p['role'] for p in build.parts}
            names = names or current
            self.assertEqual(names, current)
        a, _ = self.ws.dry(SHIP, seed=0)
        flipped = [s for s in range(1, 8) if self.ws.dry(SHIP, seed=s)[0].nodes != a.nodes]
        self.assertTrue(flipped)

    def test_footprint_covers_the_wings(self):
        width, depth = spacecraft.footprint_mm(SHIP)
        build, _ = self.ws.dry(SHIP)
        lo, hi = build.bounds(('solid',))
        self.assertLessEqual((hi[0] - lo[0]) * 1000, width)
        self.assertLessEqual((hi[1] - lo[1]) * 1000, depth)
        self.assertAlmostEqual((hi[1] - lo[1]) * 1000, depth, delta=1)

    def test_large_ships_stay_within_the_scene_limits(self):
        big = {**SHIP, 'hull_segments': 6, 'segment_length_m': 30, 'beam_m': 16, 'ship_class': 'carrier', 'engine_rows': 3,
               'engine_cols': 4, 'panel_pairs': 3}
        build, _ = self.ws.dry(big)
        self.assertLessEqual(build.cost['nodes'], 45)
        self.assertLessEqual(build.cost['instances'], 100)
        self.assertLessEqual(build.cost['triangles'], 60_000)
        for node in build.nodes:
            self.assertTrue(all(abs(v) <= 1000 for v in node['translation_m']))
            self.assertTrue(all(v <= 100 for v in node.get('dimensions_m', [])))
        plane = next(n for n in build.nodes if n['id'] == core.ident('unit', 'deck'))
        self.assertEqual(plane['scale'], [2, 1, 1])

    def test_check_rejects_with_stable_codes(self):
        for params, code in (({**SHIP, 'hull_segments': 2, 'panel_pairs': 3, 'habitat': False}, 'GENERATOR_PARAM_RANGE'),
                             ({**SHIP, 'hull_segments': 2}, 'GENERATOR_PARAM_RANGE'),
                             ({**SHIP, 'ship_class': 'x'}, 'GENERATOR_PARAM_ENUM'), ({**SHIP, 'habitat': 1}, 'GENERATOR_PARAM_BOOL')):
            with self.assertRaises(GeneratorRejected) as caught:
                spacecraft.check(dict(params))
            self.assertEqual(caught.exception.code, code)


if __name__ == '__main__':
    unittest.main()
