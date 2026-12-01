"""Explicit source/document recovery snapshots; no launch, dispatch or restore."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import zipfile

from evidence import EvidenceError, build_manifest, verify_manifest

MAX_TOTAL = 16 * 1024 * 1024
MAX_FILES = 128


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode('utf-8')


def create_pack(project, paths, output, *, git_head, snapshots=None):
    root = Path(project).absolute()
    if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_FILES:
        raise ValueError('explicit bounded file list required')
    if not isinstance(git_head, str) or not re.fullmatch('[0-9a-f]{40}', git_head):
        raise ValueError('full source commit required')
    target = Path(output).absolute()
    folder = root / '工作台项目记录' / '交接包'
    if target.parent != folder or target.suffix != '.zip':
        raise ValueError('output must be a new zip in project handoff folder')
    for path in (target, *target.parents):
        if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
            raise ValueError('linked output refused')
    manifest = build_manifest(str(root), paths)
    contents = {}
    total = 0
    for entry in manifest['files']:
        with (root / entry['path']).open('rb') as source:
            raw = source.read(manifest['max_bytes'] + 1)
        if len(raw) != entry['size'] or hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('source changed during snapshot')
        total += len(raw)
        if total > MAX_TOTAL:
            raise ValueError('snapshot size limit exceeded')
        contents['files/' + entry['path']] = raw
    if not verify_manifest(str(root), manifest)['ok']:
        raise ValueError('source changed during snapshot')
    snapshots = {} if snapshots is None else snapshots
    if not isinstance(snapshots, dict) or set(snapshots) - {'calls.json', 'tasks.json'}:
        raise ValueError('only controller metadata snapshots allowed')
    for name, payload in snapshots.items():
        raw = encoded(payload)
        total += len(raw)
        if total > MAX_TOTAL:
            raise ValueError('snapshot size limit exceeded')
        contents['snapshots/' + name] = raw
    catalog = dict(schema=1, project=str(root), source_git_head=git_head,
                   scope='explicit working files and controller metadata; no Git history or runtime database',
                   entries=[dict(path=name, size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
                            for name, raw in sorted(contents.items())])
    # Exclusive creation protects earlier packs. Never delete an existing output.
    with target.open('xb') as destination:
        with zipfile.ZipFile(destination, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, raw in sorted(contents.items()):
                archive.writestr(name, raw)
            archive.writestr('bundle-manifest.json', encoded(catalog))
    return verify_pack(target)


def verify_pack(path):
    """Verify member hashes without extracting files or running packaged code."""
    if Path(path).stat().st_size > MAX_TOTAL + 1024 * 1024:
        raise ValueError('archive size limit exceeded')
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        names = [item.filename for item in members]
        if (len(names) != len(set(n.casefold() for n in names)) or len(names) > MAX_FILES + 3
                or sum(item.file_size for item in members) > MAX_TOTAL + 1024 * 1024):
            raise ValueError('invalid archive bounds')
        for name in names:
            parts = PurePosixPath(name).parts
            if not parts or PurePosixPath(name).is_absolute() or '..' in parts or '\\' in name or ':' in name:
                raise ValueError('unsafe archive path')
        catalog = json.loads(archive.read('bundle-manifest.json'))
        if (not isinstance(catalog, dict) or type(catalog.get('schema')) is not int
                or catalog['schema'] != 1 or not isinstance(catalog.get('entries'), list)
                or not isinstance(catalog.get('source_git_head'), str)
                or not re.fullmatch('[0-9a-f]{40}', catalog['source_git_head'])):
            raise ValueError('invalid archive manifest')
        expected = {'bundle-manifest.json'}
        for entry in catalog['entries']:
            if not isinstance(entry, dict) or set(entry) != {'path', 'size', 'sha256'}:
                raise ValueError('invalid archive entry')
            name = entry['path']
            if (not isinstance(name, str) or name in expected or not name.startswith(('files/', 'snapshots/'))
                    or type(entry['size']) is not int or not 0 <= entry['size'] <= MAX_TOTAL
                    or not isinstance(entry['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', entry['sha256'])):
                raise ValueError('invalid archive entry path')
            expected.add(name)
            raw = archive.read(name)
            if len(raw) != entry['size'] or hashlib.sha256(raw).hexdigest() != entry['sha256']:
                raise ValueError('archive hash mismatch')
        if set(names) != expected:
            raise ValueError('archive member mismatch')
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return dict(ok=True, files=len(catalog['entries']), source_git_head=catalog['source_git_head'], sha256=digest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', help='Verify an existing pack without extracting')
    parser.add_argument('--project')
    parser.add_argument('--files-list', help='Explicit UTF-8 JSON array, at most128 files')
    parser.add_argument('--output')
    parser.add_argument('--git-head')
    args = parser.parse_args()
    try:
        if args.verify:
            result = verify_pack(args.verify)
        else:
            if not all((args.project, args.files_list, args.output, args.git_head)):
                parser.error('project, files-list, output and git-head required')
            spec = Path(args.files_list)
            if spec.stat().st_size > 32768:
                raise ValueError('file list too large')
            paths = json.loads(spec.read_text(encoding='utf-8-sig'))
            snapshots = {}
            if (Path(args.project) / '.workbench-connector' / 'exchange.sqlite3').is_file():
                from call_ledger import CallLedger
                ledger = CallLedger(args.project)
                snapshots = {'calls.json': ledger.export(), 'tasks.json': ledger.exchange.handoff_snapshot()}
            result = create_pack(args.project, paths, args.output, git_head=args.git_head, snapshots=snapshots)
        print(json.dumps(result))
    except (EvidenceError, ValueError, OSError, KeyError, zipfile.BadZipFile):
        parser.exit(2, 'Recovery snapshot refused or invalid; no restore or model call performed.\n')
