"""Local CI pipeline for vmn — runs tests daily in a dedicated venv.

``workspace=".."`` anchors every run to the repo root (this file lives in
``ci/``): muster resolves a relative pipeline workspace against the pipeline
file, so the run tests the checked-out repo whether it's launched from the CLI,
the UI trigger, or the daily schedule — not an empty per-run scratch dir.

The venv is built by muster from each stage's ``requires`` (see
substrate/envs.py): the muster runtime, then the declared reqs files and vmn
installed editable. ``requires`` does NOT augment whatever the process running
muster happens to have installed — the venv starts empty, so every tool a stage
invokes has to be declared (ruff/pytest/mypy all are, in tests/test_requirements.txt;
the vmn-exp suite's extra deps are in packages/vmn-exp/tests/test_requirements.txt).
Because ``requires`` installs after the runtime, a pin here wins over a muster
runtime dep of the same name.

muster content-addresses the venv by the interpreter identity plus the reqs
files' contents (``.mtd/envs/cpython-<X.Y>-<digest>``), so all stages share one
venv, it persists across runs, and it rebuilds only when a requirements file or
the interpreter changes; concurrent builders are serialized by muster's build
lock, so lint, typecheck and the tests run in parallel (tests_exp waits for
tests_core so the two 29-worker suites never share the host).

Each stage runs its tool with ``ctx.run`` (bare names resolve via the venv's
bin on PATH, cwd is the workspace = repo root) which captures the output into a
per-stage card shown in the UI.

An optional release lane (stamp -> build -> upload) runs only when its run param
is set, so the daily run stays test-only. See "release lane" below.

Launch manually:
    muster run ci/pipeline.py --cache-dir .mtd/cache

Cut a release (each param is independent; combine as needed):
    muster run ci/pipeline.py --cache-dir .mtd/cache \
        --param stamp=patch --param build=1 --param upload=1

Or start the server (./ci/start.sh) and let the daily schedule fire it.
UI at http://localhost:8000 (no auth needed).

The same file runs unchanged on a central server that sends each run to an
on-demand Docker worker (``ci/server.toml``): the run is pinned to the triggered
commit, so the worker tests exactly that tree (a dirty tree is refused unless
``--allow-dirty`` ships the patch). ``workspace=".."`` still resolves to the repo
root inside the worker's checkout. From a laptop:
    muster run ci/pipeline.py --runs-on docker
"""

import importlib.util
import os
import sys

from debug_router.pipeline import Param, Pipeline, stage

# muster builds/reuses one venv from this spec (cwd is the repo, so ``-e .`` and
# the relative reqs paths resolve here). Stages declaring it run inside that venv.
REQUIRES = [
    "-r",
    "tests/requirements.txt",
    "-c",
    "tests/constraints.txt",
    "-r",
    "tests/test_requirements.txt",
    # The vmn-exp suite's extra deps. It includes tests/test_requirements.txt
    # too; that file stays listed so its contents keep feeding the venv digest.
    "-r",
    "packages/vmn-exp/tests/test_requirements.txt",
    "-e",
    "packages/vmn",
    "-e",
    "packages/vmn-exp-sdk",
    "-e",
    "packages/vmn-exp[ui]",
]


# Left out of an rc of vmn alone, where a quick turnaround matters more.
VMN_EXP_TESTS = {"tests_exp", "tests_exp_unit", "tests_webui", "tests_storage_emulators"}


def _wanted(name):
    """Whether a check runs. The run's `skip` param names more to leave out (ci/run_checks.py)."""

    def wanted(c):
        vmn_rc = c.params.get("stamp") == "rc" and c.params.get("app", "vmn") == "vmn"
        return name not in c.params.get("skip", "").split() and not (vmn_rc and name in VMN_EXP_TESTS)

    return wanted


@stage(requires=REQUIRES, when=_wanted("lint"))
def lint(ctx):
    # ctx.run defaults to check=True: ruff finding lint errors (exit 1) fails the
    # stage so the pipeline goes red instead of reporting green on a broken lint.
    ctx.run(["ruff", "check", "packages", "--output-format", "concise"])


def _openmp_env():
    """macOS: torch bundles libomp and xgboost loads Homebrew's; two OpenMP
    runtimes in one worker crash it. Make xgboost load torch's too."""
    spec = importlib.util.find_spec("torch")
    if sys.platform != "darwin" or spec is None:
        return None
    torch_lib = os.path.join(os.path.dirname(spec.origin), "lib")
    return {"DYLD_LIBRARY_PATH": os.pathsep.join(filter(None, [torch_lib, os.environ.get("DYLD_LIBRARY_PATH")]))}


def _pytest(ctx, suite_dir, report, workers=("-n", "29"), marker=None):
    # ctx.run defaults to check=True: it writes the output card, then fails the
    # stage on any nonzero exit — test failures (exit 1) and pytest crashes
    # (exit >1) both go red. pytest writes the JUnit/HTML report as it runs, so a
    # red stage still carries the full output.
    # Not the `pytest` script: under a long path it starts through /bin/sh, where
    # macOS drops the DYLD_LIBRARY_PATH of _openmp_env.
    ctx.run(
        [
            "python",
            "-m",
            "pytest",
            suite_dir,
            *workers,
            *(["-m", marker] if marker else []),
            f"--junitxml=reports/{report}.xml",
            f"--html=reports/{report}.html",
            "--self-contained-html",
            "-vv",
        ],
        env=_openmp_env(),
    )


# This pipeline and the scripts around it: ci/run_checks.py and the push gate.
@stage(requires=REQUIRES, when=_wanted("tests_ci"))
def tests_ci(ctx):
    _pytest(ctx, "ci", "tests_ci", workers=())


# Two suites (vmn-exp will become a separate product): tests/ is core vmn and
# runs with vmn_exp unimportable (tests/conftest.py); packages/vmn-exp/tests is
# vmn-exp and reuses tests/'s fixtures and helpers.
# deterministic=True + declared inputs make each content-addressable: the key is
# the stage's source closure, the hash of the trees below, the venv
# fingerprint (interpreter + the requirements files' contents) and the platform
# (so a macOS laptop's result is never served to Linux CI). An unchanged tree
# restores reports/ from the cache instead of re-running the suite; the root
# pyproject.toml is an input because it declares the workspace, and
# muster's tree hashing ignores __pycache__ so bytecode never churns the key.
@stage(
    requires=REQUIRES,
    when=_wanted("tests_core"),
    deterministic=True,
    inputs=["packages/vmn", "tests", "pyproject.toml"],
    outputs=["reports/tests_core.xml", "reports/tests_core.html"],
)
def tests_core(ctx):
    _pytest(ctx, "tests", "tests_core")


# The vmn-exp unit lane: packages/vmn-exp/tests/unit runs on fakes (no Docker,
# no real sleep or subprocess), in one process, first; tests_exp waits for it.
# Its test count and wall time measure the IO-behind-interfaces migration.
@stage(
    requires=REQUIRES,
    when=_wanted("tests_exp_unit"),
    deterministic=True,
    inputs=["packages", "tests", "pyproject.toml"],
    outputs=["reports/tests_exp_unit.xml", "reports/tests_exp_unit.html"],
)
def tests_exp_unit(ctx):
    _pytest(ctx, "packages/vmn-exp/tests/unit", "tests_exp_unit", workers=())


@stage(
    requires=REQUIRES,
    when=_wanted("tests_exp"),
    deterministic=True,
    inputs=["packages", "tests", "pyproject.toml"],
    outputs=[
        "reports/tests_exp.xml",
        "reports/tests_exp.html",
        "reports/tests_exp_serial.xml",
        "reports/tests_exp_serial.html",
    ],
    # One 29-worker suite at a time; tests_webui first, as both run
    # `make _build_ui` and two npm installs in one tree race. The unit lane
    # fails fast before the long pass starts.
    after=["tests_core", "tests_webui", "tests_exp_unit"],
)
def tests_exp(ctx):
    # The web bundle is build output, not committed: the dashboard/export tests
    # and the wheel test need it.
    ctx.run(["make", "_build_ui"])
    # Playwright is unpinned and each release wants its own build; a no-op when present.
    ctx.run(["python", "-m", "playwright", "install", "chromium"])
    _pytest(ctx, "packages/vmn-exp/tests", "tests_exp", marker="not serial and not emulator")
    # Timing benchmarks, alone: under 29 busy workers they measure contention.
    _pytest(ctx, "packages/vmn-exp/tests", "tests_exp_serial", workers=(), marker="serial")


# The storage conformance kit against fake-gcs-server and Azurite containers
# (marker "emulator"): the GCS/Azure fakes in tests_exp are checked against
# emulators of the real services. One process: the containers are per session.
@stage(
    requires=REQUIRES,
    when=_wanted("tests_storage_emulators"),
    deterministic=True,
    inputs=["packages", "tests", "pyproject.toml"],
    outputs=["reports/tests_storage_emulators.xml", "reports/tests_storage_emulators.html"],
)
def tests_storage_emulators(ctx):
    _pytest(ctx, "packages/vmn-exp/tests", "tests_storage_emulators", workers=(), marker="emulator")


# The web client's vitest suite, then ESLint (rules-of-hooks, exhaustive-deps).
# Blocking: ctx.run's check=True fails the stage on a test or lint error.
# `make _build_ui` installs the node modules and type-checks (tsc -b).
@stage(
    requires=REQUIRES,
    when=_wanted("tests_webui"),
    deterministic=True,
    inputs=["packages/vmn-exp/webui"],
    outputs=["reports/tests_webui.xml"],
)
def tests_webui(ctx):
    ctx.run(["make", "_build_ui"])
    ctx.run(["make", "_test_ui"])
    ctx.run(["make", "_lint_ui"])


@stage(requires=REQUIRES, when=_wanted("typecheck"))
def typecheck(ctx):
    # report-only.
    ctx.run(["mypy", "-p", "version_stamp", "-p", "vmn_exp", "--ignore-missing-imports"],
            check=False)


# --- optional release lane -------------------------------------------------
# stamp -> build -> upload run only when their declared run param is set, after
# both test stages so a release never ships on a crashed test run. The gate is a
# `when=` condition, which muster evaluates once per run *before* the stage takes
# a slot — so an unrequested stage costs nothing (no venv, no subprocess) and
# `muster inspect` reports it as "would skip" without running anything. Each
# param stays independent: a when=-skipped stage satisfies the default
# all_success trigger, so skipping stamp does not skip build.
# muster validates and coerces the params from the declarations below (stamp
# against STAMP_MODES; build/upload to real bools) before any stage runs, so the
# stages just read ctx.params. They reuse the Makefile targets and are
# side-effecting, so they stay non-deterministic (never cached). Trigger e.g.:
#   muster run ci/pipeline.py --param stamp=patch --param build=1 --param upload=1
STAMP_MODES = ["major", "minor", "patch", "rc"]
# Which vmn app to release: vmn (the vmn package) or vmn_exp (vmn-exp and
# vmn-exp-sdk, one version), or both, vmn first. The Makefile's NAME.
RELEASE_APPS = ["vmn", "vmn_exp", "both"]


def _make(ctx, target):
    cmd = ["make", target]
    if ctx.params.get("app", "vmn") != "vmn":
        cmd.append(f"NAME={ctx.params['app']}")
    return cmd


TESTED = ["tests_core", "tests_exp", "tests_webui", "tests_storage_emulators"]


# `vmn stamp` needs a branch, and a Muster server checks a commit out detached.
# The branch is made at the tested commit: if origin/master has moved on since,
# the stamp's push is refused instead of releasing untested code.
@stage(after=TESTED, when=lambda c: bool(c.params.get("stamp")))
def release_branch(ctx):
    if ctx.run(["git", "symbolic-ref", "--quiet", "HEAD"], check=False).returncode == 0:
        return
    ctx.run(["git", "checkout", "-b", f"ci-release-{ctx.run_id}"])
    ctx.run(["git", "branch", "--set-upstream-to=origin/master"])


@stage(
    requires=REQUIRES,
    after=[*TESTED, "release_branch"],
    when=lambda c: bool(c.params.get("stamp")),
    params=[
        Param(
            "stamp",
            choices=STAMP_MODES,
            help="Stamp a version (make _<mode>); leave unset to skip",
        ),
        Param(
            "app",
            default="vmn",
            choices=RELEASE_APPS,
            help="What to release: vmn, vmn_exp (vmn-exp + vmn-exp-sdk), or both. "
            "An rc of vmn alone skips the vmn-exp tests",
        ),
    ],
)
def stamp(ctx):
    ctx.run(_make(ctx, f"_{ctx.params['stamp']}"))


@stage(
    requires=REQUIRES,
    after=["stamp"],
    when=lambda c: bool(c.params.get("build")),
    params=[Param("build", default=False, help="Build the wheel (make _build)")],
)
def build(ctx):
    ctx.run(_make(ctx, "_build"))


@stage(
    requires=REQUIRES,
    after=["build"],
    when=lambda c: bool(c.params.get("upload")),
    params=[Param("upload", default=False, help="Upload the wheel (make upload)")],
)
def upload(ctx):
    ctx.run(_make(ctx, "upload"))


pipeline = Pipeline(
    "vmn-ci",
    stages=[lint, tests_ci, tests_core, tests_webui, tests_exp_unit, tests_exp, tests_storage_emulators, typecheck, release_branch, stamp, build, upload],
    workspace="..",
)
