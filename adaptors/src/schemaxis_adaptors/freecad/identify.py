# Copyright (C) 2026 David L. F. Gaden.
"""Report the running FreeCAD release."""
import FreeCAD

print('SCHEMAXIS_VERSION', '.'.join(FreeCAD.Version()[:3]), flush=True)
