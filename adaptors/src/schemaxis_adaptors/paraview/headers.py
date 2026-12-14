# Copyright (C) 2026 David L. F. Gaden.
"""Bounded inspection of field declarations in ordinary single-region time directories."""
import os
import re
import stat
import zlib

from schemaxis_core import Fault


def declaration(path):
    """Read a simple FoamFile header, ignoring quoted text and comments. Never read the body as code."""
    compressed = path.endswith('.gz')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb', buffering=0) as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError
        block = handle.read(8192 if compressed else 4096)
    if compressed:
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        block = inflater.decompress(block, 4096)
        if len(block) < 4096 and not inflater.eof:
            raise ValueError
    prefix = re.sub(rb'/\*.*?\*/|//[^\r\n]*|"(?:[^"\\]|\\.)*"', b' ', block, flags=re.S)
    header = re.match(rb'\s*FoamFile\s*\{([^{}#$/"]*)\}', prefix)
    if not header:
        raise ValueError
    keys = re.findall(rb'(?:^|;)\s*(class|object)\b', header[1])
    pairs = re.findall(rb'(?:^|;)\s*(class|object)\s+([^;\s]+)\s*(?=;)', header[1])
    if sorted(keys) != [b'class', b'object'] or len(pairs) != 2:
        raise ValueError
    values = dict(pairs)
    if not re.fullmatch(rb'\w+Field(?:::Internal)?', values[b'class']):
        return None
    if values[b'object'] != os.fsencode(os.path.basename(path).removesuffix('.gz')):
        raise ValueError
    return values[b'object'].decode(), values[b'class'].decode()


def sample(folder):
    """One partition's field declarations. Ambiguous file names cannot establish a field."""
    fields, invalid = {}, 0
    with os.scandir(folder) as entries:
        for entry in entries:
            name = entry.name.removesuffix('.gz')
            try:
                if entry.is_dir(follow_symlinks=False):
                    continue
                if name in fields or not entry.is_file(follow_symlinks=False):
                    raise ValueError
                fields[name] = declaration(entry.path)
            except (OSError, ValueError, zlib.error):
                invalid += 1
                fields[name] = None
    return {field for field in fields.values() if field}, invalid


def inspect_sample(parts, time, location):
    """The union of stored times and declarations corroborated across every listed partition."""
    times = sorted({value for entries in parts.values() for value in entries})
    if time is None:
        time = times[-1] if times else None
    elif type(time) not in (int, float) or time not in times:
        raise Fault('TIMES_NOT_STORED', 'choose one of the stored times', location, stored=times)
    samples, invalid, missing = [], 0, 0
    for part, entries in parts.items():
        if time not in entries:
            missing += 1
            continue
        fields, skipped = sample(os.path.join(part, entries[time]))
        samples.append(fields)
        invalid += skipped
    shared = set.intersection(*samples) if samples and not missing else set()
    warnings = []
    if not times:
        warnings.append('No stored times were found.')
    elif missing:
        warnings.append(f'Partitions without this sample: {missing}.')
    if invalid:
        warnings.append(f'Unreadable or ambiguous entries: {invalid}.')
    if samples and not missing and any(fields != shared for fields in samples):
        warnings.append('Field names or classes differ across partitions.')
    coverage = 'unavailable' if not any(samples) else 'partial' if warnings else 'complete'
    return {'times': times, 'time': time, 'partitions': len(parts), 'coverage': coverage, 'warnings': warnings,
            'fields': [{'name': name, 'class': kind} for name, kind in sorted(shared)]}
