import sqlite3
import time

import pytest

from executor import execute, same_multiset, same_ordered, same_set


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "t.sqlite"
    c = sqlite3.connect(p)
    c.executescript("""
        CREATE TABLE t (id INTEGER PRIMARY KEY, x REAL, s TEXT);
        INSERT INTO t VALUES (1, 0.1, 'a'), (2, 0.2, 'b'), (3, NULL, 'a');
    """)
    c.commit()
    c.close()
    return p


def test_select(db):
    r = execute(db, "SELECT id FROM t ORDER BY id")
    assert r.ok and r.rows == [(1,), (2,), (3,)]


def test_error_is_not_ok(db):
    r = execute(db, "SELECT nope FROM t")
    assert not r.ok and r.error


def test_empty_sql(db):
    assert not execute(db, "  ").ok


@pytest.mark.parametrize("sql", [
    "INSERT INTO t VALUES (9, 1.0, 'z')",
    "UPDATE t SET s = 'q'",
    "DELETE FROM t",
    "DROP TABLE t",
    "CREATE TABLE u (a)",
])
def test_read_only(db, sql):
    before = execute(db, "SELECT * FROM t").rows
    r = execute(db, sql)
    assert not r.ok
    assert execute(db, "SELECT * FROM t").rows == before
    assert execute(db, "SELECT count(*) FROM sqlite_master").rows == [(1,)]


def test_timeout(db):
    sql = ("WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c) "
           "SELECT count(*) FROM c")
    t0 = time.perf_counter()
    r = execute(db, sql, timeout_s=1.0)
    dt = time.perf_counter() - t0
    assert not r.ok and r.timed_out
    assert dt < 5


def test_float_normalisation():
    assert same_set([(0.1 + 0.2,)], [(0.3,)])
    assert same_set([(1.0,)], [(1,)])
    assert not same_set([(0.3,)], [(0.31,)])


def test_set_vs_multiset_vs_order():
    a, b = [(1,), (1,), (2,)], [(2,), (1,)]
    assert same_set(a, b)
    assert not same_multiset(a, b)
    assert same_multiset([(1,), (2,)], [(2,), (1,)])
    assert not same_ordered([(1,), (2,)], [(2,), (1,)])
