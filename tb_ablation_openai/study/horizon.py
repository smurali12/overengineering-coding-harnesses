"""Opt-in execution clock for the exploratory ResearchEval protocol."""
import asyncio
from contextlib import asynccontextmanager


class ActiveBudget:
    def __init__(self, seconds):
        self.seconds = seconds
        self.excluded = {"quota": 0.0, "snapshot": 0.0}

    @asynccontextmanager
    async def enforce(self):
        self.loop = asyncio.get_running_loop()
        self.started = self.loop.time()
        self.deadline = asyncio.timeout_at(self.started + self.seconds)
        try:
            async with self.deadline:
                yield
        finally:
            self.active_seconds = max(0, self.loop.time() - self.started - sum(self.excluded.values()))

    @asynccontextmanager
    async def pause(self, reason):
        started = self.loop.time()
        previous = self.deadline.when()
        self.deadline.reschedule(None)
        try:
            yield
        finally:
            elapsed = self.loop.time() - started
            self.excluded[reason] += elapsed
            if not self.deadline.expired():
                self.deadline.reschedule(previous + elapsed)
