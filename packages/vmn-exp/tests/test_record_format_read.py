"""Readers honour a run's record format version: a record written by a newer
format, or one with none (a v1 record: run vmn-exp migrate), is skipped with a
warning."""
import logging

import pytest
from vmn_exp.core import index as experiment_index
from vmn_exp.core.record_format import RECORD_FORMAT_VERSION, record_format_version
from vmn_exp.core.writer import append_to_log, create_log_entry, create_run
from vmn_exp.sdk.reader import get_run, list_runs
from vmn_exp.storage.local import LocalSnapshotStorage
from writer_args import process_suffix, process_writer

FUTURE = RECORD_FORMAT_VERSION + 1


@pytest.fixture
def warnings():
    records = []

    class _Collect(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    handler = _Collect(level=logging.WARNING)
    logger = logging.getLogger("vmn")
    logger.addHandler(handler)
    yield records
    logger.removeHandler(handler)


def _storage(tmp_path):
    return LocalSnapshotStorage(str(tmp_path), area="runs")


def _run(storage, code="0.0.1", **meta_updates):
    verstr = create_run(storage, "app", code, {"timestamp": "2026-01-01T00:00:00Z"}, {}, writer=process_writer(), suffix=process_suffix())
    append_to_log(storage, "app", verstr, create_log_entry("metrics", values={"m": 1}), writer=process_writer())
    if meta_updates:
        assert storage.update_metadata("app", verstr, meta_updates)
    return verstr


def test_a_missing_format_version_is_none():
    assert record_format_version({"verstr": "v"}) is None
    assert record_format_version({"verstr": "v", "format_version": 3}) == 3


def test_storage_stamps_records_written_without_a_format_version(tmp_path):
    storage = _storage(tmp_path)
    storage.save("app", "0.0.1", {"verstr": "0.0.1", "timestamp": "t"}, {})
    assert storage.load_metadata("app", "0.0.1")["format_version"] == RECORD_FORMAT_VERSION


@pytest.mark.parametrize("use_index", [True, False])
def test_list_runs_skips_a_future_format_record_with_a_warning(
    tmp_path, warnings, use_index
):
    storage = _storage(tmp_path)
    current = _run(storage, "0.0.1")
    future = _run(storage, "0.0.2", format_version=FUTURE)

    rows = list_runs("app", storage=storage, use_index=use_index)

    assert [r["verstr"] for r in rows] == [current]
    assert any(future in w and str(FUTURE) in w for w in warnings), warnings


@pytest.mark.parametrize("use_index", [True, False])
def test_list_runs_refuses_a_v1_record_with_the_migrate_hint(
    tmp_path, warnings, use_index
):
    storage = _storage(tmp_path)
    current = _run(storage, "0.0.1")
    legacy = _run(storage, "0.0.2", format_version=None)
    assert storage.load_metadata("app", legacy) is None

    rows = list_runs("app", storage=storage, use_index=use_index)

    assert [r["verstr"] for r in rows] == [current]
    assert any(legacy in w and "vmn-exp migrate" in w for w in warnings), warnings


def test_the_index_snapshot_leaves_a_future_record_out(tmp_path, warnings):
    storage = _storage(tmp_path)
    current = _run(storage, "0.0.1")
    _run(storage, "0.0.2", format_version=FUTURE)

    snapshot = experiment_index.indexed_snapshot(storage, "app", wait=True)

    assert snapshot.row(current) is not None
    assert [r["verstr"] for r in snapshot.rows] == [current]
    assert warnings


def test_get_run_exposes_the_format_version(tmp_path):
    storage = _storage(tmp_path)
    verstr = _run(storage)
    assert get_run("app", verstr, storage=storage)["format_version"] == RECORD_FORMAT_VERSION


def test_get_run_refuses_a_record_without_a_format_version(tmp_path):
    storage = _storage(tmp_path)
    verstr = _run(storage, format_version=None)
    with pytest.raises(ValueError):
        get_run("app", verstr, storage=storage)


def test_get_run_refuses_a_future_format_record(tmp_path):
    storage = _storage(tmp_path)
    verstr = _run(storage, format_version=FUTURE)
    with pytest.raises(ValueError):
        get_run("app", verstr, storage=storage)


def test_the_registry_skips_a_future_format_version_record(tmp_path, warnings):
    from vmn_exp.registry.names import version_record_name
    from vmn_exp.registry.store import (
        ensure_model,
        get_version,
        register_version,
        registry_storage,
    )

    storage = _storage(tmp_path)
    ensure_model(storage, "resnet")
    n = register_version(storage, "resnet", {"app": "app", "verstr": "0.0.1"})
    assert get_version(storage, "resnet", n)["n"] == n

    reg, name = registry_storage(storage), version_record_name(n)
    meta, _ = reg.load("resnet", name)
    reg.save("resnet", name, dict(meta, format_version=FUTURE), {})

    assert get_version(storage, "resnet", n) is None
    assert warnings


@pytest.mark.parametrize("use_index", [True, False])
def test_a_future_record_is_warned_about_once_per_storage(tmp_path, warnings, use_index):
    storage = _storage(tmp_path)
    _run(storage, "0.0.1")
    future = _run(storage, "0.0.2", format_version=FUTURE)

    for _ in range(3):
        list_runs("app", storage=storage, use_index=use_index)
        storage.list_snapshots("app")

    assert len([w for w in warnings if future in w]) == 1, warnings


def test_storage_readers_leave_a_future_record_out(tmp_path):
    storage = _storage(tmp_path)
    current = _run(storage, "0.0.1")
    future = _run(storage, "0.0.2", format_version=FUTURE)

    assert [m["verstr"] for m in storage.list_snapshots("app")] == [current]
    assert storage.load_metadata("app", future) is None
    assert storage.load_metadata("app", current)["verstr"] == current


def test_show_json_exposes_the_format_version(app_layout, capfd):
    import json

    from exp_helpers import _bootstrap, _experiment

    _bootstrap(app_layout)
    assert _experiment(app_layout.app_name) == 0
    capfd.readouterr()
    assert _experiment(app_layout.app_name, action="show", extra_args=["--json"]) == 0
    out = capfd.readouterr().out
    payload = json.loads(out[out.index("{"):])
    assert payload["format_version"] == RECORD_FORMAT_VERSION
