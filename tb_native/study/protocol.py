"""Stdio request and shutdown methods used by the subscription metadata client."""
import asyncio
import json
from pathlib import Path


class ProtocolError(RuntimeError):
    pass


class RpcError(ProtocolError):
    def __init__(self, method, error):
        self.code = error.get("code")
        self.detail = str(error.get("message", ""))
        super().__init__(f"{method} failed: {self.code}")


class AppServer:
    def __init__(self, home, log=None, executable="codex", *, text_only=False):
        self.home = Path(home).resolve()
        self.log = log
        self.executable = executable
        self.text_only = text_only
        self.serial = 0
        self.events = []

    async def __aexit__(self, *_):
        if self.process.returncode is None:
            try:
                self.process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(self.process.wait(), 3)
            except TimeoutError:
                self.process.kill()
                await self.process.wait()

    async def send(self, message):
        self.process.stdin.write((json.dumps(message) + "\n").encode())
        await self.process.stdin.drain()

    async def receive(self):
        line = await self.process.stdout.readline()
        if not line:
            raise ProtocolError("App-server closed stdio before replying")
        return json.loads(line)

    async def call(self, method, params=None):
        self.serial += 1
        request_id = self.serial
        await self.send({"id": request_id, "method": method, "params": params or {}})
        while True:
            message = await self.receive()
            if message.get("id") == request_id and "method" not in message:
                if "error" in message:
                    raise RpcError(method, message["error"])
                return message["result"]
            self.events.append(message)
