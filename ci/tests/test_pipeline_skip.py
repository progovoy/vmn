"""Leaving stages out of a run with the `skip` param (ci/pipeline.py)."""

import os
from types import SimpleNamespace

import pytest
import run_checks

pytest.importorskip("debug_router")
from debug_router.pipeline import conditions
from debug_router.pipeline.conditions import ConditionContext
from debug_router.pipeline.loader import load_pipeline

CI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKS = [*run_checks.CLEARING, "lint", "typecheck"]


@pytest.fixture(scope="module")
def pipeline():
    return load_pipeline(os.path.join(CI, "pipeline.py"))


def runs(pipeline, name, **params):
    return conditions.should_run(pipeline.get_stage(name), ConditionContext(params=params))


@pytest.mark.parametrize("name", CHECKS)
def test_a_check_runs_unless_it_is_named(pipeline, name):
    assert runs(pipeline, name)
    assert runs(pipeline, name, skip=" ".join(set(CHECKS) - {name}))
    assert not runs(pipeline, name, skip=f"other {name}")


def test_every_test_stage_is_needed_to_clear_a_push(pipeline):
    stages = {s.name for s in pipeline.topological_order()}
    assert {name for name in stages if name.startswith("tests_")} == set(run_checks.CLEARING)


EXP = {"tests_exp", "tests_exp_unit", "tests_webui", "tests_storage_emulators"}


@pytest.mark.parametrize("name", CHECKS)
def test_an_rc_of_vmn_alone_leaves_out_the_vmn_exp_tests(pipeline, name):
    assert runs(pipeline, name, stamp="rc", app="vmn") == (name not in EXP)


@pytest.mark.parametrize("params", [
    {"app": "vmn"},  # nothing stamped: the nightly run
    {"stamp": "patch", "app": "vmn"},
    {"stamp": "rc", "app": "vmn_exp"},
    {"stamp": "rc", "app": "both"},
])
def test_every_other_run_tests_everything(pipeline, params):
    assert all(runs(pipeline, name, **params) for name in CHECKS)


def test_both_apps_can_be_released_together(pipeline):
    app = next(p for p in pipeline.param_spec if p.name == "app")
    assert "both" in app.choices


class Ctx:
    """Records the commands of a stage; `git symbolic-ref` says whether HEAD is on a branch."""

    run_id = "r-1"

    def __init__(self, on_branch):
        self.on_branch, self.calls = on_branch, []

    def run(self, cmd, check=True):
        self.calls.append(cmd)
        return SimpleNamespace(returncode=0 if self.on_branch else 1)


def release_branch(pipeline, on_branch):
    ctx = Ctx(on_branch)
    pipeline.get_stage("release_branch").fn(ctx)
    return ctx.calls[1:]


def test_a_detached_checkout_gets_a_branch_of_its_own_before_the_stamp(pipeline):
    # `vmn stamp` refuses a detached HEAD, which is what a Muster server checks out.
    # The tested commit, not wherever origin/master is by now: then the push is refused.
    assert release_branch(pipeline, on_branch=False) == [
        ["git", "checkout", "-b", "ci-release-r-1"],
        ["git", "branch", "--set-upstream-to=origin/master"],
    ]
    assert "release_branch" in pipeline.get_stage("stamp").after


def test_a_checkout_on_a_branch_is_left_on_it(pipeline):
    assert release_branch(pipeline, on_branch=True) == []


def test_only_a_release_makes_a_branch(pipeline):
    assert not runs(pipeline, "release_branch")
    assert runs(pipeline, "release_branch", stamp="rc")


def test_no_branch_is_made_when_a_test_stage_failed(pipeline):
    stamp_waits_for = set(pipeline.get_stage("stamp").after) - {"release_branch"}
    assert set(pipeline.get_stage("release_branch").after) == stamp_waits_for
