"""Local collection inventories and recent folder references; no media is copied."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import threading

from .runs import path_kind, present, read_record, record_publications, suspicion

MAX_FILES = 50000


def run_folder(source):
    """For a folder holding a run written by the Schemaxis core: its state and its
    publications (see runs.py). None for any other folder or file."""
    found = read_record(source) if source.is_dir() else None
    if found is None:
        return None
    state, candidates = record_publications(*found)
    publications = present(candidates, path_kind(source), state)
    return state, publications


def folder_contents(folder):
    """The number of files in a folder and their total size; links are not followed."""
    count = size = 0
    for directory, _, names in os.walk(folder):
        for name in names:
            status = os.lstat(os.path.join(directory, name))
            if stat.S_ISREG(status.st_mode):
                count, size = count + 1, size + status.st_size
    return count, size


def run_candidates(source, publications):
    """A run's publications and the metadata the run wrote beside each, with what the
    viewer shows of each: its output, stage and sweep values, or the publication it describes."""
    for entry in publications:
        about = {'output': entry['output'], 'stage': entry['stage'], 'publication': entry['publication'],
                 'properties': entry['properties'], 'sweepValues': entry['sweepValues']}
        if entry['folder']:
            about['kind'] = 'folder'
        yield source/entry['publication'], about
        if entry['metadata']:
            yield source/entry['metadata'], {'describes': entry['publication']}


def file_fingerprint(status):
    """Identity and revision of a registered filesystem entry."""
    return (status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns, status.st_ctime_ns)


def source_inventory(source, index, run, seen=None):
    """Inventory one input in its original position, preserving file and metadata roles."""
    if not (source.is_dir() or source.is_file()):
        raise ValueError(f'Not a regular file or folder: {source}')
    if seen is None:
        seen = set()
    directory = source.is_dir()
    candidates = run_candidates(source, run[1]) if run else ((path, None) for path in
                                                              (source.rglob('*') if directory else [source]))
    root = f'{index + 1}-{source.name}' if directory else 'selected-files'
    files = []
    for path, about in candidates:
        if not about and directory and '.output-index' in path.relative_to(source).parts:
            continue
        folder = bool(about) and about.get('kind') == 'folder'
        if not (path.is_dir() if folder else path.is_file()):
            continue
        real = path.resolve()
        if directory and not real.is_relative_to(source):
            continue
        role = (real, bool(about) and 'describes' in about)
        if role in seen:
            continue
        seen.add(role)
        relative = path.relative_to(source).as_posix() if directory else path.name
        status = real.stat()
        count, size = folder_contents(real) if folder else (None, status.st_size)
        row = {'name': f'{root}/{relative}' if directory else relative,
               'relativePath': relative, 'root': root, 'rootLabel': source.name if directory else 'Selected files',
               'size': size, 'scope': root, '_path': real, '_fingerprint': file_fingerprint(status)}
        if about:
            row.update(about)
        if folder:
            row['files'] = count
        files.append(row)
        if len(seen) > MAX_FILES:
            raise ValueError(f'Collection exceeds {MAX_FILES} files; select a smaller folder')
    return files


def record_name(row):
    """The display order of local inventory rows."""
    return row['name']


def merged_inventory(inventories):
    """Deduplicate by path and metadata role in input order, then sort for display."""
    files, seen = [], set()
    for rows in inventories:
        for row in rows:
            role = (row['_path'], 'describes' in row)
            if role in seen:
                continue
            seen.add(role)
            files.append(row)
            if len(files) > MAX_FILES:
                raise ValueError(f'Collection exceeds {MAX_FILES} files; select a smaller folder')
    return sorted(files, key=record_name)


def inventory(inputs, runs=None):
    """Stable relative paths; discovered links never escape a selected root. A run written by
    the Schemaxis core gives what it published, never its working folders."""
    files, seen = [], set()
    for index, raw in enumerate(inputs):
        source = Path(raw).expanduser().resolve(strict=True)
        run = runs[str(source)] if runs is not None else run_folder(source)
        files.extend(source_inventory(source, index, run, seen))
    return [row | {'id': str(index)} for index, row in enumerate(sorted(files, key=record_name))]


def source_information(path, index, run):
    """A selected folder's subfolders or a selected run's state."""
    if not path.is_dir():
        return None
    entry = {'root': f'{index + 1}-{path.name}', 'label': path.name, 'folders': []}
    if run:
        return entry | {'run': run[0]}
    for child in path.rglob('*'):
        if '.output-index' in child.relative_to(path).parts:
            continue
        if child.is_dir() and not child.is_symlink():
            entry['folders'].append(child.relative_to(path).as_posix())
            if len(entry['folders']) > MAX_FILES:
                raise ValueError('Too many subfolders; choose a smaller folder')
    signs = suspicion(path)
    if signs:
        entry['suspect'] = [{'folder': path.name, 'signs': signs}]
    return entry


def source_folders(inputs, runs=None):
    """Each selected folder with its subfolders; for a run, its state in place of subfolders."""
    result = []
    for index, raw in enumerate(inputs):
        path = Path(raw).expanduser().resolve(strict=True)
        run = runs[str(path)] if runs is not None else run_folder(path)
        entry = source_information(path, index, run)
        if entry:
            result.append(entry)
    return result


def collection_kind(paths, runs=None):
    """Recognise Schemaxis output membership without importing its runtime."""
    for raw in paths:
        if runs[str(raw)] if runs is not None else run_folder(Path(raw)):
            return 'run'
        manifest = Path(raw)/'publication-metadata.json'
        try:
            if manifest.stat().st_size > 2 * 1024 * 1024:
                continue
            value = json.loads(manifest.read_text())
            if isinstance(value, dict) and value.get('version') == 'schemaxis.artifact-metadata/1' and isinstance(value.get('publications'), list):
                return 'run'
        except (OSError, ValueError):
            pass
    return 'collection'


def going(source):
    """Whether a source is a run of the core whose record did not say it was over."""
    run = source.get('run')
    return isinstance(run, dict) and run.get('status') not in ('complete', 'failed', 'stopped')


def history_file():
    return Path(os.environ.get('XDG_STATE_HOME', str(Path.home()/'.local/state')))/'schemaxis/viewer-recent.json'


class LocalLibrary:
    def __init__(self, history=None):
        self.lock = threading.RLock()
        self.collections = {}
        self.history = Path(history) if history else None
        self.recent = []
        self.preferences = {'theme': 'system', 'sidebarCollapsed': False}
        if self.history:
            try:
                saved = json.loads(self.history.read_text()[:256000])
                if isinstance(saved, dict):
                    preferences = saved.get('preferences', {})
                    if preferences.get('theme') in ('light', 'dark', 'system'):
                        self.preferences['theme'] = preferences['theme']
                    if type(preferences.get('sidebarCollapsed')) is bool:
                        self.preferences['sidebarCollapsed'] = preferences['sidebarCollapsed']
                    saved = saved.get('recent', [])
                self.recent = [row for row in saved if isinstance(row, dict) and isinstance(row.get('paths'), list)
                               and all(isinstance(p, str) for p in row['paths'])][:40]
            except (OSError, ValueError, TypeError):
                pass

    def register(self, paths, *, label=None, kind=None, key=None, expected=None):
        resolved = [str(Path(path).expanduser().resolve(strict=True)) for path in paths]
        runs = {path: run_folder(Path(path)) for path in resolved}
        kind = kind or collection_kind(resolved, runs)
        inputs = []
        static_seen = set()
        for index, raw in enumerate(resolved):
            path, run = Path(raw), runs[raw]
            inputs.append((run, source_inventory(path, index, run, static_seen if run is None else None),
                           source_information(path, index, run)))
        identity = key or secrets.token_urlsafe(12)
        title = label or ', '.join(Path(path).name for path in resolved) or 'Local collection'
        row = {'id': identity, 'label': title, 'kind': kind, 'paths': resolved,
               'viewed': datetime.now(timezone.utc).isoformat()}
        if kind == 'run':
            row['expected'] = expected or {}
        with self.lock:
            collection = self._snapshot(row, inputs, self.collections.get(identity), expected or {})
            self.collections[identity] = collection
            self.recent = [collection['info'], *[old for old in self.recent if old.get('paths') != resolved]][:40]
            self._save()
        return identity

    @staticmethod
    def _file_identity(row):
        """The selected entry, its publication role, and the version the URL may serve."""
        return (row['_path'], row['name'], row.get('kind'), row.get('describes'),
                row.get('publication'), row.get('output'), row.get('stage'), row['_fingerprint'])

    def _snapshot(self, info, inputs, previous, expected=None):
        """Commit a new ordered inventory without reassigning previously issued URL IDs."""
        by_entry = {self._file_identity(row): row['id'] for row in previous['records']} if previous else {}
        next_id = previous['next_id'] if previous else 0
        chosen = info.get('expected', {}) if expected is None else expected
        records = []
        for row in merged_inventory(item[1] for item in inputs):
            identity = by_entry.get(self._file_identity(row))
            path = row['_path']
            digest = chosen.get(str(path)) if row.get('kind') != 'folder' else None
            if digest and (expected is not None or identity is None):
                with path.open('rb') as stream:
                    digestor = hashlib.sha256()
                    for block in iter(lambda: stream.read(1024 * 1024), b''):
                        digestor.update(block)
                if digestor.hexdigest() != digest:
                    raise ValueError(f'Publication changed after verification: {path.name}')
            if identity is None:
                identity = str(next_id)
                next_id += 1
            records.append(row | {'id': identity})
        return {'info': info | {'count': len(records)}, 'inputs': inputs, 'records': records,
                'sources': [item[2] for item in inputs if item[2] is not None],
                'by_id': {row['id']: row for row in records}, 'next_id': next_id}

    def _refresh(self, collection):
        """Update only active run sources, preserving their snapshots when the record is unreadable."""
        inputs = collection['inputs'].copy()
        changed = False
        for index, (previous, _, source) in enumerate(inputs):
            if source is None or not going(source):
                continue
            path = Path(collection['info']['paths'][index])
            try:
                run = run_folder(path) if path.resolve(strict=True) == path else None
                if run is None or run == previous:
                    continue
                records = source_inventory(path, index, run)
            except (OSError, RuntimeError):
                continue
            inputs[index] = (run, records, source | {'run': run[0]})
            changed = True
        if changed:
            return self._snapshot(collection['info'], inputs, collection)
        return collection

    def _save(self):
        if self.history:
            temporary = None
            try:
                self.history.parent.mkdir(parents=True, exist_ok=True)
                temporary = self.history.with_suffix('.tmp-' + secrets.token_hex(4))
                temporary.write_text(json.dumps({'recent': self.recent, 'preferences': self.preferences}))
                temporary.replace(self.history)
            except OSError:
                if temporary:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass

    def set_preferences(self, values):
        if not isinstance(values, dict) or set(values) - {'theme', 'sidebarCollapsed'}:
            raise ValueError('Unknown viewer preference')
        if 'theme' in values and values['theme'] not in ('light', 'dark', 'system'):
            raise ValueError('Choose light, dark or system')
        if 'sidebarCollapsed' in values and type(values['sidebarCollapsed']) is not bool:
            raise ValueError('Sidebar preference must be a boolean')
        with self.lock:
            self.preferences.update(values)
            self._save()
            return dict(self.preferences)

    def listing(self):
        with self.lock:
            return {'preferences': dict(self.preferences), 'recent': list(self.recent), 'collections': [entry['info'] | {'sources': entry['sources']} for entry in self.collections.values()]}

    def sources(self, identity):
        with self.lock:
            return self.collections[identity]['sources']

    def records(self, identity, prefix):
        with self.lock:
            stored = self.collections.get(identity)
            if stored is None:
                recent = next((row for row in self.recent if row.get('id') == identity), None)
                if recent is None:
                    raise KeyError(identity)
                self.register(recent['paths'], label=recent.get('label'), kind=recent.get('kind', 'collection'), key=identity, expected=recent.get('expected'))
            collection = self._refresh(self.collections[identity])
            self.collections[identity] = collection
            return [{key: value for key, value in row.items() if not key.startswith('_')} |
                    {'id': f'{identity}-{row["id"]}', 'url': f'{prefix}file/{identity}/{row["id"]}'}
                    for row in collection['records']]

    def file(self, identity, index):
        with self.lock:
            if not str(index).isdecimal():
                raise KeyError(index)
            row = self.collections[identity]['by_id'][str(int(index))]
            if row.get('kind') == 'folder':
                raise KeyError(index)
            path = row['_path']
            if path.resolve(strict=True) != path or file_fingerprint(path.stat()) != row['_fingerprint']:
                raise ValueError('Selected file changed; reopen the folder to refresh')
            return path


def browse(directory=None):
    """List names for a local folder chooser; file bytes require an explicit open."""
    path = Path(directory).expanduser().resolve(strict=True) if directory else Path.home()
    if not path.is_dir():
        raise ValueError('Choose a folder')
    children = []
    for child in path.iterdir():
        if child.is_dir() and not child.name.startswith('.'):
            children.append({'name': child.name, 'path': str(child)})
        if len(children) > 5000:
            raise ValueError('Too many folders; enter a more specific path')
    return {'directory': str(path), 'parent': str(path.parent),
            'folders': sorted(children, key=lambda child: child['name'].casefold())}
