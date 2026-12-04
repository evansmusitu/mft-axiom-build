"""Persistent tiled worlds: spatial partitioning, incremental rebuilds, exact reconstruction.

A single MSL V2 scene is capped at 64 nodes and 128 evaluated instances. Those
caps are not lifted here. A world is instead a set of square tiles; each tile is
its own complete MSL V2 scene in tile-local coordinates, built from the
generator placements whose footprint lies inside it. World scale comes from
many bounded tiles, each independently validated by the canonical compiler.

Revisions are immutable and content addressed (same tables and compare-and-swap
head as ``worlds``). A change rebuilds only the tiles it touches; every other
tile keeps its scene bytes and plan digest, which is what makes caching and
re-rendering only affected tiles possible later. ``reconstruct`` rebuilds a
whole revision from its recorded placements and seeds and must reproduce every
tile byte for byte.

Local trusted-curator store, like the registry: no authentication, no
execution rights. A tile scene is a draft that still needs approval.
"""
from . import generators, production_v2, stage
from .generators.core import Builder
from .registry import TOKEN, require, sha, valid_id
from ..msl_v2.compile_plan import compile_scene
from ..msl_v2.normalize import canonical, digest
from ..msl_v2.parse import parse_scene
from ..msl_v2.registry import ID, check

SCHEMA = 'musitu.studio.world-tiles-revision.v1'
PLACEMENT_FIELDS = {'generator_asset', 'instance_id', 'seed', 'lod', 'origin_mm', 'yaw_quarter_turns', 'scale_permille',
                    'params', 'materials'}
MAX_TILES = 64
MAX_PLACEMENTS = 256
MIN_TILE_MM, MAX_TILE_MM = 10_000, 400_000


def tile_of(origin_mm, tile_size_mm):
    return origin_mm[0] // tile_size_mm, origin_mm[1] // tile_size_mm


def _tile_key(tile):
    return '%d,%d' % tile


def _scene_id(world, tile):
    def part(value):
        return ('m%d' % -value) if value < 0 else str(value)
    name = '%s_t%s_%s' % (world, part(tile[0]), part(tile[1]))
    check(name, ID)
    return name


def _placement(spec):
    require(type(spec) is dict and set(spec) == PLACEMENT_FIELDS, 'placement shape')
    check(spec['instance_id'], ID)
    require(type(spec['origin_mm']) is list and len(spec['origin_mm']) == 3
            and all(type(v) is int and abs(v) <= 10_000_000 for v in spec['origin_mm']), 'placement origin')
    return spec


def build_tile(library, world, seed, tile, tile_size_mm, placements, *, lod=None):
    """Compile one tile from its placements. Deterministic in its inputs; no stored state is read."""
    require(placements, 'empty tile')
    centre = (tile[0] * tile_size_mm + tile_size_mm // 2, tile[1] * tile_size_mm + tile_size_mm // 2)
    local = []
    boxes = []
    for spec in sorted(placements, key=lambda p: p['instance_id']):
        recipe = generators.validate_recipe(library.resolve_recipe(spec['generator_asset'], kind='generator'))
        module = generators.GENERATORS[recipe['op']]
        origin = [spec['origin_mm'][0] - centre[0], spec['origin_mm'][1] - centre[1], spec['origin_mm'][2]]
        rect = production_v2.footprint(module, module.check(spec['params']), origin, spec['yaw_quarter_turns'], spec['scale_permille'])
        half = tile_size_mm // 2
        require(-half <= rect[0] and rect[2] <= half and -half <= rect[1] and rect[3] <= half, 'placement crosses a tile boundary')
        level = lod or spec['lod']
        dry = Builder(instance_id=spec['instance_id'], seed=spec['seed'], lod=level, materials={r: 'M_' + r for r in module.ROLES},
                      origin_mm=tuple(origin), yaw_quarter_turns=spec['yaw_quarter_turns'], scale_permille=spec['scale_permille'])
        module.generate(dry, module.check(spec['params']))
        boxes.append(dry.bounds())
        local.append((spec, origin, level, getattr(module, 'STAGE_FLOOR', True)))
    bounds = (tuple(min(b[0][i] for b in boxes) for i in range(3)), tuple(max(b[1][i] for b in boxes) for i in range(3)))
    scene = stage.build(_scene_id(world, tile), seed, bounds, floor=all(item[3] for item in local))
    occupied = []
    assets = []
    rects = {}
    for spec, origin, level, _ in local:
        request = canonical({**spec, 'schema': production_v2.SCHEMA, 'base_revision_digest': sha(scene), 'origin_mm': origin,
                             'lod': level})
        review = production_v2.compile_request_v2(library, request, base_scene=scene, expected_base_revision=sha(scene),
                                                  occupied=occupied)
        scene = review['scene_bytes']
        occupied.append({'instance_id': spec['instance_id'], 'layer': review['placement']['layer'],
                         'rect_mm': review['placement']['rect_mm']})
        rects[spec['instance_id']] = {'layer': review['placement']['layer'], 'rect_mm': review['placement']['rect_mm']}
        assets += [a for a in review['asset_ids'] if a not in assets]
    plan = compile_scene(scene)
    return {'scene_bytes': scene, 'plan_sha256': plan['plan_sha256'], 'estimate': plan['estimate'], 'lod': lod,
            'instances': sorted(rects), 'footprints': rects, 'asset_ids': assets, 'tile_origin_mm': list(centre)}


def _head(library, world):
    row = library._db.execute('SELECT head FROM aip_world WHERE tenant=? AND world=?', (library._tenant, world)).fetchone()
    return row[0] if row else None


def _totals(tiles):
    keys = ('source_nodes', 'instances', 'triangles', 'unique_meshes')
    return {'tiles': len(tiles), **{k: sum(t['estimate'][k] for t in tiles.values()) for k in keys}}


def _commit(library, world, parent, seed, tile_size_mm, placements, tiles, expected_head):
    """Store one immutable revision and move the head with compare-and-swap."""
    db, tenant = library._db, library._tenant
    require(not db.in_transaction, 'nested transaction prohibited')
    db.execute('BEGIN IMMEDIATE')
    try:
        actual = _head(library, world)
        require(actual == expected_head, 'stale world head')
        if actual is None:
            require(db.execute('SELECT COUNT(*) FROM aip_world WHERE tenant=?', (tenant,)).fetchone()[0] < 128, 'world count')
        require(db.execute('SELECT COUNT(*) FROM aip_revision WHERE tenant=?', (tenant,)).fetchone()[0] < 1024, 'revision count')
        stored_tiles = {}
        for key, tile in sorted(tiles.items()):
            stored_tiles[key] = {'scene_blob': library._storeblob(tile['scene_bytes']), 'plan_sha256': tile['plan_sha256'],
                                 'estimate': tile['estimate'], 'lod': tile['lod'], 'instances': tile['instances'],
                                 'footprints': tile['footprints'], 'asset_ids': tile['asset_ids'],
                                 'tile_origin_mm': tile['tile_origin_mm']}
        stored_placements = []
        for spec in sorted(placements, key=lambda p: p['instance_id']):
            stored_placements.append({'instance_id': spec['instance_id'], 'tile': list(tile_of(spec['origin_mm'], tile_size_mm)),
                                      'spec_blob': library._storeblob(canonical(spec))})
        assets = sorted({a for tile in tiles.values() for a in tile['asset_ids']})
        require(len(assets) <= 128, 'revision asset count')
        # Inside the write transaction: an asset revoked after the tiles were built must not enter a new head.
        for asset in assets:
            library.resolve_recipe(asset)
        record = {'schema': SCHEMA, 'tenant': tenant, 'world': world, 'parent': parent, 'seed': seed,
                  'tile_size_mm': tile_size_mm, 'placements': stored_placements, 'tiles': stored_tiles,
                  'totals': _totals(tiles), 'asset_ids': assets, 'execution_authorized': False}
        key = digest(record)
        record['revision_id'] = key
        encoded = canonical(record)
        require(len(encoded) <= 60000, 'revision record size')
        if db.execute('SELECT 1 FROM aip_revision WHERE tenant=? AND id=?', (tenant, key)).fetchone() is None:
            db.execute('INSERT INTO aip_revision VALUES(?,?,?)', (tenant, key, encoded))
        db.execute('INSERT INTO aip_world VALUES(?,?,?) ON CONFLICT(tenant,world) DO UPDATE SET head=excluded.head',
                   (tenant, world, key))
        db.commit()
        return record
    except BaseException:
        db.rollback()
        raise


def create(library, world, *, seed, tile_size_mm):
    require(type(world) is str and TOKEN.fullmatch(world) and len(world) <= 24, 'world id')
    require(type(seed) is int and 0 <= seed <= 2 ** 32 - 1, 'world seed')
    require(type(tile_size_mm) is int and MIN_TILE_MM <= tile_size_mm <= MAX_TILE_MM, 'tile size')
    return _commit(library, world, None, seed, tile_size_mm, [], {}, None)


def read(library, revision_id, *, verify=True):
    """Load one revision. With ``verify`` every tile is recompiled and every asset re-resolved."""
    require(valid_id(revision_id), 'revision digest')
    row = library._db.execute('SELECT record FROM aip_revision WHERE tenant=? AND id=?',
                              (library._tenant, revision_id)).fetchone()
    require(row is not None, 'revision unavailable')
    record = parse_scene(row[0])
    require(record.get('schema') == SCHEMA and record.get('revision_id') == revision_id and record.get('tenant') == library._tenant
            and digest({k: v for k, v in record.items() if k != 'revision_id'}) == revision_id, 'revision integrity')
    # A self-consistent record is still refused if it claims any authority.
    require(record.get('execution_authorized') is False and record.get('commercial_approved', False) is False, 'revision integrity')
    if verify:
        for tile in record['tiles'].values():
            require(compile_scene(library._readblob(tile['scene_blob']))['plan_sha256'] == tile['plan_sha256'], 'tile plan mismatch')
        for asset in record['asset_ids']:
            library.resolve_recipe(asset)
        for placement in record['placements']:
            library._readblob(placement['spec_blob'])
    return record


def _specs(library, record):
    return [_placement(parse_scene(library._readblob(p['spec_blob']))) for p in record['placements']]


def _loaded_tiles(library, record):
    return {key: {**tile, 'scene_bytes': library._readblob(tile['scene_blob'])} for key, tile in record['tiles'].items()}


def _apply(library, world, expected_head, placements, lods, touched):
    """Rebuild exactly the touched tiles; carry every other tile over unchanged."""
    prior = read(library, expected_head)
    require(prior['world'] == world, 'world mismatch')
    require(len(placements) <= MAX_PLACEMENTS and len({p['instance_id'] for p in placements}) == len(placements), 'placement set')
    size, seed = prior['tile_size_mm'], prior['seed']
    by_tile = {}
    for spec in placements:
        by_tile.setdefault(tile_of(spec['origin_mm'], size), []).append(spec)
    require(len(by_tile) <= MAX_TILES, 'tile count')
    old = _loaded_tiles(library, prior)
    tiles = {}
    rebuilt = []
    for tile, members in sorted(by_tile.items()):
        key = _tile_key(tile)
        if key in touched or key not in old:
            tiles[key] = build_tile(library, world, seed, tile, size, members, lod=lods.get(key))
            rebuilt.append(key)
        else:
            tiles[key] = old[key]
    record = _commit(library, world, expected_head, seed, size, placements, tiles, expected_head)
    return {'revision': record, 'rebuilt_tiles': rebuilt, 'reused_tiles': sorted(set(tiles) - set(rebuilt)),
            'removed_tiles': sorted(set(old) - set(tiles))}


def _lods(record):
    return {key: tile['lod'] for key, tile in record['tiles'].items() if tile['lod'] is not None}


def place(library, world, spec, *, expected_head):
    """Add one generator placement; only its tile is rebuilt."""
    spec = _placement(spec)
    prior = read(library, expected_head, verify=False)
    placements = _specs(library, prior)
    require(spec['instance_id'] not in {p['instance_id'] for p in placements}, 'instance already placed')
    key = _tile_key(tile_of(spec['origin_mm'], prior['tile_size_mm']))
    return _apply(library, world, expected_head, placements + [spec], _lods(prior), {key})


def remove(library, world, instance_id, *, expected_head):
    prior = read(library, expected_head, verify=False)
    placements = _specs(library, prior)
    target = next((p for p in placements if p['instance_id'] == instance_id), None)
    require(target is not None, 'instance not placed')
    key = _tile_key(tile_of(target['origin_mm'], prior['tile_size_mm']))
    return _apply(library, world, expected_head, [p for p in placements if p is not target], _lods(prior), {key})


def lod_policy(record, camera_mm, *, detail_within_mm, proxy_within_mm):
    """Shot-dependent level of detail per tile from the camera's ground distance. Integer arithmetic only."""
    require(type(detail_within_mm) is int and type(proxy_within_mm) is int and 0 < detail_within_mm <= proxy_within_mm, 'LOD radii')
    require(type(camera_mm) in (list, tuple) and len(camera_mm) >= 2 and all(type(v) is int for v in camera_mm[:2]), 'camera')
    out = {}
    for key, tile in record['tiles'].items():
        dx, dy = tile['tile_origin_mm'][0] - camera_mm[0], tile['tile_origin_mm'][1] - camera_mm[1]
        squared = dx * dx + dy * dy
        out[key] = 'detail' if squared <= detail_within_mm ** 2 else 'proxy' if squared <= proxy_within_mm ** 2 else 'impostor'
    return out


def apply_lod(library, world, lods, *, expected_head):
    """Set the level of detail of tiles; only tiles whose level changes are rebuilt."""
    prior = read(library, expected_head, verify=False)
    require(type(lods) is dict and set(lods) <= set(prior['tiles']) and all(v in ('impostor', 'proxy', 'detail') for v in lods.values()),
            'LOD assignment')
    current = _lods(prior)
    changed = {key for key, level in lods.items() if current.get(key) != level}
    return _apply(library, world, expected_head, _specs(library, prior), {**current, **lods}, changed)


def _ancestry(library, record):
    """Follow the parent links to the first revision: every ancestor must exist, be intact and be the same world."""
    seen, parent = {record['revision_id']}, record['parent']
    while parent is not None:
        require(parent not in seen and len(seen) <= 1024, 'revision history cycle')
        ancestor = read(library, parent, verify=False)       # raises when the row is missing or was edited
        require((ancestor['world'], ancestor['seed'], ancestor['tile_size_mm']) ==
                (record['world'], record['seed'], record['tile_size_mm']), 'revision history mismatch')
        seen.add(parent)
        parent = ancestor['parent']
    return len(seen)


def reconstruct(library, revision_id):
    """Rebuild every tile from the recorded placements, seeds and assets and require identical bytes.

    Also verifies the whole history chain and every stored number: nothing in the report is taken from
    the stored record without having been recomputed.
    """
    record = read(library, revision_id)
    history = _ancestry(library, record)
    by_tile = {}
    for spec in _specs(library, record):
        by_tile.setdefault(_tile_key(tile_of(spec['origin_mm'], record['tile_size_mm'])), []).append(spec)
    require(set(by_tile) == set(record['tiles']), 'tile set mismatch')
    rebuilt_tiles = {}
    for key, members in sorted(by_tile.items()):
        tile = tuple(int(v) for v in key.split(','))
        rebuilt = build_tile(library, record['world'], record['seed'], tile, record['tile_size_mm'], members,
                             lod=record['tiles'][key]['lod'])
        stored = record['tiles'][key]
        require(sha(rebuilt['scene_bytes']) == stored['scene_blob'] and rebuilt['plan_sha256'] == stored['plan_sha256'],
                'world reconstruction mismatch')
        require(all(rebuilt[field] == stored[field] for field in ('estimate', 'instances', 'footprints', 'asset_ids', 'tile_origin_mm')),
                'world reconstruction mismatch')
        rebuilt_tiles[key] = rebuilt
    totals = _totals(rebuilt_tiles)
    require(totals == record['totals']
            and record['asset_ids'] == sorted({a for tile in rebuilt_tiles.values() for a in tile['asset_ids']}),
            'world reconstruction mismatch')
    return {'revision_id': revision_id, 'tiles_reconstructed': len(by_tile), 'totals': totals,
            'history_revisions_verified': history, 'identical': True}


def head(library, world):
    require(type(world) is str and TOKEN.fullmatch(world), 'world id')
    return _head(library, world)
