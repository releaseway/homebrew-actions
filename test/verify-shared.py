"""Shared-file check: the source keeps every listed file and copies match their lock."""
import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import unittest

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


if __name__ == '__main__':
    unittest.main()
