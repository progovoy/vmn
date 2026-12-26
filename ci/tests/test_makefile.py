"""The Makefile's targets work on the checkout make runs in, whoever started it."""

import os
import subprocess

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.mark.parametrize("target", ["_build_ui", "_test_ui", "_lint_ui", "_build", "clean", "upload", "check"])
def test_an_inherited_pwd_does_not_move_the_paths(target):
    # A Muster server starts stages with its own folder in $PWD, and make keeps it.
    env = {**os.environ, "PWD": "/somewhere/else"}
    shown = subprocess.run(["make", "-n", target], cwd=REPO, env=env, check=True, capture_output=True, text=True)
    assert "/somewhere/else" not in shown.stdout
    assert REPO in shown.stdout
