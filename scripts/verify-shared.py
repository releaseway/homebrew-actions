"""Shared release files are edited only in releaseway/actions and copied by its scripts/sync-shared.py."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile

MANIFEST = 'scripts/shared-manifest.json'
LOCK = 'scripts/shared.lock.json'
REMOTE = 'https://github.com/releaseway/actions.git'
SYNC_HINT = 'Edit shared files in releaseway/actions, push it, then run its scripts/sync-shared.py --to <this repository>.'


def relative(name):
    if (type(name) is not str or not name or str(PurePosixPath(name)) != name or name.startswith('/')
            or {'..', '.git'} & set(name.split('/'))):
        raise ValueError(f'unsafe shared file path: {name!r}')
    return name


def manifest(root):
    return parse_manifest((root / MANIFEST).read_text())


def parse_manifest(text):
    data = json.loads(text)
    files = data.get('files') if type(data) is dict else None
    if type(files) is not list or not all(type(name) is str for name in files) or len(set(files)) != len(files):
        raise ValueError(f'{MANIFEST}: files must be a list of paths without duplicates')
    return [relative(name) for name in files]


def lock(root):
    data = json.loads((root / LOCK).read_text())
    if type(data) is not dict:
        raise ValueError(f'{LOCK}: expected a JSON object')
    files = data.get('files')
    if (type(data.get('source_commit')) is not str or not re.fullmatch(r'[0-9a-f]{40}', data['source_commit'])
            or type(files) is not dict or not all(type(value) is str and re.fullmatch(r'[0-9a-f]{64}', value)
                                                  for value in files.values())):
        raise ValueError(f'{LOCK}: expected source_commit and sha256 file digests')
    for name in files:
        relative(name)
    return data


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(root):
    source, copy = (root / MANIFEST).is_file(), (root / LOCK).is_file()
    if source == copy:
        raise ValueError(f'expected exactly one of {MANIFEST} (releaseway/actions) or {LOCK} (synced copy)')
    if source:
        files = manifest(root)
        missing = [name for name in files if not (root / name).is_file()]
        if missing:
            raise ValueError('shared files listed in the manifest are missing: ' + ', '.join(missing))
        return f'{len(files)} shared source files present'
    files = lock(root)['files']
    changed = [name for name, expected in sorted(files.items())
               if (root / name).is_symlink() or not (root / name).is_file() or digest(root / name) != expected]
    if changed:
        raise ValueError(f'shared files differ from {LOCK}: ' + ', '.join(changed) + '. ' + SYNC_HINT)
    return f'{len(files)} shared files match {LOCK}'


def git(repository, *args):
    # Caller GIT_* variables (for example GIT_DIR in hooks) would redirect these commands to another repository.
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env['GIT_TERMINAL_PROMPT'] = '0'
    return subprocess.run(['git', '-c', 'credential.helper=', '-C', str(repository), *args],
                          stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=120)


def blob_id(data, id_length):
    """Git object id of file bytes, so remote blobs compare without downloading them."""
    return hashlib.new('sha1' if id_length == 40 else 'sha256', b'blob %d\0' % len(data) + data).hexdigest()


def fetch_main(temp, url):
    """Return main's commit, tree entries and manifest; only Git metadata and the manifest are read."""
    fetched = git(temp, 'init', '-q')
    if not fetched.returncode:
        fetched = git(temp, 'fetch', '-q', '--filter=blob:none', '--no-tags', url, 'refs/heads/main')
    if fetched.returncode:
        raise ValueError(fetched.stderr.decode(errors='replace').strip() or 'git fetch failed')
    head = git(temp, 'rev-parse', 'FETCH_HEAD').stdout.decode().strip()
    tree = git(temp, 'ls-tree', '-r', '-z', '--full-tree', head)
    manifest_blob = git(temp, 'cat-file', 'blob', f'{head}:{MANIFEST}')
    if tree.returncode or manifest_blob.returncode:
        raise ValueError(f'cannot read the tree or {MANIFEST} of {head}')
    entries = {}
    for line in tree.stdout.decode().split('\0'):
        if line:
            meta, name = line.split('\t', 1)
            mode, kind, oid = meta.split()
            entries[name] = oid if kind == 'blob' and mode in ('100644', '100755') else None
    return head, entries, manifest_blob.stdout.decode()


def verify_remote(root, url=None):
    """Compare this copy with releaseway/actions main by content; fetched files are read, never run."""
    url = url or os.environ.get('RELEASEWAY_SHARED_REMOTE', REMOTE)
    if not (root / LOCK).is_file() or (root / MANIFEST).exists():
        raise ValueError(f'the releaseway/actions comparison runs only in synced copies with {LOCK}')
    recorded = lock(root)
    with tempfile.TemporaryDirectory() as temp:
        try:
            head, entries, manifest_text = fetch_main(temp, url)
            ancestor = git(temp, 'merge-base', '--is-ancestor', recorded['source_commit'], head).returncode == 0
        except (subprocess.TimeoutExpired, ValueError) as error:
            raise ValueError(f'cannot check releaseway/actions main ({url}): {error}') from None
    if not ancestor:
        raise ValueError(f'{LOCK} records {recorded["source_commit"]}, which is not on releaseway/actions main '
                         f'({head}). Push releaseway/actions first, then sync from that commit.')
    expected = {name: entries.get(name) for name in parse_manifest(manifest_text)}
    unreadable = sorted(name for name, oid in expected.items() if oid is None)
    if unreadable:
        raise ValueError(f'cannot check releaseway/actions main ({head}): its manifest lists missing or '
                         'non-file entries: ' + ', '.join(unreadable))
    local = {name: blob_id((root / name).read_bytes(), len(head)) for name in set(expected) | set(recorded['files'])
             if (root / name).is_file() and not (root / name).is_symlink()}
    behind = sorted(name for name in set(expected) | set(local) if expected.get(name) != local.get(name))
    if behind:
        raise ValueError(f'shared files are behind releaseway/actions main ({head}): ' + ', '.join(behind)
                         + '. Run scripts/sync-shared.py --to <this repository> in releaseway/actions at that commit.')
    return f'{len(expected)} shared files match releaseway/actions main ({head})'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--remote', action='store_true',
                        help='also compare this synced copy with releaseway/actions main (reads file contents only)')
    remote = parser.parse_args().remote
    try:
        print('Shared files verified: ' + verify(Path.cwd()))
        if remote:
            print('Shared files current: ' + verify_remote(Path.cwd()))
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f'error: {error}')
