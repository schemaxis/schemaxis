# Copyright (C) 2026 David L. F. Gaden.
"""Layer 2, guarantee 4: an output's name says what it is.

A run publishes every output in its stage's folder, under the file name its
adaptor gave it with one property added for each sweep that reaches the stage:

    outputs/inspect/picture__height_7.png

The properties follow the file-name standard the viewer reads
(`schemaxis.artifact-name/1`, without its leading counter): double underscores
between properties, one underscore between a key and its value. Metadata an
adaptor has about an output goes beside it as `<file>.metadata.json`.
"""
import math
import os
import re

METADATA = 'schemaxis.artifact-metadata/1'
COMPANION = '.metadata.json'
NUMBER = re.compile(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:e-?[0-9]+)?\Z')


def key(name, taken):
    """A property key for a sweep written at a place of this name: letters and digits."""
    clean = re.sub('[^A-Za-z0-9]', '', str(name))
    clean = clean if clean[:1].isalpha() else 'sweep' + clean
    return next(choice for choice in [clean, *(f'{clean}{count}' for count in range(2, len(taken) + 3))]
                if choice not in taken)


def scalar(value):
    if value is None or type(value) is bool:
        return {None: 'null', True: 'true', False: 'false'}[value]
    if type(value) in (int, float) and math.isfinite(value):
        return str(value).replace('e+', 'e')
    encoded = ''.join(chr(byte) if chr(byte).isascii() and (chr(byte).isalnum() or byte == 45) else f'.x{byte:02X}.'
                      for byte in str(value).encode('utf-8')) or '.empty.'
    if NUMBER.fullmatch(encoded) or encoded in ('true', 'false', 'null', 'list'):
        encoded = f'.x{ord(encoded[0]):02X}.' + encoded[1:]
    return encoded


def writable(value):
    """Whether a sweep value can be written into a file name: a scalar or a flat list of them."""
    plain = (str, int, float, bool, type(None))
    return isinstance(value, plain) or (isinstance(value, list) and all(isinstance(item, plain) for item in value))


def named(path, properties):
    """An output's path with the properties added to its file name, before the extension."""
    fields = [name + '_' + ('list' + ''.join('_' + scalar(item) for item in value) if isinstance(value, list)
                            else scalar(value)) for name, value in properties.items()]
    folder, name = os.path.split(str(path))
    stem, extension = os.path.splitext(name)
    return os.path.join(folder, '__'.join([stem, *fields]) + extension)
