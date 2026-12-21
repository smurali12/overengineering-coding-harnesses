class SlidingWindowLimiter:
    def __init__(self, max_requests: int, window_sec: float):
        self.max_requests = max_requests
        self.window_sec = window_sec
        # BUG 1: global list shared across all clients
        self.timestamps = []

    def allow(self, client_id: str, now: float) -> bool:
        # BUG 2: uses >= instead of >, keeping expired boundary requests
        cutoff = now - self.window_sec
        self.timestamps = [t for t in self.timestamps if t >= cutoff]
        # BUG 3: records rejected requests too, starving future requests
        allowed = len(self.timestamps) < self.max_requests
        self.timestamps.append(now)
        return allowed

    def remaining(self, client_id: str, now: float) -> int:
        cutoff = now - self.window_sec
        active = [t for t in self.timestamps if t >= cutoff]
        return max(0, self.max_requests - len(active))
