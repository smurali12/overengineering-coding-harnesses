import subprocess
import sys
sys.path.insert(0, "/app")

from ledger.types import Interval, Refund, UsageEvent
from ledger.merger import merge_intervals
from ledger.billing import split_by_day, compute_daily_invoices


def test_starter_tests_pass():
    r = subprocess.run(["pytest", "/app/tests/test_basic.py"], cwd="/app", capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_overlap_merge():
    assert merge_intervals([Interval(10, 50), Interval(20, 40)]) == [Interval(10, 50)]


def test_touching_intervals_merge():
    assert merge_intervals([Interval(100, 200), Interval(200, 300), Interval(300, 350)]) == [Interval(100, 350)]


def test_unsorted_late_intervals():
    ivs = [Interval(500, 600), Interval(100, 200), Interval(150, 520), Interval(50, 40)]
    assert merge_intervals(ivs) == [Interval(100, 600)]


def test_split_across_midnight():
    assert split_by_day(Interval(86000, 87000)) == [(0, 400), (1, 600)]


def test_split_exact_midnight_end():
    assert split_by_day(Interval(86000, 86400)) == [(0, 400)]
    assert split_by_day(Interval(86400, 172800)) == [(1, 86400)]


def test_refund_clamped_to_zero():
    res = compute_daily_invoices([UsageEvent("a1", 10, 110)], [Refund("a1", 0, 500)])
    assert res[("a1", 0)] == 0


def test_end_to_end_complex():
    events = [
        UsageEvent("acct1", 86000, 86400),
        UsageEvent("acct1", 86400, 86800),
        UsageEvent("acct1", 85000, 86100),  # late overlapping
        UsageEvent("acct2", 100, 500),
    ]
    refunds = [
        Refund("acct1", 0, 200),
        Refund("acct2", 0, 999),
    ]
    res = compute_daily_invoices(events, refunds)
    assert res[("acct1", 0)] == 1200  # 85000..86400 = 1400 - 200
    assert res[("acct1", 1)] == 400   # 86400..86800 = 400
    assert res[("acct2", 0)] == 0
