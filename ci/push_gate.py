#!/usr/bin/env python3
"""Refuses a push to `master` of a commit the full run has not passed.

Git calls it through ci/hooks/pre-push. `ci/all.sh` writes a record for each
commit that passes. A commit on top of a recorded one needs no run of its own
when it is a vmn version stamp or the generated vmn-exp changelog.
"""

import os
import re
import subprocess
import sys
from collections import namedtuple

Commit = namedtuple("Commit", "subject files parents")

NOTHING = "0" * 40
STAMP = re.compile(r"(vmn|vmn_exp): Stamped version [\w.+-]+")
# What a stamp writes: version_backends in .vmn/<app>/conf.yml, and vmn's own state.
STAMPED = {
    ".vmn/vmn/last_known_app_version.yml",
    ".vmn/vmn_exp/last_known_app_version.yml",
    "packages/vmn/pyproject.toml",
    "packages/vmn/src/version_stamp/version.py",
    "packages/vmn-exp/pyproject.toml",
    "packages/vmn-exp-sdk/pyproject.toml",
    "uv.lock",
}
CHANGELOG = {"packages/vmn-exp/CHANGELOG.md"}  # make _changelog


def home(environ):
    return environ.get("VMN_CI_HOME") or os.path.join(environ["HOME"], ".vmn-ci")


def record_path(ci_home, sha):
    """The file ci/run_checks.py writes when this commit passes."""
    return os.path.join(ci_home, "passed", sha)


def needs_no_run(commit):
    if len(commit.parents) != 1:
        return False
    files = set(commit.files)
    return files <= CHANGELOG or (bool(STAMP.fullmatch(commit.subject.strip())) and files <= STAMPED)


def unchecked(tip, commit_of, passed):
    """The commit that still needs a run before `tip` may be pushed, or None."""
    sha = tip
    while not passed(sha):
        commit = commit_of(sha)
        if not needs_no_run(commit):
            return sha
        sha = commit.parents[0]
    return None


def tips_for_master(lines):
    """The commits being pushed to `master`, from what git gives a pre-push hook."""
    pushes = [line.split() for line in lines if line.strip()]
    return [p[-3] for p in pushes if p[-2] == "refs/heads/master" and p[-3] != NOTHING]


def _git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def git_commit(sha):
    subject, parents = _git("show", "-s", "--format=%s%n%P", sha).split("\n")[:2]
    files = _git("diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha)
    return Commit(subject, files.splitlines(), parents.split())


def main(stdin, environ):
    ci_home = home(environ)
    for tip in tips_for_master(stdin):
        missing = unchecked(tip, git_commit, lambda sha: os.path.exists(record_path(ci_home, sha)))
        if missing:
            print(
                f"Not pushed: {missing[:9]} has not passed the full checks.\n"
                "  Run    ci/all.sh\n"
                "  or go around it with    git push --no-verify",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.stdin, os.environ))
