# Copyright (C) 2026 David L. F. Gaden.
"""ParaView release admission shared by the local CLI and Studio."""
from importlib import metadata

# Admission is separate from each route's operation checks and evidence.
RELEASES = {
    '5.13.3': {
        'serial': ('compatible', 'The selected operations still need the route’s native verification.'),
        'mpi': ('compatible', 'The requested rank count and permitted outputs still need native verification.'),
    },
    '5.13.2': {
        'serial': ('compatible', 'Serial use is admitted with limited native evidence.'),
        'mpi': ('unsupported', 'ParaView 5.13.2 is admitted for serial execution only.'),
    },
}


def versions_for(mode):
    """Return the releases admitted for the requested execution mode."""
    return tuple(version for version, modes in RELEASES.items()
                 if modes.get(mode, ('unsupported',))[0] == 'compatible')


def release_support(version, mode):
    """Explain mode admission without starting or qualifying an application."""
    status, reason = RELEASES.get(version, {}).get(
        mode, ('unknown', 'This ParaView release has no admission declaration for the requested mode.'))
    return {'version': version, 'mode': mode, 'status': status, 'reason': reason}


def release_matrix():
    """Return the declared choices for an installation picker."""
    return [release_support(version, mode) for version, modes in RELEASES.items() for mode in modes]


def package_version():
    """The installed adaptor package version, if the source is installed."""
    try:
        return metadata.version('schemaxis-adaptors')
    except metadata.PackageNotFoundError:
        return None
