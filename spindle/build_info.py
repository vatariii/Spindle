"""Which build of Spindle this is.

``tools/build_candidate.py`` writes ``spindle/_build.py`` (BUILD_SHA, VERSION) into its own copy
of the commit it packages. The source tree never holds that file, so running from source reports a
development build. A build file that does not fit this Spindle is never repeated.
"""
from __future__ import annotations

import re
import sys

from . import __version__

DEVELOPMENT, UNKNOWN = 'development', 'unknown'


def build_id() -> str:
    """The full commit a package was built from, 'development' when running from source, or
    'unknown' when a package does not say."""
    try:
        from . import _build
    except ImportError:
        return UNKNOWN if getattr(sys, 'frozen', False) else DEVELOPMENT
    sha = getattr(_build, 'BUILD_SHA', '')
    if isinstance(sha, str) and re.fullmatch(r'[0-9a-f]{40}', sha) and getattr(_build, 'VERSION', '') == __version__:
        return sha
    return UNKNOWN


def build_line() -> str:
    """The build, as About shows it."""
    build = build_id()
    if build == DEVELOPMENT:
        return 'Development build, run from source'
    return 'Unidentified build' if build == UNKNOWN else f'Build {build}'
