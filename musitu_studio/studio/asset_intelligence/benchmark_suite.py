"""Reproducible Studio benchmark paths. Three different kinds of numbers, kept apart:

* ``structural``  compiler-side facts and timings (pure Python, offline, always runnable);
* ``native``      actual renderer measurements from the pinned Blender binary on a local
                  CPU, only where the owner has authorized such runs (explicit call);
* visual quality  is NOT measured here. Image statistics are objective descriptors
                  (coverage, uniformity), never a quality or superiority score.

Scenarios are a closed, versioned table with fixed seeds so that any result can
be reproduced. Nothing here dispatches work, contacts a provider or approves
anything; a scenario scene is a draft like any other.
"""
import json
import math
import statistics
import tempfile
import time
import tracemalloc
from pathlib import Path

from . import generators, materials, production_v2, stage, world_tiles
from .generators.core import LODS, Builder
from .library import AssetLibrary
from .registry import LICENSE, sha
from ..msl_v2.compile_plan import compile_scene
from ..msl_v2.normalize import canonical

SUITE = 'musitu.studio.benchmark-suite.v1'
SCENARIOS = {
    # id: (category, generator, params, view, presentation scale, seed)
    'god_mode_2099': ('GOD MODE - THE AWAKENING OF 2099', 'megacity_district.v1',
                      {'towers_per_side': 7, 'pitch_m': 30, 'tower_width_m': 14, 'floors_core': 34, 'floors_rim': 6,
                       'landmark': True, 'streets': True}, 'hero', 50, 2099),
    'architecture_tower': ('architecture', 'facade_tower.v1',
                           {'floors': 40, 'floor_height_m': 4, 'bays_wide': 4, 'bays_deep': 4, 'bay_m': 6,
                            'style': 'curtain_wall', 'setback': True, 'lit_windows': 'sparse'}, 'hero', 100, 2099),
    'architecture_interior': ('architecture', 'interior_room.v1',
                              {'width_m': 12, 'depth_m': 10, 'height_m': 4, 'seats': 8, 'columns': 2, 'lamps': 3,
                               'style': 'office', 'opening': 'window'}, 'reveal', 1000, 2099),
    'ecosystem_terrain': ('ecosystems', 'terrain_tile.v1',
                          {'landform': 'island', 'cells': 12, 'cell_m': 16, 'levels': 5, 'step_m': 6, 'water_level': 2,
                           'boulders': 3}, 'reveal', 250, 2099),
    'ecosystem_forest': ('ecosystems', 'forest_stand.v1',
                         {'stand_m': 80, 'density': 2, 'clearing_m': 20, 'conifer_zones': 2}, 'reveal', 250, 2099),
    'product_machine': ('product visualization', 'machine_assembly.v1',
                        {'gear_count': 3, 'piston_count': 5, 'piston_height_dm': 25, 'layout': 'zigzag', 'guards': True},
                        'reveal', 1000, 2099),
    'product_spacecraft': ('product visualization', 'spacecraft.v1',
                           {'ship_class': 'explorer', 'hull_segments': 4, 'segment_length_m': 20, 'beam_m': 12,
                            'engine_rows': 2, 'engine_cols': 3, 'panel_pairs': 2, 'habitat': True, 'antenna': True},
                           'hero', 50, 2099),
    'space_planet': ('space', 'planet_system.v1',
                     {'planet_radius_m': 40, 'style': 'gas', 'ring': 'double', 'moon_count': 3, 'axial_tilt_deg': 25,
                      'glow': 'polar', 'orbit_paths': True}, 'reveal', 100, 2099),
    'transport_corridor': ('transport', 'transport_corridor.v1',
                           {'spans': 5, 'span_m': 40, 'deck_height_m': 12, 'vehicles': 3, 'cars': 2, 'mode': 'maglev',
                            'station': True}, 'reveal', 100, 2099),
    'ecosystem_water': ('ecosystems', 'water_body.v1',
                        {'kind': 'harbour', 'size_m': 80, 'depth_steps': 2, 'structures': 2, 'props': 5, 'state': 'choppy',
                         'edge': 'hard'}, 'reveal', 1000, 2099),
    'character_mannequin': ('characters', 'character_mannequin.v1',
                            {'height_cm': 180, 'build': 'average', 'pose': 'stride', 'mirror': False}, 'reveal', 1000, 2099),
}
# Several generators composed into ONE scene by chained, individually reviewed asset proposals,
# with semantic material recipes from the starter pack instead of preview fixtures.
COMPOSITES = {
    'god_mode_2099_awakening': {
        'category': 'GOD MODE - THE AWAKENING OF 2099', 'seed': 2099, 'view': 'hero',
        'placements': (
            {'generator': 'megacity_district.v1', 'instance_id': 'district', 'lod': 'detail', 'origin_mm': (0, 0, 0), 'yaw': 0, 'scale': 50,
             'params': {'towers_per_side': 3, 'pitch_m': 40, 'tower_width_m': 20, 'floors_core': 34, 'floors_rim': 6,
                        'landmark': True, 'streets': True},
             'materials': {'structure': ('concrete', 'mineral'), 'accent': ('aluminium', 'metal'),
                           'light': ('cyan', 'emissive', 'neon'), 'ground': ('asphalt', 'mineral', 'wet')}},
            {'generator': 'transport_corridor.v1', 'instance_id': 'maglev', 'lod': 'impostor', 'origin_mm': (0, -4500, 0), 'yaw': 0, 'scale': 50,
             'params': {'spans': 5, 'span_m': 40, 'deck_height_m': 12, 'vehicles': 3, 'cars': 2, 'mode': 'maglev', 'station': True},
             'materials': {'deck': ('concrete', 'mineral'), 'structure': ('metal', 'steel'), 'vehicle': ('paint-gloss', 'synthetic'),
                           'light': ('cyan', 'emissive', 'neon'), 'accent': ('aluminium', 'metal')}},
            {'generator': 'spacecraft.v1', 'instance_id': 'ark', 'lod': 'proxy', 'origin_mm': (0, -500, 17500), 'yaw': 0, 'scale': 100,
             'params': {'ship_class': 'explorer', 'hull_segments': 4, 'segment_length_m': 20, 'beam_m': 12, 'engine_rows': 2,
                        'engine_cols': 3, 'panel_pairs': 2, 'habitat': True, 'antenna': True},
             'materials': {'hull': ('metal', 'titanium'), 'panel': ('carbon-fibre', 'synthetic'), 'engine': ('metal', 'steel'),
                           'light': ('emissive', 'panel'), 'accent': ('gold', 'metal')}},
        )},
}
REPEATS = 5


def available():
    """Scenarios whose generator is present and has fixed parameters."""
    return [name for name, spec in SCENARIOS.items() if spec[1] in generators.GENERATORS and _params(name) is not None]


def _params(name):
    params = SCENARIOS[name][2]
    if params is None:
        module = generators.GENERATORS.get(SCENARIOS[name][1])
        params = getattr(module, 'BENCHMARK_PARAMS', None)
    return params


class Workbench:
    """A temporary single-tenant library holding the fixture materials and recipe of one scenario."""

    def __init__(self, name):
        self.name = name
        self.category, self.op, _, self.view, self.scale, self.seed = SCENARIOS[name]
        self.params = _params(name)
        self.module = generators.GENERATORS[self.op]
        self._tmp = tempfile.TemporaryDirectory()
        self.library = AssetLibrary(Path(self._tmp.name) / 'bench.db', 'bench')
        palette = getattr(self.module, 'PREVIEW_PALETTE', {})
        self.materials = {}
        for index, role in enumerate(self.module.ROLES):
            fields = palette.get(role) or {'base_color': [0.4, 0.42, 0.45], 'metallic': 0.1, 'roughness': round(0.4 + 0.02 * index, 2),
                                           'emission_color': [0, 0, 0], 'emission_strength': 0}
            self.materials[role] = self.library.add(
                'material', canonical(fields), source='synthetic benchmark fixture', license_id=LICENSE,
                license_evidence=b'Non-commercial benchmark fixture only', tags=[role.replace('_', '-')], dependencies=[],
                synthetic=True)['asset_id']
        self.generator = self.library.add_recipe('generator', generators.recipe(self.op), tags=['benchmark'], dependencies=[],
                                                 curator_authorized=True)['asset_id']

    def close(self):
        self.library.close()
        self._tmp.cleanup()

    def base(self, lod):
        dry = Builder(instance_id=self.name, seed=self.seed, lod=lod, materials={r: 'M_' + r for r in self.module.ROLES},
                      origin_mm=(0, 0, 0), scale_permille=self.scale)
        self.module.generate(dry, self.module.check(self.params))
        return stage.build(self.name, self.seed, dry.bounds(), view=self.view, softbox_strength=8,
                           floor=getattr(self.module, 'STAGE_FLOOR', True))

    def request(self, base, lod):
        return canonical({'schema': production_v2.SCHEMA, 'base_revision_digest': sha(base), 'generator_asset': self.generator,
                          'instance_id': self.name, 'seed': self.seed, 'lod': lod, 'origin_mm': [0, 0, 0],
                          'yaw_quarter_turns': 0, 'scale_permille': self.scale, 'params': self.params,
                          'materials': dict(self.materials)})

    def review(self, lod='detail'):
        base = self.base(lod)
        return production_v2.compile_request_v2(self.library, self.request(base, lod), base_scene=base,
                                                expected_base_revision=sha(base))


def composite(name):
    """Chain the reviewed proposals of one composite. Returns the final scene, plan and revision chain."""
    spec = COMPOSITES[name]
    with tempfile.TemporaryDirectory() as tmp:
        library = AssetLibrary(Path(tmp) / 'bench.db', 'bench')
        try:
            starter = {tuple(tags): recipe for tags, recipe in materials.standard_library()}
            assets, low, high = {}, None, None
            for placement in spec['placements']:
                module = generators.GENERATORS[placement['generator']]
                dry = Builder(instance_id=placement['instance_id'], seed=spec['seed'], lod=placement['lod'],
                              materials={r: 'M_' + r for r in module.ROLES}, origin_mm=placement['origin_mm'],
                              yaw_quarter_turns=placement['yaw'], scale_permille=placement['scale'])
                module.generate(dry, module.check(placement['params']))
                box = dry.bounds()
                low = list(box[0]) if low is None else [min(a, b) for a, b in zip(low, box[0])]
                high = list(box[1]) if high is None else [max(a, b) for a, b in zip(high, box[1])]
                for tags in placement['materials'].values():
                    if tags not in assets:
                        assets[tags] = library.add_recipe('material', starter[tags], tags=list(tags), dependencies=[],
                                                          curator_authorized=True)['asset_id']
                if placement['generator'] not in assets:
                    assets[placement['generator']] = library.add_recipe(
                        'generator', generators.recipe(placement['generator']), tags=['benchmark'], dependencies=[],
                        curator_authorized=True)['asset_id']
            scene = stage.build(name, spec['seed'], (tuple(low), tuple(high)), view=spec['view'], softbox_strength=8, floor=True)
            occupied, chain, reports = [], [], {}
            for placement in spec['placements']:
                request = canonical({'schema': production_v2.SCHEMA, 'base_revision_digest': sha(scene),
                                     'generator_asset': assets[placement['generator']], 'instance_id': placement['instance_id'],
                                     'seed': spec['seed'], 'lod': placement['lod'], 'origin_mm': list(placement['origin_mm']),
                                     'yaw_quarter_turns': placement['yaw'], 'scale_permille': placement['scale'],
                                     'params': placement['params'],
                                     'materials': {role: assets[tags] for role, tags in placement['materials'].items()}})
                review = production_v2.compile_request_v2(library, request, base_scene=scene, expected_base_revision=sha(scene),
                                                          occupied=occupied)
                chain.append({'instance_id': placement['instance_id'], 'generator': placement['generator'], 'lod': placement['lod'],
                              'layer': review['placement']['layer'], 'request_sha256': review['request_sha256'],
                              'base_revision_digest': sha(scene), 'revision_digest': sha(review['scene_bytes']),
                              'plan_sha256': review['plan']['plan_sha256'], 'cost': review['cost']})
                for role, report in review['material_reports'].items():
                    reports[placement['instance_id'] + ':' + role] = {'class': report['class'], 'lost_channels': report['lost_channels'],
                                                                      'equivalence': report['equivalence']}
                occupied.append({key: review['placement'][key] for key in ('instance_id', 'layer', 'rect_mm')})
                scene = review['scene_bytes']
            return {'composite': name, 'category': spec['category'], 'seed': spec['seed'], 'scene_bytes': scene,
                    'plan': review['plan'], 'chain': chain, 'material_reports': reports}
        finally:
            library.close()


def scene_bytes(name, lod='detail'):
    """Canonical scene of one scenario or composite: the exact bytes a native run executes."""
    if name in COMPOSITES:
        return composite(name)['scene_bytes']
    bench = Workbench(name)
    try:
        return bench.review(lod)['scene_bytes']
    finally:
        bench.close()


def structural(name):
    """Compiler-side benchmark of one scenario. Timings include tracemalloc overhead."""
    bench = Workbench(name)
    try:
        base = bench.base('detail')
        request = bench.request(base, 'detail')
        times = []
        digests = set()
        tracemalloc.start()
        for _ in range(REPEATS):
            started = time.perf_counter()
            review = production_v2.compile_request_v2(bench.library, request, base_scene=base, expected_base_revision=sha(base))
            times.append(time.perf_counter() - started)
            digests.add(review['plan']['plan_sha256'])
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        levels = {}
        for lod in LODS:
            estimate = bench.review(lod)['plan']['estimate']
            levels[lod] = {key: estimate[key] for key in ('source_nodes', 'instances', 'triangles', 'unique_meshes')}
        return {'scenario': name, 'category': bench.category, 'generator': bench.op, 'seed': bench.seed,
                'presentation_scale_permille': bench.scale, 'view': bench.view,
                'plan_sha256': review['plan']['plan_sha256'], 'scene_sha256': sha(review['scene_bytes']),
                'reproducible': len(digests) == 1, 'proposal_bytes': len(request), 'scene_bytes': len(review['scene_bytes']),
                'median_compile_ms': round(statistics.median(times) * 1000, 3), 'python_traced_peak_bytes': peak,
                'estimate': review['plan']['estimate'], 'estimate_by_lod': levels, 'render': 'NOT_RUN'}
    finally:
        bench.close()


def world_reuse():
    """Persistent-world benchmark: full build versus incremental change versus exact reconstruction."""
    bench = Workbench('god_mode_2099')
    try:
        small = {'towers_per_side': 3, 'pitch_m': 20, 'tower_width_m': 10, 'floors_core': 20, 'floors_rim': 6,
                 'landmark': True, 'streets': True}

        def spec(name, origin):
            return {'generator_asset': bench.generator, 'instance_id': name, 'seed': 2099, 'lod': 'detail',
                    'origin_mm': list(origin), 'yaw_quarter_turns': 0, 'scale_permille': 1000, 'params': small,
                    'materials': dict(bench.materials)}

        started = time.perf_counter()
        head = world_tiles.create(bench.library, 'awakening', seed=2099, tile_size_mm=100_000)['revision_id']
        for index in range(9):
            origin = (50_000 + 100_000 * (index % 3), 50_000 + 100_000 * (index // 3), 0)
            head = world_tiles.place(bench.library, 'awakening', spec('district_%d' % index, origin), expected_head=head)['revision']['revision_id']
        full_seconds = time.perf_counter() - started
        record = world_tiles.read(bench.library, head)
        started = time.perf_counter()
        lods = world_tiles.lod_policy(record, (150_000, 150_000, 0), detail_within_mm=60_000, proxy_within_mm=120_000)
        change = world_tiles.apply_lod(bench.library, 'awakening', lods, expected_head=head)
        lod_seconds = time.perf_counter() - started
        started = time.perf_counter()
        moved = world_tiles.lod_policy(change['revision'], (50_000, 50_000, 0), detail_within_mm=60_000, proxy_within_mm=120_000)
        second = world_tiles.apply_lod(bench.library, 'awakening', moved, expected_head=change['revision']['revision_id'])
        move_seconds = time.perf_counter() - started
        started = time.perf_counter()
        report = world_tiles.reconstruct(bench.library, second['revision']['revision_id'])
        return {'scenario': 'world_reuse', 'category': 'reusable persistent worlds', 'tiles': record['totals']['tiles'],
                'totals_all_detail': record['totals'], 'totals_after_lod': change['revision']['totals'],
                'full_build_ms': round(full_seconds * 1000, 1), 'first_lod_assignment_ms': round(lod_seconds * 1000, 1),
                'camera_move_ms': round(move_seconds * 1000, 1), 'camera_move_rebuilt_tiles': len(second['rebuilt_tiles']),
                'camera_move_reused_tiles': len(second['reused_tiles']),
                'reconstruct_ms': round((time.perf_counter() - started) * 1000, 1), 'reconstruction_identical': report['identical'],
                'revision_id': second['revision']['revision_id'], 'render': 'NOT_RUN'}
    finally:
        bench.close()


def structural_composite(name):
    started = time.perf_counter()
    first = composite(name)
    seconds = time.perf_counter() - started
    second = composite(name)
    return {'composite': name, 'category': first['category'], 'seed': first['seed'], 'scene_sha256': sha(first['scene_bytes']),
            'plan_sha256': first['plan']['plan_sha256'], 'reproducible': first['scene_bytes'] == second['scene_bytes'],
            'scene_bytes': len(first['scene_bytes']), 'estimate': first['plan']['estimate'], 'chain': first['chain'],
            'material_reports': first['material_reports'], 'compose_ms': round(seconds * 1000, 1), 'render': 'NOT_RUN'}


# A persistent world whose nine tiles hold nine different generators (a diorama: every subject at its
# presentation scale). Each tile is a complete MSL scene, so the world as a whole exceeds the per-scene caps.
WORLD_SHOWCASE = {'world': 'awakening', 'seed': 2099, 'tile_size_mm': 100_000,
                  'tiles': (('god_mode_2099', 'detail'), ('architecture_tower', 'detail'), ('architecture_interior', 'detail'),
                            ('ecosystem_terrain', 'detail'), ('ecosystem_forest', 'detail'), ('ecosystem_water', 'detail'),
                            ('product_machine', 'detail'), ('transport_corridor', 'proxy'), ('character_mannequin', 'detail'))}


def showcase_world():
    """Build the showcase world in a temporary library. Returns its revision facts and every tile scene."""
    spec = WORLD_SHOWCASE
    with tempfile.TemporaryDirectory() as tmp:
        library = AssetLibrary(Path(tmp) / 'world.db', 'bench')
        try:
            head = world_tiles.create(library, spec['world'], seed=spec['seed'], tile_size_mm=spec['tile_size_mm'])['revision_id']
            lods = {}
            for index, (name, lod) in enumerate(spec['tiles']):
                _, op, params, _, scale, seed = SCENARIOS[name]
                module = generators.GENERATORS[op]
                palette = getattr(module, 'PREVIEW_PALETTE', {})
                materials = {}
                for position, role in enumerate(module.ROLES):
                    fields = palette.get(role) or {'base_color': [0.4, 0.42, 0.45], 'metallic': 0.1, 'roughness': round(0.4 + 0.02 * position, 2),
                                                   'emission_color': [0, 0, 0], 'emission_strength': 0}
                    materials[role] = library.add('material', canonical(fields), source='synthetic benchmark fixture', license_id=LICENSE,
                                                  license_evidence=b'Non-commercial benchmark fixture only',
                                                  tags=[role.replace('_', '-')], dependencies=[], synthetic=True)['asset_id']
                generator = library.add_recipe('generator', generators.recipe(op), tags=['benchmark'], dependencies=[],
                                               curator_authorized=True)['asset_id']
                tile = (index % 3, index // 3)
                size = spec['tile_size_mm']
                placement = {'generator_asset': generator, 'instance_id': name, 'seed': seed, 'lod': 'detail',
                             'origin_mm': [tile[0] * size + size // 2, tile[1] * size + size // 2, 0], 'yaw_quarter_turns': 0,
                             'scale_permille': scale, 'params': params, 'materials': materials}
                head = world_tiles.place(library, spec['world'], placement, expected_head=head)['revision']['revision_id']
                lods['%d,%d' % tile] = lod
            if any(lod != 'detail' for lod in lods.values()):
                head = world_tiles.apply_lod(library, spec['world'], lods, expected_head=head)['revision']['revision_id']
            record = world_tiles.read(library, head)
            report = world_tiles.reconstruct(library, head)
            tiles = []
            for index, (name, lod) in enumerate(spec['tiles']):
                key = '%d,%d' % (index % 3, index // 3)
                stored = record['tiles'][key]
                scene = library._readblob(stored['scene_blob'])
                tiles.append({'tile': key, 'scenario': name, 'generator': SCENARIOS[name][1], 'lod': stored['lod'],
                              'scene_sha256': sha(scene), 'plan_sha256': stored['plan_sha256'], 'estimate': stored['estimate'],
                              'scene_bytes': scene})
            return {'world': spec['world'], 'revision_id': head, 'totals': record['totals'], 'tiles': tiles,
                    'history_revisions_verified': report['history_revisions_verified'], 'reconstruction_identical': report['identical'],
                    'per_scene_caps': {'nodes': 64, 'instances': 128}}
        finally:
            library.close()


def star_mesh():
    """The synthetic fixture mesh of the mesh showcase: a closed 40-triangle star prism (canonical record)."""
    from . import mesh_convert
    ring = [(round(r * math.cos(math.radians(90 + 36 * k)), 6), round(r * math.sin(math.radians(90 + 36 * k)), 6))
            for k, r in ((k, 1.0 if k % 2 == 0 else 0.45) for k in range(10))]
    positions = [(0, 0, 0.25), (0, 0, -0.25)] + [(x, y, 0.25) for x, y in ring] + [(x, y, -0.25) for x, y in ring]
    indices = []
    for k in range(10):
        a, b, c, d = 2 + k, 2 + (k + 1) % 10, 12 + k, 12 + (k + 1) % 10
        indices += [0, a, b, 1, d, c, a, c, d, a, d, b]
    return mesh_convert.canonical_mesh(positions, indices, source_sha256=sha(b'musitu synthetic star prism fixture v1'))


def mesh_showcase():
    """A scene whose three box placeholders are bound to a curated mesh recipe. Returns scene, binding and assets."""
    from . import mesh_binding
    base_scene_bytes = stage.build('mesh_showcase', 2099, ((-2.5, -1.2, 0.0), (2.5, 1.2, 2.5)), view='hero', softbox_strength=8, floor=True)
    scene = json.loads(base_scene_bytes)
    def material(name, color, metallic, roughness, emission=0):
        return {'id': name, 'op': 'principled.v1', 'base_color': color, 'metallic': metallic, 'roughness': roughness,
                'emission_color': color if emission else [0, 0, 0], 'emission_strength': emission}
    scene['materials'] += [material('showcase_gold', [1, 0.77, 0.34], 1, 0.25), material('showcase_stone', [0.5, 0.5, 0.52], 0, 0.8),
                           material('showcase_cyan', [0.05, 0.6, 1], 0, 0.4, 4)]
    def box(name, dims, at, mat, turn=0):
        half = math.radians(turn) / 2
        return {'id': name, 'op': 'box.v1', 'parent': None, 'translation_m': at,
                'rotation_xyzw': [0, 0, round(math.sin(half), 9), round(math.cos(half), 9)], 'scale': [1, 1, 1],
                'dimensions_m': dims, 'material': mat}
    scene['nodes'] += [box('pedestal', [1.6, 1, 0.4], [0, 0, 0.2], 'showcase_stone'),
                       box('star', [2, 0.6, 2], [0, 0, 1.4], 'showcase_gold'),
                       box('star_left', [0.9, 0.3, 0.9], [-1.9, 0, 0.45], 'showcase_cyan', 30),
                       box('star_right', [0.9, 0.3, 0.9], [1.9, 0, 0.45], 'showcase_cyan', -30)]
    scene_bytes = canonical(scene)
    with tempfile.TemporaryDirectory() as tmp:
        library = AssetLibrary(Path(tmp) / 'mesh.db', 'bench')
        try:
            asset = library.add_recipe('model', star_mesh(), tags=['star', 'fixture'], dependencies=[], curator_authorized=True)['asset_id']
            bound = mesh_binding.bind_assets(library, scene_bytes, {'star': asset, 'star_left': asset, 'star_right': asset})
            status = library.status(asset)
        finally:
            library.close()
    plan = compile_scene(scene_bytes)
    return {'scene_bytes': scene_bytes, 'base_scene_bytes': base_scene_bytes, 'plan_sha256': plan['plan_sha256'],
            'plan_estimate': plan['estimate'], 'binding': bound['binding'],
            'asset_ids': bound['asset_ids'], 'asset_status': status}


def run_structural():
    cases = [structural(name) for name in available()]
    return {'schema': SUITE, 'kind': 'structural', 'cases': cases, 'composites': [structural_composite(name) for name in sorted(COMPOSITES)],
            'world': world_reuse(),
            'limitations': 'Pure Python compile timings with tracemalloc overhead on the host that ran them. '
                           'No renderer, GPU, visual-quality or competitor comparison.'}


def run_native(name, *, blender_root, authorization, output_root):
    """One genuine local CPU run of a scenario. Explicit, authorized call only; see studio/msl_native."""
    from ..msl_native import worker
    scene = scene_bytes(name)
    output_root = Path(output_root)
    scene_file = output_root / (name + '.scene.json')
    scene_file.write_bytes(scene)
    receipt = worker.execute(scene_file, sha(scene), output_root, blender_root, authorization=authorization)
    result = {'scenario': name, 'category': (COMPOSITES.get(name) or {}).get('category') or SCENARIOS[name][0], 'state': receipt['state'], 'failure': receipt.get('failure'),
              'failure_code': receipt.get('failure_code'), 'scene_sha256': sha(scene), 'plan_sha256': receipt['plan_sha256'],
              'estimate': receipt['estimate'], 'processes': receipt.get('processes'), 'qualification': receipt['qualification']}
    if receipt['state'] == 'VERIFIED':
        checks = receipt['verification']['checks']
        result.update(native_triangles=checks['evidence']['native_triangles'],
                      estimated_triangles=checks['evidence']['estimated_triangles'],
                      native_seconds=checks['evidence']['seconds'], render=checks['evidence']['render'],
                      artifacts=receipt['artifacts'], glb_semantic_sha256=checks['glb']['semantic_sha256'])
        try:
            from . import textures
            decoded = textures.decode_png((output_root / plan_scene_id(scene) / 'artifacts' / 'preview.png').read_bytes())
            result['image_statistics'] = textures.image_statistics(decoded)
            result['pixel_sha256'] = textures.pixel_digest(decoded)
        except ImportError:
            result['image_statistics'] = 'TEXTURE_INSPECTOR_NOT_PRESENT'
    return result, receipt


def image_difference(first, second):
    """Integer difference of two decoded images of the same shape (see textures.decode_png).

    Repeated native runs of one scene are not always byte-identical (measured: two of eleven
    benchmark scenes), so previews are compared with a tolerance, never by digest alone.
    """
    shape = ('width', 'height', 'channels', 'bit_depth')
    if any(first[key] != second[key] for key in shape) or first['bit_depth'] != 8:
        raise ValueError('images are not comparable')
    channels = first['channels']
    differing = largest = total = 0
    for row_a, row_b in zip(first['rows'], second['rows']):
        if row_a == row_b:
            continue
        for start in range(0, len(row_a), channels):
            deltas = [abs(row_a[start + c] - row_b[start + c]) for c in range(channels)]
            if any(deltas):
                differing += 1
                largest = max(largest, max(deltas))
                total += sum(deltas)
    return {'pixel_count': first['width'] * first['height'], 'differing_pixels': differing, 'max_channel_delta': largest,
            'sum_abs_delta': total}


# Tolerance for "the same preview" across runs of the pinned binary: at most 5 % of the pixels may
# differ and no channel by more than 16 of 255. Measured worst case on 2026-12-04: 2.9 % and 10.
PREVIEW_TOLERANCE = {'max_differing_permille': 50, 'max_channel_delta': 16}


def within_tolerance(difference):
    return (difference['differing_pixels'] * 1000 <= PREVIEW_TOLERANCE['max_differing_permille'] * difference['pixel_count']
            and difference['max_channel_delta'] <= PREVIEW_TOLERANCE['max_channel_delta'])


def plan_scene_id(scene):
    return compile_scene(scene)['scene_id']


if __name__ == '__main__':
    print(json.dumps(run_structural(), indent=1))
