"""The controller owns Codex auth. This module never reads auth storage."""
import asyncio
import json
import os
import tomllib
from pathlib import Path

MODELS = ("gpt-5.6-sol", "gpt-6-sol", "gpt-6.1-sol", "gpt-6.2-sol", "gpt-6-luna")
EFFORTS = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
CODEX_VERSION = "0.173.0"


class ProtocolError(RuntimeError):
    pass


class AuthenticationError(ProtocolError):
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

    async def __aenter__(self):
        env = {key: os.environ[key] for key in (
            "PATH", "HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "SSL_CERT_FILE"
        ) if key in os.environ}
        env["CODEX_HOME"] = str(self.home)
        if self.text_only:
            path = self.home / "config.toml"
            if path.exists():
                with path.open("rb") as stream:
                    config = tomllib.load(stream)
                if set(config) - {"cli_auth_credentials_store"}:
                    raise ProtocolError("Use a dedicated Codex home without custom settings for the text adapter")
        version = await asyncio.create_subprocess_exec(
            self.executable, "--version", env=env, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await version.communicate()
        if stdout.decode().strip() != f"codex-cli {CODEX_VERSION}":
            raise ProtocolError(f"Expected codex-cli {CODEX_VERSION}")
        isolation = (
            "--disable", "apps", "--disable", "plugins", "--disable", "hooks",
            "--disable", "memories", "--disable", "multi_agent_v2",
            "--disable", "code_mode_host", "--disable", "sleep_tool",
        ) if self.text_only else ()
        self.process = await asyncio.create_subprocess_exec(
            self.executable, "app-server", "--stdio", "--strict-config",
            "-c", 'forced_login_method="chatgpt"', "-c", 'model_provider="openai"',
            "-c", 'service_tier="default"', "-c", 'web_search="disabled"',
            *isolation, env=env, cwd=self.home, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, limit=8 * 1024 * 1024,
        )
        try:
            async with asyncio.timeout(25):
                await self.call("initialize", {
                    "clientInfo": {"name": "terminal_bench_study", "version": "0.1.0"},
                    "capabilities": {"experimentalApi": True},
                })
                await self.send({"method": "initialized"})
                if self.text_only:
                    await self.require_sleep_disabled()
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def require_sleep_disabled(self):
        cursor = None
        seen = set()
        while True:
            page = await self.call("experimentalFeature/list", {"limit": 100, "cursor": cursor})
            for feature in page["data"]:
                if feature.get("name") == "sleep_tool":
                    if feature.get("enabled") is False:
                        return
                    raise ProtocolError("Codex sleep_tool remains enabled in text-only mode")
            cursor = page.get("nextCursor")
            if not cursor or cursor in seen:
                raise ProtocolError("Could not verify the Codex sleep_tool setting")
            seen.add(cursor)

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


async def discover(server):
    account = (await server.call("account/read", {"refreshToken": False})).get("account")
    if not account or account.get("type") != "chatgpt" or account.get("planType") != "plus":
        raise AuthenticationError("A ChatGPT Plus sign-in is required in the controller Codex home")
    entries = {}
    cursor = None
    seen = set()
    while True:
        page = await server.call("model/list", {"includeHidden": False, "limit": 100, "cursor": cursor})
        for entry in page["data"]:
            if entry.get("model") in MODELS and not entry.get("hidden"):
                entries[entry["model"]] = [
                    item["reasoningEffort"] for item in entry["supportedReasoningEfforts"]
                ]
        cursor = page.get("nextCursor")
        if not cursor:
            return {model: entries.get(model) for model in MODELS}
        if cursor in seen:
            raise ProtocolError("Model catalog repeated a cursor")
        seen.add(cursor)


def validate_model(catalog, model, effort):
    if effort not in EFFORTS or effort not in (catalog.get(model) or []):
        raise ProtocolError(f"Requested model and effort are unavailable: {model} / {effort}")


async def read_quota(server):
    response = await server.call("account/rateLimits/read")
    if not isinstance(response, dict):
        raise ProtocolError("Malformed quota response")
    return {key: value for key, value in response.items()
            if key in {"ordinaryUsageAllowed", "rateLimits", "rateLimitsByLimitId"}}
