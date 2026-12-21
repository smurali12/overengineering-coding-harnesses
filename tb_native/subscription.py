"""Account metadata only. No thread, turn, purchase or reset RPCs."""
import asyncio
import json
import os
from pathlib import Path
import stat
import subprocess
import time
import tomllib

from study.protocol import AppServer
from study.quota import quota_state
import presets as P

CLI = Path.home()/".codex/packages/app-server-daemon/current/codex"
PROFILE = Path.home()/".config/researcheval-native/codex-home"
AUTH = PROFILE/"auth.json"
PRO = {"pro", "prolite", "promax"}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def auth_check(path):
    require(path.is_file() and not path.is_symlink() and
            path.stat().st_uid == os.getuid() and stat.S_IMODE(path.stat().st_mode) == 0o600,
            "dedicated ChatGPT login missing or unsafe")
    data = json.loads(path.read_text())
    require(data.get("auth_mode") == "chatgpt" and not data.get("OPENAI_API_KEY")
            and (data.get("tokens") or {}).get("access_token"), "ChatGPT file login required")


def assess(account, catalog, snapshot, models, efforts):
    require(account.get("type") == "chatgpt" and account.get("planType") in PRO,
            "Pro subscription unverified")
    for name in models:
        require(set(efforts) <= set(catalog.get(name, [])), "model/effort unavailable: "+name)
    root = snapshot.get("rateLimits") or {}
    require(root.get("planType") == account["planType"], "inconsistent entitlement")
    buckets = [root, *(snapshot.get("rateLimitsByLimitId") or {}).values()]
    windows = []
    for b in buckets:
        credits = b.get("credits")
        if b is root or credits is not None:
            require(credits and credits.get("hasCredits") is False
                    and credits.get("unlimited") is False and float(credits["balance"]) == 0,
                    "credit balance nonzero or unavailable")
        for key in ("primary", "secondary"):
            w = b.get(key)
            if w:
                windows.append({k:w.get(k) for k in ("usedPercent","resetsAt","windowDurationMins")})
    require((snapshot.get("rateLimitResetCredits") or {}).get("availableCount") == 0,
            "banked reset availability nonzero or unknown")
    state, reset = quota_state(snapshot)
    require(state in ("ready", "paused") and type(snapshot.get("ordinaryUsageAllowed")) is bool,
            "included usage not confirmed")
    if state == "ready":
        require(snapshot["ordinaryUsageAllowed"] is True, "ordinary allowance not authorized")
        busy = [w for w in windows if w["usedPercent"] >= 70]
        if busy:
            state, reset = "paused", max(w["resetsAt"] or 0 for w in busy)
    return dict(plan=account["planType"], state=state, reset=reset, windows=windows,
                time=time.time(), zero_credits=True, zero_resets=True)


async def inspect(models, efforts):
    auth_check(AUTH)
    require(not PROFILE.is_symlink() and PROFILE.stat().st_mode & 0o077 == 0,
            "private profile directory required")
    require(tomllib.loads((PROFILE/"config.toml").read_text()) == {"cli_auth_credentials_store":"file"},
            "dedicated clean file profile required")
    require(subprocess.check_output([CLI,"--version"], text=True).strip()=="codex-cli "+P.CODEX_VERSION,
            "wrong Codex version")
    server = AppServer(PROFILE)
    server.process = await asyncio.create_subprocess_exec(
        str(CLI), "app-server", "--listen", "stdio://", "-c", 'forced_login_method="chatgpt"',
        "-c", 'model_provider="openai"', "-c", 'service_tier="default"',
        env=dict(PATH=os.environ["PATH"], HOME=str(Path.home()), CODEX_HOME=str(PROFILE)),
        cwd=PROFILE, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=8*1024*1024)
    try:
        async with asyncio.timeout(45):
            await server.call("initialize", {"clientInfo":{"name":"tb_native","version":"1.0"},
                                             "capabilities":{"experimentalApi":True}})
            await server.send({"method":"initialized"})
            account = (await server.call("account/read", {"refreshToken":False})).get("account") or {}
            page = await server.call("model/list", {"limit":100,"includeHidden":False})
            catalog = {m["model"]:[v["reasoningEffort"] for v in m["supportedReasoningEfforts"]]
                       for m in page["data"] if not m.get("hidden")}
            snapshot = await server.call("account/rateLimits/read")
            return assess(account, catalog, snapshot, models, efforts)
    finally:
        await server.__aexit__()
