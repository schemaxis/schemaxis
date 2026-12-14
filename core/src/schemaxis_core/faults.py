# Copyright (C) 2026 David L. F. Gaden.
"""The one kind of problem the core reports: a code, a message and a place."""


class Fault(Exception):
    """A problem in a workflow or a run. `location` is a pointer into the workflow."""

    def __init__(self, code, message, location='', **observed):
        super().__init__(message)
        self.code = code
        self.message = message
        self.location = location
        self.observed = observed

    def to_dict(self):
        return {'code': self.code, 'message': self.message, 'location': self.location, 'observed': self.observed}

    def __str__(self):
        return f'{self.code} at {self.location or "/"}: {self.message}'
