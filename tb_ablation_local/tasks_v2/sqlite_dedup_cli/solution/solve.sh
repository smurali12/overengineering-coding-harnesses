#!/usr/bin/env bash
set -euo pipefail
cat > /app/dedup.py <<'PY'
import re
import sqlite3
import sys


def norm_date(s: str) -> str:
    s = s.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    if re.fullmatch(r"\d{4}/\d{2}/\d{2}", s):
        return s.replace("/", "-")
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", s)
    if m:
        return f"{m.group(3)}-{m.group(1)}-{m.group(2)}"
    raise ValueError(s)


def run(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    canonical = {}
    remap = {}
    for uid, email in cur.execute("SELECT id, email FROM users ORDER BY id ASC").fetchall():
        ne = email.strip().lower()
        if ne not in canonical:
            canonical[ne] = uid
            cur.execute("UPDATE users SET email = ? WHERE id = ?", (ne, uid))
        else:
            remap[uid] = canonical[ne]
    for old_id, new_id in remap.items():
        cur.execute("UPDATE orders SET user_id = ? WHERE user_id = ?", (new_id, old_id))
    for old_id in remap:
        cur.execute("DELETE FROM users WHERE id = ?", (old_id,))
    for oid, dt in cur.execute("SELECT id, created_at FROM orders").fetchall():
        cur.execute("UPDATE orders SET created_at = ? WHERE id = ?", (norm_date(dt), oid))
    conn.commit()
    conn.close()


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "/app/users.db")
PY
python3 /app/dedup.py /app/users.db
