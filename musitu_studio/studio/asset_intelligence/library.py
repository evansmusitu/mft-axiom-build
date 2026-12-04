"""Qualification overlay over the C02 registry. Additive: the base ``Registry``
record format and behaviour are unchanged. Qualification added here is invisible
to a base ``Registry`` opened on the same database (it keeps treating such assets
as unqualified). Revocation is different: it must hold for EVERY reader of the
database, so a revoked record is moved out of the base table into a tombstone and
a database trigger refuses to insert it again; a base ``Registry`` then reports
the asset as unavailable, for the asset and for everything that depends on it.

The immutable asset record keeps its ingest-time status. Everything learned
later is an append-only, tenant-scoped overlay event:

* inspection/conversion receipts for QUARANTINED external bytes (the asset stays
  quarantined; a receipt is evidence, never an approval);
* typed-recipe qualification for closed synthetic JSON recipes that the base
  validator does not know (offline fixture scope only, never commercial);
* revocation, which stops resolution of the asset and of everything that
  depends on it.

This is still a local trusted-curator store, not an authenticated service. The
tenant is bound at construction by trusted code; every mutating overlay call
needs an explicit ``curator_authorized=True`` supplied by that trusted caller,
never by a model, proposal or user field. Nothing here authorizes execution.
"""
import re
import sqlite3

from .registry import LICENSE, Registry, require, sha, valid_id
from . import mesh_convert
from ..msl_v2.normalize import canonical, digest
from ..msl_v2.parse import parse_scene

RECEIPT_SCHEMA = 'musitu.studio.asset-receipt.v1'
PROFILE = re.compile(r'[a-z][a-z0-9.-]{0,39}/[0-9]{1,3}(:[a-z0-9.-]{1,24})?')
REASON = re.compile(r'[A-Za-z0-9][A-Za-z0-9 _.,:/-]{0,159}')
RECIPE_PROFILE = 'typed-recipe/2'
MAX_RECEIPT_BYTES = 49152
MAX_RECEIPTS_PER_ASSET = 16


def _curator(flag):
    require(flag is True, 'explicit trusted curator role required')


def typed_validators():
    """Closed table of reviewed typed-recipe validators (kind -> callable).

    Imported lazily so that this module stays importable while a division is
    absent; an unknown kind is rejected, never guessed.
    """
    table = {}
    try:
        from .generators import validate_recipe as generator_recipe
        table['generator'] = generator_recipe
    except ImportError:
        pass
    try:
        from .materials import validate_recipe as material_recipe
        table['material'] = material_recipe
    except ImportError:
        pass
    table['model'] = mesh_recipe
    return table


def mesh_recipe(data):
    """A canonical mesh record as a typed recipe: curated synthetic fixture meshes only (at most 64 KiB).

    External model bytes never take this path: they stay QUARANTINED with a conversion receipt.
    """
    require(type(data) is dict and data.get('schema') == mesh_convert.SCHEMA, 'mesh recipe')
    try:
        mesh_convert.verify_mesh(data)
    except mesh_convert.MeshRejected as rejected:
        raise ValueError('mesh recipe: ' + rejected.code) from None
    return data


mesh_recipe.VERSION = 'mesh-recipe/1.0.0'


class AssetLibrary(Registry):
    def __init__(self, path, tenant):
        super().__init__(path, tenant)
        self._db.executescript('''
        CREATE TABLE IF NOT EXISTS aip_receipt(tenant TEXT NOT NULL,asset TEXT NOT NULL,profile TEXT NOT NULL,digest TEXT NOT NULL,PRIMARY KEY(tenant,asset,profile));
        CREATE TABLE IF NOT EXISTS aip_revoked(tenant TEXT NOT NULL,asset TEXT NOT NULL,reason TEXT NOT NULL,PRIMARY KEY(tenant,asset));
        CREATE TABLE IF NOT EXISTS aip_tombstone(tenant TEXT NOT NULL,asset TEXT NOT NULL,record BLOB NOT NULL,PRIMARY KEY(tenant,asset));
        CREATE TRIGGER IF NOT EXISTS aip_revoked_stays_out BEFORE INSERT ON aip_asset
            WHEN EXISTS (SELECT 1 FROM aip_revoked WHERE tenant=NEW.tenant AND asset=NEW.id)
            BEGIN SELECT RAISE(ABORT, 'asset revoked'); END;
        CREATE INDEX IF NOT EXISTS aip_receipt_digest ON aip_receipt(tenant,digest);''')
        # Revocations recorded before tombstones existed are completed here.
        pending = self._db.execute('SELECT r.asset FROM aip_revoked r JOIN aip_asset a ON a.tenant=r.tenant AND a.id=r.asset '
                                   'WHERE r.tenant=?', (self._tenant,)).fetchall()
        if pending:
            self._begin()
            try:
                for (asset,) in pending:
                    self._entomb(asset)
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise

    # ---- transactions -------------------------------------------------
    def _begin(self):
        require(not self._db.in_transaction, 'nested transaction prohibited')
        self._db.execute('BEGIN IMMEDIATE')

    # ---- revocation ---------------------------------------------------
    def is_revoked(self, asset_id):
        require(valid_id(asset_id), 'invalid asset id')
        return self._db.execute('SELECT 1 FROM aip_revoked WHERE tenant=? AND asset=?',
                                (self._tenant, asset_id)).fetchone() is not None

    def _entomb(self, asset_id):
        """Move one record out of the base table, unchanged, so that no reader of the database can resolve it."""
        row = self._db.execute('SELECT record FROM aip_asset WHERE tenant=? AND id=?', (self._tenant, asset_id)).fetchone()
        if row is not None:
            self._db.execute('INSERT OR IGNORE INTO aip_tombstone VALUES(?,?,?)', (self._tenant, asset_id, row[0]))
            self._db.execute('DELETE FROM aip_asset WHERE tenant=? AND id=?', (self._tenant, asset_id))

    def revoke(self, asset_id, *, reason, curator_authorized):
        _curator(curator_authorized)
        require(type(reason) is str and REASON.fullmatch(reason), 'revocation reason')
        self.get(asset_id)
        self._begin()
        try:
            self._db.execute('INSERT OR IGNORE INTO aip_revoked VALUES(?,?,?)', (self._tenant, asset_id, reason))
            self._entomb(asset_id)
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise

    def get(self, asset_id):
        """Base lookup; a revoked asset is read from its tombstone so that it can still be named, audited and refused."""
        require(valid_id(asset_id), 'invalid asset id')
        # Base table first, tombstone second: a record only ever moves in that direction, so a concurrent
        # revocation between the two reads cannot make an existing asset look unavailable.
        row = self._db.execute('SELECT record FROM aip_asset WHERE tenant=? AND id=?', (self._tenant, asset_id)).fetchone()
        if row is None:
            row = self._db.execute('SELECT record FROM aip_tombstone WHERE tenant=? AND asset=?',
                                   (self._tenant, asset_id)).fetchone()
        require(row is not None, 'asset unavailable')
        record = parse_scene(row[0])
        require(record.get('asset_id') == asset_id and record.get('tenant') == self._tenant
                and digest({k: v for k, v in record.items() if k != 'asset_id'}) == asset_id, 'record integrity')
        return record

    def add(self, *args, **kwargs):
        try:
            return super().add(*args, **kwargs)
        except sqlite3.IntegrityError:
            if self._db.in_transaction:
                self._db.rollback()
            raise ValueError('asset revoked') from None      # the database refuses to take a revoked record back

    def asset_ids(self):
        """Every asset id of this tenant in order, including revoked ones."""
        return [row[0] for row in self._db.execute(
            'SELECT id FROM aip_asset WHERE tenant=? UNION SELECT asset FROM aip_tombstone WHERE tenant=? ORDER BY 1',
            (self._tenant, self._tenant))]

    def _active_tree(self, asset_id):
        """The asset and its whole dependency closure exist for this tenant and are not revoked."""
        seen = set()
        active = set()

        def visit(key, depth):
            require(depth <= 16 and key not in active and len(seen) < 256, 'dependency bound/cycle')
            record = self.get(key)
            require(not self.is_revoked(key), 'asset revoked')
            if key in seen:
                return
            active.add(key)
            for dep in record['dependencies']:
                visit(dep, depth + 1)
            active.remove(key)
            seen.add(key)

        visit(asset_id, 1)
        return seen

    # Base-class entry points honour revocation when called through the library.
    def resolve(self, asset_id):
        self._active_tree(asset_id)
        return super().resolve(asset_id)

    # ---- receipts -----------------------------------------------------
    def _receipt_row(self, asset_id, profile):
        return self._db.execute('SELECT digest FROM aip_receipt WHERE tenant=? AND asset=? AND profile=?',
                                (self._tenant, asset_id, profile)).fetchone()

    def _attach(self, asset_id, profile, body):
        """Insert-only. An identical receipt replays; a different one for the same key conflicts."""
        require(type(profile) is str and PROFILE.fullmatch(profile), 'receipt profile')
        record = self.get(asset_id)
        receipt = {'schema': RECEIPT_SCHEMA, 'tenant': self._tenant, 'asset_id': asset_id, 'profile': profile,
                   'asset_content_sha256': record['content_sha256'], 'execution_authorized': False,
                   'commercial_approved': False, **body}
        receipt['receipt_sha256'] = digest(receipt)
        encoded = canonical(receipt)
        require(len(encoded) <= MAX_RECEIPT_BYTES, 'receipt size')
        row = self._receipt_row(asset_id, profile)
        if row is not None:
            require(row[0] == sha(encoded), 'receipt conflict')
            return receipt
        count = self._db.execute('SELECT COUNT(*) FROM aip_receipt WHERE tenant=? AND asset=?',
                                 (self._tenant, asset_id)).fetchone()[0]
        require(count < MAX_RECEIPTS_PER_ASSET, 'receipt count limit')
        self._db.execute('INSERT INTO aip_receipt VALUES(?,?,?,?)',
                         (self._tenant, asset_id, profile, self._storeblob(encoded)))
        return receipt

    def receipt(self, asset_id, profile):
        """Read and integrity-check one receipt; missing and foreign are indistinguishable."""
        require(type(profile) is str and PROFILE.fullmatch(profile), 'receipt profile')
        record = self.get(asset_id)
        row = self._receipt_row(asset_id, profile)
        require(row is not None, 'receipt unavailable')
        data = parse_scene(self._readblob(row[0]))
        body = {k: v for k, v in data.items() if k != 'receipt_sha256'}
        require(data.get('schema') == RECEIPT_SCHEMA and data.get('tenant') == self._tenant
                and data.get('asset_id') == asset_id and data.get('profile') == profile
                and data.get('asset_content_sha256') == record['content_sha256']
                and data.get('receipt_sha256') == digest(body)
                and data.get('execution_authorized') is False and data.get('commercial_approved') is False,
                'receipt integrity')
        return data

    def receipt_profiles(self, asset_id):
        self.get(asset_id)
        return [row[0] for row in self._db.execute(
            'SELECT profile FROM aip_receipt WHERE tenant=? AND asset=? ORDER BY profile', (self._tenant, asset_id))]

    # ---- effective status --------------------------------------------
    def status(self, asset_id):
        """Effective status = immutable ingest status plus overlay events."""
        record = self.get(asset_id)
        if self.is_revoked(asset_id):
            return 'REVOKED'
        if record['status'] == 'OFFLINE_FIXTURE_ONLY':
            return 'OFFLINE_FIXTURE_ONLY'
        if self._receipt_row(asset_id, RECIPE_PROFILE) is not None:
            return 'OFFLINE_RECIPE_QUALIFIED'
        return 'QUARANTINED'

    # ---- typed synthetic recipes -------------------------------------
    def add_recipe(self, kind, data, *, tags, dependencies, curator_authorized, source='studio synthetic recipe'):
        """Register a closed synthetic JSON recipe under the reviewed typed validators.

        The stored record stays QUARANTINED for any base-registry reader; the
        qualification is an overlay receipt, re-validated on every resolution.
        Scope is offline fixtures only: the synthetic test licence, never commercial.
        """
        _curator(curator_authorized)
        validators = typed_validators()
        require(type(kind) is str and kind in validators, 'typed recipe kind not enabled')
        require(type(data) is dict, 'recipe must be an object')
        payload = canonical(data)
        normalized = validators[kind](parse_scene(payload))
        require(canonical(normalized) == payload, 'recipe not in canonical form')
        require(type(dependencies) is list and all(valid_id(dep) for dep in dependencies), 'dependencies')
        for dep in dependencies:
            self.resolve_recipe(dep)
        record = self.add(kind, payload, source=source, license_id=LICENSE,
                          license_evidence=b'Synthetic Studio recipe: offline fixture use only; no commercial grant.',
                          tags=tags, dependencies=dependencies, synthetic=False)
        self._begin()
        try:
            self._attach(record['asset_id'], RECIPE_PROFILE,
                         {'kind': kind, 'validator': getattr(validators[kind], 'VERSION', 'unversioned'),
                          'qualification': 'OFFLINE_RECIPE_QUALIFIED', 'license_id': LICENSE})
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise
        return record

    def _qualified_payload(self, asset_id):
        """Fully validate ONE asset as a resolvable offline recipe; no dependency walk."""
        record = self.get(asset_id)
        require(not self.is_revoked(asset_id), 'asset revoked')
        if record['status'] == 'OFFLINE_FIXTURE_ONLY':
            return record, parse_scene(Registry.resolve(self, asset_id))
        qualification = self.receipt(asset_id, RECIPE_PROFILE)
        validators = typed_validators()
        require(record['kind'] in validators and qualification.get('kind') == record['kind']
                and qualification.get('qualification') == 'OFFLINE_RECIPE_QUALIFIED'
                and record['license_id'] == LICENSE and record['commercial_approved'] is False, 'asset not qualified')
        payload = self._readblob(record['content_sha256'])
        require(len(payload) == record['bytes'], 'content size')
        self._readblob(record['license_sha256'])
        normalized = validators[record['kind']](parse_scene(payload))
        require(canonical(normalized) == payload, 'recipe not in canonical form')
        return record, normalized

    def resolve_recipe(self, asset_id, kind=None):
        """Return the validated recipe object for a legacy synthetic or typed-qualified asset.

        The whole dependency closure must exist for this tenant, be unrevoked and
        be independently re-validated; nothing is trusted from a stored status.
        """
        closure = self._active_tree(asset_id)
        record, normalized = self._qualified_payload(asset_id)
        require(kind is None or record['kind'] == kind, 'asset kind')
        for key in sorted(closure - {asset_id}):
            self._qualified_payload(key)
        return normalized

    def discover(self, kind, tags, limit=10):
        """Base tag discovery over legacy fixtures, skipping revoked assets instead of failing."""
        from .registry import KINDS, tags_checked
        require(type(kind) is str and kind in KINDS and type(limit) is int and 1 <= limit <= 25, 'query shape')
        wanted = set(tags_checked(tags))
        matches = []
        for (key,) in self._db.execute('SELECT id FROM aip_asset WHERE tenant=? ORDER BY id', (self._tenant,)).fetchall():
            record = self.get(key)
            if record['kind'] != kind or self.status(key) not in ('OFFLINE_FIXTURE_ONLY', 'OFFLINE_RECIPE_QUALIFIED'):
                continue
            score = len(wanted.intersection(record['tags']))
            if wanted and not score:
                continue
            try:
                self.resolve_recipe(key)
            except ValueError:
                continue
            matches.append((score, key, record))
        return [record for _, _, record in sorted(matches, key=lambda item: (-item[0], item[1]))[:limit]]

    # ---- bounded mesh conversion (Phase 1) ---------------------------
    def _quarantined_model(self, asset_id):
        record = self.get(asset_id)
        require(not self.is_revoked(asset_id), 'asset revoked')
        require(record['kind'] == 'model' and record['status'] == 'QUARANTINED'
                and record['commercial_approved'] is False, 'quarantined model required')
        data = self._readblob(record['content_sha256'])
        require(len(data) == record['bytes'], 'content size')
        self._readblob(record['license_sha256'])
        return record, data

    def convert_model(self, asset_id, *, curator_authorized, unit='m'):
        """Convert tenant-bound quarantined GLB bytes to the canonical mesh and store the evidence.

        Two independent existing parsers must agree with the converter on the
        derived mesh-only file. The asset remains QUARANTINED afterwards.
        """
        _curator(curator_authorized)
        require(type(unit) is str and unit in mesh_convert.UNIT_SCALES, 'unit')
        record, data = self._quarantined_model(asset_id)
        mesh = mesh_convert.convert_glb(data, unit=unit)
        checks = _cross_check(data, mesh, unit)
        buffer = mesh_convert.encode_mesh(mesh)
        descriptor = mesh_convert.describe(mesh)
        profile = 'mesh-conversion/1:' + unit
        self._begin()
        try:
            blob = self._storeblob(buffer)
            require(blob == mesh['mesh_sha256'], 'mesh identity')
            receipt = self._attach(asset_id, profile, {
                'descriptor': descriptor, 'mesh_blob': blob, 'cross_checks': checks,
                'lossy_channels_for_mesh_only_contract': mesh_convert.lossy_channels(mesh),
                'asset_status': 'QUARANTINED', 'license_id': record['license_id'],
                'license_sha256': record['license_sha256']})
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise
        return receipt

    def mesh(self, asset_id, *, unit='m'):
        """Rebuild and re-verify the stored canonical mesh for a converted, unrevoked asset."""
        require(type(unit) is str and unit in mesh_convert.UNIT_SCALES, 'unit')
        record, data = self._quarantined_model(asset_id)
        receipt = self.receipt(asset_id, 'mesh-conversion/1:' + unit)
        require(receipt['descriptor'].get('source_sha256') == record['content_sha256'] == sha(data), 'mesh source binding')
        mesh = mesh_convert.decode_mesh(self._readblob(receipt['mesh_blob']), receipt['descriptor'])
        require(mesh['mesh_sha256'] == receipt['mesh_blob'], 'mesh identity')
        return mesh

    def assets_with_mesh(self, mesh_sha256):
        """Tenant-scoped deduplication query: which of this tenant's assets convert to this geometry."""
        require(valid_id(mesh_sha256), 'invalid mesh id')
        found = []
        for asset, profile in self._db.execute(
                "SELECT asset,profile FROM aip_receipt WHERE tenant=? AND profile LIKE 'mesh-conversion/1:%' ORDER BY asset,profile",
                (self._tenant,)).fetchall():
            try:
                if self.receipt(asset, profile)['mesh_blob'] == mesh_sha256 and not self.is_revoked(asset):
                    found.append({'asset_id': asset, 'profile': profile})
            except ValueError:
                continue
        return found


def _cross_check(source, mesh, unit):
    """Defence in depth: independent existing parsers must agree with the converter."""
    from .glb_preflight import LIMIT, MAX_INDICES, MAX_VERTICES, inspect_glb
    from ..msl_v21.assets import sanitize_glb
    derived = mesh_convert.to_mesh_only_glb(mesh)
    sanitized = sanitize_glb(derived)
    require(sanitized['triangles'] == mesh['triangle_count'] and sanitized['indices'] == mesh['indices']
            and len(sanitized['positions']) == mesh['vertex_count'], 'independent sanitizer disagreement')
    for theirs, ours in zip(sanitized['positions'], mesh['positions']):
        require(float(theirs[0]) == ours[0] and float(theirs[1]) == ours[2] and -float(theirs[2]) == ours[1],
                'independent sanitizer disagreement')
    checks = {'msl_v21_sanitizer_on_derived': 'AGREE'}
    if len(derived) <= LIMIT and mesh['vertex_count'] <= MAX_VERTICES and 3 * mesh['triangle_count'] <= MAX_INDICES:
        preflight = inspect_glb(derived)
        require(preflight['vertices'] == mesh['vertex_count'] and preflight['triangles'] == mesh['triangle_count'],
                'independent preflight disagreement')
        checks['c02_preflight_on_derived'] = 'AGREE'
    else:
        checks['c02_preflight_on_derived'] = 'OUT_OF_PROFILE'
    try:
        original = inspect_glb(source)
    except ValueError:
        checks['c02_preflight_on_source'] = 'OUT_OF_PROFILE'
    else:
        require(original['vertices'] == mesh['welding']['source_vertices'], 'independent preflight disagreement')
        if unit == 'm':
            lo, hi = original['bounds_m']
            require([lo[0], -hi[2] if hi[2] else 0.0, lo[1]] == mesh['bounds_m']['min']
                    and [hi[0], -lo[2] if lo[2] else 0.0, hi[1]] == mesh['bounds_m']['max']
                    or mesh['welding']['unreferenced_vertices_removed'] > 0, 'independent preflight disagreement')
        checks['c02_preflight_on_source'] = 'AGREE'
    return checks
