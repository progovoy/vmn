"""Tests for the optional release stages in ci/pipeline.py.

Run with the muster venv (it has debug_router + pytest):
    .mtd/muster_venv/bin/pytest ci/test_pipeline.py -q

The tests_ci stage runs it too. Skipped where there is no debug_router.
"""

import importlib.util
import os
import types

import pytest

pytest.importorskip("debug_router")

from debug_router.pipeline import StageSkipped, conditions  # noqa: E402
from debug_router.pipeline.conditions import ConditionContext  # noqa: E402

HERE = os.path.dirname(__file__)


def _load_pipeline_module():
    spec = importlib.util.spec_from_file_location(
        "vmn_ci_pipeline", os.path.join(HERE, "pipeline.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeCtx:
    """Minimal StageContext stand-in: records ctx.run calls, carries params,
    mirrors ctx.skip (raises StageSkipped) and ctx.run's check=True (a nonzero
    exit raises), and returns a CompletedProcess-like result whose exit code the
    test controls."""

    def __init__(self, run_returncode=0, **params):
        self.params = params
        self.calls = []
        self.skipped = None
        self.run_returncode = run_returncode

    def run(self, cmd, *, check=True, **kwargs):
        self.calls.append((cmd, kwargs))
        # Mirror StageContext.run: under check=True a nonzero exit raises (the
        # real card is written first), so a stage that omits check=False fails.
        if check and self.run_returncode != 0:
            raise RuntimeError(f"command failed (exit {self.run_returncode})")
        return types.SimpleNamespace(returncode=self.run_returncode)

    def skip(self, reason=""):
        self.skipped = reason
        raise StageSkipped(reason)


@pytest.fixture(scope="module")
def mod():
    return _load_pipeline_module()


# ---- tests_core / tests_exp ---------------------------------------------
# Two suites (vmn-exp will become a separate product): tests/ is core vmn,
# packages/vmn-exp/tests is vmn-exp.

SUITES = {"tests_core": "tests", "tests_exp": "packages/vmn-exp/tests"}
# Not the `pytest` script: under a long path it starts through /bin/sh, where
# macOS drops the DYLD_LIBRARY_PATH that keeps one OpenMP runtime in a worker.
PYTEST = ["python", "-m", "pytest"]


def _pytest_calls(ctx):
    return [cmd for cmd, _ in ctx.calls if cmd[:3] == PYTEST]


@pytest.mark.parametrize("name,suite_dir", SUITES.items())
def test_test_stage_runs_its_suite_on_exit_zero(mod, name, suite_dir):
    ctx = FakeCtx(run_returncode=0)
    getattr(mod, name)(ctx)  # green: no exception
    assert _pytest_calls(ctx)[0][3] == suite_dir


@pytest.mark.parametrize("name", SUITES)
def test_test_stage_fails_on_test_failure(mod, name):
    # exit 1 = at least one test failed. The stage must go RED (raise), not
    # report green while the suite is broken.
    ctx = FakeCtx(run_returncode=1)
    with pytest.raises(RuntimeError):
        getattr(mod, name)(ctx)


@pytest.mark.parametrize("name", SUITES)
def test_test_stage_fails_on_pytest_crash(mod, name):
    # exit >1 = pytest itself crashed — also RED.
    ctx = FakeCtx(run_returncode=2)
    with pytest.raises(RuntimeError):
        getattr(mod, name)(ctx)


def test_each_suite_writes_its_own_reports(mod):
    ctxs = {name: FakeCtx() for name in SUITES}
    for name, ctx in ctxs.items():
        getattr(mod, name)(ctx)
    core, exp = (_pytest_calls(ctxs[n])[0] for n in SUITES)
    assert "--junitxml=reports/tests_core.xml" in core
    assert "--junitxml=reports/tests_exp.xml" in exp


# ---- tests_webui ---------------------------------------------------------
# The web client's vitest suite and ESLint, blocking.


def test_the_pipeline_runs_the_webui_unit_tests(mod):
    assert "tests_webui" in {s.name for s in mod.pipeline.topological_order()}
    ctx = FakeCtx()
    mod.tests_webui(ctx)
    assert [cmd for cmd, _ in ctx.calls][:2] == [["make", "_build_ui"], ["make", "_test_ui"]]


class FailingOn(FakeCtx):
    def __init__(self, target):
        super().__init__()
        self.target = target

    def run(self, cmd, *, check=True, **kwargs):
        self.calls.append((cmd, kwargs))
        if cmd == ["make", self.target] and check:
            raise RuntimeError(f"{self.target} failed")
        return types.SimpleNamespace(returncode=0)


def test_the_webui_stage_fails_on_a_test_failure(mod):
    with pytest.raises(RuntimeError):
        mod.tests_webui(FailingOn("_test_ui"))


def test_the_webui_stage_runs_lint_after_the_tests(mod):
    ctx = FakeCtx()
    mod.tests_webui(ctx)
    assert [cmd for cmd, _ in ctx.calls] == [
        ["make", "_build_ui"], ["make", "_test_ui"], ["make", "_lint_ui"],
    ]


def test_the_webui_stage_fails_on_a_lint_error(mod):
    with pytest.raises(RuntimeError):
        mod.tests_webui(FailingOn("_lint_ui"))


# ---- lint --------------------------------------------------------------


def test_lint_passes_on_exit_zero(mod):
    ctx = FakeCtx(run_returncode=0)
    mod.lint(ctx)  # green: no exception
    assert ctx.calls and ctx.calls[0][0][0] == "ruff"


def test_lint_fails_on_ruff_error(mod):
    # exit 1 = ruff found lint errors. The stage must go RED (raise) so the
    # pipeline fails, rather than reporting green on a broken lint.
    ctx = FakeCtx(run_returncode=1)
    with pytest.raises(RuntimeError):
        mod.lint(ctx)


# ---- stamp -------------------------------------------------------------


@pytest.mark.parametrize(
    "mode,target",
    [
        ("patch", "_patch"),
        ("minor", "_minor"),
        ("major", "_major"),
        ("rc", "_rc"),
    ],
)
def test_stamp_runs_matching_make_target(mod, mode, target):
    ctx = FakeCtx(stamp=mode)
    mod.stamp(ctx)
    assert ctx.calls == [(["make", target], {})]


# Whether stamp runs at all is now a `when=` condition, not a ctx.skip inside the
# body — see the conditional-release-lane tests below.

# An unknown stamp mode is rejected by muster (against the declared choices)
# before the stage runs, so the stage no longer validates it — see
# test_pipeline_declares_release_params for the declared choices.


# ---- build -------------------------------------------------------------


def test_build_runs_make_build_when_enabled(mod):
    # muster coerces the declared bool, so the stage sees real True.
    ctx = FakeCtx(build=True)
    mod.build(ctx)
    assert ctx.calls == [(["make", "_build"], {})]


def test_build_needs_no_template_for_rc(mod):
    # `vmn stamp` writes the rc version into pyproject.toml, so the build reads
    # it from there; nothing has to be passed from stamp to build any more.
    ctx = FakeCtx(build=True, stamp="rc")
    mod.build(ctx)
    assert ctx.calls == [(["make", "_build"], {})]


@pytest.mark.parametrize("stage,params,target", [
    ("stamp", {"stamp": "patch"}, "_patch"),
    ("build", {"build": True}, "_build"),
    ("upload", {"upload": True}, "upload"),
])
def test_the_app_param_releases_vmn_exp(mod, stage, params, target):
    # app=vmn_exp releases vmn-exp and vmn-exp-sdk (Makefile NAME=vmn_exp).
    ctx = FakeCtx(app="vmn_exp", **params)
    getattr(mod, stage)(ctx)
    assert ctx.calls == [(["make", target, "NAME=vmn_exp"], {})]


def test_build_no_template_for_non_rc_stamp(mod):
    ctx = FakeCtx(build=True, stamp="patch")
    mod.build(ctx)
    assert ctx.calls == [(["make", "_build"], {})]


# ---- upload ------------------------------------------------------------


def test_upload_runs_make_upload_when_enabled(mod):
    ctx = FakeCtx(upload=True)
    mod.upload(ctx)
    assert ctx.calls == [(["make", "upload"], {})]


# ---- conditional release lane ------------------------------------------
# The release stages declare `when=`, so muster decides before the stage takes a
# slot: an unrequested stage never resolves the venv or starts a subprocess, and
# `muster inspect` shows it as "would skip" without running anything.


def _cond(**params):
    return ConditionContext(params=params)


@pytest.mark.parametrize("name", ["stamp", "build", "upload"])
def test_release_stage_is_not_scheduled_without_its_param(mod, name):
    assert conditions.should_run(mod.pipeline.get_stage(name), _cond()) is False


@pytest.mark.parametrize(
    "name,params",
    [
        ("stamp", {"stamp": "patch"}),
        ("build", {"build": True}),
        ("upload", {"upload": True}),
    ],
)
def test_release_stage_is_scheduled_when_its_param_is_set(mod, name, params):
    spec = mod.pipeline.get_stage(name)
    # Assert the condition exists, or this passes vacuously: an unconditional
    # stage always runs.
    assert conditions.is_conditional(spec)
    assert conditions.should_run(spec, _cond(**params)) is True


def test_build_is_independent_of_stamp(mod):
    # `--param build=1` alone still builds: a when=-skipped stage satisfies the
    # default all_success trigger in muster, so skipping stamp doesn't cascade.
    ctx = _cond(build=True)
    assert conditions.should_run(mod.pipeline.get_stage("build"), ctx) is True
    assert conditions.should_run(mod.pipeline.get_stage("stamp"), ctx) is False


# ---- caching -----------------------------------------------------------


@pytest.mark.parametrize("name,inputs", [
    # The core suite reads only vmn; the vmn-exp suite reads all three
    # packages plus the core suite's helpers in tests/.
    ("tests_core", {"packages/vmn", "tests", "pyproject.toml"}),
    ("tests_exp", {"packages", "tests", "pyproject.toml"}),
    ("tests_webui", {"packages/vmn-exp/webui"}),
])
def test_test_stages_are_cached_on_the_sources_they_read(mod, name, inputs):
    # The daily run re-ran the whole suite even when nothing changed. Declaring
    # the trees the tests actually read makes the stage content-addressable, so
    # an unchanged repo restores the JUnit/HTML reports instead of re-running.
    spec = mod.pipeline.get_stage(name)
    assert spec.deterministic is True
    assert set(spec.inputs) == inputs
    assert spec.outputs  # a cache hit must restore the reports the UI renders


# ---- wiring ------------------------------------------------------------


def test_release_stages_run_after_tests_in_order(mod):
    order = [s.name for s in mod.pipeline.topological_order()]
    for name in ("tests_core", "tests_exp", "tests_webui", "stamp", "build", "upload"):
        assert name in order, f"{name} missing from pipeline"
    assert order.index("tests_core") < order.index("stamp")
    assert order.index("tests_exp") < order.index("stamp")
    assert order.index("tests_webui") < order.index("stamp")
    assert order.index("stamp") < order.index("build")
    assert order.index("build") < order.index("upload")


def test_the_suites_run_one_after_the_other(mod):
    # Each suite runs 29 xdist workers; running both at once would put 58 on
    # the host, twice the load of the single suite this pipeline used to run.
    assert "tests_core" in mod.pipeline.get_stage("tests_exp").after


def test_the_webui_stage_never_builds_the_ui_beside_tests_exp(mod):
    # Both run `make _build_ui` (npm install + vite build into the same dirs);
    # two at once would race on node_modules and the bundle.
    assert "tests_webui" in mod.pipeline.get_stage("tests_exp").after


def test_release_stages_are_not_cached(mod):
    # Side-effecting stages must never be content-address cached.
    for name in ("stamp", "build", "upload"):
        assert mod.pipeline.get_stage(name).deterministic is False


def test_pipeline_declares_release_params(mod):
    # The release lane's params are declared so the trigger UI can render them
    # as typed fields (a stamp-mode dropdown, build/upload checkboxes).
    spec = {p.name: p for p in mod.pipeline.param_spec}
    assert set(spec) == {"stamp", "build", "upload", "app"}
    assert spec["app"].choices == ["vmn", "vmn_exp", "both"]
    assert spec["app"].default == "vmn"
    assert spec["stamp"].choices == ["major", "minor", "patch", "rc"]
    assert not spec["stamp"].required  # unset = skip
    assert spec["build"].type == "bool"
    assert spec["upload"].type == "bool"


# ---- tests_storage_emulators -------------------------------------------
# The storage conformance kit against fake-gcs-server and Azurite (plan 41
# D15 stage 2): Docker tests under the `emulator` marker, in their own stage.


def test_the_pipeline_runs_the_storage_emulator_stage(mod):
    assert "tests_storage_emulators" in {s.name for s in mod.pipeline.topological_order()}
    ctx = FakeCtx()
    mod.tests_storage_emulators(ctx)
    cmd = ctx.calls[0][0]
    assert cmd[:4] == [*PYTEST, "packages/vmn-exp/tests"]
    assert cmd[cmd.index("-m", 3) + 1] == "emulator"
    assert "--junitxml=reports/tests_storage_emulators.xml" in cmd
    spec = mod.pipeline.get_stage("tests_storage_emulators")
    assert spec.deterministic is True and spec.outputs

    exp = FakeCtx()
    mod.tests_exp(exp)
    markers = [cmd[cmd.index("-m", 3) + 1] for cmd in _pytest_calls(exp)]
    assert markers == ["not serial and not emulator", "serial"]
    assert "tests_storage_emulators" in mod.pipeline.get_stage("stamp").after


# ---- tests_exp_unit ----------------------------------------------------
# The vmn-exp unit lane (plan 44 G3): packages/vmn-exp/tests/unit, fakes only,
# no Docker. It runs first; the full exp suite waits for it.


def test_exp_unit_stage_exists_and_tests_exp_runs_after_it(mod):
    order = [s.name for s in mod.pipeline.topological_order()]
    assert order.index("tests_exp_unit") < order.index("tests_exp")
    assert "tests_exp_unit" in mod.pipeline.get_stage("tests_exp").after
    ctx = FakeCtx()
    mod.tests_exp_unit(ctx)
    cmd = ctx.calls[0][0]
    assert cmd[:4] == [*PYTEST, "packages/vmn-exp/tests/unit"]
    assert "--junitxml=reports/tests_exp_unit.xml" in cmd
    spec = mod.pipeline.get_stage("tests_exp_unit")
    assert spec.deterministic is True and spec.outputs
    # The unit conftest reuses the parent exp conftest and tests/'s fixtures.
    assert set(spec.inputs) == {"packages", "tests", "pyproject.toml"}


def test_the_ci_stage_runs_these_tests_too(mod):
    ctx = FakeCtx()
    mod.tests_ci(ctx)
    assert _pytest_calls(ctx)[0][3] == "ci"


def test_exp_installs_the_browser_its_playwright_wants_before_the_tests(mod):
    # Playwright is unpinned, and each release wants a chromium build of its own.
    ctx = FakeCtx()
    mod.tests_exp(ctx)
    commands = [cmd for cmd, _ in ctx.calls]
    install = commands.index(["python", "-m", "playwright", "install", "chromium"])
    assert install < commands.index(_pytest_calls(ctx)[0])
