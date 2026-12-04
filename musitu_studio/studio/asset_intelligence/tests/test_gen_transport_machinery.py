"""Contract and structural tests for transport_corridor.v1 and machine_assembly.v1 (offline)."""
import math
import unittest

from musitu_studio.studio.asset_intelligence import production_v2
from musitu_studio.studio.asset_intelligence.generators import core, machinery, transport
from generator_contract import GeneratorContract

TOL = 1e-6   # metres, the same tolerance as core.overlap

CORRIDOR = {'spans': 5, 'span_m': 40, 'deck_height_m': 12, 'vehicles': 3, 'cars': 2, 'mode': 'maglev', 'station': True}
MACHINE = {'gear_count': 3, 'piston_count': 5, 'piston_height_dm': 25, 'layout': 'zigzag', 'guards': True}


def boxes_of(build, role):
    """World boxes of a role: the prototype plus every linked copy of the role's grids."""
    out = []
    for part in build.parts:
        if part['role'] == role and part['bounds_m'] is not None:
            out.append(part['bounds_m'])
        elif part['role'].startswith(role + '/copies'):
            out.extend(part['copies'])
    return out


def part(build, role):
    return next(p for p in build.parts if p['role'] == role)


class TransportContract(GeneratorContract, unittest.TestCase):
    OP = 'transport_corridor.v1'
    PRESENTATION_SCALE = 100
    CASES = [CORRIDOR,
             {**CORRIDOR, 'mode': 'road'},
             {**CORRIDOR, 'station': False},
             {'spans': 3, 'span_m': 20, 'deck_height_m': 6, 'vehicles': 1, 'cars': 1, 'mode': 'maglev', 'station': False},
             {'spans': 3, 'span_m': 20, 'deck_height_m': 6, 'vehicles': 1, 'cars': 1, 'mode': 'road', 'station': True},
             {'spans': 8, 'span_m': 50, 'deck_height_m': 20, 'vehicles': 4, 'cars': 3, 'mode': 'road', 'station': True},
             {'spans': 8, 'span_m': 50, 'deck_height_m': 20, 'vehicles': 4, 'cars': 3, 'mode': 'maglev', 'station': True},
             {'spans': 8, 'span_m': 50, 'deck_height_m': 20, 'vehicles': 4, 'cars': 3, 'mode': 'maglev', 'station': False},
             {'spans': 3, 'span_m': 20, 'deck_height_m': 20, 'vehicles': 2, 'cars': 3, 'mode': 'maglev', 'station': True}]
    BAD = [{**CORRIDOR, 'spans': 2}, {**CORRIDOR, 'spans': 9}, {**CORRIDOR, 'span_m': 19}, {**CORRIDOR, 'span_m': 51},
           {**CORRIDOR, 'deck_height_m': 5}, {**CORRIDOR, 'deck_height_m': 21}, {**CORRIDOR, 'vehicles': 0},
           {**CORRIDOR, 'vehicles': 5}, {**CORRIDOR, 'cars': 0}, {**CORRIDOR, 'cars': 4}, {**CORRIDOR, 'mode': 'rail'},
           {**CORRIDOR, 'station': 'yes'}, {**CORRIDOR, 'span_m': 40.0}, {**CORRIDOR, 'spans': True},
           # four trains of three cars do not fit a 72 m maglev deck (two lanes, one slot each)
           {'spans': 3, 'span_m': 20, 'deck_height_m': 6, 'vehicles': 4, 'cars': 3, 'mode': 'maglev', 'station': False}]

    def dry(self, params, lod='detail', **kw):
        return self.ws.dry(params, lod=lod, **kw)[0]

    def test_vehicles_sit_on_the_deck_and_never_overlap(self):
        for params in self.CASES:
            for lod in ('proxy', 'detail'):
                build = self.dry(params, lod)
                deck = part(build, 'deck')['bounds_m']
                lift = {'maglev': 0.25, 'road': 0.0}[params['mode']]
                cars = boxes_of(build, 'car/body')
                self.assertEqual(len(cars), params['vehicles'] * params['cars'], (params, lod))
                for box in cars:
                    self.assertAlmostEqual(box[0][2], deck[1][2] + lift, places=6, msg=(params, lod))
                    self.assertGreaterEqual(box[0][0], deck[0][0] - TOL)
                    self.assertLessEqual(box[1][0], deck[1][0] + TOL)
                    self.assertGreaterEqual(box[0][1], deck[0][1] - TOL)
                    self.assertLessEqual(box[1][1], deck[1][1] + TOL)
                self.assertEqual(len({tuple(map(tuple, b)) for b in cars}), len(cars), 'a copy coincides with another car')
                for i, a in enumerate(cars):
                    for b in cars[i + 1:]:
                        self.assertFalse(core.overlap(a, b), (params, lod))

    def test_vehicles_clear_walls_station_and_lamps(self):
        for params in self.CASES:
            build = self.dry(params)
            cars = boxes_of(build, 'car/body') + boxes_of(build, 'car/glass')
            blockers = [p['bounds_m'] for p in build.parts
                        if p['bounds_m'] is not None and p['class'] == 'solid'
                        and (p['role'].startswith(('station/', 'wall:')) or p['role'] == 'deck')]
            blockers += boxes_of(build, 'station/column') + boxes_of(build, 'lamp/post')
            for car in cars:
                for other in blockers:
                    # The deck is touched (cars rest on it) and never entered.
                    self.assertFalse(core.overlap(car, other), (params, car, other))

    def test_a_train_docks_at_the_station_platform(self):
        for params in self.CASES:
            if not params['station']:
                continue
            build = self.dry(params)
            platform = part(build, 'station/platform')['bounds_m']
            docked = [b for b in boxes_of(build, 'car/body')
                      if b[0][0] < platform[1][0] and b[1][0] > platform[0][0]
                      and (b[0][1] >= platform[1][1] - 0.4 or b[1][1] <= platform[0][1] + 0.4)]
            self.assertTrue(docked, params)

    def test_pylons_reach_the_ground_and_carry_the_deck(self):
        for params in self.CASES:
            build = self.dry(params)
            deck = part(build, 'deck')['bounds_m']
            pylons = boxes_of(build, 'pylon')
            caps = boxes_of(build, 'cap')
            self.assertEqual(len(pylons), params['spans'] + 1)
            self.assertEqual(len(caps), params['spans'] + 1)
            for column, cap in zip(sorted(pylons), sorted(caps)):
                self.assertAlmostEqual(column[0][2], 0.0, places=6)
                self.assertAlmostEqual(column[1][2], cap[0][2], places=6)       # column ends under the cap
                self.assertAlmostEqual(cap[1][2], deck[0][2], places=6)         # cap ends under the deck
                self.assertGreaterEqual(column[0][0], deck[0][0])
                self.assertLessEqual(column[1][0], deck[1][0])
            xs = [(b[0][0] + b[1][0]) / 2 for b in sorted(pylons)]
            gaps = {round(b - a, 6) for a, b in zip(xs, xs[1:])}
            self.assertEqual(gaps, {float(params['span_m'])})
            self.assertAlmostEqual(xs[0], -xs[-1], places=6)
            self.assertAlmostEqual(deck[1][2], params['deck_height_m'], places=6)
            proxy = self.dry(params, 'proxy')
            self.assertEqual(len(boxes_of(proxy, 'pylon')), params['spans'] + 1)

    def test_lamps_alternate_edges_and_emit(self):
        for params in self.CASES:
            build = self.dry(params)
            heads = boxes_of(build, 'lamp/head')
            posts = boxes_of(build, 'lamp/post')
            self.assertEqual((len(heads), len(posts)), (params['spans'] + 1,) * 2)
            deck = part(build, 'deck')['bounds_m']
            sides = [1 if (h[0][1] + h[1][1]) > 0 else -1 for h in sorted(heads)]
            self.assertEqual(sides, [(-1, 1)[i % 2] for i in range(len(heads))])
            for head, post in zip(sorted(heads), sorted(posts)):
                self.assertAlmostEqual(head[0][2], post[1][2], places=6)      # the head rests on its post
                self.assertLessEqual(head[1][1], deck[1][1] + TOL)
                self.assertGreaterEqual(head[0][1], deck[0][1] - TOL)
            material = next(n for n in build.nodes if n['id'] == part(build, 'lamp/head')['id'])['material']
            self.assertEqual(material, 'M_light')

    def test_station_flag_and_lod_contents(self):
        with_station = self.dry(CORRIDOR)
        without = self.dry({**CORRIDOR, 'station': False})
        self.assertTrue(any(p['role'].startswith('station/') for p in with_station.parts))
        self.assertFalse(any(p['role'].startswith('station/') for p in without.parts))
        platform = part(with_station, 'station/platform')['bounds_m']
        roof = part(with_station, 'station/roof')['bounds_m']
        self.assertGreater(roof[0][2], max(b[1][2] for b in boxes_of(with_station, 'car/body')))
        self.assertAlmostEqual(platform[0][2], part(with_station, 'deck')['bounds_m'][1][2], places=6)
        impostor = self.dry(CORRIDOR, 'impostor')
        self.assertLessEqual(impostor.cost['nodes'], 8)
        self.assertEqual(boxes_of(impostor, 'car/body'), [])
        detail = self.dry(CORRIDOR)
        self.assertTrue(all(part(detail, role)['class'] == 'detail' for role in ('car/glass', 'station/strip')))

    def test_detail_budget_leaves_room_for_the_stage(self):
        for params in self.CASES:
            cost = self.dry(params).cost
            self.assertLessEqual(cost['nodes'], 45, params)
            self.assertLessEqual(cost['instances'], 100, params)
            self.assertLessEqual(cost['triangles'], 60000, params)
            self.assertLessEqual(self.dry(params, 'impostor').cost['nodes'], 8, params)

    def test_seed_moves_trains_between_slots(self):
        params = {**CORRIDOR, 'spans': 8, 'span_m': 50, 'station': False, 'vehicles': 2, 'cars': 1}
        layouts = set()
        for seed in range(1, 8):
            build = self.ws.dry(params, seed=seed)[0]
            layouts.add(tuple(sorted(tuple(map(tuple, b)) for b in boxes_of(build, 'car/body'))))
        self.assertGreater(len(layouts), 1)

    def test_capacity_rule_fails_closed_with_a_stable_code(self):
        bad = {'spans': 3, 'span_m': 20, 'deck_height_m': 6, 'vehicles': 4, 'cars': 3, 'mode': 'maglev', 'station': False}
        with self.assertRaises(core.GeneratorRejected) as caught:
            transport.check(dict(bad))
        self.assertEqual(caught.exception.code, 'GENERATOR_PARAM_RANGE')
        self.assertEqual(transport.footprint_mm(CORRIDOR), (5 * 40_000 + 12_000, 11_200))
        self.assertEqual(transport.footprint_mm({**CORRIDOR, 'mode': 'road'})[1], 18_200)

    def test_large_deck_uses_a_node_scale_and_stays_in_range(self):
        build = self.dry({**CORRIDOR, 'spans': 8, 'span_m': 50})
        deck = next(n for n in build.nodes if n['id'] == part(build, 'deck')['id'])
        self.assertLessEqual(max(deck['dimensions_m']), 100)
        self.assertGreater(deck['scale'][0], 1)
        self.assertTrue(all(abs(v) <= 1000 for n in build.nodes for v in n['translation_m']))


class MachineryContract(GeneratorContract, unittest.TestCase):
    OP = 'machine_assembly.v1'
    CASES = [MACHINE,
             {**MACHINE, 'layout': 'inline'},
             {**MACHINE, 'guards': False},
             {'gear_count': 2, 'piston_count': 2, 'piston_height_dm': 15, 'layout': 'inline', 'guards': False},
             {'gear_count': 2, 'piston_count': 2, 'piston_height_dm': 15, 'layout': 'zigzag', 'guards': True},
             {'gear_count': 4, 'piston_count': 8, 'piston_height_dm': 35, 'layout': 'zigzag', 'guards': True},
             {'gear_count': 4, 'piston_count': 8, 'piston_height_dm': 35, 'layout': 'inline', 'guards': True},
             {'gear_count': 4, 'piston_count': 3, 'piston_height_dm': 35, 'layout': 'zigzag', 'guards': False},
             {'gear_count': 2, 'piston_count': 8, 'piston_height_dm': 15, 'layout': 'inline', 'guards': True}]
    BAD = [{**MACHINE, 'gear_count': 1}, {**MACHINE, 'gear_count': 5}, {**MACHINE, 'piston_count': 1},
           {**MACHINE, 'piston_count': 9}, {**MACHINE, 'piston_height_dm': 14}, {**MACHINE, 'piston_height_dm': 36},
           {**MACHINE, 'layout': 'ring'}, {**MACHINE, 'guards': 1}, {**MACHINE, 'gear_count': 3.0},
           {**MACHINE, 'piston_count': True}]
    SEEDED = False   # a machine does not use the seed: same request, same nodes for every seed

    def dry(self, params, lod='detail', **kw):
        return self.ws.dry(params, lod=lod, **kw)[0]

    def test_seed_does_not_change_the_machine(self):
        a = self.dry(MACHINE, seed=1)
        b = self.dry(MACHINE, seed=2)
        self.assertEqual(a.nodes, b.nodes)

    def test_gear_bodies_keep_a_tooth_height_apart(self):
        for params in self.CASES:
            build = self.dry(params)
            bodies = [part(build, 'gear:%d/body' % k) for k in range(params['gear_count'])]
            centres = []
            radii = []
            for body in bodies:
                lo, hi = body['bounds_m']
                centres.append(tuple((a + b) / 2 for a, b in zip(lo, hi)))
                radii.append((hi[0] - lo[0]) / 2)
            self.assertEqual([round(r, 6) for r in radii[:2]], [1.2, 0.8])      # alternating large and small
            for k in range(len(bodies) - 1):
                self.assertFalse(core.overlap(bodies[k]['bounds_m'], bodies[k + 1]['bounds_m']), (params, k))
                distance = math.dist(centres[k], centres[k + 1])
                self.assertGreaterEqual(distance + 1e-3, radii[k] + radii[k + 1] + machinery.TOOTH_H / 1000, (params, k))
                # The axis-aligned boxes of the discs are separated along X as well.
                self.assertGreaterEqual(centres[k + 1][0] - centres[k][0], radii[k] + radii[k + 1] - TOL)
            raised = [c[2] - centres[0][2] for c in centres]
            expected = [0.0 if k % 2 == 0 or params['layout'] == 'inline' else 1.0 for k in range(len(bodies))]
            self.assertEqual([round(v, 6) for v in raised], expected)

    def test_everything_stays_on_the_base(self):
        for params in self.CASES:
            for lod in ('proxy', 'detail'):
                build = self.dry(params, lod)
                base = part(build, 'base')['bounds_m']
                for p in build.parts:
                    box = p['bounds_m']
                    if box is None:
                        continue
                    for item in p.get('copies', [box]):
                        self.assertGreaterEqual(item[0][0], base[0][0] - TOL, (p['role'], params))
                        self.assertLessEqual(item[1][0], base[1][0] + TOL, (p['role'], params))
                        self.assertGreaterEqual(item[0][1], base[0][1] - TOL, (p['role'], params))
                        self.assertLessEqual(item[1][1], base[1][1] + TOL, (p['role'], params))
                        floor = 0.0 if p['role'].startswith(('beam', 'base')) else base[1][2]
                        self.assertGreaterEqual(item[0][2], floor - TOL, (p['role'], params))
                lo, hi = build.bounds(('solid',))
                self.assertAlmostEqual(lo[2], 0.0, places=6)

    def test_teeth_and_decoration_are_detail_class(self):
        for params in self.CASES:
            build = self.dry(params)
            teeth = [p for p in build.parts if '/tooth:' in p['role']]
            self.assertEqual(len(teeth), sum((6, 4)[k % 2] for k in range(params['gear_count'])))
            self.assertTrue(all(p['class'] == 'detail' for p in teeth))
            for role in ('flywheel/hub', 'flywheel/spoke:0', 'flywheel/spoke:1', 'flywheel/spoke:2', 'ring'):
                self.assertEqual(part(build, role)['class'], 'detail', role)
            self.assertEqual(part(build, 'flywheel/rim')['class'], 'solid')
            proxy = self.dry(params, 'proxy')
            self.assertFalse(any('/tooth:' in p['role'] for p in proxy.parts))

    def test_flywheel_spokes_pass_through_the_hole_without_colliding_with_solids(self):
        for params in self.CASES:
            build = self.dry(params)
            rim = part(build, 'flywheel/rim')['bounds_m']
            spoke = part(build, 'flywheel/spoke:0')['bounds_m']
            self.assertTrue(core.overlap(rim, spoke), 'spokes lie inside the filled torus box on purpose')
            for role, box in build.solid_boxes():
                if role != 'flywheel/rim':
                    self.assertFalse(core.overlap(rim, box), (params, role))

    def test_pistons_are_linked_copies_of_one_prototype(self):
        for params in self.CASES:
            build = self.dry(params)
            n = params['piston_count']
            barrels = boxes_of(build, 'piston')
            self.assertEqual(len(barrels), n)
            self.assertEqual(len(boxes_of(build, 'piston/cap')), n)
            self.assertEqual(len(boxes_of(build, 'ring')), n - 1)
            height = params['piston_height_dm'] / 10
            self.assertTrue(all(abs((b[1][2] - b[0][2]) - height) < 1e-6 for b in barrels))
            xs = sorted((b[0][0] + b[1][0]) / 2 for b in barrels)
            self.assertEqual({round(b - a, 6) for a, b in zip(xs, xs[1:])}, {1.5})
            manifold = part(build, 'manifold')['bounds_m']
            caps = boxes_of(build, 'piston/cap')
            self.assertTrue(all(abs(c[1][2] - manifold[0][2]) < 1e-6 for c in caps))   # the manifold rests on the caps

    def test_cabinet_has_an_emissive_panel_on_its_front_face(self):
        build = self.dry(MACHINE)
        cabinet = part(build, 'cabinet')['bounds_m']
        panel = part(build, 'cabinet/panel')['bounds_m']
        self.assertAlmostEqual(panel[1][1], cabinet[0][1], places=6)
        self.assertGreater(panel[0][2], cabinet[0][2])
        self.assertLess(panel[1][2], cabinet[1][2])
        node = next(n for n in build.nodes if n['id'] == part(build, 'cabinet/panel')['id'])
        self.assertEqual(node['material'], 'M_light')

    def test_guards_flag(self):
        with_guards = self.dry(MACHINE)
        without = self.dry({**MACHINE, 'guards': False})
        self.assertTrue(any(p['role'].startswith('guard/') for p in with_guards.parts))
        self.assertFalse(any(p['role'].startswith('guard/') for p in without.parts))
        posts = boxes_of(with_guards, 'guard/post')
        self.assertEqual(len(posts), MACHINE['piston_count'] + 1)
        for post in posts:
            for barrel in boxes_of(with_guards, 'piston'):
                self.assertFalse(core.overlap(post, barrel))

    def test_budget_and_footprint(self):
        for params in self.CASES:
            cost = self.dry(params).cost
            self.assertLessEqual(cost['nodes'], 50, params)
            self.assertLessEqual(cost['instances'], 100, params)
            self.assertLessEqual(cost['triangles'], 60000, params)
            self.assertLessEqual(self.dry(params, 'impostor').cost['nodes'], 12, params)
            length, depth = machinery.footprint_mm(params)
            lo, hi = self.dry(params).bounds(('solid',))
            self.assertAlmostEqual((hi[0] - lo[0]) * 1000, length, delta=1)
            self.assertAlmostEqual((hi[1] - lo[1]) * 1000, depth, delta=1)
            self.assertLessEqual(length, 40_000)
        self.assertLess(machinery.footprint_mm(self.CASES[3])[0], machinery.footprint_mm(self.CASES[5])[0])

    def test_gear_train_is_collision_free_for_every_gear_count_and_layout(self):
        for gears in range(2, 5):
            for layout in ('inline', 'zigzag'):
                build = self.dry({**MACHINE, 'gear_count': gears, 'layout': layout})
                self.assertEqual(production_v2.solid_overlaps(build), [], (gears, layout))


if __name__ == '__main__':
    unittest.main()
