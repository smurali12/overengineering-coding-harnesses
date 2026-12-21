# JSONL Event Statistics Specification

Analyze `/app/events.jsonl` and write `/app/report.json`.

## Rules
1. Exclude any line where `bot` is `true` OR `status == 0`.
2. Deduplicate remaining events by `event_id`, keeping ONLY the **last** occurrence in file order.
3. Compute `total_events` (total deduplicated non-excluded events) and `excluded_lines` (number of excluded lines).
4. Under `endpoints`, for each endpoint (`/api/login`, `/api/pay`, `/api/profile`, `/api/search`), compute:
   - `count`: integer count of deduplicated events
   - `error_count`: count with `status >= 500` (4xx is NOT an error)
   - `error_rate`: `round(error_count / count, 4)`
   - `p95_ms`: nearest-rank 95th percentile of `ms`: `sorted_ms[math.ceil(0.95 * N) - 1]`
5. Output JSON schema:
```json
{
  "total_events": 0,
  "excluded_lines": 0,
  "endpoints": {
    "/api/login": {"count": 0, "error_count": 0, "error_rate": 0.0, "p95_ms": 0}
  }
}
```
