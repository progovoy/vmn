"""Leaving stages out of a run with the `skip` param (ci/pipeline.py)."""

import os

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
