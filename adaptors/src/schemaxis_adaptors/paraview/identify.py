# Copyright (C) 2026 David L. F. Gaden.
"""Report the version from the ParaView server manager in this Python."""
from paraview import servermanager
from paraview.simple import GetParaViewSourceVersion
from vtkmodules.vtkParallelCore import vtkMultiProcessController

controller = vtkMultiProcessController.GetGlobalController()
if controller and controller.GetNumberOfProcesses() != 1:
    raise RuntimeError('ParaView did not start with one process')
manager = servermanager.vtkSMProxyManager
print('SCHEMAXIS_VERSION', f'{manager.GetVersionMajor()}.{manager.GetVersionMinor()}.{manager.GetVersionPatch()}',
      flush=True)
print('SCHEMAXIS_BUILD', GetParaViewSourceVersion(), flush=True)
