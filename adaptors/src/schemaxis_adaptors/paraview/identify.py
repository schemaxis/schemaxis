# Copyright (C) 2026 David L. F. Gaden.
"""Report the version from the ParaView server manager in this Python."""
from paraview import servermanager

manager = servermanager.vtkSMProxyManager
print('SCHEMAXIS_VERSION', f'{manager.GetVersionMajor()}.{manager.GetVersionMinor()}.{manager.GetVersionPatch()}',
      flush=True)
