"""Offline tests for the qualification overlay: receipts, conversion, revocation, tenancy."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from musitu_studio.studio.asset_intelligence import library as lib_module
from musitu_studio.studio.asset_intelligence import mesh_convert as mc
from musitu_studio.studio.asset_intelligence.library import AssetLibrary
from musitu_studio.studio.asset_intelligence.registry import LICENSE, Registry
from musitu_studio.studio.msl_v2.normalize import canonical
from musitu_studio.studio.asset_intelligence.tests.test_mesh_convert import TETRA_I, TETRA_P, TRIANGLE, build_glb, cube


class LibraryCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'library.db'
        self.lib = AssetLibrary(self.path, 'tenant_a')
        self.addCleanup(self.lib.close)
        self.other = AssetLibrary(self.path, 'tenant_b')
        self.addCleanup(self.other.close)

    def model(self, raw, library=None, **kw):
        args = dict(source='synthetic GLB fixture', license_id='CC0-1.0', license_evidence=b'curator claim only',
                    tags=['fixture'], dependencies=[])
        args.update(kw)
        return (library or self.lib).add('model', raw, **args)['asset_id']


class ConversionReceiptTests(LibraryCase):
    def test_conversion_is_evidence_and_quarantine_is_preserved(self):
        positions, indices, normals, uvs = cube()
        raw = build_glb(positions, indices, normals, uvs)
        asset = self.model(raw)
        receipt = self.lib.convert_model(asset, curator_authorized=True)
        self.assertEqual(receipt['profile'], 'mesh-conversion/1:m')
        self.assertEqual(receipt['asset_status'], 'QUARANTINED')
        self.assertFalse(receipt['execution_authorized'])
        self.assertFalse(receipt['commercial_approved'])
        self.assertEqual(receipt['lossy_channels_for_mesh_only_contract'], ['normal', 'uv0'])
        self.assertEqual(receipt['cross_checks'], {'msl_v21_sanitizer_on_derived': 'AGREE',
                                                   'c02_preflight_on_derived': 'AGREE',
                                                   'c02_preflight_on_source': 'OUT_OF_PROFILE'})
        self.assertEqual(receipt['descriptor']['topology']['watertight'], True)
        # The immutable record and every base-registry reader still see a quarantined asset.
        self.assertEqual(self.lib.get(asset)['status'], 'QUARANTINED')
        self.assertEqual(self.lib.status(asset), 'QUARANTINED')
        with self.assertRaises(ValueError):
            self.lib.resolve(asset)
        base = Registry(self.path, 'tenant_a')
        try:
            with self.assertRaises(ValueError):
                base.resolve(asset)
        finally:
            base.close()
        mesh = self.lib.mesh(asset)
        self.assertEqual(mesh, mc.convert_glb(raw))
        self.assertEqual(self.lib.receipt(asset, 'mesh-conversion/1:m'), receipt)
        self.assertEqual(self.lib.receipt_profiles(asset), ['mesh-conversion/1:m'])

    def test_base_profile_source_agrees_with_c02_preflight(self):
        asset = self.model(build_glb(TETRA_P, TETRA_I))
        receipt = self.lib.convert_model(asset, curator_authorized=True)
        self.assertEqual(receipt['cross_checks']['c02_preflight_on_source'], 'AGREE')
        self.assertEqual(receipt['lossy_channels_for_mesh_only_contract'], [])

    def test_replay_units_and_deduplication(self):
        raw = build_glb(TETRA_P, TETRA_I)
        asset = self.model(raw)
        first = self.lib.convert_model(asset, curator_authorized=True)
        self.assertEqual(self.lib.convert_model(asset, curator_authorized=True), first)
        centimetres = self.lib.convert_model(asset, curator_authorized=True, unit='cm')
        self.assertNotEqual(centimetres['mesh_blob'], first['mesh_blob'])
        self.assertEqual(self.lib.receipt_profiles(asset), ['mesh-conversion/1:cm', 'mesh-conversion/1:m'])
        self.assertEqual(self.lib.mesh(asset, unit='cm')['space']['source_unit'], 'cm')
        # Same geometry, different file (renumbered vertices): one canonical identity.
        order = [3, 1, 0, 2]
        renumber = {old: new for new, old in enumerate(order)}
        twin = self.model(build_glb([TETRA_P[i] for i in order], [renumber[i] for i in TETRA_I]), tags=['twin'])
        self.assertNotEqual(twin, asset)
        self.assertEqual(self.lib.convert_model(twin, curator_authorized=True)['mesh_blob'], first['mesh_blob'])
        self.assertEqual({hit['asset_id'] for hit in self.lib.assets_with_mesh(first['mesh_blob'])}, {asset, twin})
        self.assertEqual(self.other.assets_with_mesh(first['mesh_blob']), [])

    def test_trusted_role_kind_and_unit_are_required(self):
        asset = self.model(build_glb(*TRIANGLE))
        for flag in (False, None, 1, 'true'):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                self.lib.convert_model(asset, curator_authorized=flag)
        with self.assertRaises(ValueError):
            self.lib.convert_model(asset, curator_authorized=True, unit='km')
        texture = self.lib.add('texture', build_glb(*TRIANGLE), source='x', license_id='CC0-1.0',
                               license_evidence=b'claim', tags=[], dependencies=[])['asset_id']
        with self.assertRaises(ValueError):
            self.lib.convert_model(texture, curator_authorized=True)
        with self.assertRaises(ValueError):
            self.lib.mesh(asset)  # no receipt yet
        with self.assertRaises(ValueError):
            self.lib.convert_model('0' * 64, curator_authorized=True)

    def test_unsupported_or_malicious_bytes_leave_no_receipt(self):
        import io
        import zipfile
        blob = io.BytesIO()
        with zipfile.ZipFile(blob, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr('../../escape.py', b'x' * 200000)
        bomb = self.model(blob.getvalue())
        scripted = self.model(build_glb(*TRIANGLE, mutate=lambda d: d.update(extras={'script': 'import os'})), tags=['s'])
        external = self.model(build_glb(*TRIANGLE, mutate=lambda d: d['buffers'][0].update(uri='https://example.invalid/x')), tags=['e'])
        for asset in (bomb, scripted, external):
            with self.subTest(asset=asset[:8]):
                with self.assertRaises(ValueError):
                    self.lib.convert_model(asset, curator_authorized=True)
                self.assertEqual(self.lib.receipt_profiles(asset), [])
                self.assertEqual(self.lib.status(asset), 'QUARANTINED')
        self.assertFalse((Path(self.tmp.name) / 'escape.py').exists())
        self.assertFalse(self.lib._db.in_transaction)

    def test_cross_tenant_isolation_without_existence_oracle(self):
        asset = self.model(build_glb(TETRA_P, TETRA_I))
        self.lib.convert_model(asset, curator_authorized=True)
        missing = '1' * 64
        for call in (lambda a: self.other.convert_model(a, curator_authorized=True), self.other.mesh,
                     lambda a: self.other.receipt(a, 'mesh-conversion/1:m'), self.other.receipt_profiles,
                     self.other.status, lambda a: self.other.revoke(a, reason='x', curator_authorized=True)):
            with self.assertRaises(ValueError) as foreign:
                call(asset)
            with self.assertRaises(ValueError) as absent:
                call(missing)
            self.assertEqual(str(foreign.exception), str(absent.exception))
        # The same bytes registered by the other tenant are a different asset with separate evidence.
        twin = self.model(build_glb(TETRA_P, TETRA_I), library=self.other)
        self.assertNotEqual(twin, asset)
        self.assertEqual(self.other.receipt_profiles(twin), [])

    def test_revocation_blocks_conversion_and_reads(self):
        asset = self.model(build_glb(TETRA_P, TETRA_I))
        receipt = self.lib.convert_model(asset, curator_authorized=True)
        with self.assertRaises(ValueError):
            self.lib.revoke(asset, reason='x', curator_authorized=False)
        with self.assertRaises(ValueError):
            self.lib.revoke(asset, reason='bad\nreason', curator_authorized=True)
        self.lib.revoke(asset, reason='licence claim withdrawn', curator_authorized=True)
        self.lib.revoke(asset, reason='second call is idempotent', curator_authorized=True)
        self.assertEqual(self.lib.status(asset), 'REVOKED')
        with self.assertRaises(ValueError):
            self.lib.mesh(asset)
        with self.assertRaises(ValueError):
            self.lib.convert_model(asset, curator_authorized=True, unit='cm')
        self.assertEqual(self.lib.assets_with_mesh(receipt['mesh_blob']), [])
        # Evidence stays readable for audit; it is simply no longer usable.
        self.assertEqual(self.lib.receipt(asset, 'mesh-conversion/1:m'), receipt)
        reopened = AssetLibrary(self.path, 'tenant_a')
        try:
            self.assertEqual(reopened.status(asset), 'REVOKED')
        finally:
            reopened.close()

    def test_tampering_is_detected(self):
        asset = self.model(build_glb(TETRA_P, TETRA_I))
        receipt = self.lib.convert_model(asset, curator_authorized=True)
        db = self.lib._db
        original = db.execute('SELECT bytes FROM aip_blob WHERE tenant=? AND digest=?', ('tenant_a', receipt['mesh_blob'])).fetchone()[0]
        flipped = bytearray(original)
        flipped[40] ^= 1
        db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (bytes(flipped), 'tenant_a', receipt['mesh_blob']))
        with self.assertRaises(ValueError):
            self.lib.mesh(asset)
        db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (original, 'tenant_a', receipt['mesh_blob']))
        self.assertEqual(self.lib.mesh(asset)['mesh_sha256'], receipt['mesh_blob'])
        # A receipt row redirected to another tenant-local blob is rejected.
        row = db.execute('SELECT digest FROM aip_receipt WHERE tenant=? AND asset=?', ('tenant_a', asset)).fetchone()[0]
        db.execute('UPDATE aip_receipt SET digest=? WHERE tenant=? AND asset=?', (receipt['mesh_blob'], 'tenant_a', asset))
        with self.assertRaises(ValueError):
            self.lib.receipt(asset, 'mesh-conversion/1:m')
        db.execute('UPDATE aip_receipt SET digest=? WHERE tenant=? AND asset=?', (row, 'tenant_a', asset))
        # A forged receipt body with a self-consistent hash but a wrong tenant is rejected.
        forged = dict(receipt, tenant='tenant_b')
        forged.pop('receipt_sha256')
        from musitu_studio.studio.msl_v2.normalize import digest
        forged['receipt_sha256'] = digest(forged)
        blob = canonical(forged)
        import hashlib
        key = hashlib.sha256(blob).hexdigest()
        db.execute('INSERT INTO aip_blob VALUES(?,?,?)', ('tenant_a', key, blob))
        db.execute('UPDATE aip_receipt SET digest=? WHERE tenant=? AND asset=?', (key, 'tenant_a', asset))
        with self.assertRaises(ValueError):
            self.lib.receipt(asset, 'mesh-conversion/1:m')

    def test_source_bytes_changed_after_conversion_invalidate_the_mesh(self):
        asset = self.model(build_glb(TETRA_P, TETRA_I))
        self.lib.convert_model(asset, curator_authorized=True)
        record = self.lib.get(asset)
        self.lib._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (b'bad', 'tenant_a', record['content_sha256']))
        with self.assertRaises(ValueError):
            self.lib.mesh(asset)

    def test_failed_conversion_rolls_back(self):
        asset = self.model(build_glb(TETRA_P, TETRA_I))
        blobs = self.lib._db.execute('SELECT COUNT(*) FROM aip_blob').fetchone()[0]
        with mock.patch.object(AssetLibrary, '_attach', side_effect=ValueError('injected')):
            with self.assertRaises(ValueError):
                self.lib.convert_model(asset, curator_authorized=True)
        self.assertFalse(self.lib._db.in_transaction)
        self.assertEqual(self.lib._db.execute('SELECT COUNT(*) FROM aip_blob').fetchone()[0], blobs)
        self.assertEqual(self.lib.receipt_profiles(asset), [])
        self.assertEqual(self.lib.convert_model(asset, curator_authorized=True)['asset_status'], 'QUARANTINED')

    def test_receipt_limits(self):
        asset = self.model(build_glb(*TRIANGLE))
        for bad in ('Mesh/1', 'mesh', 'mesh/1:', 'mesh/1:UPPER', '../x/1', 'a' * 50 + '/1', 5, None):
            with self.subTest(profile=bad), self.assertRaises(ValueError):
                self.lib.receipt(asset, bad)
        self.lib._begin()
        try:
            for i in range(lib_module.MAX_RECEIPTS_PER_ASSET):
                self.lib._attach(asset, 'probe/%d' % i, {'n': i})
            with self.assertRaises(ValueError):
                self.lib._attach(asset, 'probe/999', {'n': 1})
            with self.assertRaises(ValueError):
                self.lib._attach(asset, 'probe/0', {'n': 'changed'})
            with self.assertRaises(ValueError):
                self.lib._attach(asset, 'big/1', {'pad': 'x' * 60000})
        finally:
            self.lib._db.rollback()

    def test_base_registry_behaviour_is_unchanged_through_the_library(self):
        payload = canonical({'base_color': [0.1, 0.2, 0.3], 'metallic': 0.8, 'roughness': 0.2,
                             'emission_color': [0, 0, 0], 'emission_strength': 0})
        material = self.lib.add('material', payload, source='synthetic fixture', license_id=LICENSE,
                                license_evidence=b'fixture only', tags=['metal'], dependencies=[], synthetic=True)
        self.assertEqual(self.lib.status(material['asset_id']), 'OFFLINE_FIXTURE_ONLY')
        self.assertEqual(self.lib.resolve(material['asset_id']), payload)
        self.assertEqual(self.lib.discover('material', ['metal'])[0]['asset_id'], material['asset_id'])
        self.lib.revoke(material['asset_id'], reason='test', curator_authorized=True)
        with self.assertRaises(ValueError):
            self.lib.resolve(material['asset_id'])
        self.assertEqual(self.lib.discover('material', ['metal']), [])

    def test_schema_is_additive_for_an_existing_base_database(self):
        base_path = Path(self.tmp.name) / 'legacy.db'
        base = Registry(base_path, 'tenant_a')
        asset = base.add('model', build_glb(*TRIANGLE), source='legacy', license_id='CC0-1.0', license_evidence=b'claim',
                         tags=[], dependencies=[])['asset_id']
        base.close()
        upgraded = AssetLibrary(base_path, 'tenant_a')
        try:
            self.assertEqual(upgraded.convert_model(asset, curator_authorized=True)['asset_status'], 'QUARANTINED')
        finally:
            upgraded.close()
        again = Registry(base_path, 'tenant_a')
        try:
            self.assertEqual(again.get(asset)['status'], 'QUARANTINED')
        finally:
            again.close()
        tables = {row[0] for row in sqlite3.connect(base_path).execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # Additive only: the four base tables are untouched; the overlay adds three tables and one guard trigger.
        self.assertEqual(tables, {'aip_blob', 'aip_asset', 'aip_world', 'aip_revision', 'aip_receipt', 'aip_revoked', 'aip_tombstone'})
        triggers = {row[0] for row in sqlite3.connect(base_path).execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        self.assertEqual(triggers, {'aip_revoked_stays_out'})


def _probe_validator(data):
    if set(data) != {'op', 'level'} or data['op'] != 'probe.v1' or type(data['level']) is not int or not 0 <= data['level'] <= 3:
        raise ValueError('probe recipe')
    return data


_probe_validator.VERSION = 'probe/1'


class TypedRecipeMechanismTests(LibraryCase):
    """Mechanism only, with an injected closed validator; real validators have their own suites."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(lib_module, 'typed_validators', lambda: {'vfx': _probe_validator})
        patcher.start()
        self.addCleanup(patcher.stop)

    def recipe(self, level=1, **kw):
        args = dict(tags=['probe'], dependencies=[], curator_authorized=True)
        args.update(kw)
        return self.lib.add_recipe('vfx', {'op': 'probe.v1', 'level': level}, **args)['asset_id']

    def test_typed_recipe_is_an_overlay_not_a_status_change(self):
        asset = self.recipe()
        self.assertEqual(self.lib.get(asset)['status'], 'QUARANTINED')
        self.assertEqual(self.lib.status(asset), 'OFFLINE_RECIPE_QUALIFIED')
        self.assertEqual(self.lib.resolve_recipe(asset), {'op': 'probe.v1', 'level': 1})
        self.assertEqual(self.lib.resolve_recipe(asset, kind='vfx'), {'op': 'probe.v1', 'level': 1})
        with self.assertRaises(ValueError):
            self.lib.resolve_recipe(asset, kind='material')
        with self.assertRaises(ValueError):
            self.lib.resolve(asset)  # the legacy resolver never accepts overlay-qualified recipes
        self.assertEqual(self.recipe(), asset)  # idempotent
        receipt = self.lib.receipt(asset, 'typed-recipe/2')
        self.assertEqual((receipt['validator'], receipt['license_id']), ('probe/1', LICENSE))
        self.assertFalse(receipt['commercial_approved'])

    def test_closed_validation_and_trusted_role(self):
        for data in ({'op': 'probe.v1', 'level': 9}, {'op': 'exec', 'level': 1}, {'op': 'probe.v1', 'level': 1, 'python': 'x'},
                     {'op': 'probe.v1'}, [], 'x'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.lib.add_recipe('vfx', data, tags=[], dependencies=[], curator_authorized=True)
        with self.assertRaises(ValueError):
            self.lib.add_recipe('vfx', {'op': 'probe.v1', 'level': 1}, tags=[], dependencies=[], curator_authorized=False)
        with self.assertRaises(ValueError):
            self.lib.add_recipe('audio', {'op': 'probe.v1', 'level': 1}, tags=[], dependencies=[], curator_authorized=True)
        self.assertEqual(self.lib._db.execute('SELECT COUNT(*) FROM aip_asset').fetchone()[0], 0)

    def test_validator_removed_or_tightened_closes_existing_recipes(self):
        asset = self.recipe(level=3)
        with mock.patch.object(lib_module, 'typed_validators', lambda: {}):
            with self.assertRaises(ValueError):
                self.lib.resolve_recipe(asset)

        def strict(data):
            if data.get('level', 9) > 1:
                raise ValueError('tightened')
            return data

        with mock.patch.object(lib_module, 'typed_validators', lambda: {'vfx': strict}):
            with self.assertRaises(ValueError):
                self.lib.resolve_recipe(asset)

    def test_dependency_closure_revocation_and_tenancy(self):
        leaf = self.recipe(level=0, tags=['leaf'])
        middle = self.recipe(level=1, dependencies=[leaf], tags=['middle'])
        top = self.recipe(level=2, dependencies=[middle], tags=['top'])
        self.assertEqual(self.lib.resolve_recipe(top)['level'], 2)
        with self.assertRaises(ValueError):
            self.other.resolve_recipe(top)
        with self.assertRaises(ValueError):
            self.other.add_recipe('vfx', {'op': 'probe.v1', 'level': 1}, tags=[], dependencies=[leaf], curator_authorized=True)
        quarantined = self.model(build_glb(*TRIANGLE))
        with self.assertRaises(ValueError):
            self.recipe(level=3, dependencies=[quarantined], tags=['bad'])
        self.lib.revoke(leaf, reason='withdrawn', curator_authorized=True)
        for asset in (leaf, middle, top):
            with self.subTest(asset=asset[:8]), self.assertRaises(ValueError):
                self.lib.resolve_recipe(asset)
        self.assertEqual(self.lib.status(top), 'OFFLINE_RECIPE_QUALIFIED')  # own status; closure decides resolution
        self.assertEqual(self.lib.discover('vfx', ['top']), [])

    def test_tampered_recipe_bytes_or_forged_overlay_row(self):
        asset = self.recipe()
        record = self.lib.get(asset)
        db = self.lib._db
        db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (b'{"level":9,"op":"probe.v1"}', 'tenant_a', record['content_sha256']))
        with self.assertRaises(ValueError):
            self.lib.resolve_recipe(asset)
        # An overlay row without a valid receipt blob does not qualify a quarantined asset.
        opaque = self.model(build_glb(*TRIANGLE))
        db.execute('INSERT INTO aip_receipt VALUES(?,?,?,?)', ('tenant_a', opaque, 'typed-recipe/2', '0' * 64))
        with self.assertRaises(ValueError):
            self.lib.resolve_recipe(opaque)


if __name__ == '__main__':
    unittest.main()
