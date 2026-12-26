# CLAUDE.md

# Claude Code instructions

When generating commit messages, pull request text, patches, or any code-related output, omit any Claude co-author trailer unless I explicitly ask for it.

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# Splitting tasks
Split big tasks into separate worktrees and do in parallel, but TDD takes precedence.
Each worktree agent must follow TDD internally: write its tests first (red), then implement (green).
If multiple worktrees touch independent features, each worktree owns its own red-green-refactor cycle.
Each worktree agent should write ~200-300 lines max per file. If writing more, split into additional worktrees.
When finished - always try /simplify on the change.

## Timeout handling
If you see API timeouts, split the current task into smaller parallel worktrees rather than retrying.

## Worktree hygiene
- Never push worktree branches to remote.
- When a worktree agent finishes, immediately remove the worktree (`git worktree remove --force`) and delete its local branch (`git branch -D`).
- Before starting new work, check for and clean up any stale worktrees from previous sessions (`git worktree list`).

## Permissions hygiene
- Do not accumulate one-off permission rules in `.claude/settings.local.json`.
- Prefer broad wildcards (e.g., `Bash(git:*)`) over specific subcommand rules.
- Keep the allow list under 30 entries.

## Code practices
- Keep functions small and single-purpose; prefer clear names over comments.
- Don't add abstractions, config flags, or error handling for cases that can't happen — match the scope of the change to what was actually asked.
- Reuse existing helpers/patterns in the codebase instead of duplicating logic.
- Keep diffs minimal and focused; don't refactor unrelated code in the same change — unrelated improvements go through the boy scout rule below.
- Run the relevant tests (see Running Tests) before considering a change done.

## Boy scout rule
Whenever you notice a problem or an opportunity to improve the code (a bug, duplication, a misleading name, dead code, a missing test, direct IO that should be injected), fix it even when it is not part of the task you are working on.
- Do it in a separate subagent in its own worktree, so the fix lands as its own commit and never mixes into the task's diff.
- The subagent follows TDD and the worktree hygiene rules like any other change.
- If the fix is too big or risky to do on the side, report it at the end of the task instead of dropping it.

## IO behind interfaces (dependency injection)
All IO goes through an interface that the caller receives; logic never reaches for it directly. IO means: time (`time.time`/`monotonic`/`sleep`, `datetime.now`), sockets and HTTP, subprocesses, the filesystem, environment variables, SQLite, git, randomness/uuid, stdin/stdout.
- Production wires the real implementations in the entry point (`version_stamp.cli:main`, `vmn_exp.cli.main:main`, the `vmn-exp ui` app factory) and passes them down. Tests construct the same code with fakes.
- vmn-exp has two more kinds of entry point that build real IO (`vmn_exp.core.real_io.real_io()`), because neither is handed one: the command handler shims in `vmn_exp/cli/plugin.py` (one `real_io()` per invocation, until core vmn passes `vmn_ctx.io`), and the public functions of `vmn_exp.sdk` (`start_run` and the other functions `vmn_exp/sdk/__init__.py` exports or docs/vmn-exp/sdk.md documents; a library has no main). The index I/O helper process's `main()` (`vmn_exp/core/index_io_process.py`) builds `real_io()` too, because it is its own interpreter. Everything they call takes its IO as a parameter.
- Logic takes its IO as constructor/function parameters (`clock`, `sleep`, `fs`, `http`, `run_process`, `env`, ...). Don't call `time.time()`, `subprocess.run()`, `open()`, `os.environ` etc. inside logic, and don't hide a real implementation in a default argument (`clock=time.time`) in new code — the real one is chosen in main.
- Fakes are small in-memory classes kept with the tests (e.g. a `FakeClock` you advance by hand). Prefer them over `monkeypatch`/`mock.patch` of module globals.
- The goal is that most code is covered by unit tests that run in milliseconds with no Docker, no git repo, no network and no real sleeping. Keep the Docker/real-git tests for the thin real implementations and a few end-to-end flows.
- An interface for IO is never a "needless abstraction" under the Code practices rule above.
- Existing code is only partly there (many `clock=time.time` defaults, direct `subprocess`/`open`/`os.environ` calls). New code must comply; migrate old code when you touch it or via the boy scout rule, test first.

## Test-driven development (required)
All feature work and bug fixes must follow strict TDD:
1. Write the test first. It must fail for the right reason (red).
2. Write the minimum implementation code needed to make it pass (green). Do not modify the test to make it pass.
3. Refactor implementation code only, keeping tests green.

Rules:
- Never edit a test to force a passing result — if the test seems wrong, stop and ask before touching it.
- Do not write implementation code before its test exists.
- Each new behavior gets a test asserting it before any code implements it.
- A new behavior's first test is a unit test that uses fakes (see IO behind interfaces): no Docker, no real git repo, no network, no real sleeping. Docker/real-git tests are only for the real IO implementations and end-to-end flows.

## Project Overview

vmn is a CLI tool and Python library for automatic semantic versioning. Versions live in git annotated tags — zero lock-in, zero databases.

Key differentiators vs semantic-release/release-please:
- Language-agnostic (not JS-centric)
- Multi-repo dependency tracking with `vmn goto` state recovery
- Microservice topology (root apps with independent service versions)
- 4-segment hotfix versioning (`major.minor.patch.hotfix`)
- Auto-init on first `vmn stamp` — no separate `vmn init` required
- Works offline, with shallow clones, in air-gapped environments

## Development Setup

The repo is a uv workspace of three packages (see docs/packaging.md):
`packages/vmn` (`version_stamp`), `packages/vmn-exp-sdk` (the job-side
`vmn_exp.sdk`/`storage`/`core`/`registry`/`integrations`/`_base`) and
`packages/vmn-exp` (`vmn_exp.cli`/`ui`/`snapshot`/`importers`/`gitmode`/`reports`, the
`vmn-exp` command and `webui/`). `vmn_exp` is a PEP 420 namespace package split
across the last two — never add a `vmn_exp/__init__.py`.

```sh
python3 -m venv ./venv
source ./venv/bin/activate
pip install -U pip "setuptools>=64"
pip install -r ./tests/requirements.txt
pip install -r ./packages/vmn-exp/tests/test_requirements.txt  # core + vmn-exp test deps
pip install -e packages/vmn -e packages/vmn-exp-sdk -e "packages/vmn-exp[ui]"
make _build_ui  # the web UI bundle (vmn_exp/ui/static, export_bundle) is git-ignored build output; needs npm
vmn --version  # e.g. 0.10.2-rc.11+dev: a source checkout adds +dev
```

`uv sync` also works from the repo root. Build the wheels with
`uv build --all-packages` (or `make _build NAME=vmn|vmn_exp`, which builds the
web UI first; a bare `uv build` ships whatever bundle is on disk).

Import rules (packages/vmn-exp/tests/test_packaging_split.py): `version_stamp` never imports
`vmn_exp`; the vmn-exp-sdk subpackages reach vmn only through the git-free
`version_stamp.store` (the SDK depends on vmn for it), never the rest of
`version_stamp`, and import no vmn-exp subpackage (except a lazy
`vmn_exp.gitmode`); vmn-exp reaches `version_stamp` through `version_stamp.api`
and `version_stamp.store` (its own subpackages import only `version_stamp.api`
directly; the store layer comes through the SDK). `api` and `store` are vmn's
public cross-package contracts. vmn loads `vmn goto` of dev
versions (`register_dev_version`) from the `vmn.plugins` entry point that
vmn-exp declares.

## Running Tests

Two suites (vmn-exp will become a separate product):
- **core** — `tests/`: vmn alone. `tests/conftest.py` puts only `packages/vmn/src`
  on `sys.path` and makes `vmn_exp` unimportable (`tests/no_vmn_exp.py`), so it
  passes without vmn-exp installed; deps in `tests/test_requirements.txt`.
- **exp** — `packages/vmn-exp/tests/`: vmn-exp. Its conftest adds all three
  `src/` roots plus `tests/`, reusing the core fixtures (`tests/vmn_fixtures.py`)
  and helpers (`exp_helpers.py` = `tests/helpers.py` + `_experiment`/`_exp`/
  `_storage`/`cli_module`); deps in `packages/vmn-exp/tests/test_requirements.txt`
  (includes the core file). A test that needs `vmn_exp` or a vmn-exp command
  belongs here; one asserting vmn works *without* vmn-exp belongs in core.

New vmn-exp behaviour gets its first test in `packages/vmn-exp/tests/unit/` (shared fakes in `tests/fakes/`); a guard there fails a test that sleeps, spawns a process or asks for `app_layout`.

Tests require Docker. Activate the test venv first — the suites run through the
active interpreter's `coverage`/`pytest`, and the release-notes tests need the
`git-cliff` binary that `tests/test_requirements.txt` installs into it.
In a git worktree, SDK helper subprocesses import the *installed* vmn: set
`PYTHONPATH` to the worktree's three `packages/*/src` roots (or re-run
`pip install -e` from it). The web UI bundle (`vmn_exp/ui/static`) is
git-ignored, so a fresh worktree needs `make _build_ui` (or a copy) for the UI
load tests.
```sh
source ./venv/bin/activate
./tests/run_pytest.sh                        # core suite (= --suite core)
./packages/vmn-exp/tests/run_pytest.sh       # exp suite (= tests/run_pytest.sh --suite exp)
./packages/vmn-exp/tests/run_pytest.sh --pass serial  # only the serial timing benchmarks (--pass both|parallel|serial, default both)
./tests/run_pytest.sh --suite exp-unit       # packages/vmn-exp/tests/unit: fakes only, no Docker, no real sleep or subprocess
make _test_ui                                # web client vitest suite (CI stage tests_webui; needs npm)
make _lint_ui                                # web client ESLint, hooks rules (same stage)
```

Run a specific test:
```sh
./tests/run_pytest.sh --specific_test <test_name>
./packages/vmn-exp/tests/run_pytest.sh --specific_test <test_name>
```

UI load harness (real `vmn-exp ui` + live job processes; see packages/vmn-exp/tests/uiload/README.md):
```sh
python packages/vmn-exp/tests/uiload/run.py live --profile smoke --duration 0   # watch in a browser
VMN_UILOAD_PROFILE=smoke python -m pytest -s packages/vmn-exp/tests/test_uiload_profile.py
```

CI is the local Muster pipeline in `ci/pipeline.py` — there is no GitHub Actions
workflow. `ci/all.sh` runs it on the current commit in a checkout of its own (once,
at the end, before a push to `master`); `ci/all.sh --fast` runs the quick stages on
the folder as it is. A pre-push hook can require a passed run; only the user may say
to go around it. See `ci/README.md`.

Skip a test:
```sh
./tests/run_pytest.sh --skip_test <test_name>
```

Tests run in parallel (29 workers by default) using pytest-xdist. Timing benchmarks carry
`@pytest.mark.serial`: `run_pytest.sh` (and the CI `tests_exp` stage) run them alone in a
second, one-process pass, since under 29 busy workers they measure contention.

### Key Concepts

- **App name**: Identifier for a versioned app (e.g., `my_app` or `root_app/service1`). Cannot contain `-` or start with `/`
- **Root app**: Parent container for microservices, format `root_app/service_name`. Root version is an auto-incrementing integer.
- **Version format**: `major.minor.patch[.hotfix][-prerelease.rcn][+buildmetadata]`
- **Tag format**: `{app_name}_{version}` where `/` in app names becomes `-`

### Data Flow

1. Version info stored in git annotated tag messages as YAML (`vmn_info` + `stamping` sections with changesets). Changeset `remote`s carry no credentials (`core/utils.py:redact_changesets`: `https://user:token@host/x` → `https://host/x`, ssh keeps its user); `vmn goto` cloning a dep from such a URL borrows the checkout's own remote's credentials on the same scheme+host (`borrow_credentials`).
2. Local state tracked in `.vmn/{app_name}/last_known_app_version.yml`
3. `stamp` command: increments version → writes to backends → commits → tags → pushes

### Configuration

Per-app config in `.vmn/{app_name}/conf.yml`. Key fields:
- `template`: Version display format (e.g., `[{major}][.{minor}]`)
- `conventional_commits`: Auto-detect release mode from commit messages (`fix:` → patch, `feat:` → minor, `BREAKING CHANGE` → major). When enabled, `-r` flag is optional.
- `release_mode_policy`: `optional` (--orm behavior) or `strict` (-r behavior) — controls how detected release mode is applied
- `default_release_mode`: Fallback release mode (`patch`/`minor`/`major`/`hotfix`) when none is resolved from CLI or conventional commits
- `changelog.path`: Generate CHANGELOG.md on stamp (requires conventional_commits)
- `github_release.draft`: Create GitHub Release on stamp (requires `gh` CLI + `GITHUB_TOKEN`)
- `deps`: External repository dependencies for multi-repo tracking
- `version_backends`: Auto-embed version into package.json, Cargo.toml, pyproject.toml, or any file via regex/Jinja2
- `policies.whitelist_release_branches`: Restrict which branches can stamp/release
- Branch-specific overrides: canonical layout `.vmn/{app}/branch_conf/{branch}/conf.yml` (branch slashes become real directories; root apps use `root_conf.yml`). Legacy flat `<branch>_conf.yml` and nested `{branch}/conf.yml` files are still read (precedence canonical > flat > legacy) and are auto-migrated to the canonical layout on the next `vmn stamp`.

### Test Infrastructure

- `tests/vmn_fixtures.py`: Pytest fixtures including `FSAppLayoutFixture` for creating isolated git repos, registered by both suites' `conftest.py`
- Tests create temporary git repos with remotes to simulate real workflows

## CLI Commands (core vmn)

Full flag reference: README.md `<details>` blocks and `vmn <cmd> --help`.

- `vmn stamp -r <mode> <name>`: stamp a version (major/minor/patch/hotfix). Auto-inits, idempotent. `--pr <id>` prerelease, `--orm` optional release mode, `--pull`, `--dry-run`, `--git-push-user/--git-push-token` (env `VMN_GIT_PUSH_*`; ephemeral HTTPS push URL only). Without `-r`: only mid-prerelease or with `conventional_commits`.
- `vmn release <name>`: promote prerelease to final (`-v`, `--stamp`). Pushes only its tag.
- `vmn show <name>`: version info (`--verbose`, `--raw`, `--base`, `--type`, `-u`, `--dev`, `--conf`, `--from-file`, `--ignore-dirty`, `-t`).
- `vmn goto -v <version> <name>`: checkout repo + deps at a version; without `-v` returns to a branch tip via `ensure_on_branch()` (`backends/branch_checkout.py`, resolver in `backends/branch_resolver.py`). Building a backend never switches branches; commands that commit declare `commits` in their `CommandSpec` (`cli/constants.py`, `cli/plugin_api.py`). `tests/test_git_process_budget.py` caps git processes for detached stamp/goto. Dev-version goto restores through `version_stamp.snapshot.restore.restore_record`.
- `vmn gen -t <template> -o <output> <name>`, `vmn add -v <version> --bm <metadata> <name>`.
- `vmn snapshot [create|list|show|note|delete|restore|export|diff] <name>`: save/restore uncommitted work as a dev verstr (`cli/snapshot_cmd.py`, `version_stamp/snapshot/`). See docs/snapshots.md.
- `vmn config <name>` (TUI; `--vim`, `--global`, `--branch`), `vmn config gen <name>` (non-interactive, never overwrites).
- `vmn worktrees create|list|remove|freeze|pull` (alias `vmn wt`): islands — see below.
- `vmn skill [--install --target claude|cursor|agents]`, `vmn --completion[-install|-uninstall]`.

### Islands (worktrees)

- Layout mirrors the source relative to the common parent of app + deps; manifest in `island.json`.
- Each repo gets private branch `island/{name}/{source}` tracking the `vmn-readonly` remote (unusable push URL). `stamp`/`release`/`add`/`init-app` are refused on `island/` branches.
- vmn never borrows another branch's upstream: `git push -u origin <branch>` before `vmn stamp`.
- Islands are for app + deps work next to `goto`; parallel agent worktrees use plain `git worktree`.

## vmn-exp

`vmn-exp` (experiment tracking, SDK, model registry, sweeps, web UI/server) is documented in `docs/vmn-exp/` — read the relevant doc before changing a feature, and `docs/plans/<NN>-*.md` for the design behind a plan item. Architecture overview: `docs/vmn-exp/architecture.md`.

| Topic | Doc |
|---|---|
| CLI reference, status/alerts, nesting, storage + plugin contract, offline/push, streams, env vars | `experiments.md` |
| Python SDK (`start_run`, logging, autolog, readers, query language) | `sdk.md` |
| `vmn-exp ui`, boards, outer runs, pivots, baselines | `ui.md` |
| HTTP API | `ui-api.md` |
| Central server, settings, journal, auth | `server.md`, `byo-bucket.md` |
| Model/dataset registry, sweeps, reports | `models.md`, `sweeps.md`, `reports.md` |

Invariants worth knowing without opening a doc:
- Packages: `vmn_exp/sdk` depends only on `vmn_exp.core|storage|registry|_base` and `version_stamp.store`; the SDK subpackages reach vmn only through `version_stamp.store` (git-free), never the rest of `version_stamp`, nor `vmn_exp.snapshot`/`ui`/`cli`; vmn-exp reaches `version_stamp` through `version_stamp.api` and `version_stamp.store`; git-mode creation (`vmn_exp.gitmode`) is imported lazily.
- Status is derived, never stored (`created`/`running`/`stuck`/`succeeded`/`failed`); `stuck` = stale heartbeat *and* stale store write time past `max(3 * interval, 60s)`.
- Read-only actions never take the repo lock; `vmn-exp run` and the SDK hold it only for create/auto-init.
- Run verstrs are claimed atomically (`create_exclusive`); local writes are temp + rename; only a stream's owner appends/ships/compacts it, and the owner is the record copy (every process of one local copy ships all its streams), not a process; each stream still has one appending process (an adopted run writes its own `<writer>-sdk~<owner>` stream). The one exception is `vmn-exp buffers ship`: it ships a log buffer's streams after taking that buffer's owner lock, which it can only when the owning process is gone or has given the buffer up. A live owner's buffer is never shipped from outside.
- Store layout v2 (`store.yml`, `layout: 2`); v1 stores are refused with a migrate hint. Per-host state (index cache, push ledger) lives outside the store (`storage/host_dirs.py`).
- Every vmn SQLite file goes through `core/sqlite_conn.py`.
- The UI reads lock-free index snapshots kept fresh by a background refresher; never add per-request store listing.

## Environment Variables

Core: `VMN_WORKING_DIR`, `VMN_LOCK_FILE_PATH` (user override only; vmn never injects it into a child), `GITHUB_TOKEN`/`GH_TOKEN`, `VMN_GIT_PUSH_USER`/`VMN_GIT_PUSH_TOKEN`, `VMN_SNAPSHOT_MAX_FILE_MB`/`VMN_SNAPSHOT_MAX_TOTAL_MB`, `VMN_STORE`/`VMN_STORE_BUCKET`/`VMN_STORE_PREFIX`/`VMN_STORE_ENDPOINT_URL` (snapshot store; each read before its `VMN_EXPERIMENT_*` twin; conf `store:`, legacy `experiment.storage` moved on stamp).
vmn-exp (`VMN_EXP_*`, `VMN_EXPERIMENT_*`, `VMN_MODE`, `VMN_CAPTURE_ENV`, `VMN_SYSTEM_METRICS`, `VMN_UI_TOKEN`, …): see docs/vmn-exp/experiments.md. `VMN_EXPERIMENT_ID` set in the environment auto-parents any new run, except the first plain `start_run()` in the direct child of `vmn-exp run`, `vmn-exp rerun` or a sweep trial, which records into that run (`--no-adopt` / `VMN_EXP_ADOPT=0` turn it off).

## Docs Layout

Core vmn and vmn-exp are documented separately (vmn-exp will become a separate product): core docs never carry experiment material beyond one link to `docs/vmn-exp/README.md`.

- `README.md`: core vmn only. Skimmable top level with reference material (commands, flags, conf.yml keys, backends, env vars) inside `<details>` blocks; deep guides live in `docs/` and are linked, not inlined. Keep it that way — don't paste long reference back into it.
- `docs/agent-skill.md`: **generated** from `vmn skill`. Regenerate it (don't hand-edit) whenever `packages/vmn/src/version_stamp/cli/skill.py` changes.
- `docs/vmn-exp/agent-skill.md`: **generated** from `vmn-exp skill`. Regenerate it (don't hand-edit) whenever `packages/vmn-exp/src/vmn_exp/cli/skill.py` changes.
- `docs/snapshots.md`: the `vmn snapshot` guide (core vmn; vmn-exp stores in one closing section). `docs/packaging.md`: the three-package split, import rules, and how releases version each package. `docs/agent-methodology.md`: optional dev rules for AI agents.
- `docs/vmn-vs-*.md`, `docs/migrating-from-*.md`: comparison/migration guides for core vmn; they link to README anchors instead of repeating setup.
- `docs/vmn-exp/`: all vmn-exp docs, indexed by `docs/vmn-exp/README.md`. One canonical home per topic; other docs summarize and link:
  - `client-guide.md`: task walkthrough (store choice, submit/sweep, Kubernetes git-free recipe, in-job SDK, watch, compare, restore/goto/rerun/export, resume/rewind/fork, models, prune).
  - `experiments.md`: `vmn-exp` CLI reference, status/alerts, nesting, storage + plugin contract, offline + `push`, env vars.
  - `sdk.md`: the `vmn_exp.sdk` Python SDK (`start_run`, logging, autolog, readers, query language, integrations).
  - `ui.md`: `vmn-exp ui` deployment and the dashboard. `ui-api.md`: the HTTP API. `models.md`: model/dataset registry. `sweeps.md`: sweeps.
  - `server.md`: `vmn-exp ui` as a central server (`server.yml`, SQLite cache, change journal, resync/rebuild, OIDC/API tokens/roles). `byo-bucket.md`: store areas, the server's permission sets, journal lifecycle rule. `reports.md`: reports, panels, publish/export, comments.
  - `upgrading.md`: patch-only release rules (no deprecation period: old forms go at once), and the Behaviour changes / Formats tables. A behaviour change, removals included, adds its row; a format version bump adds a Formats row (`packages/vmn-exp/tests/test_upgrading_md.py` ratchets it).
  - `notebooks.md`: the SDK in Jupyter (one run across cells, re-run cells, kernel restarts, the snapshot); its numbered cells are run by `packages/vmn-exp/tests/test_docs_notebook_cells.py`.
  - `ai-fleet-tracking.md`: for AI agents — which SDK/CLI call moves each UI fleet count (the parent group header). `vmn-vs-mlflow.md`, `migrating-from-mlflow.md`, `vmn-vs-wandb.md` (W&B comparison and API mapping).
