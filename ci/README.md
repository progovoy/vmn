# vmn Local CI

A test pipeline powered by [Muster](https://github.com/progovoy/multi_target_debugger):
run it on a commit with `ci/all.sh`, or daily from a server with a web dashboard.

## Checking a commit

| Command | What it does |
|---------|--------------|
| `ci/all.sh` | the full run: every stage, on the commit checked out here, uncommitted changes left out |
| `ci/all.sh --fast` | lint, typecheck and the quick suites, on this folder as it is |
| `ci/all.sh --resume` | the last full run again, on the same commit: only the stages that did not pass |
| `ci/all.sh --ui` | these runs in Muster's web page, live, until Ctrl-C |
| `SKIP="lint typecheck" ci/all.sh` | leaves stages out by name |

A full run has a checkout of its own, `~/.vmn-ci/checkout`, so commit first. Edits
made while it runs do not reach it. One full run at a time on the machine; a
second one says so and stops. It never takes a result from the cache: tests read
files outside their stage's declared inputs (`docs/`, for one). The output of
each stage is in `~/.vmn-ci/runs/<run>/<stage>/console.log`. `VMN_CI_HOME` moves
the folder.

Muster is found through `MUSTER`, then `PATH`, then `.mtd/muster_venv` (made by
`ci/start.sh`), then `../multi_target_debugger/.venv`.

When `.mtd/muster_venv` lacks something newer Muster code needs, `ci/all.sh --ui`
installs it first. It does not while a full run is going: wait for the run to end.

### The push gate

With the hook on, a push to `master` is refused until every `tests_*` stage of a
full run has passed on that commit. `lint` and `typecheck` do not count, though a
lint finding still makes the run red. Turn it on once per clone (worktrees share it):

```bash
git config core.hooksPath ci/hooks
```

Two kinds of commit on top of one that passed need no run: a vmn version stamp,
and the generated `packages/vmn-exp/CHANGELOG.md`. So before a release
(`release_exp.sh`, or the release lane below) run `ci/all.sh` on the commit you
release, or the stamp's own push is refused. Other branches and tags are never
asked about. `git push --no-verify` goes around it.

## The daily server

```bash
./ci/start.sh
```

Open **http://localhost:8000** — no password needed.
Click **Trigger** to see the pipeline DAG and launch a run manually.

This creates a Python venv, installs muster from `../multi_target_debugger`,
seeds a daily schedule, and starts the Muster pipeline server.

```mermaid
flowchart TD
    A["./ci/start.sh"] --> B{muster venv exists?}
    B -- no --> C["create venv<br/>Python 3.12"]
    B -- yes --> D["pip install muster"]
    C --> D
    D --> E["rebuild web UI<br/>(npm run build)"]
    E --> G["seed daily schedule"]
    G --> H["muster serve --no-auth :8000"]
    H --> I["🌐 http://localhost:8000"]
```

## Run tests now

Instead of waiting for the 2am daily run:

```bash
# Option A: start server + trigger immediately
./ci/start.sh --run-now

# Option B: run without the server (CLI only)
.mtd/muster_venv/bin/muster run ci/pipeline.py --cache-dir .mtd/cache
```

## The pipeline

```mermaid
graph LR
    lint["lint<br/><i>ruff check</i>"]
    tests_ci["tests_ci<br/><i>pytest ci</i>"]
    tests_core["tests_core<br/><i>pytest tests -n 29</i>"]
    tests_exp_unit["tests_exp_unit<br/><i>pytest packages/vmn-exp/tests/unit</i>"]
    tests_exp["tests_exp<br/><i>pytest packages/vmn-exp/tests -n 29</i>"]
    tests_webui["tests_webui<br/><i>make _test_ui _lint_ui</i>"]
    tests_storage_emulators["tests_storage_emulators<br/><i>pytest -m emulator</i>"]
    typecheck["typecheck<br/><i>mypy</i>"]
    tests_core --> tests_exp
    tests_webui --> tests_exp
    tests_exp_unit --> tests_exp
    tests_exp --> stamp["stamp<br/><i>make _&lt;mode&gt;</i>"]
    tests_storage_emulators --> stamp
    stamp --> build["build<br/><i>make _build</i>"]
    build --> upload["upload<br/><i>make upload</i>"]

    style tests_ci fill:#264653,stroke:#1d3557,color:#fff
    style lint fill:#264653,stroke:#1d3557,color:#fff
    style tests_core fill:#264653,stroke:#1d3557,color:#fff
    style tests_exp_unit fill:#264653,stroke:#1d3557,color:#fff
    style tests_exp fill:#264653,stroke:#1d3557,color:#fff
    style tests_webui fill:#264653,stroke:#1d3557,color:#fff
    style tests_storage_emulators fill:#264653,stroke:#1d3557,color:#fff
    style typecheck fill:#264653,stroke:#1d3557,color:#fff
    style stamp fill:#2a9d8f,stroke:#1d3557,color:#fff
    style build fill:#2a9d8f,stroke:#1d3557,color:#fff
    style upload fill:#2a9d8f,stroke:#1d3557,color:#fff
```

| Stage | What it does | Cached? |
|-------|-------------|---------|
| `lint` | Runs `ruff check` on `version_stamp/` | No |
| `tests_ci` | Runs the tests of the pipeline, `ci/all.sh`, the push gate and the release targets, `pytest ci` | No |
| `tests_core` | Runs the core vmn suite, `pytest tests -n 29` (parallel, 29 workers; `vmn_exp` is unimportable in it), produces JUnit XML + HTML report | Yes, on `packages/vmn`, `tests`, `pyproject.toml` |
| `tests_exp_unit` | Runs the vmn-exp unit lane, `pytest packages/vmn-exp/tests/unit` in one process (fakes only: its guard fails a test that sleeps, spawns a process or asks for Docker), produces JUnit XML + HTML report; its count and wall time track the IO-behind-interfaces migration | Yes, on `packages`, `tests`, `pyproject.toml` |
| `tests_exp` | Builds the git-ignored web UI bundle (`make _build_ui`), installs the Chromium build Playwright wants (a download only when it is missing), then runs the vmn-exp suite, `pytest packages/vmn-exp/tests -n 29 -m "not serial and not emulator"`, then the `serial`-marked timing benchmarks alone (`tests_exp_serial` reports), produces JUnit XML + HTML reports | Yes, on `packages`, `tests`, `pyproject.toml` |
| `tests_webui` | Builds the web UI (`make _build_ui`: `npm install`, `tsc -b`, `vite build`), then runs its vitest suite (`make _test_ui`, JUnit report `reports/tests_webui.xml`) and ESLint with `react-hooks/rules-of-hooks` and `react-hooks/exhaustive-deps` as errors (`make _lint_ui`). Blocking | Yes, on `packages/vmn-exp/webui` |
| `tests_storage_emulators` | Runs the storage conformance kit against fake-gcs-server and Azurite containers through the real GCS and Azure SDKs, `pytest packages/vmn-exp/tests -m emulator` (one process; needs Docker), produces JUnit XML + HTML reports | Yes, on `packages`, `tests`, `pyproject.toml` |
| `typecheck` | Runs `mypy` on `version_stamp/` | No |
| `release_branch` | **Optional.** With `stamp`: puts a detached checkout (a Muster server's) on a branch `ci-release-<run>` that pushes to `master`, since `vmn stamp` refuses a detached HEAD | No |
| `stamp` | **Optional.** `make _<mode>` (`vmn stamp`) when `--param stamp=<mode>` is set | No |
| `build` | **Optional.** `make _build` (wheel) when `--param build=1` is set | No |
| `upload` | **Optional.** `make upload` (twine) when `--param upload=1` is set | No |

## Release lane (optional stages)

`stamp`, `build`, and `upload` are **opt-in**: each records a `skipped` status
(via `ctx.skip`, not a fake `succeeded`) unless its run param is set, so the
daily/manual test run stays test-only and reads honestly in the UI. When set,
they reuse the repo's `Makefile` targets and run after the test stages (the
DAG is `tests_core + tests_webui + tests_exp_unit → tests_exp + tests_storage_emulators → stamp → build → upload`), so a release never
ships on a crashed test run. A skipped stage still satisfies its dependents, so the chain proceeds.
Being side-effecting, they are never cached.

The three params are **declared** on their stages (`@stage(params=[Param(...)])`),
so the trigger UI renders them as typed fields — a `stamp` dropdown and
`build`/`upload` checkboxes, each with help text — and muster validates and
coerces them (against the declared choices / to real bools) before any stage
runs. They're independent — pass only the steps you want:

```bash
MUSTER=.mtd/muster_venv/bin/muster

# Stamp a patch, build the wheel, and upload — the full release:
$MUSTER run ci/pipeline.py --cache-dir .mtd/cache \
    --param stamp=patch --param build=1 --param upload=1

# Just stamp a minor version (no build/upload):
$MUSTER run ci/pipeline.py --cache-dir .mtd/cache --param stamp=minor

# Just build a wheel to test packaging (no stamp, no upload):
$MUSTER run ci/pipeline.py --cache-dir .mtd/cache --param build=1
```

| Param | Accepted values | Maps to |
|-------|-----------------|---------|
| `stamp` | `major` / `minor` / `patch` / `rc` | `make _major` / `_minor` / `_patch` / `_rc` |
| `app` | `vmn` (default) / `vmn_exp` / `both` | `NAME=<app>`; `both` stamps vmn, then vmn_exp on top, and builds all three packages |
| `build` | `1` / `true` / `yes` / `on` | `make _build` |
| `upload` | `1` / `true` / `yes` / `on` | `make upload` |

`rc` makes a prerelease of the next patch version (`0.11.3-rc.1`), or the next rc
of a prerelease already started. An rc of `vmn` alone skips the vmn-exp stages
(`tests_exp`, `tests_exp_unit`, `tests_webui`, `tests_storage_emulators`), so it
does not show whether vmn-exp still works with that vmn; every other run tests
everything.

muster rejects an unknown `stamp` value against the declared choices before any
stage runs, so a typo fails fast rather than silently skipping. `tests_webui`, `tests_exp` and `build`
need `npm` (UI build) and `upload` needs `twine` on `PATH` — `ctx.run` keeps
the system `PATH`, so tools installed outside the venv still resolve. `make _build`
builds at the version `vmn show <app>` reports for HEAD (`build_dist.sh`), so
after `stamp=rc` the wheel embeds `0.10.2-rc.N`, and after a `vmn release` it
embeds `0.10.2`; it refuses a HEAD that is not a stamped version.

The lane does not regenerate vmn-exp's changelog yet (`release_exp.sh` does,
after its upload); after a vmn_exp release from here, run
`make _changelog NAME=vmn_exp`.

You can also set these on a schedule via its `params` object, e.g. a weekly
release schedule with `{"stamp": "patch", "build": "1", "upload": "1"}`.

The pipeline sets `workspace=".."`, so muster anchors every run to the repo
root (this file lives in `ci/`, and muster resolves a relative pipeline
workspace against the pipeline file). That means a run tests the checked-out
repo in place whether it's launched from the CLI, the UI **Trigger** button, or
the daily schedule — muster doesn't drop it in an empty per-run scratch dir.

`lint`, `typecheck`, `tests_ci`, `tests_core`, `tests_webui` and `tests_exp_unit` have no
dependencies, so they run in parallel; `tests_exp` waits for `tests_core` so only one 29-worker
suite loads the host at a time, for `tests_webui` so two `make _build_ui`
runs never share the web UI's `node_modules`, and for `tests_exp_unit` so a
broken unit lane fails before the long pass starts.
Every stage declares `requires` (`tests/requirements.txt` +
`tests/test_requirements.txt` + `packages/vmn-exp/tests/test_requirements.txt` +
the three packages installed editable). muster builds that venv once, content-addressed by the
requirements files' contents under `.mtd/envs/`, and every stage runs inside
it — no hand-rolled venv or `pip install`. Because the workspace is the repo,
that venv persists across runs and rebuilds only when a requirements file
changes; muster's build lock serializes the concurrent builders, so the first
stage to need it builds it and the others reuse it.

Each stage runs its tool through `ctx.run` (bare names resolve via the venv's
`bin` on `PATH`), which captures the tool output into a per-stage **card** shown
in the run UI. `tests_core`/`tests_exp` additionally write
`reports/tests_core.{xml,html}` / `reports/tests_exp.{xml,html}` (JUnit + HTML)
as downloadable artifacts.

Typecheck is report-only; a lint finding fails the `lint` stage.
Each test stage fails (red) on any nonzero pytest or vitest exit — test failures
(exit 1) as well as a pytest crash (exit >1); it never shows green over a broken
suite. The JUnit/HTML report and the stage card are written before the failure,
so a red run still carries the full output.

## Running on a central server (clean clone)

The setup above runs the pipeline **on top of your dev tree** (`workspace=".."`
anchors each run to the checked-out repo, uncommitted changes and all) — ideal
for local iteration. A central/shared muster server should instead test a
**clean clone of a committed ref**, so a dirty working tree can't taint results.
Muster's **workspace checkout** feature does exactly this, and — importantly —
the *same* `ci/pipeline.py` works in both places unchanged:

| Mode | Who runs it | `ci/pipeline.py` read from | `workspace=".."` resolves to |
|------|-------------|----------------------------|------------------------------|
| **Local dev** | `muster run ci/pipeline.py` | your dev tree `…/vmn/ci/` | your working tree |
| **Central server** | a workspace checkout | `<checkout>/repo/ci/` | the clean clone |

That works because `workspace` is resolved **relative to the pipeline file's own
directory** (`_resolve_workspace`), and a *checkout*'s copy of the pipeline lives
inside the clone — so `..` lands on the clone root. There is **no chicken-and-egg**
for params: the clone is created first, then the trigger form inspects
`ci/pipeline.py` *from inside the clone* (`resolve_trigger_file`), so a ref's
params come from that ref's own pipeline file. It's a true per-ref recipe, with
the clone as the bootstrap.

### Recipe

Do it from the **Workspaces** panel in the UI, or via the API:

```bash
BASE=http://central-host:8000

# 1. Create a workspace: clone vmn at a committed ref (defaults to the repo's
#    default branch when ref is omitted). Returns {"workspace_id": "ws-…"}.
WS=$(curl -s -X POST $BASE/api/workspaces \
  -H 'content-type: application/json' \
  -d '{"repo_url":"https://github.com/progovoy/vmn","ref":"master"}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["workspace_id"])')

# 2. Wait for it to finish cloning (status: cloning → setup → ready).
until [ "$(curl -s $BASE/api/workspaces/$WS | python3 -c 'import sys,json;print(json.load(sys.stdin)["status"])')" = ready ]; do sleep 2; done

# 3. Trigger the pipeline from inside the checkout. pipeline_file is
#    checkout-relative; the run uses the clone as its workspace.
curl -s -X POST $BASE/api/pipeline/runs \
  -H 'content-type: application/json' \
  -d "{\"workspace_id\":\"$WS\",\"pipeline_file\":\"ci/pipeline.py\",\"params\":{}}"

# Re-test a newer commit later: refresh the same workspace (fetch → reset --hard
#   → clean -fdx) and trigger again.
curl -s -X POST $BASE/api/workspaces/$WS/refresh
```

`GET /api/workspaces/refs?repo_url=…` lists a repo's branches/tags (via
`git ls-remote`) to populate the ref picker.

### Caveats specific to vmn

- **Clones are full-depth by design — do not add `--depth`.** `vmn stamp` and
  `vmn goto` both walk annotated tags across history to compute versions; a
  shallow clone lacks them, so stamping/goto would produce wrong versions or
  fail. Shallow-clone is intentionally unsupported (see the note in muster's
  `workspace_lifecycle.py`); the speed win isn't worth breaking correctness.
- **Multi-repo `deps` need reconstruction in the clone.** In your dev tree,
  dependent repos sit alongside vmn; next to a fresh clone they don't. Use the
  workspace's `vmn_app`/`vmn_version` (via a template) so `vmn goto` restores the
  dependent checkouts, or a `setup_cmd` that clones them — otherwise any stage
  that reaches for a sibling repo will fail.
- **Cold venv cache per checkout.** Muster content-addresses the test venv under
  the workspace's `.mtd/envs/`, so a fresh clone rebuilds it. Point the run at a
  shared `cache_dir` on a persistent volume to avoid a cold build every time.
- **Clean env has no push credentials.** The clone has no local git creds; the
  release lane's push uses `--git-push-user`/`--git-push-token` (or the
  `VMN_GIT_PUSH_USER`/`VMN_GIT_PUSH_TOKEN` env fallbacks) for exactly this.

## Useful commands

All commands use the muster CLI from the dedicated venv:

```bash
MUSTER=.mtd/muster_venv/bin/muster

# See the stage graph
$MUSTER inspect ci/pipeline.py

# List all runs
$MUSTER status

# See details of a specific run
$MUSTER status <run_id>

# Resume a failed run from where it stopped
$MUSTER resume ci/pipeline.py <run_id> --cache-dir .mtd/cache

# Re-run just one stage
$MUSTER rerun ci/pipeline.py <run_id> --stage tests_core --cache-dir .mtd/cache
```

## Schedule

Runs daily at 02:00 local time. The schedule is defined in
`.mtd/schedules/s-vmn-daily.json`:

```json
{
  "id": "s-vmn-daily",
  "name": "vmn nightly tests",
  "cron": "0 2 * * *",
  "pipeline_file": "/path/to/vmn/ci/pipeline.py",
  "cache_dir": "/path/to/vmn/.mtd/cache",
  "enabled": true
}
```

The paths are absolute because the server starts a scheduled run in an empty
folder. `ci/start.sh` writes them, and corrects a schedule that has relative ones.

Edit the cron expression to change the schedule, or set `"enabled": false` to
pause it. You can also edit schedules through the web UI.

## File layout

| Path | Purpose |
|------|---------|
| `ci/pipeline.py` | Pipeline definition (stages, DAG) |
| `ci/all.sh`, `ci/run_checks.py` | Run the pipeline on a commit, or on this folder |
| `ci/push_gate.py`, `ci/hooks/` | The pre-push hook |
| `ci/tests/` | Tests of the two above |
| `ci/start.sh` | Bootstrap + launch script for the daily server |
| `.mtd/envs/` | muster-built venvs for running tests, keyed by requirements contents |
| `.mtd/muster_venv/` | Dedicated venv for muster itself |
| `.mtd/runs/` | Run history (state.json, cards, console logs) |
| `.mtd/cache/` | Content-addressed stage cache |
| `.mtd/schedules/` | Schedule configs (JSON) |
| `.mtd/workspaces/` | Per-run scratch dirs (stage outputs) |

Everything under `.mtd/` is gitignored. Delete it to start completely fresh.

## Prerequisites

- Python >= 3.11 (default `/opt/homebrew/bin/python3.12`; override with `MTD_PYTHON=<path>`)
- Node.js (for building the muster web UI from source — `brew install node`)
- `../multi_target_debugger` checked out next to this repo
- Docker (optional, only for the backward-compat tests)

## Environment variables

The start script sets these automatically. Override them to customize:

| Variable | Default | Purpose |
|----------|---------|---------|
| `MTD_PIPELINES_DIR` | repo root | Where the trigger page looks for pipeline `.py` files |
| `MTD_PIPELINE_STATE_DIR` | `.mtd/runs` | Run history directory |
| `MTD_PIPELINE_WORKSPACES_DIR` | `.mtd/workspaces` | Per-run scratch dirs for stage outputs |

## Troubleshooting

**"No pipelines available" on the trigger page**

The `MTD_PIPELINES_DIR` env var must point to the directory containing your
pipeline files. The start script sets this to the repo root. If you run
`muster serve` manually, export it first:
`export MTD_PIPELINES_DIR="$(pwd)"`

**"port 8000 is already in use"**

Kill the old process: `kill $(lsof -ti :8000)`

**"The web UI is not built"**

Build it from source:
```bash
cd ../multi_target_debugger/ui && npm install && npm run build
```

Or add Node to your PATH and re-run `./ci/start.sh` — it rebuilds the web UI
from source on every start, so UI changes always ship and never go stale.

**Tests fail with Docker errors**

The 3 backward-compat tests require Docker. If Docker isn't available or its
network is broken, they skip gracefully. This is expected.

**"venv creation failed"**

Ensure Python 3.12 is at `/opt/homebrew/bin/python3.12`, or point
`MTD_PYTHON` at another interpreter.

**"cannot load its standard library (pyexpat/ssl)"**

Homebrew's Python bottle was built on a newer macOS than this machine runs, so
its `pyexpat` needs a symbol the system `libexpat` lacks and pip cannot
bootstrap. Either update macOS, or use a self-contained interpreter:

```sh
uv python install 3.12
MTD_PYTHON=~/.local/bin/python3.12 ./ci/start.sh
```
