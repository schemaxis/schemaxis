# Copyright (C) 2026 David L. F. Gaden
"""Private entry point loaded by the scheduler in a reusable pvbatch process."""
import json
import os
from pathlib import Path
import sys

requests = 0


def apply(document, folder, inputs):
    """Run the original schedule and finish metadata before the core hashes the tree."""
    global requests
    if not requests:
        sys.path.insert(0, str(Path(__file__).with_name('runtime.zip')))
    from schemaxis.adaptors.paraview.native_run import execute
    from schemaxis.artifacts import atomic_json
    from schemaxis.publication_metadata import finalise
    requests += 1
    work = Path(folder)
    settings = ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'VTK_SMP_MAX_THREADS')
    atomic_json(work/'worker.json', {'pid': os.getpid(), 'number': requests, 'inputs': inputs,
                                     'threads': {key: os.environ.get(key) for key in settings}})
    output = work/'native'
    output.mkdir()
    execute(json.loads(document['source']), output, output_root=document['outputRoot'],
            expected_version=document.get('runtimeVersion'))
    finalise(output)
