# Copyright (C) 2026 David L. F. Gaden.
"""FreeCAD, the part reference workflow R2 uses: a box, handed on as STEP or BREP.

    {"version": "schemaxis.freecad/1", "units": "mm",
     "nodes": [{"id": "body", "filter": "box", "options": {"length": 20, "width": 10, "height": 5}}],
     "output": "body"}
"""
import json
from pathlib import Path
import re

from schemaxis_core import Fault
from schemaxis_core.schemas import array

from .. import Application, filters, keys, node_operations, nodes, solid_pipeline

FORMATS = ('step', 'brep')
DEFAULT_FORMATS = ('step',)
WRITTEN = re.compile(rb"(FILE_NAME\('[^']*',')[^']*'")
VOCABULARY = json.loads(Path(__file__).with_name('operations.json').read_text(encoding='utf-8'))
FILTERS = filters(VOCABULARY)


class FreeCAD(Application):
    version = 'schemaxis.freecad/1'
    supported = ('1.1.4',)
    variable, programs = 'SCHEMAXIS_FREECAD', ('freecadcmd', 'FreeCADCmd')
    variations = ('A STEP file records the time it was written in its header (FILE_NAME), so two STEP files '
                  'of the same model differ in that one field. They are compared without it.',)

    def skeleton(self):
        shape = solid_pipeline('FreeCAD', VOCABULARY)
        shape['properties']['formats'] = {**array({'enum': list(FORMATS)}, 1, len(FORMATS)),
                                         'uniqueItems': True, 'default': list(DEFAULT_FORMATS),
                                         'description': 'The encodings to export for the selected solid.'}
        return shape

    def operations(self):
        return node_operations('freecad', VOCABULARY)

    def same(self, name, first, second):
        if name != 'step':
            return super().same(name, first, second)
        contents = []
        for path in (first, second):
            with open(path, 'rb') as handle:
                contents.append(WRITTEN.sub(rb"\g<1>'", handle.read(), count=1))
        return contents[0] == contents[1]

    def check(self, document, location):
        keys(document, location, {'units', 'nodes', 'output', 'formats'})
        if document.get('units', 'mm') != 'mm':
            raise Fault('UNSUPPORTED_UNITS', 'this vocabulary is in millimetres', location + '/units')
        if document.get('output') not in nodes(document, location, FILTERS):
            raise Fault('INVALID_DOCUMENT', 'output names the node that is handed on', location + '/output')
        formats = document.get('formats', list(DEFAULT_FORMATS))
        if (not isinstance(formats, list) or not formats or any(name not in FORMATS for name in formats)
                or len(set(formats)) != len(formats)):
            raise Fault('INVALID_DOCUMENT', 'formats is a non-empty list of distinct STEP and BREP names',
                        location + '/formats', allowed=list(FORMATS))

    def outputs(self, document, location):
        return {name: {'path': f'model.{name}', 'type': {'meaning': 'solid', 'encoding': name}}
                for name in document.get('formats', DEFAULT_FORMATS)}

    def representations(self, document, name):
        """Describe the other encoding of the same solid."""
        if name not in FORMATS:
            return {}
        return {other: {'meaning': 'solid', 'encoding': other} for other in FORMATS if other != name}

    def with_outputs(self, document, names):
        """Use the requested encodings without editing the supplied document."""
        return {**document, 'formats': list(names)}
