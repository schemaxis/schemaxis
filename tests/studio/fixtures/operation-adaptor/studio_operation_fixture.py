# Copyright (C) 2026 David L. F. Gaden.
"""An independently installed declaration with no native program."""
from schemaxis_core import Adaptor
from schemaxis_core.schemas import array, record, variants


class FixtureAdaptor(Adaptor):
    version = 'schemaxis.studio-fixture/1'

    def operations(self):
        yield {
            'adaptor': 'studio-fixture',
            'kind': 'source',
            'name': 'turn',
            'collection': 'commands',
            'fragment': {'id': '<item ID>', 'operation': 'turn'},
            'definition': {
                'native': 'TurnFixture',
                'meaning': 'Turn a fixture one way or the other.',
                'search': ['rotate specimen'],
                'units': '<strong>fixture units</strong>',
                'mistakes': ['<img src="/fixture-image" onerror="window.fixtureExecuted = true">',
                             'Keep the fixture steady.'],
                'link': 'javascript:window.fixtureExecuted=true',
                'options': {
                    'direction': {'type': 'choice', 'default': 'left', 'choices': ['left', 'right'],
                                  'sets': 'FixtureDirection', 'meaning': 'Select the direction of rotation.'},
                    'profile': {'type': 'fixture-profile', 'meaning': 'A profile object with named values.',
                                'link': 'https://user:password@example.invalid/manual'},
                },
            },
        }

    def skeleton(self):
        operations = {row['name']: row['definition'] for row in self.operations()}
        return record({'commands': array(variants(operations, 'operation', {'id': {'type': 'string'}}))},
                      ['commands'])

    def check(self, document, location):
        pass

    def outputs(self, document, location):
        return {}
