"""Shared release files are edited only in releaseway/actions and copied by its scripts/sync-shared.py."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys

MANIFEST = 'scripts/shared-manifest.json'
LOCK = 'scripts/shared.lock.json'
SYNC_HINT = 'Edit shared files in releaseway/actions, push it, then run its scripts/sync-shared.py --to <this repository>.'


def relative(name):
    if (type(name) is not str or not name or str(PurePosixPath(name)) != name or name.startswith('/')
            or {'..', '.git'} & set(name.split('/'))):
        raise ValueError(f'unsafe shared file path: {name!r}')
    return name


def manifest(root):
    data = json.loads((root / MANIFEST).read_text())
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


if __name__ == '__main__':
    try:
        print('Shared files verified: ' + verify(Path.cwd()))
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f'error: {error}')
