import sys
sys.path.insert(0, '/app')

from ledger.types import Interval, UsageEvent, Refund
from ledger.merger import merge_intervals
from ledger.billing import compute_daily_invoices


def test_basic_overlap():
    res = merge_intervals([Interval(10, 30), Interval(20, 40)])
    assert res == [Interval(10, 40)]


def test_basic_invoice():
    res = compute_daily_invoices([UsageEvent('a1', 100, 250)], [Refund('a1', 0, 50)])
    assert res == {('a1', 0): 100}
