# Copyright (C) 2026 David L. F. Gaden.
"""Runs inside FreeCAD (layer 2): one job's document becomes its solid files."""
import json
import math
import os
from pathlib import Path

import FreeCAD
import Import

VOCABULARY = json.loads(Path(__file__).with_name('operations.json').read_text(encoding='utf-8'))


def apply(document, folder, inputs):
    """Export the selected recomputed feature and record its solid measurements."""
    for name in list(FreeCAD.listDocuments()):
        FreeCAD.closeDocument(name)
    model = FreeCAD.newDocument('Schemaxis')
    made = {}
    for index, node in enumerate(document['nodes']):
        definition = VOCABULARY[node['filter']]
        made[node['id']] = feature = model.addObject(definition['native'], f'N{index}')
        feature.Label = node['id']
        for option, value in node.get('options', {}).items():
            setattr(feature, definition['options'][option]['sets'], value)
    model.recompute()
    selected = made[document['output']]
    shape = selected.Shape
    box = shape.BoundBox
    spatial = {'state': 'unknown', 'units': 'mm'}
    if box.isValid():
        bounds = [box.XMin, box.XMax, box.YMin, box.YMax, box.ZMin, box.ZMax]
        if all(math.isfinite(value) for value in bounds):
            spatial.update(state='known', bounds=bounds,
                           boundsOrder=['xmin', 'xmax', 'ymin', 'ymax', 'zmin', 'zmax'])
    for name in document.get('formats', ('step',)):
        path = os.path.join(folder, f'model.{name}')
        if name == 'step':
            # Import names the product after the node. Part.export numbers it by export count.
            Import.export([selected], path)
        elif name == 'brep':
            shape.exportBrep(path)
        with open(path + '.metadata.json', 'w', encoding='utf-8') as handle:
            json.dump({'artifact': {'kind': 'solid'},
                       'size': {'bytes': os.path.getsize(path), 'solids': len(shape.Solids)},
                       'spatial': spatial}, handle, allow_nan=False)
