#!/usr/bin/env bash
set -euo pipefail
cat > /app/ledger/merger.py <<'PY'
from .types import Interval


def merge_intervals(intervals: list[Interval]) -> list[Interval]:
    valid = sorted((iv for iv in intervals if iv.end > iv.start), key=lambda x: (x.start, x.end))
    if not valid:
        return []
    merged = [valid[0]]
    for iv in valid[1:]:
        last = merged[-1]
        if iv.start <= last.end:
            merged[-1] = Interval(last.start, max(last.end, iv.end))
        else:
            merged.append(iv)
    return merged
PY

cat > /app/ledger/billing.py <<'PY'
from collections import defaultdict
from .merger import merge_intervals
from .types import Interval, Refund, UsageEvent

DAY_SEC = 86400


def split_by_day(iv: Interval) -> list[tuple[int, int]]:
    if iv.end <= iv.start:
        return []
    out = []
    cur = iv.start
    while cur < iv.end:
        day = cur // DAY_SEC
        next_mid = (day + 1) * DAY_SEC
        seg_end = min(iv.end, next_mid)
        if seg_end > cur:
            out.append((day, seg_end - cur))
        cur = seg_end
    return out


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

    return {k: max(0, v) for k, v in totals.items()}
PY
