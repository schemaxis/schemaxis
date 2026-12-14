# Copyright (C) 2026 David L. F. Gaden.
"""Layer 4, Studio: the user's own files. Listing a folder for the file chooser, and
reading and writing the file the user chose. The text is kept as written, `$fill`
markers included."""
import os
from pathlib import Path
import secrets

MAX_TEXT = 4 * 1024 * 1024


def browse_inputs(directory=None, extensions=''):
    """List local names only; the chooser never reads file bytes."""
    if directory is not None and not isinstance(directory, str):
        raise ValueError('provide a directory path')
    path = Path(directory).expanduser() if directory else Path.home()
    if not path.is_absolute():
        path = Path.cwd() / path
    path = path.resolve()
    if not isinstance(extensions, str):
        raise ValueError('provide comma-separated file extensions')
    allowed = {'.' + suffix.strip().lower().lstrip('*.') for suffix in extensions.split(',') if suffix.strip()}
    entries = []
    for child in path.iterdir():
        is_directory = child.is_dir()
        if is_directory or (child.is_file() and (not allowed or any(child.name.lower().endswith(suffix) for suffix in allowed))):
            entries.append({'name': child.name, 'path': str(child), 'directory': is_directory})
            if len(entries) > 2000:
                raise ValueError('too many entries; enter a more specific folder')
    entries.sort(key=lambda item: (not item['directory'], item['name'].casefold()))
    return {'directory': str(path), 'parent': str(path.parent), 'entries': entries}


def chosen(path):
    """An absolute path the user named."""
    if not isinstance(path, str) or not path or '\x00' in path or not os.path.isabs(path):
        raise ValueError('choose a file by its full path')
    return Path(path)


def read_text(path):
    """The text of a file the user chose to open."""
    path = chosen(path)
    if path.stat().st_size > MAX_TEXT:
        raise ValueError('Studio opens files of at most 4 MiB')
    return {'path': str(path), 'text': path.read_text(encoding='utf-8')}


def write_text(path, text):
    """Save the text whole or not at all, through a file created for this save alone
    beside it, so no other file there is written or replaced."""
    path = chosen(path)
    if not isinstance(text, str):
        raise ValueError('provide the text to save')
    if not path.parent.is_dir():
        raise ValueError(f'the folder {path.parent} does not exist')
    data = text.encode('utf-8')
    for _ in range(100):
        part = path.with_name(f'.{path.name}.{secrets.token_hex(8)}.part')
        try:
            handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
            break
        except FileExistsError:
            continue
    else:
        raise ValueError(f'could not create a file to save through in {path.parent}')
    try:
        with os.fdopen(handle, 'wb') as stream:
            stream.write(data)
        os.replace(part, path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return {'path': str(path)}
