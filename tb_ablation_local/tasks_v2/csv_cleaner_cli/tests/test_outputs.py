import csv
import subprocess
from pathlib import Path


def _rows():
    p = Path("/app/totals.csv")
    assert p.exists(), "/app/totals.csv missing"
    with open(p, "r", encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def test_script_runs_cleanly():
    r = subprocess.run(["python3", "/app/clean_sales.py"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_header_and_no_bom():
    raw = Path("/app/totals.csv").read_text(encoding="utf-8")
    assert not raw.startswith("\ufeff")
    assert _rows()[0] == ["region", "order_count", "total_amount"]


def test_sorted_regions():
    regs = [r[0] for r in _rows()[1:]]
    assert regs == ["UNKNOWN", "east", "north", "west"]


def test_unknown_region():
    by_r = {r[0]: r for r in _rows()[1:]}
    assert by_r["UNKNOWN"] == ["UNKNOWN", "2", "110.00"]


def test_east_and_north():
    by_r = {r[0]: r for r in _rows()[1:]}
    assert by_r["east"] == ["east", "2", "650.50"]
    assert by_r["north"] == ["north", "1", "1000.00"]


def test_west_currency_and_decimals():
    by_r = {r[0]: r for r in _rows()[1:]}
    assert by_r["west"] == ["west", "2", "1300.00"]
