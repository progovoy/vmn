# Packaging

Status: **implemented.** This replaced the single `setup.py` and its
`VMN_DIST=exp` switch. Where the implementation differs from the original
design, the section says so under "Differs from the design".

## Installing

| You want | Install | Commands you get |
|---|---|---|
| Versioning only | `pipx install vmn` (or `pip install vmn`) | `vmn` |
| Experiment tracking, the model registry, the dashboard | `pip install "vmn-exp[ui]"` (drop `[ui]` without the dashboard) | `vmn-exp`, and `vmn goto` for dev versions |
| Recording metrics from a training job or container | `pip install vmn-exp-sdk` (`[s3]` for a bucket, `pynvml` for GPU `sys_*`) | none; `from vmn_exp.sdk import start_run` |

`vmn-exp` pulls in `vmn` and `vmn-exp-sdk`, so one install gives you all three.
A job image needs only `vmn-exp-sdk` (which pulls in `vmn` for its git-free
store layer, without loading git): it records runs git-free, with
`VMN_SNAPSHOT_METADATA` (from `vmn-exp export`) and `VMN_EXPERIMENT_DIR` and/or
`VMN_STORE` (the legacy `VMN_EXPERIMENT_STORE`/`VMN_EXPERIMENT_BUCKET` still
work).

Upgrading from vmn 0.10.x or earlier, where `vmn exp`, `vmn model` and `vmn ui`
were part of `vmn`: install `vmn-exp` and use `vmn-exp …` instead (for example
`vmn-exp run my_app -- python train.py`, `vmn-exp model list`, `vmn-exp ui`).
Experiment records on disk and in S3 are unchanged.

From a checkout (development): see "Repository layout" below, or run `uv sync`.

## Goals

- Three independent installs from one repo:
  - `vmn`: stamping only.
  - `vmn-exp`: the experiment platform (CLI, UI, capture).
  - `vmn-exp-sdk`: the metrics writer for jobs.
- No file is shipped by more than one distribution.
- `vmn-exp` can later move to its own repository and build on `vmn` as a normal
  dependency, with no code changes.

## Problems with the current setup

1. Both wheels ship `version_stamp`, so installing `vmn` and the slim
   `vmn-exp` overwrites files, and uninstalling either breaks the other.
2. One `setup.py` builds two products, switched by an environment variable, and
   the package lists are written out twice.
3. Runtime dependencies are read from `tests/requirements.txt`.
4. The slim wheel includes `version_stamp.cli` and `vmn_exp.cli` only because of
   incidental module-level imports.
5. Releases rewrite `version.py` with `gen_ver.py`, then revert it. The build uses
   the deprecated `setup.py bdist_wheel`, and there is no `pyproject.toml`.
6. Loose extras: an empty `exp` extra, and extras that only pin framework versions.

## Distributions

| Install | Import packages | Commands | Depends on |
|---|---|---|---|
| `vmn` | `version_stamp` | `vmn` | GitPython, PyYAML, Jinja2, git-cliff, …; extra `s3` (boto3, for `vmn snapshot --store s3://`) |
| `vmn-exp` | `vmn_exp.cli`, `.ui`, `.snapshot`, `.importers`, `.gitmode`, `.reports` | `vmn-exp` | `vmn<1`, `vmn-exp-sdk==<same version>`; extras `ui`, `s3`, `gcs`, `azure`, `mlflow`, `postgres`, `parquet` |
| `vmn-exp-sdk` | `vmn_exp.sdk`, `.storage`, `.core`, `.registry`, `.integrations`, `._base` | none | PyYAML, filelock, psutil, `vmn>0.11.2,<1` (for `version_stamp.store`); extras `s3` (boto3, the same package `vmn[s3]` adds), `gcs`, `azure`, `pandas` |

`vmn_exp` is a PEP 420 namespace package: it has no `__init__.py`, and each
subpackage belongs to exactly one distribution.

### vmn

- Knows nothing about experiments: the `exp`/`experiment`, `model` and `ui`
  commands are gone, and no module names `vmn_exp`.
- **`vmn goto <dev-version>`** is provided by `vmn-exp` through the
  `vmn.plugins` entry point group (`dev_version`), which registers the loader
  that restores a recorded dev version. `vmn` loads whatever that group lists.

  *Differs from the design,* which kept dev-version records inside `vmn`. Their
  storage and record format live in `vmn_exp` (the SDK needs them), so `vmn`
  alone cannot restore one; installing `vmn-exp` adds it. The plugin hook
  replaced the hardcoded `BUILTIN_PLUGINS` list rather than being removed.
- **`vmn snapshot`** is built in (`version_stamp.snapshot`): it records and
  restores working state with `vmn` alone, in the repo-local stores or in an
  `s3://` (`pip install 'vmn[s3]'`) or `file://` store named by `--store`,
  `VMN_STORE*` (then the legacy `VMN_EXPERIMENT_*`) or conf `store:` (then the
  legacy `experiment.storage`, which `vmn stamp` moves to `store:`). `vmn-exp`
  registers a snapshot store opener
  (`plugin_api.register_snapshot_store_opener`) that takes over when it is
  installed and adds its other backends (`gs://`, `az://`). See [snapshots.md](snapshots.md).
- `version_stamp.api` becomes vmn's public, versioned contract:
  - documented;
  - covered by contract tests;
  - names are deprecated before they are removed.
- `import version_stamp.api` loads no `git` module (its names resolve lazily),
  so no change to the GitPython imports was needed.
- `version_stamp.store` is a second public contract, the one the SDK uses: the
  git-free store layer, with the same rules as `version_stamp.api`. Modules:
  `names` (record file names, metadata patches), `areas`, `uri`, `code` (code
  objects), `per_process` (locks), `s3_errors`, `s3_client`, `s3_base` (key
  helpers, object primitives), `s3_records` (record writes), `s3_reads`,
  `s3_store`, `marker` (`store.yml`), `config` (which store: flags >
  `VMN_STORE*` > `VMN_EXPERIMENT_*` > conf `store:` > `experiment.storage`)
  and `open`. It imports only the stdlib, `yaml`,
  `version_stamp.core.{utils,constants}` and itself; boto3 only lazily, from
  the `vmn[s3]` extra.

### vmn-exp

- The full experiment platform: the `vmn-exp` command (experiment actions
  directly — `vmn-exp run app -- cmd` — plus `model` and `ui`),
  the dashboard, and the MLflow importer.
- `vmn-exp skill` prints/installs the experiment skill block for AI agents
  (`vmn skill` is core-only and points at it); it reuses vmn's install
  machinery through `version_stamp.api.run_skill` with its own name and markers.
- `vmn_exp.gitmode` holds the git-dependent parts of the SDK: cold start
  (`_init_app`, `handle_init`) and snapshot capture. `start_run()` loads it only
  when needed.
- Its subpackages reach `version_stamp` only through `version_stamp.api`; the
  store layer (`version_stamp.store`) comes in through the SDK.
- Command-line code lives here, not in the SDK: the `vmn-exp model` handlers
  and parser (`cli/model_cmd.py`, `cli/model_parser.py`, store flags in
  `cli/storage_flags.py`), the engine of `vmn-exp push` and `vmn-exp buffers
  ship` (`cli/pushing/`) and `vmn_exp.reports`. The registry functions and
  storage they call stay in the SDK.

### vmn-exp-sdk

- Meant for job images: `start_run()` in git-free mode, using
  `VMN_EXPERIMENT_DIR` or a bucket, plus `VMN_SNAPSHOT_METADATA` or resuming a
  run id. Covers logging metrics, params and artifacts, autolog, the framework
  integrations, the reader API and the model registry.
- If `start_run()` would need git (a cold start or a snapshot capture), it fails
  with "install vmn-exp for git mode".
- `vmn_exp._base` holds the few helpers the SDK used to take from
  `version_stamp` (logger, `now_iso`, path validation, `yaml_safe_load`,
  `sha256_file`, `resolve_root_path`, the repo lock); packages/vmn-exp/tests/test_exp_base.py
  keeps each copy behaving like the original. They were copied, not shared, when the SDK had no dependency on
  `vmn`; it now depends on vmn for `version_stamp.store` only, and the copies
  stay until they are folded into it (plan 45 P6). `parse_record_metadata` moves here, since the record format belongs to
  experiments.

## Import rules (enforced by tests)

1. `version_stamp.*` never imports `vmn_exp` (packages/vmn-exp/tests/test_packaging_split.py).
2. `vmn-exp-sdk` subpackages import `version_stamp` only through
   `version_stamp.store`, and none of the `vmn-exp` subpackages except a lazy
   `vmn_exp.gitmode` import (same file). `version_stamp.store` imports nothing
   from vmn outside `version_stamp.core.{utils,constants}` (same file).
3. `vmn-exp` subpackages import `version_stamp` only through `version_stamp.api`
   (same file).
4. No path appears in two built wheels, and the SDK and vmn wheels alone record
   a run without `vmn_exp.cli` installed, loading no `git` and nothing of
   `version_stamp` beyond `.store`, `.core` and `.version`
   (packages/vmn-exp/tests/test_installation.py; packages/vmn-exp/tests/test_exp_import_boundary.py
   checks the checkout).

## Repository layout

One uv workspace:

```
pyproject.toml   workspace root (uv workspace, mypy config); not a package
packages/
  vmn/          pyproject.toml  src/version_stamp/
  vmn-exp-sdk/  pyproject.toml  src/vmn_exp/{sdk,storage,core,registry,integrations,_base}
  vmn-exp/      pyproject.toml  src/vmn_exp/{cli,ui,snapshot,importers,gitmode,reports}  webui/
  vmn-exp/tests/  the vmn-exp suite (all three packages)
tests/           the core vmn suite (vmn alone)
```

- For development, `uv sync` (or `pip install -e` of each package) installs all
  three editable. Each suite's conftest.py puts its `src/` folders first on
  `sys.path` (tests/: vmn's only, with `vmn_exp` made unimportable;
  packages/vmn-exp/tests/: all three), and `helpers._SRC_PATH` /
  `exp_helpers._SRC_PATH` are the matching `PYTHONPATH` for subprocesses, so a
  worktree tests its own tree.
- `uv build --all-packages` builds the three wheels. The web UI bundle
  (`vmn_exp/ui/static/`, `export_bundle/`) is git-ignored build output that
  `uv build` packages as found on disk: run `make _build_ui` first.
- `setup.py`, `VMN_DIST`, `gen_ver.py` and `MANIFEST.in` are deleted.
- Runtime dependencies live in each `pyproject.toml`; `tests/requirements.txt`
  and `tests/constraints.txt` are dev-only pins.
- The tests are split in two suites: `tests/` (core vmn, run with
  `tests/run_pytest.sh`) and `packages/vmn-exp/tests/` (vmn-exp and vmn-exp-sdk,
  run with `packages/vmn-exp/tests/run_pytest.sh`); the exp suite reuses the
  core fixtures (`tests/vmn_fixtures.py`) and helpers.

Moving `vmn-exp` to its own repository later: run `git filter-repo` on
`packages/vmn-exp*`, then change its `vmn` dependency from the workspace copy to
the PyPI release.

## Versioning and release

- Two vmn apps: `vmn` (for the `vmn` distribution) and `vmn_exp` (a shared
  version for `vmn-exp` and `vmn-exp-sdk`, which pin each other exactly; see
  [Compatibility](#compatibility) for what holds across machines).
- Each app's `version_backends` (`generic_selectors` in
  `.vmn/vmn/conf.yml` and `.vmn/vmn_exp/conf.yml`) writes the new version into
  `project.version`, into `version_stamp/version.py` (vmn), and into vmn-exp's
  `vmn-exp-sdk==` pin, as part of `vmn stamp`. That replaces `gen_ver.py` and
  the checkout revert. packages/vmn-exp/tests/test_workspace.py checks the selectors against the
  real files and through a real `vmn stamp`.
- `vmn --version` from a source checkout prints the stamped version with a
  `+dev` local label (`version_stamp/core/dev_build.py`); an installed wheel
  prints it plain.
- `./release_exp.sh` releases vmn-exp and vmn-exp-sdk with a patch bump (a minor
  bump the very first time, past the 0.0.1 placeholders). It refuses a dirty
  tree. The release is always a patch, so behaviour changes, removals and
  format changes are announced in
  [vmn-exp/upgrading.md](vmn-exp/upgrading.md), not by the version number.
  After the upload it runs `make _changelog NAME=vmn_exp`, which rebuilds
  [packages/vmn-exp/CHANGELOG.md](../packages/vmn-exp/CHANGELOG.md) with
  git-cliff (`packages/vmn-exp/cliff.toml`) from the `vmn_exp_` tags, scoped to
  the two exp packages, then commits it as `docs(exp): changelog` and pushes.
  The file is never edited by hand; a rerun is a no-op and repairs a failed
  push. So a release tag holds the changelog up to the previous release.
  vmn is released on its own (`vmn stamp vmn`, `make _build`, `make upload`).
- `make upload` sends each file to its project's `~/.pypirc` section
  (`[pypi]` for vmn, `[vmn-exp]`, `[vmn-exp-sdk]`), so per-project tokens
  work; a missing section falls back to `[pypi]`, for one account-wide token.
  `--skip-existing` makes a rerun safe.
- `make patch` releases vmn; `make patch NAME=vmn_exp` releases vmn-exp and
  vmn-exp-sdk; `NAME=both` releases vmn, then vmn-exp and vmn-exp-sdk. `_build` runs `uv build` for the matching packages (and builds
  the web UI for vmn_exp) at the version `vmn show <app>` reports for HEAD
  (`build_dist.sh` writes it into the files for the build only), so a
  `vmn release` (a final tag on the rc commit) builds the release; a HEAD that
  is not a stamped version, or a dirty tree, is refused. In `ci/pipeline.py` the `app` param (`vmn` or
  `vmn_exp`) picks which.

### PyPI

State checked on 2026-11-11:

- `vmn` is on PyPI up to 0.11.2 (`requires-python >=3.8`); 0.10.1 is the last
  release before the split, and every release from 0.10.2 on leaves `vmn exp`
  to vmn-exp.
- `vmn-exp` and `vmn-exp-sdk` are released together at one version, from
  0.1.0 up to 0.1.37 (a few patch numbers were never uploaded). Releases up to
  0.1.37 declare `requires-python >=3.8`; later ones `>=3.10`, so pip on 3.8
  or 3.9 stops at 0.1.37 ([vmn-exp/upgrading.md](vmn-exp/upgrading.md)).
  Both projects were first claimed by an empty `0.0.1` placeholder
  (2026-09-28), which is why the first real release was 0.1.0.
- Release vmn first whenever the exp packages need something new from it:
  vmn-exp-sdk requires `vmn>0.11.2,<1` (0.11.2 is the last vmn without
  `version_stamp.store`), so vmn 0.11.3 or later must be on PyPI before the
  vmn_exp release that adds the pin. Between releases the workspace vmn carries
  a `.devN` version above the pin, so editable installs satisfy it.
- A project is created by its first upload, which needs an account-wide token.
  After that, switch to per-project tokens.

## Compatibility

**In one environment**, vmn-exp and vmn-exp-sdk are always the same version:
vmn-exp pins `vmn-exp-sdk==` its own version, and the pin stays exact. vmn-exp
imports many of the SDK distribution's modules (`vmn_exp.core`, `storage`,
`sdk`, `registry`, `_base`), some by private name, and both share the
`vmn_exp` namespace, so a mismatched pair can fail at import. The pin binds
only an environment where vmn-exp is installed: a job image with the SDK
alone is free to stay on an older release.

**Across machines** the contract is the store, versioned by its store layout
(`store.yml`) and each record's record format (`format_version` in
`metadata.yml`). Today that is store layout 2 and record format 2. The
promise: a server or CLI reads the records written by any older SDK of the
same store layout and record format. A record of a newer format is skipped
with a warning to upgrade vmn-exp; a store of an unknown layout is refused.
So upgrade the server and CLI first, and job images at leisure. Nothing is
promised the other way round beyond this: a log entry of a type the reader
does not know adds nothing of its own to the run (only the `params` a `create`
or `params` entry carries are folded).

Each record format the reader accepts keeps one golden record, frozen as the
SDK that wrote it laid it out, under `packages/vmn-exp/tests/golden/` and
checked by `packages/vmn-exp/tests/test_record_compat.py`; a format bump adds
the next one and keeps the older ones green. Format changes follow the rules
in [vmn-exp/upgrading.md](vmn-exp/upgrading.md#rules).

## Migration

Done in six steps, each test-first: the import-rule tests; `vmn_exp._base`;
`vmn_exp.gitmode`; the `vmn-exp` command; the workspace layout; release
versioning through `version_backends`.
