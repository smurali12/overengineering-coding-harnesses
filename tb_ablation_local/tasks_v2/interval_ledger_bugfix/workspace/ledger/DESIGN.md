# Interval Ledger Design

1. **Interval Merging (`merger.py`)**:
   - Input intervals may arrive unsorted (late events).
   - Filter out invalid intervals where `end <= start`.
   - Sort intervals by `(start, end)` and merge any overlapping OR touching intervals (`next.start <= cur.end`).
2. **UTC Day Splitting (`billing.py`)**:
   - `split_by_day(interval)` splits `[start, end)` across UTC day boundaries (`day * 86400`).
   - Return `list[tuple[int, int]]` of `(day_index, seconds_in_that_day)`.
   - Must not emit zero-second entries (e.g. if `end` lands exactly on `86400 * k`).
3. **Daily Invoicing (`billing.py`)**:
   - `compute_daily_invoices(events, refunds)` merges intervals per `account_id`, splits by UTC day, sums seconds per `(account_id, day)`, subtracts matching refunds for that `(account_id, day)`, and clamps each `(account_id, day)` net seconds to `>= 0` (never negative).
   - Return `dict[tuple[str, int], int]` mapping `(account_id, day)` to net billable seconds (include entries with 0 if the account had usage or refunds on that day).
