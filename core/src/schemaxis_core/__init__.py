# Copyright (C) 2026 David L. F. Gaden.
"""Schemaxis core: one language for a workflow across applications, checked before
anything starts and run without repeating work.

    problems = check(template, parameters)        # includes site readiness
    plan     = plan(template, parameters)         # states, jobs
    result   = run(template, parameters, "runs/x")

A template and its parameters are Python dictionaries; JSON and YAML are two
ways of writing the same dictionaries.
"""
from .adaptors import Adaptor, installed, operations, register
from .documents import load_document
from .faults import Fault
from .live import LiveData
from .lookup import Late
from .planning import Plan, variables
from .resources import preflight
from .schemas import schema
from .session import Session, compare, ready

__all__ = ['Adaptor', 'Fault', 'Late', 'LiveData', 'Plan', 'Session', 'assess', 'check', 'compare', 'installed', 'operations',
           'load_document', 'plan', 'register', 'run', 'schema', 'variables']


def assess(template, parameters=None, readiness=True, *, folder='.'):
    """Inspection faults and warnings, with site facts from this readiness check only."""
    checked = Plan(template, parameters)
    problems, applications = list(checked.problems), {}
    resources, warnings = None, []
    if readiness and not problems:
        resources, warnings = preflight(checked, folder)
        try:
            applications = ready(checked)
        except Fault as fault:
            problems.append(fault)
    return {'problems': [problem.to_dict() for problem in problems], 'warnings': [*checked.warnings, *warnings],
            'resources': resources,
            'applications': applications, 'states': checked.states}


def check(template, parameters=None, readiness=True):
    """Every problem found by inspection, and by the readiness checks unless switched off."""
    return assess(template, parameters, readiness)['problems']


def plan(template, parameters=None):
    """The checked plan; raises the first problem if there is one."""
    checked = Plan(template, parameters)
    if checked.problems:
        raise checked.problems[0]
    return checked


def run(template, parameters=None, folder='run', readiness=True, base=None):
    """Run in a session of its own. Relative input paths are read from `base`."""
    with Session() as session:
        return session.run(template, parameters, folder, readiness, base)
