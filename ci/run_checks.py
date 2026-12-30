#!/usr/bin/env python3
"""Starts the pipeline: what `ci/all.sh` runs (its header has the usage).

A full run checks a commit, in a checkout of its own under ~/.vmn-ci, so edits
made here while it runs, or not committed, never reach the result. A fast run
checks this folder as it is.
"""

import argparse
import datetime
import fcntl
import json
import os
import shutil
import subprocess
import sys

import push_gate

PIPELINE = "ci/pipeline.py"
# The stages that must succeed before a commit may be pushed to master. Lint and
# typecheck are shown but do not count: ruff has a backlog of findings.
CLEARING = (
    "tests_ci",
    "tests_core",
    "tests_exp_unit",
    "tests_webui",
    "tests_exp",
    "tests_storage_emulators",
)
LONG = ("tests_core", "tests_exp", "tests_storage_emulators")  # Docker, or minutes


class Machine:
    """The real commands and files. The tests use a fake."""

    def run(self, cmd, cwd, env=None):
        return subprocess.run(
            cmd, cwd=cwd, env={**os.environ, **(env or {})}, stdin=subprocess.DEVNULL
        ).returncode

    def out(self, cmd, cwd):
        return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def exists(self, path):
        return os.path.exists(path)

    def read(self, path):
        with open(path) as fh:
            return fh.read()

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def say(self, text):
        print(text, flush=True)


def _must(code, what):
    if code:
        raise SystemExit(f"could not {what}")


def prepare_checkout(machine, repo, checkout, sha, branch):
    """The commit, on a branch of the same name so that Muster can say which one it is."""
    if not machine.exists(os.path.join(checkout, ".git")):
        _must(machine.run(["git", "clone", "--quiet", "--no-checkout", repo, checkout], cwd=repo),
              "make the checkout")
    _must(machine.run(["git", "fetch", "--quiet", "--force", "--tags", repo, sha], cwd=checkout),
          "fetch the commit")
    _must(machine.run(["git", "checkout", "--quiet", "--force", "--detach", sha], cwd=checkout),
          "check the commit out")
    if branch:  # a name git refuses here costs only the label
        machine.run(["git", "switch", "--quiet", "-C", branch], cwd=checkout)
    # Ignored files stay: Muster's venv and node_modules are among them.
    _must(machine.run(["git", "clean", "-fdq"], cwd=checkout), "clean the checkout")


def take_lock(home):
    """Held for a whole full run: there is one checkout to use."""
    os.makedirs(home, exist_ok=True)
    lock = open(os.path.join(home, "lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise SystemExit("a full run is already going on this machine; wait for it") from None
    return lock


def _runs(home):
    return os.path.join(home, "runs")


def _start(muster, home, run_id, skip):
    return [muster, "run", PIPELINE, "--state-dir", _runs(home), "--run-id", run_id,
            "--param", f"skip={skip}"]


def _statuses(machine, home, run_id):
    path = os.path.join(_runs(home), run_id, "state.json")
    if not machine.exists(path):  # Muster stopped before the run began
        return {}
    return {name: s.get("status", "pending") for name, s in json.loads(machine.read(path))["stages"].items()}


def _summary(machine, home, run_id, statuses):
    machine.say(f"\n== summary (whole output: {_runs(home)}/{run_id}/<stage>/console.log)")
    for name, status in statuses.items():
        machine.say(f"  {status:<16} {name}")


def full_run(machine, repo, home, muster, run_id, skip="", resume=False):
    checkout, last = os.path.join(home, "checkout"), os.path.join(home, "last-full-run.json")
    if resume:
        if not machine.exists(last):
            raise SystemExit("there is no full run to resume")
        run_id, sha, branch = json.loads(machine.read(last))
        cmd = [muster, "resume", PIPELINE, run_id, "--state-dir", _runs(home)]
    else:
        sha = machine.out(["git", "rev-parse", "HEAD"], cwd=repo)
        branch = machine.out(["git", "branch", "--show-current"], cwd=repo)
        cmd = [*_start(muster, home, run_id, skip), "--no-cache"]
        if machine.out(["git", "status", "--porcelain"], cwd=repo):
            machine.say(f"Uncommitted changes here are not part of this run: it checks {sha[:9]}.")
    prepare_checkout(machine, repo, checkout, sha, branch)
    machine.write(last, json.dumps([run_id, sha, branch]))
    code = machine.run(cmd, cwd=checkout)
    statuses = _statuses(machine, home, run_id)
    _summary(machine, home, run_id, statuses)
    if all(statuses.get(name) == "succeeded" for name in CLEARING):
        machine.write(push_gate.record_path(home, sha), json.dumps({"run": run_id}))
        machine.say(f"{sha[:9]} may be pushed to master.")
    return code


def fast_run(machine, repo, home, muster, run_id, skip=""):
    cmd = _start(muster, home, run_id, " ".join([*LONG, *skip.split()]))
    code = machine.run([*cmd, "--cache-dir", ".mtd/cache"], cwd=repo)
    _summary(machine, home, run_id, _statuses(machine, home, run_id))
    return code


def web_ui(machine, home, muster):
    """Muster's web page over these runs, until Ctrl-C."""
    return machine.run([muster, "serve"], cwd=home, env={"MTD_PIPELINE_STATE_DIR": _runs(home)})


def _own_bin(repo, name):
    """A command of the Muster venv that ci/start.sh makes in *repo*."""
    return os.path.join(repo, ".mtd", "muster_venv", "bin", name)


def _muster_source(repo):
    return os.path.join(os.path.dirname(repo), "multi_target_debugger")


def muster_is_stale(machine, repo, muster):
    """Whether the repo's own Muster can no longer start its web page: it is an
    editable install, so its code moves on without the dependencies it adds."""
    if muster != _own_bin(repo, "muster"):
        return False
    try:
        machine.out([muster, "serve", "--help"], cwd=repo)
    except subprocess.CalledProcessError:
        return True
    return False


def update_muster(machine, repo):
    _must(machine.run([_own_bin(repo, "pip"), "install", "--quiet", "-e", _muster_source(repo)], cwd=repo),
          "update Muster: run ci/start.sh")


def find_muster(machine, repo, environ, on_path):
    known = [
        environ.get("MUSTER") or on_path,
        _own_bin(repo, "muster"),
        os.path.join(_muster_source(repo), ".venv", "bin", "muster"),
    ]
    for path in filter(None, known):
        if machine.exists(path):
            return path
    raise SystemExit("Muster is not installed: run ci/start.sh once, or set MUSTER to its path")


def main():
    parser = argparse.ArgumentParser(prog="ci/all.sh")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fast", action="store_true", help="this folder as it is, without the long suites")
    mode.add_argument("--resume", action="store_true", help="the last full run again, only what did not pass")
    mode.add_argument("--ui", action="store_true", help="the runs in Muster's web page, until Ctrl-C")
    args = parser.parse_args()
    machine, home = Machine(), push_gate.home(os.environ)
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    muster = find_muster(machine, repo, os.environ, shutil.which("muster"))
    skip = os.environ.get("SKIP", "")
    run_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-") + ("fast" if args.fast else "full")
    os.makedirs(home, exist_ok=True)
    if args.ui:
        if muster_is_stale(machine, repo, muster):
            machine.say("Muster here lacks packages its code now needs; installing them ...")
            with take_lock(home):  # not under a run that is using this Muster
                update_muster(machine, repo)
        return web_ui(machine, home, muster)
    if args.fast:
        return fast_run(machine, repo, home, muster, run_id, skip)
    with take_lock(home):
        return full_run(machine, repo, home, muster, run_id, skip, args.resume)


if __name__ == "__main__":
    sys.exit(main())
