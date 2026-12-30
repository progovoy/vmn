"""What `ci/all.sh` does around Muster (ci/run_checks.py), on a fake machine."""

import json
import os
import re
import subprocess

import pytest
import run_checks

HOME, REPO = "/home/ci", "/repo"
CHECKOUT = "/home/ci/checkout"
GREEN = dict.fromkeys(run_checks.CLEARING, "succeeded")


class FakeMachine:
    """Commands and files in memory. A `muster` command leaves `stages` as the run's state."""

    def __init__(self, stages=GREEN, exits=None, dirty="", files=None):
        self.calls, self.said = [], []
        self.stages, self.exits, self.dirty = stages, exits or {}, dirty
        self.head, self.branch = "abc123", "master"
        self.files = files if files is not None else {}

    def run(self, cmd, cwd, env=None):
        self.calls.append((cmd, cwd, env or {}))
        if cmd[0] == "muster" and cmd[1] in ("run", "resume"):
            run_id = cmd[cmd.index("--run-id") + 1] if cmd[1] == "run" else cmd[3]
            state = {"stages": {name: {"status": status} for name, status in self.stages.items()}}
            self.files[f"{HOME}/runs/{run_id}/state.json"] = json.dumps(state)
        return next((code for word, code in self.exits.items() if word in cmd), 0)

    def out(self, cmd, cwd):
        if cmd[1:] == ["serve", "--help"]:
            if self.exits.get("serve"):
                raise subprocess.CalledProcessError(1, cmd)
            return "usage"
        return {"rev-parse": self.head, "branch": self.branch, "status": self.dirty}[cmd[1]]

    def exists(self, path):
        return path in self.files

    def read(self, path):
        return self.files[path]

    def write(self, path, text):
        self.files[path] = text

    def say(self, text):
        self.said.append(text)

    def muster(self):
        return next(call for call in self.calls if call[0][0] == "muster")

    def cleared(self):
        return [os.path.basename(path) for path in self.files if "/passed/" in path]


def full(machine, run_id="run-1", **kw):
    return run_checks.full_run(machine, REPO, HOME, "muster", run_id, **kw)


def test_a_full_run_checks_the_commit_in_a_checkout_of_its_own():
    machine = FakeMachine()
    assert full(machine) == 0
    cmd, cwd, _ = machine.muster()
    assert cwd == CHECKOUT
    assert cmd[:3] == ["muster", "run", "ci/pipeline.py"]
    assert "--no-cache" in cmd  # a cached pass misses changes outside a stage's declared inputs
    before = [" ".join(c) for c, _, _ in machine.calls[: machine.calls.index(machine.muster())]]
    assert any("checkout --quiet --force --detach abc123" in c for c in before)


def test_the_repo_itself_is_never_a_place_to_run_or_change_anything():
    machine = FakeMachine()
    full(machine)
    in_repo = [cmd for cmd, cwd, _ in machine.calls if cwd == REPO]
    assert all(cmd[:2] == ["git", "clone"] for cmd in in_repo)


def test_the_checkout_is_cloned_once_then_updated():
    machine = FakeMachine(files={f"{CHECKOUT}/.git": ""})
    full(machine)
    assert not any("clone" in cmd for cmd, _, _ in machine.calls)


def test_uncommitted_changes_are_said_to_be_left_out():
    machine = FakeMachine(dirty=" M a.py")
    full(machine)
    assert "not part of this run" in "\n".join(machine.said)


def test_a_checkout_that_cannot_be_prepared_stops_before_muster():
    machine = FakeMachine(exits={"fetch": 1})
    with pytest.raises(SystemExit):
        full(machine)
    assert not any(cmd[0] == "muster" for cmd, _, _ in machine.calls)


def test_a_green_run_clears_the_commit():
    machine = FakeMachine()
    full(machine)
    assert machine.cleared() == ["abc123"]


@pytest.mark.parametrize("stage", run_checks.CLEARING)
@pytest.mark.parametrize("status", ["failed", "skipped", "upstream_failed", "pending"])
def test_every_test_stage_has_to_succeed_to_clear(stage, status):
    machine = FakeMachine(stages={**GREEN, stage: status}, exits={"muster": 1})
    assert full(machine) == 1
    assert machine.cleared() == []


def test_a_test_stage_missing_from_the_run_clears_nothing():
    machine = FakeMachine(stages={"tests_core": "succeeded"})
    full(machine)
    assert machine.cleared() == []


def test_lint_alone_failing_still_clears_but_the_run_is_red():
    machine = FakeMachine(stages={**GREEN, "lint": "failed"}, exits={"muster": 1})
    assert full(machine) == 1
    assert machine.cleared() == ["abc123"]
    assert re.search(r"failed +lint", "\n".join(machine.said))


def test_skipped_stages_are_handed_to_the_pipeline():
    machine = FakeMachine()
    full(machine, skip="tests_exp lint")
    assert "skip=tests_exp lint" in machine.muster()[0]


def test_resume_goes_on_with_the_last_run_on_its_own_commit():
    first = FakeMachine(stages={**GREEN, "tests_exp": "failed"})
    full(first)
    again = FakeMachine(files=first.files)
    again.head = "def456"
    assert full(again, run_id="run-2", resume=True) == 0
    assert again.muster()[0][:4] == ["muster", "resume", "ci/pipeline.py", "run-1"]
    assert again.cleared() == ["abc123"]


def test_resume_with_nothing_to_resume_says_so():
    with pytest.raises(SystemExit, match="no full run"):
        full(FakeMachine(), resume=True)


def test_a_fast_run_checks_this_folder_without_the_long_suites_and_clears_nothing():
    machine = FakeMachine()
    run_checks.fast_run(machine, REPO, HOME, "muster", "run-1")
    cmd, cwd, _ = machine.muster()
    assert cwd == REPO
    skipped = next(part for part in cmd if part.startswith("skip="))[len("skip="):].split()
    assert skipped == ["tests_core", "tests_exp", "tests_storage_emulators"]
    assert machine.cleared() == []


def test_the_web_page_shows_the_runs_of_all_sh():
    machine = FakeMachine()
    run_checks.web_ui(machine, HOME, "muster")
    cmd, _, env = machine.muster()
    assert cmd == ["muster", "serve"]
    assert env["MTD_PIPELINE_STATE_DIR"] == f"{HOME}/runs"


OWN_MUSTER = "/projects/vmn/.mtd/muster_venv/bin/muster"


def test_an_own_muster_whose_page_cannot_start_is_stale():
    # Its code is always the latest (an editable install), its dependencies are not.
    broken = FakeMachine(exits={"serve": 1})
    assert run_checks.muster_is_stale(broken, "/projects/vmn", OWN_MUSTER)
    assert not run_checks.muster_is_stale(FakeMachine(), "/projects/vmn", OWN_MUSTER)


def test_a_muster_from_elsewhere_is_never_ours_to_update():
    broken = FakeMachine(exits={"serve": 1})
    assert not run_checks.muster_is_stale(broken, "/projects/vmn", "/bin/muster")


def test_updating_muster_installs_what_its_source_now_needs():
    machine = FakeMachine()
    run_checks.update_muster(machine, "/projects/vmn")
    [(cmd, _, _)] = machine.calls
    assert cmd == ["/projects/vmn/.mtd/muster_venv/bin/pip", "install", "--quiet", "-e",
                   "/projects/multi_target_debugger"]


def test_a_failed_muster_update_stops_with_the_reason():
    with pytest.raises(SystemExit, match="update Muster"):
        run_checks.update_muster(FakeMachine(exits={"install": 1}), "/projects/vmn")


def test_muster_is_found_by_setting_then_path_then_known_folders():
    sibling = "/projects/multi_target_debugger/.venv/bin/muster"

    def find(environ, on_path=None, files=()):
        machine = FakeMachine(files=dict.fromkeys(files, ""))
        return run_checks.find_muster(machine, "/projects/vmn", environ, on_path)

    assert find({"MUSTER": "/x/muster"}, "/bin/muster", ["/x/muster", OWN_MUSTER]) == "/x/muster"
    assert find({}, "/bin/muster", ["/bin/muster", OWN_MUSTER]) == "/bin/muster"
    assert find({}, None, [OWN_MUSTER, sibling]) == OWN_MUSTER
    assert find({}, None, [sibling]) == sibling
    with pytest.raises(SystemExit, match=re.escape("ci/start.sh")):
        find({})


def test_two_full_runs_never_share_the_checkout(tmp_path):
    with run_checks.take_lock(str(tmp_path)):
        with pytest.raises(SystemExit, match="already"):
            run_checks.take_lock(str(tmp_path))
