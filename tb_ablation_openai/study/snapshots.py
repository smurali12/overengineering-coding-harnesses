"""Transfer opaque /app archives between isolated Harbor environments."""
import asyncio
from hashlib import file_digest
from pathlib import Path
from uuid import uuid4

from harbor.agents.base import BaseAgent
from harbor.agents.oracle import OracleAgent
from harbor.models.trial.paths import TrialPaths

from .harbor_lifecycle import CREDENTIAL_ISOLATION, HIDDEN_VERIFIER, prepare_agent_logs
from .rollout import append


async def checked(environment, command, **kwargs):
    result = await environment.exec(command, timeout_sec=180, **kwargs)
    if result.return_code:
        raise RuntimeError(f"Snapshot operation failed with exit {result.return_code}")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


class Snapshots:
    def __init__(self, directory, environment):
        self.directory = directory / "snapshots"
        self.directory.mkdir(exist_ok=True)
        self.environment = environment
        self.index = 0

    async def capture(self, *labels, action_count):
        self.index += 1
        name = f"{self.index:04d}.tar.gz"
        path = self.directory / name
        pending = path.with_suffix(".partial")
        remote = f"/tmp/research-eval-{uuid4().hex}.tar.gz"
        async with asyncio.timeout(240):
            try:
                await checked(
                    self.environment,
                    f"test -d /app && test ! -L /app && "
                    f"umask 077 && tar --numeric-owner --one-file-system -C /app -czf {remote} .",
                    user="root",
                )
                await self.environment.download_file(remote, pending)
                pending.chmod(0o600)
                checksum = await asyncio.to_thread(digest, pending)
                pending.replace(path)
                append(self.directory / "index.jsonl", {
                    "file": name, "sha256": checksum, "bytes": path.stat().st_size,
                    "labels": labels, "action_count": action_count, "scope": "/app",
                })
            finally:
                pending.unlink(missing_ok=True)
                await checked(self.environment, f"rm -f {remote}", user="root")


class SnapshotFixture(BaseAgent):
    """Zero-inference baseline capture or replay into a fresh official task."""

    @staticmethod
    def name():
        return "research-eval-snapshot-fixture"

    def version(self):
        return "0.1.0"

    def __init__(self, *, capture=None, restore=None, sha256=None, **kwargs):
        super().__init__(**kwargs)
        if bool(capture) == bool(restore) or bool(restore) != bool(sha256):
            raise ValueError("Specify one capture target or a restore archive and digest")
        self.capture_dir = Path(capture) if capture else None
        self.restore = Path(restore) if restore else None
        self.sha256 = sha256

    async def setup(self, environment):
        await prepare_agent_logs(environment, self.environment_logs_dir)
        for command in (HIDDEN_VERIFIER, CREDENTIAL_ISOLATION):
            await checked(environment, command)

    async def run(self, instruction, environment, context):
        if self.capture_dir:
            await Snapshots(self.capture_dir, environment).capture("baseline", action_count=0)
            return

        if await asyncio.to_thread(digest, self.restore) != self.sha256:
            raise ValueError("Snapshot digest mismatch")
        remote = f"/tmp/research-eval-{uuid4().hex}.tar.gz"
        async with asyncio.timeout(240):
            await environment.upload_file(self.restore, remote)
            try:
                await checked(
                    environment,
                    f"test -d /app && test ! -L /app && "
                    f"find /app -mindepth 1 -maxdepth 1 -exec rm -rf -- {{}} + && "
                    f"tar --numeric-owner --same-owner --same-permissions -C /app -xzf {remote}",
                    user="root",
                )
            finally:
                await checked(environment, f"rm -f {remote}", user="root")


class SnapshotOracle(OracleAgent):
    """Capture the official solution state in a separate zero-inference trial."""

    @staticmethod
    def name():
        return "research-eval-snapshot-oracle"

    def __init__(self, *, capture, task_dir, logs_dir, **kwargs):
        super().__init__(logs_dir=logs_dir, task_dir=Path(task_dir),
                         trial_paths=TrialPaths(trial_dir=logs_dir.parent), **kwargs)
        self.capture_dir = Path(capture)

    async def setup(self, environment):
        await prepare_agent_logs(environment, self.environment_logs_dir)
        await checked(environment, CREDENTIAL_ISOLATION)

    async def run(self, instruction, environment, context):
        await super().run(instruction, environment, context)
        await Snapshots(self.capture_dir, environment).capture("oracle", action_count=0)
