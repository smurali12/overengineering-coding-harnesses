from collections import defaultdict
from .merger import merge_intervals
from .types import Interval, Refund, UsageEvent

DAY_SEC = 86400


def split_by_day(iv: Interval) -> list[tuple[int, int]]:
    if iv.end <= iv.start:
        return []
    # BUG 3: ignores midnight boundaries and assumes single day
    return [(iv.start // DAY_SEC, iv.end - iv.start)]


def compute_daily_invoices(
    events: list[UsageEvent], refunds: list[Refund]
) -> dict[tuple[str, int], int]:
    by_acct: dict[str, list[Interval]] = defaultdict(list)
    for ev in events:
        by_acct[ev.account_id].append(Interval(ev.start, ev.end))

    totals: dict[tuple[str, int], int] = defaultdict(int)
    for acct, ivs in by_acct.items():
        for m in merge_intervals(ivs):
            for day, secs in split_by_day(m):
                totals[(acct, day)] += secs

    for rf in refunds:
        totals[(rf.account_id, rf.day)] -= rf.seconds
    # BUG 4: fails to clamp negative totals to 0
    return dict(totals)
