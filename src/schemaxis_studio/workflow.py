# Copyright (C) 2026 David L. F. Gaden.
"""Layer 4, Studio: what Studio puts between the user's file and the core.

Two things are Studio's own. A `$fill` marker is a value the user has still to give
(decision 20): Check and Run are refused while one remains, and each is named by its
place. A document on its own is checked and run as a workflow of one stage (decision
19), and every place the core names inside that stage is given back as a place in
the document. Everything else is the core's answer, unchanged."""
import json

from schemaxis_core import Fault, assess, plan, variables

WORKFLOW = 'schemaxis.workflow/2'
STAGE = '/stages/0/document'


def fills(value, pointer=''):
    """The place of every `$fill` marker in a document."""
    if isinstance(value, dict):
        if isinstance(value.get('$fill'), str):
            return [pointer]
        return [found for key, child in value.items()
                for found in fills(child, f'{pointer}/{key.replace("~", "~0").replace("/", "~1")}')]
    if isinstance(value, list):
        return [found for index, child in enumerate(value) for found in fills(child, f'{pointer}/{index}')]
    return []


def unfilled(document):
    """Studio's refusal while values remain to be filled, as faults at their places."""
    return [{'code': 'UNFILLED_VALUE', 'message': 'This value is still to be filled; fill it before Check or Run.',
             'location': pointer, 'observed': {}} for pointer in fills(document)]


def lone(document):
    """Whether a document is a document of one application rather than a workflow."""
    return not (isinstance(document, dict) and document.get('version') == WORKFLOW)


def workflow(document):
    """The workflow the core is given: a lone document becomes the one stage of a workflow."""
    return {'version': WORKFLOW, 'stages': [{'id': 'document', 'document': document}]} if lone(document) else document


def placed(problems, document):
    """Faults of a lone document's workflow at their places in the document."""
    if not lone(document):
        return problems
    return [{**problem, 'location': problem['location'][len(STAGE):]
             if problem['location'] == STAGE or problem['location'].startswith(STAGE + '/') else ''}
            for problem in problems]


def parsed(text):
    """The document in an editor's text, or the fault that says why there is none."""
    try:
        return json.loads(text), None
    except ValueError as error:
        return None, {'code': 'INVALID_JSON', 'message': str(error), 'location': '', 'observed': {}}


def checked(text, readiness=True):
    """Inspect an edit. Only explicit checks probe the installed programs."""
    document, problem = parsed(text)
    if problem:
        return {'problems': [problem]}
    refused = unfilled(document)
    if refused:
        return {'problems': refused, 'refused': True}
    report = assess(workflow(document), readiness=readiness)
    return {**report, 'problems': placed(report['problems'], document), 'lone': lone(document)}


def planned(text):
    """Plan: the core's plan, or the first problem."""
    document, problem = parsed(text)
    if problem:
        return {'problems': [problem]}
    refused = unfilled(document)
    if refused:
        return {'problems': refused, 'refused': True}
    try:
        return {'plan': plan(workflow(document)).to_dict(), 'lone': lone(document)}
    except Fault as fault:
        return {'problems': placed([fault.to_dict()], document)}


def described_variables(text):
    """Describe the variables in the editor's current workflow draft."""
    document, problem = parsed(text)
    if problem:
        return {'problem': problem}
    try:
        return {'variables': variables(document)}
    except Fault as fault:
        return {'problem': fault.to_dict()}
