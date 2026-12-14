# Copyright (C) 2026 David L. F. Gaden.
"""Layer 2, the part of a worker that runs inside the application (design 5.8).

The engine starts the application's own Python on this file. It loads the
adaptor's inside file once, then for every job the engine sends it moves to the
folder the document's own paths start from, calls that
file's `apply(document, folder, inputs)` and answers with what the job cost,
or with the error. A live worker calls `bounds(document, inputs, node)` to
answer a query instead. Asked to release, it calls the file's `release()` if there
is one and hands the freed memory back to the system. Standard library only: this runs under whatever Python the
application carries.
"""
import importlib.util
import json
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))


def held():
    """Memory this application holds now and the most it has held, in bytes."""
    if os.name == 'nt':
        return 0, None
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == 'darwin' else 1024)
    try:
        with open('/proc/self/statm', encoding='ascii') as handle:
            return int(handle.read().split()[1]) * os.sysconf('SC_PAGE_SIZE'), peak
    except (OSError, ValueError):
        return peak, peak


def release(module):
    """Have the adaptor let go of what it can make again, then give the freed memory back
    to the system where the C library has a call for that."""
    if hasattr(module, 'release'):
        module.release()
    try:
        import ctypes
        ctypes.CDLL(None).malloc_trim(0)
    except (ImportError, OSError, AttributeError):
        pass


def answer(channel, began, error=None, result=None):
    now, peak = held()
    reply = {'seconds': time.monotonic() - began, 'memoryBytes': now, 'peakMemoryBytes': peak}
    if result is not None:
        reply['result'] = result
    if error:
        reply['error'] = error
    channel.write(json.dumps(reply) + '\n')
    channel.flush()


def main():
    # This file's folder must not hide the application's own modules.
    sys.path[:] = [entry for entry in sys.path if os.path.abspath(entry or '.') != HERE]
    read, write, inside = os.environ.pop('SCHEMAXIS_WORKER').split(',', 2)
    if os.name == 'nt':
        import msvcrt
        read = msvcrt.open_osfhandle(int(read), os.O_RDONLY)
        write = msvcrt.open_osfhandle(int(write), os.O_WRONLY)
    for descriptor in (int(read), int(write)):
        os.set_inheritable(descriptor, False)
    jobs, replies = os.fdopen(int(read), 'r', encoding='utf-8'), os.fdopen(int(write), 'w', encoding='utf-8')
    began = time.monotonic()
    try:
        spec = importlib.util.spec_from_file_location('schemaxis_inside', inside)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        answer(replies, began)
    except BaseException:
        answer(replies, began, traceback.format_exc())
        os._exit(1)
    for line in jobs:
        began = time.monotonic()
        try:
            request = json.loads(line)
            result = None
            if request == 'release':
                release(module)
            else:
                os.chdir(request.pop('base'))
                if 'node' in request:
                    result = module.bounds(**request)
                else:
                    module.apply(**request)
            answer(replies, began, result=result)
        except BaseException:
            answer(replies, began, traceback.format_exc())
        sys.stdout.flush()
        sys.stderr.flush()
    os._exit(0)


main()
