"""The settings the server's Postgres connections are opened with."""
import pytest

conninfo_to_dict = pytest.importorskip("psycopg.conninfo").conninfo_to_dict

from vmn_exp.ui import pg_pool  # noqa: E402

DSN = "postgresql://vmn@db/vmn"


def _options(dsn, **kwargs):
    return conninfo_to_dict(pg_pool.conninfo(dsn, **kwargs)).get("options", "")


def test_request_connections_turn_jit_off():
    assert "-c jit=off" in _options(DSN, request=True)


def test_a_dsn_that_sets_jit_beats_the_default():
    # Postgres keeps the last -c of a setting.
    options = _options(DSN + "?options=-c%20jit%3Don", request=True)
    assert options.index("-c jit=off") < options.index("-c jit=on")


def test_dedicated_connections_keep_the_servers_jit_setting():
    assert "jit" not in _options(DSN)
