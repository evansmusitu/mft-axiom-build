"""Offline fail-closed tests of the native runner's preconditions. Blender is never started."""
import hashlib
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from musitu_studio.studio.msl_native import __main__ as cli
from musitu_studio.studio.msl_native import worker

ROOT = Path(__file__).resolve().parents[1]
SCENE = ROOT.parent / 'msl_v2' / 'fixtures' / 'orbit_reveal.json'
REFERENCE = hashlib.sha256(b'synthetic test reference, not an owner authorization').hexdigest()


class Preconditions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / 'out'
        self.out.mkdir()
        self.fake = self.root / 'blender-fake'
        self.fake.mkdir()
        binary = self.fake / 'blender'
        binary.write_bytes(b'#!/bin/sh\nexit 0\n')
        binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
        self.sha = hashlib.sha256(SCENE.read_bytes()).hexdigest()
        # Any attempt to start a process in these tests is a failure of the fail-closed design.
        patcher = mock.patch.object(worker.subprocess, 'Popen', side_effect=AssertionError('process started'))
        patcher.start()
        self.addCleanup(patcher.stop)
        runner = mock.patch.object(worker.subprocess, 'run', side_effect=AssertionError('process started'))
        runner.start()
        self.addCleanup(runner.stop)

    def run_closed(self, reason, **overrides):
        args = dict(scene_path=SCENE, expected_sha256=self.sha, output_root=self.out, blender_root=self.fake,
                    authorization=worker.authorization(REFERENCE))
        args.update(overrides)
        with self.assertRaises(worker.NativeClosed) as caught:
            worker.execute(args.pop('scene_path'), args.pop('expected_sha256'), args.pop('output_root'),
                           args.pop('blender_root'), **args)
        self.assertEqual(str(caught.exception), reason)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_authorization_is_explicit_exact_and_local_cpu_only(self):
        good = worker.authorization(REFERENCE)
        self.assertEqual(good['scope'], 'OWNER_AUTHORIZED_LOCAL_SANDBOX_CPU')
        bad = [None, {}, 'yes', True, dict(good, scope='HOSTED'), dict(good, device='GPU'), dict(good, device='T4'),
               dict(good, blender_release='4.5.14 LTS'), dict(good, reference_sha256='abc'), dict(good, reference_sha256=None),
               dict(good, extra='x'), {k: v for k, v in good.items() if k != 'reference_sha256'},
               dict(good, schema='musitu.studio.native-authorization.v0'), dict(good, scope='OWNER_AUTHORIZED_LOCAL_SANDBOX_GPU')]
        for record in bad:
            with self.subTest(record=record):
                self.run_closed('NATIVE_EXECUTION_NOT_AUTHORIZED', authorization=record)

    def test_scene_must_be_the_exact_approved_valid_msl_bytes(self):
        self.run_closed('SCENE_DIGEST_INVALID', expected_sha256='XYZ')
        self.run_closed('SCENE_DIGEST_INVALID', expected_sha256=None)
        self.run_closed('SCENE_DIGEST_MISMATCH', expected_sha256='0' * 64)
        missing = self.root / 'missing.json'
        self.run_closed('SCENE_FILE_INVALID', scene_path=missing)
        link = self.root / 'link.json'
        link.symlink_to(SCENE)
        self.run_closed('SCENE_FILE_INVALID', scene_path=link)
        big = self.root / 'big.json'
        big.write_bytes(b' ' * 70000)
        self.run_closed('SCENE_FILE_INVALID', scene_path=big, expected_sha256=hashlib.sha256(big.read_bytes()).hexdigest())
        empty = self.root / 'empty.json'
        empty.write_bytes(b'')
        self.run_closed('SCENE_FILE_INVALID', scene_path=empty, expected_sha256=hashlib.sha256(b'').hexdigest())
        for label, mutate in {'unknown field': lambda s: s.update(python='import os'),
                              'v1 schema': lambda s: s.update(schema='musitu.blender.job.v1'),
                              'amplification': lambda s: s['nodes'][2].update(count_x=128, count_y=128)}.items():
            scene = json.loads(SCENE.read_bytes())
            mutate(scene)
            path = self.root / 'bad.json'
            path.write_bytes(json.dumps(scene).encode())
            with self.subTest(case=label):
                self.run_closed('SCENE_NOT_VALID_MSL', scene_path=path, expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest())

    def test_fractional_animated_frame_rate_is_refused(self):
        scene = json.loads(SCENE.read_bytes())
        scene['fps'] = {'num': 60, 'den': 7}
        path = self.root / 'fractional.json'
        path.write_bytes(json.dumps(scene).encode())
        self.run_closed('NATIVE_FRACTIONAL_FPS_ANIMATION_UNSUPPORTED', scene_path=path,
                        expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest())

    def test_only_the_pinned_official_binary_is_accepted(self):
        self.run_closed('BLENDER_BINARY_NOT_PINNED')
        self.run_closed('BLENDER_BINARY_INVALID', blender_root=self.root / 'absent')
        (self.fake / 'blender').chmod(0o600)
        self.run_closed('BLENDER_BINARY_INVALID')
        (self.fake / 'blender').unlink()
        (self.fake / 'blender').symlink_to('/bin/true')
        self.run_closed('BLENDER_BINARY_INVALID')
        linked_root = self.root / 'linked'
        linked_root.symlink_to(self.fake)
        self.run_closed('BLENDER_BINARY_INVALID', blender_root=linked_root)

    def test_pinned_executable_with_a_modified_tree_is_refused(self):
        pinned = worker.load_profile()['blender']
        with mock.patch.object(worker, 'sha256_file', return_value=pinned['executable_sha256']):
            self.run_closed('BLENDER_TREE_NOT_PINNED', verify_tree=True)

    def test_output_root_timeout_and_isolation(self):
        pinned = worker.load_profile()['blender']['executable_sha256']
        with mock.patch.object(worker, 'sha256_file', return_value=pinned):
            self.run_closed('OUTPUT_ROOT_INVALID', output_root=self.root / 'absent')
            link = self.root / 'outlink'
            link.symlink_to(self.out)
            self.run_closed('OUTPUT_ROOT_INVALID', output_root=link)
            for bad in (0, -1, 100000, 2.5, True, '60'):
                with self.subTest(timeout=bad):
                    self.run_closed('NATIVE_TIMEOUT_INVALID', timeout_seconds=bad)
            # Isolation that cannot be established closes the run before a run directory exists.
            with mock.patch.object(worker.subprocess, 'run', side_effect=OSError('no unshare')):
                self.run_closed('ISOLATION_UNAVAILABLE')
            with mock.patch.object(worker.subprocess, 'run', return_value=mock.Mock(returncode=1)):
                self.run_closed('ISOLATION_UNAVAILABLE')

    def test_run_directory_is_never_reused(self):
        pinned = worker.load_profile()['blender']['executable_sha256']
        (self.out / 'orbit_reveal').mkdir()
        with mock.patch.object(worker, 'sha256_file', return_value=pinned), \
                mock.patch.object(worker.subprocess, 'run', return_value=mock.Mock(returncode=0)):
            with self.assertRaises(worker.NativeClosed) as caught:
                worker.execute(SCENE, self.sha, self.out, self.fake, authorization=worker.authorization(REFERENCE))
        self.assertEqual(str(caught.exception), 'RUN_DIRECTORY_EXISTS')


class ProfileTests(unittest.TestCase):
    def test_profile_pins_cpu_only_and_keeps_gates_open(self):
        profile = worker.load_profile()
        self.assertEqual(profile['device'], 'CPU')
        self.assertEqual((profile['gate5'], profile['gate6'], profile['release'], profile['independent_approvals']),
                         ('OPEN', 'OPEN', 'NO_GO', '0/12'))
        self.assertEqual(profile['blender']['version'], [4, 5, 17])
        self.assertIn('--net', profile['isolation_argv'])
        self.assertIn('--user', profile['isolation_argv'])
        self.assertIn('--disable-autoexec', profile['blender_argv'])
        self.assertIn('--factory-startup', profile['blender_argv'])
        self.assertEqual(sorted(profile['environment']), ['LANG', 'PATH'])
        self.assertFalse({'HOME', 'USER'} & set(profile['environment']))
        for digest in ('archive_sha256', 'executable_sha256', 'tree_sha256'):
            self.assertRegex(profile['blender'][digest], r'^[0-9a-f]{64}$')

    def test_tampered_profile_is_refused(self):
        original = (ROOT / 'profile.json').read_text()
        for key, value in (('device', 'GPU'), ('gate5', 'CLOSED'), ('gate6', 'ACCEPTED'), ('release', 'GO'), ('schema', 'x')):
            changed = json.loads(original)
            changed[key] = value
            with self.subTest(key=key), mock.patch.object(Path, 'read_text', return_value=json.dumps(changed)):
                with self.assertRaises(worker.NativeClosed):
                    worker.load_profile()

    def test_installation_digest_is_deterministic_and_content_sensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'a').mkdir()
            (root / 'a' / 'x.py').write_text('print(1)\n')
            (root / 'blender').write_bytes(b'\x7fELF')
            os.symlink('a/x.py', root / 'link')
            first = worker.installation_digest(root)
            self.assertEqual(first, worker.installation_digest(root))
            self.assertEqual((first['tree_files'], first['tree_bytes']), (2, 13))
            (root / 'a' / 'x.py').write_text('print(2)\n')
            self.assertNotEqual(worker.installation_digest(root)['tree_sha256'], first['tree_sha256'])
            (root / 'a' / 'x.py').write_text('print(1)\n')
            self.assertEqual(worker.installation_digest(root), first)
            (root / 'a' / '__pycache__').mkdir()
            (root / 'a' / '__pycache__' / 'x.pyc').write_bytes(b'cache')
            self.assertNotEqual(worker.installation_digest(root)['tree_sha256'], first['tree_sha256'])

    def test_cli_requires_the_exact_scope_acknowledgement(self):
        argv = ['--scene', str(SCENE), '--blender-root', '/nonexistent', '--output-root', '/nonexistent',
                '--authorization-sha256', REFERENCE]
        with mock.patch.object(worker, 'execute', side_effect=AssertionError('must not run')):
            self.assertEqual(cli.main(argv + ['--accept-scope', 'ANY']), 2)
        self.assertEqual(cli.main(argv + ['--accept-scope', 'OWNER_AUTHORIZED_LOCAL_SANDBOX_CPU']), 2)  # closed: bad binary


if __name__ == '__main__':
    unittest.main()
