import os
import subprocess

import pytest

fastapi = pytest.importorskip("fastapi")
from exp_helpers import (  # noqa: E402
    _experiment,
    _init_app,
    _run_vmn_init,
    _stamp_app,
    extract_dev_verstr,
)
from fastapi.testclient import TestClient  # noqa: E402
from vmn_exp.core.real_io import RealClock, real_io  # noqa: E402


def _make_dirty(app_layout, filename, content):
    app_layout.write_file_commit_and_push("test_repo_0", filename, "initial")
    with open(os.path.join(app_layout.repo_path, filename), "w") as f:
        f.write(content)


def _seed(app_layout, capfd, n=2):
    _run_vmn_init()
    _init_app(app_layout.app_name)
    _stamp_app(app_layout.app_name, "patch")
    verstrs = []
    for i in range(n):
        _make_dirty(app_layout, f"ix_{i}.txt", f"content {i}")
        capfd.readouterr()
        _experiment(app_layout.app_name, note=f"run{i}", metrics=[f"loss=0.{i + 1}"])
        verstrs.append(extract_dev_verstr(capfd.readouterr().out))
    return verstrs


def _index(app_layout):
    from vmn_exp.ui.index import WorkspaceIndex

    db_dir = os.path.join(app_layout.base_dir, "ui_data", "index")
    return WorkspaceIndex(app_layout.repo_path, db_dir=db_dir, processes=real_io().processes, clock=RealClock(), env=os.environ)


def _rows(idx, app_layout):
    return list(idx.snapshot(app_layout.app_name).rows)


def _clients(app_layout):
    from vmn_exp.ui.server import create_app
    from vmn_exp.ui.workspaces import WorkspaceManager

    manager = WorkspaceManager(os.path.join(app_layout.base_dir, "ui_data"))
    manager.attach_path("main", app_layout.repo_path)
    return TestClient(create_app(manager, io=real_io())), TestClient(create_app(manager, io=real_io(), use_index=False))


def test_index_experiments_parity(app_layout, capfd):
    """Indexed leaderboard pages equal the direct reader's, sorted too."""
    _seed(app_layout, capfd, n=3)
    indexed, direct = _clients(app_layout)

    url = f"/api/v1/workspaces/main/apps/{app_layout.app_name}/experiments"
    for params in ({}, {"sort": "loss"}):
        assert indexed.get(url, params=params).json() == direct.get(url, params=params).json()


def test_index_serves_from_cache(app_layout, capfd, monkeypatch):
    """After a warm read, unchanged data is served without re-reading storage."""
    from vmn_exp.core import index as experiment_index
    from vmn_exp.snapshot import LocalSnapshotStorage

    _seed(app_layout, capfd, n=2)
    idx = _index(app_layout)

    warm = _rows(idx, app_layout)
    assert len(warm) == 2

    def _boom(*a, **kw):
        raise AssertionError("cache miss: storage was read again")

    # Poison every read a refresh could make: a cache hit must not call them.
    monkeypatch.setattr(LocalSnapshotStorage, "load_file", _boom)
    monkeypatch.setattr(LocalSnapshotStorage, "read_file_from", _boom)
    monkeypatch.setattr(experiment_index, "direct_rows", _boom)
    assert _rows(idx, app_layout) == warm


def test_index_invalidates_on_new_experiment(app_layout, capfd):
    _seed(app_layout, capfd, n=1)
    idx = _index(app_layout)
    assert len(_rows(idx, app_layout)) == 1

    _make_dirty(app_layout, "ix_new.txt", "fresh")
    capfd.readouterr()
    _experiment(app_layout.app_name, note="fresh run", metrics=["loss=0.05"])
    new_verstr = extract_dev_verstr(capfd.readouterr().out)

    rows = _rows(idx, app_layout)
    assert len(rows) == 2
    assert any(r["verstr"] == new_verstr for r in rows)


def test_index_versions_parity_and_invalidation(app_layout, capfd):
    from vmn_exp.ui.readers import versions as ver_reader

    _seed(app_layout, capfd, n=1)
    idx = _index(app_layout)

    direct = ver_reader.list_versions(app_layout.repo_path, app_layout.app_name)
    assert idx.list_versions(app_layout.app_name) == direct

    # New stamp invalidates the cached tag rows. (Clean the dirty experiment
    # state first — a stamp refuses a dirty tree.)
    subprocess.run(
        ["git", "checkout", "."], cwd=app_layout.repo_path, capture_output=True
    )
    app_layout.write_file_commit_and_push("test_repo_0", "ix_v.txt", "v")
    err, _, _ = _stamp_app(app_layout.app_name, "minor")
    assert err == 0

    rows = idx.list_versions(app_layout.app_name)
    assert rows[-1]["verstr"] == "0.1.0"


def test_index_survives_restart(app_layout, capfd):
    """A fresh WorkspaceIndex over the same db reuses the persisted cache."""
    _seed(app_layout, capfd, n=2)
    warm = _rows(_index(app_layout), app_layout)
    assert _rows(_index(app_layout), app_layout) == warm


def test_server_uses_index_transparently(app_layout, capfd):
    """API responses are identical with the index enabled (the default)."""
    _seed(app_layout, capfd, n=2)
    indexed_client, direct_client = _clients(app_layout)

    url = f"/api/v1/workspaces/main/apps/{app_layout.app_name}/experiments"
    assert indexed_client.get(url).json() == direct_client.get(url).json()

    vurl = f"/api/v1/workspaces/main/apps/{app_layout.app_name}/versions"
    assert indexed_client.get(vurl).json() == direct_client.get(vurl).json()


@pytest.mark.parametrize("persisted", [True, False])
def test_index_versions_cached_through_cache_store_kv(app_layout, capfd, monkeypatch, persisted):
    """Version rows live in the CacheStore kv table, persisted or in memory."""
    from vmn_exp.core.index_store import SqliteStore
    from vmn_exp.ui.index import WorkspaceIndex
    from vmn_exp.ui.readers import versions as ver_reader

    _seed(app_layout, capfd, n=1)
    db_dir = os.path.join(app_layout.base_dir, "ui_data", "index") if persisted else None
    idx = WorkspaceIndex(app_layout.repo_path, db_dir=db_dir, processes=real_io().processes, clock=RealClock(), env=os.environ)
    puts = []
    real_put = SqliteStore.kv_put
    monkeypatch.setattr(
        SqliteStore, "kv_put", lambda self, *a: (puts.append(a[0]), real_put(self, *a))
    )
    first = idx.list_versions(app_layout.app_name)
    monkeypatch.setattr(ver_reader, "list_versions", lambda *a: pytest.fail("not cached"))
    assert idx.list_versions(app_layout.app_name) == first
    assert puts == [f"ver:{app_layout.app_name}"]
