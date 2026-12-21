# Sliding-Window Rate Limiter Specification

Fix `/app/limiter.py` so `SlidingWindowLimiter(max_requests: int, window_sec: float)` passes all rules:

1. **Per-client isolation**: `allow(client_id: str, now: float) -> bool` must track request history independently per `client_id`.
2. **Exact sliding window**: A request at timestamp `now` sees prior accepted requests with `ts > now - window_sec`. Any request with `ts <= now - window_sec` has expired and must be evicted.
3. **No rejection penalty**: If the client already has `>= max_requests` active requests in the window, `allow()` returns `False` and MUST NOT record the rejected timestamp in the window.
4. **Remaining quota helper**: `remaining(client_id: str, now: float) -> int` evicts expired timestamps using the same rule and returns `max(0, max_requests - len(active))`.
