# Copyright (C) 2026 David L. F. Gaden.
"""Report ParaView's release only when pvbatch has the requested MPI world."""
import sys

from paraview import servermanager
from paraview.simple import GetParaViewSourceVersion
from vtkmodules.vtkParallelCore import vtkMultiProcessController

controller = vtkMultiProcessController.GetGlobalController()
if controller.GetNumberOfProcesses() != int(sys.argv[1]):
    raise RuntimeError('ParaView did not start the requested number of ranks')
manager = servermanager.vtkSMProxyManager
print('SCHEMAXIS_VERSION', f'{manager.GetVersionMajor()}.{manager.GetVersionMinor()}.{manager.GetVersionPatch()}',
      flush=True)
print('SCHEMAXIS_BUILD', GetParaViewSourceVersion(), flush=True)
