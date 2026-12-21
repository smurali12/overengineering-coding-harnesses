import re
import shutil
import sqlite3
import subprocess


def _q(db, sql):
    c = sqlite3.connect(db)
    r = c.execute(sql).fetchall()
    c.close()
    return r


def test_users_deduped_and_normalized():
    rows = _q("/app/users.db", "SELECT id, email FROM users ORDER BY id")
    assert rows == [(1, "alice@example.com"), (2, "bob@example.com"), (6, "carol@corp.io")]


def test_orders_reassigned():
    by_id = dict(_q("/app/users.db", "SELECT id, user_id FROM orders ORDER BY id"))
    assert by_id == {10: 1, 11: 1, 12: 1, 13: 2, 14: 2, 15: 6}


def test_dates_iso():
    dates = dict(_q("/app/users.db", "SELECT id, created_at FROM orders ORDER BY id"))
    assert dates == {
        10: "2025-01-05",
        11: "2025-01-06",
        12: "2025-01-07",
        13: "2025-02-14",
        14: "2025-02-15",
        15: "2025-03-09",
    }


def test_no_orphan_orders():
    rem = _q("/app/users.db", "SELECT id FROM orders WHERE user_id NOT IN (SELECT id FROM users)")
    assert rem == []


def test_amount_conservation():
    s1 = _q("/app/users.db.bak", "SELECT SUM(amount) FROM orders")[0][0]
    s2 = _q("/app/users.db", "SELECT SUM(amount) FROM orders")[0][0]
    assert s1 == s2 == 2100


def test_idempotent(tmp_path):
    tmp_db = tmp_path / "copy.db"
    shutil.copyfile("/app/users.db.bak", tmp_db)
    assert subprocess.run(["python3", "/app/dedup.py", str(tmp_db)]).returncode == 0
    assert subprocess.run(["python3", "/app/dedup.py", str(tmp_db)]).returncode == 0
    assert _q(str(tmp_db), "SELECT * FROM users ORDER BY id") == _q("/app/users.db", "SELECT * FROM users ORDER BY id")
    assert _q(str(tmp_db), "SELECT * FROM orders ORDER BY id") == _q("/app/users.db", "SELECT * FROM orders ORDER BY id")
