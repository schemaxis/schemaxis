# Copyright (C) 2026 David L. F. Gaden.
"""The inside file of a stand-in application for the core's tests: plain Python that
remembers what it has done, as a real application remembers what it has loaded."""
import os
from pathlib import Path
import time

applied, loaded, derived = [], [], []


def apply(document, folder, inputs, reused=()):
    if document.get('fragile') and applied:
        raise RuntimeError('this application only works when fresh')
    if document.get('fail'):
        raise RuntimeError('this job always fails')
    if document.get('gate'):
        root = Path(folder).parents[1]
        print(document['text'], flush=True)
        (root / 'ready').write_text(str(os.getpid()))
        deadline = time.monotonic() + 8
        while not (root / 'go').exists():
            if time.monotonic() > deadline:
                raise TimeoutError('test gate was not released')
            time.sleep(0.01)
    if document.get('reportThreads'):
        document = {**document, 'text': os.environ.get('OMP_NUM_THREADS', 'unset')}
    applied.append(document['text'])
    time.sleep(document.get('sleep', 0))
    if document.get('read'):
        with open(document['read'], encoding='utf-8') as handle:
            document = {**document, 'text': handle.read().strip()}
    if document.get('holdMB'):
        loaded.append(bytearray(b'x') * (document['holdMB'] << 20))
    if document.get('deriveMB'):
        derived.append(bytearray(b'x') * (document['deriveMB'] << 20))
    if 'out' not in reused:
        with open(os.path.join(folder, 'out.txt'), 'w', encoding='utf-8') as handle:
            handle.write(document['text'] + '\n')
    with open(os.path.join(folder, 'process.txt'), 'w', encoding='utf-8') as handle:
        handle.write(f'{os.getpid()} {len(applied)}')


def release():
    derived.clear()


def bounds(document, inputs, node):
    if document.get('fail'):
        raise RuntimeError('inspection failed')
    made = [] if loaded else [node]
    loaded.append(node)
    return {'bounds': {'min': [0, 0, 0], 'max': [document['scale']] * 3}, 'made': made, 'time': 0}
