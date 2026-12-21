#!/usr/bin/env bash
set -euo pipefail
cat > /app/limiter.py <<'PY'
from collections import defaultdict, deque


class SlidingWindowLimiter:
    def __init__(self, max_requests: int, window_sec: float):
        self.max_requests = max_requests
        self.window_sec = window_sec
        self.buckets: dict[str, deque[float]] = defaultdict(deque)

    def _evict(self, client_id: str, now: float) -> deque[float]:
        q = self.buckets[client_id]
        cutoff = now - self.window_sec
        while q and q[0] <= cutoff:
            q.popleft()
        return q

    def allow(self, client_id: str, now: float) -> bool:
        q = self._evict(client_id, now)
        if len(q) >= self.max_requests:
            return False
        q.append(now)
        return True

    def remaining(self, client_id: str, now: float) -> int:
        q = self._evict(client_id, now)
        return max(0, self.max_requests - len(q))
PY
