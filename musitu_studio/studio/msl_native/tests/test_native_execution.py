"""GENUINE native runs. Skipped unless an operator explicitly opts in.

Set both variables on a machine where the owner has authorized local CPU runs:

    MUSITU_NATIVE_BLENDER_ROOT   root of the pinned, extracted official Blender 4.5.17 LTS archive
    MUSITU_NATIVE_AUTHORIZATION  SHA-256 of the private owner authorization record

Absent variables mean SKIPPED, never PASS. These tests start real Blender
processes (CPU only, isolated namespaces, no network) and nothing else: no
provider, queue, ledger, deployment or GPU.
"""
import hashlib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from musitu_studio.studio.msl_native import verify, worker

ROOT = Path(__file__).resolve().parents[1]
SCENES = {'orbit_reveal': ROOT.parent / 'msl_v2' / 'fixtures' / 'orbit_reveal.json',
          'conformance_all_ops': ROOT / 'fixtures' / 'conformance_all_ops.json'}
BLENDER = os.environ.get('MUSITU_NATIVE_BLENDER_ROOT')
REFERENCE = os.environ.get('MUSITU_NATIVE_AUTHORIZATION', '')
ENABLED = bool(BLENDER) and re.fullmatch(r'[0-9a-f]{64}', REFERENCE) is not None


@unittest.skipUnless(ENABLED, 'native execution not authorized in this environment (variables unset)')
class NativeExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='musitu-native-test-')
        self.addCleanup(self.tmp.cleanup)
        self.authorization = worker.authorization(REFERENCE)

    def run_scene(self, scene_path, subdir, **kw):
        out = Path(self.tmp.name) / subdir
        out.mkdir()
        raw = Path(scene_path).read_bytes()
        return worker.execute(scene_path, hashlib.sha256(raw).hexdigest(), out, BLENDER, authorization=self.authorization, **kw), out

    def test_fixtures_execute_and_verify_independently(self):
        for scene_id, path in SCENES.items():
            with self.subTest(scene=scene_id):
                receipt, out = self.run_scene(path, scene_id)
                self.assertEqual(receipt['state'], 'VERIFIED', receipt.get('failure_code'))
                self.assertEqual(receipt['qualification'], 'LOCAL_NATIVE_RENDER_VERIFIED')
                self.assertEqual(receipt['execution_mode'], 'CPU_ONLY')
                self.assertFalse(receipt['gate5_accepted'])
                self.assertFalse(receipt['gate6_accepted'])
                run = out / scene_id
                self.assertEqual(json.loads((run / 'worker_receipt.json').read_text()), receipt)
                # Verification is repeatable from the files alone.
                self.assertEqual(verify.verify_run(run, path.read_bytes(), worker.load_profile()), receipt['verification'])
                evidence = json.loads((run / 'evidence.json').read_text())
                self.assertEqual(evidence['network_interfaces'], ['lo'])
                self.assertEqual(evidence['render']['device'], 'CPU')
                # The checked-in evidence came from the same pinned binary. The image is byte
                # reproducible; the export is reproducible as scene graph + canonical geometry
                # (the exporter's triangle order is not stable, so GLB bytes may differ).
                recorded = json.loads((ROOT / 'evidence' / scene_id / 'worker_receipt.json').read_text())
                self.assertEqual(receipt['artifacts']['preview.png']['sha256'], recorded['artifacts']['preview.png']['sha256'])
                self.assertEqual(receipt['verification']['checks']['glb']['semantic_sha256'],
                                 recorded['verification']['checks']['glb']['semantic_sha256'])

    def test_native_processes_never_write_into_the_source_tree(self):
        source = ROOT.parents[1]

        def caches():
            return sorted(str(p) for p in source.rglob('__pycache__'))

        before = caches()
        receipt, _ = self.run_scene(SCENES['orbit_reveal'], 'readonly')
        self.assertEqual(receipt['state'], 'VERIFIED')
        self.assertEqual(caches(), before)

    def test_image_bytes_and_export_semantics_are_reproducible_across_runs(self):
        first, _ = self.run_scene(SCENES['conformance_all_ops'], 'a')
        second, _ = self.run_scene(SCENES['conformance_all_ops'], 'b')
        self.assertEqual(first['state'], 'VERIFIED')
        self.assertEqual(first['artifacts']['preview.png'], second['artifacts']['preview.png'])
        self.assertEqual(first['verification']['checks']['glb']['semantic_sha256'],
                         second['verification']['checks']['glb']['semantic_sha256'])
        self.assertEqual(first['verification']['checks']['glb']['geometry'], second['verification']['checks']['glb']['geometry'])

    def test_timeout_kills_the_whole_process_group_and_fails(self):
        receipt, out = self.run_scene(SCENES['conformance_all_ops'], 'timeout', timeout_seconds=1)
        self.assertEqual((receipt['state'], receipt['failure']), ('FAILED', 'EXECUTE_TIMEOUT'))
        self.assertFalse(receipt['native_render_verified'])
        self.assertNotIn('verification', receipt)
        leftovers = [p for p in Path('/proc').iterdir() if p.name.isdigit() and self.tmp.name.encode() in _cmdline(p)]
        self.assertEqual(leftovers, [])

    def test_tampered_output_fails_reverification(self):
        receipt, out = self.run_scene(SCENES['orbit_reveal'], 'tamper')
        self.assertEqual(receipt['state'], 'VERIFIED')
        glb = out / 'orbit_reveal' / 'artifacts' / 'scene.glb'
        data = bytearray(glb.read_bytes())
        data[-9] ^= 1
        glb.write_bytes(bytes(data))
        with self.assertRaises(verify.NativeMismatch):
            verify.verify_run(out / 'orbit_reveal', SCENES['orbit_reveal'].read_bytes(), worker.load_profile())

    def test_invalid_scene_never_reaches_blender(self):
        scene = json.loads(SCENES['orbit_reveal'].read_bytes())
        scene['nodes'][0]['script'] = 'import os'
        path = Path(self.tmp.name) / 'bad.json'
        path.write_bytes(json.dumps(scene).encode())
        out = Path(self.tmp.name) / 'closed'
        out.mkdir()
        with self.assertRaises(worker.NativeClosed):
            worker.execute(path, hashlib.sha256(path.read_bytes()).hexdigest(), out, BLENDER, authorization=self.authorization)
        self.assertEqual(list(out.iterdir()), [])


def _cmdline(process):
    try:
        return (process / 'cmdline').read_bytes()
    except OSError:
        return b''


if __name__ == '__main__':
    unittest.main()
