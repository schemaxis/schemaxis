# Open work on the Linux preview

The [execution guide](docs/execution.md) describes the current behaviour.

- Qualify the desktop clients, native workers, cancellation and resource
  accounting on Windows and macOS.
- Measure swap cost by application before using it to choose between keeping
  a worker and restarting it.
- Qualify larger ParaView rank counts and total memory use. Point exports
  require one rank until partition boundary duplicates are resolved.
- Generalise format negotiation beyond the available producer encodings.
  The FreeCAD adaptor currently supplies STEP and BREP.
- Decide how to align studies whose different cases have different stored times.

## N16. Open large recursive collections in Viewer

Opening an ordinary folder with `schemaxis-viewer .` currently fails once
the recursive inventory exceeds 50,000 files. An engineer should be able
to browse and filter a larger collection, open results found late in the
scan and cancel an unfinished scan. Show progress and make any incomplete
inventory visible. Never silently truncate the results.

Investigate streaming or paged discovery with bounded memory, including
the browser's folder import. Check a nested tree with more than 50,000
files and verify that the last file is reachable. Keep the fast path for
recognised run folders that only need their recorded publications.
