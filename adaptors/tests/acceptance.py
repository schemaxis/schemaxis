# Copyright (C) 2026 David L. F. Gaden.
"""The acceptance of a workflow on kept-open applications (design 7, rule 6): every state
gives the same results run alone as run together, and together starts fewer applications."""
import copy

from schemaxis_core import compare, plan, run


def alone_against_together(test, template, parameters, folder):
    """Run every state together, then each state alone with every sweep parameter fixed at
    that state's value, and fail `test` where a state's outputs differ. The sweep parameters
    are the entries of `parameters` written {"$analytic": {"type": "values", "values": [...]}}.
    Returns the record of the run together and the number of application starts alone."""
    together = run(template, parameters, folder / 'together')
    checked = plan(template, parameters)
    section = {name: part for part, entries in parameters.items() if isinstance(entries, dict) for name in entries}
    starts = 0
    for state in range(checked.states):
        single = copy.deepcopy(parameters)
        for sweep in checked.order:
            for name in checked.lookup.named[sweep]:
                given = parameters[section[name]][name]['$analytic']['values']
                single[section[name]][name] = given[checked.position(state)[sweep]]
        alone = run(template, single, folder / f'alone{state}')
        starts += alone['summary']['starts']
        test.assertEqual(compare(together, alone, [(state, 0)]), [], f'state {state}')
    return together, starts
