"""Which pushes to `master` the pre-push hook lets through (ci/push_gate.py)."""

import os
import subprocess

import push_gate
import pytest
import run_checks
from push_gate import Commit

CI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODE = Commit("fix: the split", ["packages/vmn/src/version_stamp/api.py"], ["base"])
STAMP = Commit(
    "vmn_exp: Stamped version 0.1.37\n",
    [
        ".vmn/vmn_exp/last_known_app_version.yml",
        "packages/vmn-exp-sdk/pyproject.toml",
        "packages/vmn-exp/pyproject.toml",
        "uv.lock",
    ],
    ["base"],
)


def gate(history, passed=(), tip="tip"):
    return push_gate.unchecked(tip, history.__getitem__, lambda sha: sha in passed)


def test_a_commit_that_passed_may_be_pushed():
    assert gate({"tip": CODE}, passed=["tip"]) is None


def test_code_on_top_of_a_passed_commit_may_not():
    assert gate({"tip": CODE}, passed=["base"]) == "tip"


@pytest.mark.parametrize("subject", [STAMP.subject, "vmn: Stamped version 0.10.2-rc.11"])
def test_a_version_stamp_on_a_passed_commit_may(subject):
    assert gate({"tip": STAMP._replace(subject=subject)}, passed=["base"]) is None


def test_a_stamp_on_unchecked_code_names_the_code():
    history = {"tip": STAMP, "base": CODE._replace(parents=["older"])}
    assert gate(history, passed=["older"]) == "base"


@pytest.mark.parametrize("extra", ["packages/vmn/src/version_stamp/api.py", ".vmn/vmn/conf.yml"])
def test_a_stamp_that_also_touches_something_else_may_not(extra):
    assert gate({"tip": STAMP._replace(files=[*STAMP.files, extra])}, passed=["base"]) == "tip"


def test_a_version_file_changed_by_hand_may_not():
    assert gate({"tip": STAMP._replace(subject="bump")}, passed=["base"]) == "tip"


def test_the_generated_changelog_alone_may():
    # `make _changelog` commits and pushes it after a vmn_exp release.
    commit = Commit("docs(exp): changelog", ["packages/vmn-exp/CHANGELOG.md"], ["base"])
    assert gate({"tip": commit}, passed=["base"]) is None


def test_documents_need_a_run_because_tests_read_them():
    commit = Commit("docs: sdk", ["docs/vmn-exp/sdk.md"], ["base"])
    assert gate({"tip": commit}, passed=["base"]) == "tip"


def test_a_merge_needs_its_own_run():
    merge = Commit("Merge", [], ["base", "other"])
    assert gate({"tip": merge}, passed=["base", "other"]) == "tip"


def test_the_first_commit_needs_a_run():
    assert gate({"tip": CODE._replace(files=[], parents=[])}) == "tip"


def test_only_a_push_to_master_is_asked_about():
    lines = [
        "refs/heads/x aaa refs/heads/x bbb",
        "refs/tags/vmn_1 aaa refs/tags/vmn_1 000",
        "HEAD ccc refs/heads/master ddd",
    ]
    assert push_gate.tips_for_master(lines) == ["ccc"]


def test_deleting_master_has_no_commit_to_check():
    assert push_gate.tips_for_master([f"(delete) {'0' * 40} refs/heads/master ddd"]) == []


def test_the_real_hook_refuses_until_the_commit_is_recorded(tmp_path):
    repo, home = tmp_path / "repo", str(tmp_path / "home")
    repo.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["VMN_CI_HOME"] = home

    def git(*args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=repo, env=env, capture_output=True, text=True,
        )

    git("init", "-q", "--bare", str(tmp_path / "remote"))
    git("init", "-q", "-b", "master")
    git("config", "core.hooksPath", os.path.join(CI, "hooks"))
    git("remote", "add", "origin", str(tmp_path / "remote"))
    (repo / "code.py").write_text("1")
    git("add", ".")
    git("commit", "-qm", "code")

    refused = git("push", "origin", "master")
    assert refused.returncode != 0
    assert "ci/all.sh" in refused.stderr
    assert git("push", "origin", "master:refs/heads/side").returncode == 0
    run_checks.Machine().write(push_gate.record_path(home, git("rev-parse", "HEAD").stdout.strip()), "{}")
    assert git("push", "origin", "master").returncode == 0
