import sqlite3
import sys


def run(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    # BUG: only lowercases without stripping, deduping, reassigning orders, or normalizing dates
    cur.execute('UPDATE users SET email = LOWER(email)')
    conn.commit()
    conn.close()


if __name__ == '__main__':
    run(sys.argv[1] if len(sys.argv) > 1 else '/app/users.db')
