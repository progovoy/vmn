#!/usr/bin/env python3
"""CLI package: argument parsing, command handlers, and entry point.

``main`` and ``vmn_run`` are loaded lazily (PEP 562) so that
``import vmn_exp.sdk`` does not pull in the heavy CLI stack
(git, rich, prompt_toolkit, stamping backends …).  Any code that
calls ``version_stamp.cli.main()`` still works unchanged; only the
*import* of this package becomes lightweight.
"""

import sys

_MISSING_GIT_HINT = (
    "Git executable not found: vmn requires Git. Install it from "
    "https://git-scm.com/downloads and make sure 'git' is on your PATH."
)


def _is_missing_git(exc: ImportError) -> bool:
    """GitPython raises ImportError at import time when git is not installed."""
    return any("Bad git executable" in str(e) for e in (exc, exc.__cause__))


def _report_missing_git() -> None:
    print(f"[ERROR] {_MISSING_GIT_HINT}", file=sys.stderr)


def _missing_git_main(command_line=None) -> int:
    _report_missing_git()
    return 1


def _missing_git_run(command_line=None, frontend=None):
    _report_missing_git()
    return 1, None


def __getattr__(name: str):
    if name not in ("main", "vmn_run"):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    try:
        from version_stamp.cli.entry import main, vmn_run
    except ImportError as exc:
        if not _is_missing_git(exc):
            raise
        return _missing_git_main if name == "main" else _missing_git_run

    globals().update({"main": main, "vmn_run": vmn_run})
    return main if name == "main" else vmn_run
