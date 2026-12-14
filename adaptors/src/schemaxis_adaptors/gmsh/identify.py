# Copyright (C) 2026 David L. F. Gaden.
"""Identify the Gmsh library loaded by this interpreter and its Python binding."""
import gmsh

gmsh.initialize([], readConfigFiles=False)
try:
    version = gmsh.option.getString('General.Version')
    if version == gmsh.GMSH_API_VERSION:
        print('SCHEMAXIS_VERSION', version, flush=True)
finally:
    gmsh.finalize()
