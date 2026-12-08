"""Shared-file checks: the source keeps every listed file, copies match their lock and releaseway/actions main."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

M = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/verify-shared.py'))


class VerifySharedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / 'scripts').mkdir()
        (self.root / 'scripts/tool.py').write_text('print(1)\n')

    def tearDown(self):
        self.temp.cleanup()

    def write_lock(self, files, commit='a' * 40):
        (self.root / M['LOCK']).write_text(json.dumps(dict(source_commit=commit, files=files)))

    def locked(self):
        self.write_lock({'scripts/tool.py': hashlib.sha256(b'print(1)\n').hexdigest()})

    def test_source_requires_every_manifest_file(self):
        (self.root / M['MANIFEST']).write_text(json.dumps(dict(files=['scripts/tool.py'])))
        self.assertIn('1 shared source files', M['verify'](self.root))
        (self.root / 'scripts/tool.py').unlink()
        with self.assertRaisesRegex(ValueError, 'missing: scripts/tool.py'):
            M['verify'](self.root)

    def test_copy_matches_lock(self):
        self.locked()
        self.assertIn('1 shared files match', M['verify'](self.root))

    def test_one_byte_change_fails_with_sync_hint(self):
        self.locked()
        (self.root / 'scripts/tool.py').write_text('print(2)\n')
        with self.assertRaisesRegex(ValueError, r'differ from .*scripts/tool.py.*sync-shared.py --to'):
            M['verify'](self.root)

    def test_missing_copy_fails(self):
        self.locked()
        (self.root / 'scripts/tool.py').unlink()
        with self.assertRaisesRegex(ValueError, 'scripts/tool.py'):
            M['verify'](self.root)

    def test_requires_exactly_one_role(self):
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            M['verify'](self.root)
        self.locked()
        (self.root / M['MANIFEST']).write_text(json.dumps(dict(files=[])))
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            M['verify'](self.root)

    def test_rejects_malformed_or_escaping_records(self):
        for name in ['../outside.py', '/etc/passwd', 'scripts/../x.py', 'scripts//x.py', '', '.git/HEAD']:
            self.write_lock({name: '0' * 64})
            with self.assertRaisesRegex(ValueError, 'unsafe', msg=name):
                M['verify'](self.root)
        self.write_lock({'scripts/tool.py': 'short'})
        with self.assertRaisesRegex(ValueError, 'sha256'):
            M['verify'](self.root)
        self.write_lock({}, commit='main')
        with self.assertRaisesRegex(ValueError, 'source_commit'):
            M['verify'](self.root)
        (self.root / M['LOCK']).write_text('[]')
        with self.assertRaisesRegex(ValueError, 'JSON object'):
            M['verify'](self.root)
        (self.root / M['LOCK']).unlink()
        for manifest in [dict(files=['a', 'a']), dict(files=[1]), ['a']]:
            (self.root / M['MANIFEST']).write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, 'duplicates', msg=manifest):
                M['verify'](self.root)

    def test_linked_copy_fails(self):
        outside = Path(self.temp.name, 'outside.py')
        outside.write_text('print(1)\n')
        (self.root / 'scripts/tool.py').unlink()
        (self.root / 'scripts/tool.py').symlink_to(outside)
        self.locked()
        with self.assertRaisesRegex(ValueError, 'scripts/tool.py'):
            M['verify'](self.root)


class RemoteTests(unittest.TestCase):
    """A file:// repository stands in for releaseway/actions; its files are only read."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.source = Path(self.temp.name, 'source')
        self.copy = Path(self.temp.name, 'copy')
        self.url = self.source.as_uri()
        self.source.mkdir()
        self.git('init', '-q', '-b', 'main')
        # allowFilter makes the file:// source serve a blobless fetch like GitHub does.
        for name, value in [('user.name', 'test'), ('user.email', 'test@example.invalid'),
                            ('commit.gpgsign', 'false'), ('core.hooksPath', '/dev/null'),
                            ('uploadpack.allowFilter', 'true')]:
            self.git('config', name, value)
        self.publish({'scripts/tool.py': 'print(1)\n'})
        self.sync()

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args):
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        return subprocess.check_output(['git', '-C', str(self.source), *args], stderr=subprocess.DEVNULL,
                                       text=True, env=env).strip()

    def publish(self, files):
        for name, text in files.items():
            (self.source / name).parent.mkdir(parents=True, exist_ok=True)
            (self.source / name).write_text(text)
        (self.source / M['MANIFEST']).write_text(json.dumps(dict(files=sorted(files))))
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'publish')
        return self.git('rev-parse', 'HEAD')

    def sync(self):
        files = json.loads((self.source / M['MANIFEST']).read_text())['files']
        for name in files:
            (self.copy / name).parent.mkdir(parents=True, exist_ok=True)
            (self.copy / name).write_bytes((self.source / name).read_bytes())
        (self.copy / 'scripts').mkdir(parents=True, exist_ok=True)
        (self.copy / M['LOCK']).write_text(json.dumps(dict(
            source_commit=self.git('rev-parse', 'HEAD'),
            files={name: M['digest'](self.copy / name) for name in files})))

    def test_matching_copy_passes_even_after_unrelated_source_commits(self):
        self.assertIn('1 shared files match', M['verify_remote'](self.copy, self.url))
        (self.source / 'README.md').write_text('not shared\n')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'docs')
        self.assertIn(self.git('rev-parse', 'HEAD'), M['verify_remote'](self.copy, self.url))

    def test_stale_copy_lists_behind_files_with_sync_hint(self):
        self.publish({'scripts/tool.py': 'print(2)\n', 'scripts/new.py': 'new\n'})
        with self.assertRaisesRegex(ValueError, r'behind .*: scripts/new.py, scripts/tool.py\. Run scripts/sync-shared.py'):
            M['verify_remote'](self.copy, self.url)

    def test_dropped_shared_file_still_present_is_behind(self):
        self.publish({'scripts/new.py': 'new\n'})
        self.sync()
        self.publish({'scripts/tool.py': 'print(1)\n'})
        with self.assertRaisesRegex(ValueError, 'behind .*: scripts/new.py'):
            M['verify_remote'](self.copy, self.url)

    def test_lock_commit_missing_from_main_asks_to_push_first(self):
        self.git('checkout', '-q', '-b', 'unpushed')
        self.publish({'scripts/tool.py': 'print(3)\n'})
        self.sync()
        self.git('checkout', '-q', 'main')
        with self.assertRaisesRegex(ValueError, 'not on releaseway/actions main .*Push releaseway/actions first'):
            M['verify_remote'](self.copy, self.url)

    def test_fetch_failure_is_reported_as_unchecked(self):
        missing = Path(self.temp.name, 'missing').as_uri()
        with mock.patch.dict(os.environ, {'RELEASEWAY_SHARED_REMOTE': missing}):
            with self.assertRaisesRegex(ValueError, 'cannot check releaseway/actions main'):
                M['verify_remote'](self.copy)

    def test_runs_only_in_synced_copies(self):
        with self.assertRaisesRegex(ValueError, 'only in synced copies'):
            M['verify_remote'](self.source, self.url)

    def test_compares_the_main_branch_not_a_tag_named_main(self):
        self.git('update-ref', 'refs/tags/main', 'HEAD')
        self.publish({'scripts/tool.py': 'print(4)\n'})
        with self.assertRaisesRegex(ValueError, 'behind .*: scripts/tool.py'):
            M['verify_remote'](self.copy, self.url)

    def test_ignores_git_variables_of_the_calling_repository(self):
        before = self.git('config', '--list', '--local')
        with mock.patch.dict(os.environ, {'GIT_DIR': str(self.source / '.git')}):
            M['verify_remote'](self.copy, self.url)
        self.assertEqual(self.git('config', '--list', '--local'), before)

    def test_manifest_entry_missing_on_main_cannot_be_checked(self):
        (self.source / M['MANIFEST']).write_text(json.dumps(dict(files=['scripts/ghost.py', 'scripts/tool.py'])))
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'broken manifest')
        with self.assertRaisesRegex(ValueError, 'cannot check .*non-file entries: scripts/ghost.py'):
            M['verify_remote'](self.copy, self.url)

    def test_missing_manifest_on_main_cannot_be_checked(self):
        self.git('rm', '-q', M['MANIFEST'])
        self.git('commit', '-q', '-m', 'drop manifest')
        with self.assertRaisesRegex(ValueError, 'cannot check .*shared-manifest.json'):
            M['verify_remote'](self.copy, self.url)

    def test_command_line_runs_both_checks(self):
        script = Path(__file__).resolve().parents[1] / 'scripts/verify-shared.py'
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        env['RELEASEWAY_SHARED_REMOTE'] = self.url
        result = subprocess.run([sys.executable, str(script), '--remote'], cwd=self.copy, env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Shared files current: 1 shared files match releaseway/actions main', result.stdout)
        self.publish({'scripts/tool.py': 'print(5)\n'})
        result = subprocess.run([sys.executable, str(script), '--remote'], cwd=self.copy, env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('error: shared files are behind', result.stderr)


if __name__ == '__main__':
    unittest.main()
