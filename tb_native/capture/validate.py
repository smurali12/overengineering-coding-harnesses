"""Offline check of what each preset actually sends to the model. No subscription use.

Starts each local CLI (Claude Code and Codex, at the pinned versions if available) against
mock_server.py with the flags and config from presets.py, captures the first model request, and
checks it:

  full  the CLI's stock system prompt and its stock-only tools are present
  bare  BARE_PROMPT reaches the model verbatim, and the tool set is the bare one

    ../.venv/bin/python capture/validate.py [--claude-bin claude] [--codex-bin path/to/codex]

The CLIs run on this host, not in a task container, so host-only details (paths, OS, plugins
managed by your organization) differ from a real cell. The per-cell audit in audit.py checks
delivery inside the container.
"""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import toml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import presets as P  # noqa: E402

CLAUDE_MODEL = "claude-opus-5-5"
CODEX_MODEL = "gpt-6.3-astra"
PROMPT = "Reply with the word done."


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def capture(cmd, env, cwd, out_path):
    """Run cmd against a fresh mock server; return the first captured request body."""
    port = free_port()
    env = dict(env)
    for k, v in env.items():
        env[k] = v.replace("{PORT}", str(port))
    cmd = [c.replace("{PORT}", str(port)) for c in cmd]
    server = subprocess.Popen([sys.executable, str(HERE / "mock_server.py"), str(port), out_path])
    try:
        time.sleep(0.8)
        proc = subprocess.run(
            cmd, input=PROMPT, text=True, capture_output=True, env=env, cwd=cwd, timeout=180
        )
    finally:
        server.terminate()
        server.wait()
    reqs = []
    if os.path.exists(out_path):
        with open(out_path) as f:
            reqs = [json.loads(line) for line in f]
    model_reqs = [r for r in reqs if r["path"].split("?")[0].endswith(("/messages", "/responses"))]
    if not model_reqs:
        tail = (proc.stdout + proc.stderr)[-1500:]
        raise RuntimeError(f"no model request captured (exit {proc.returncode}):\n{tail}")
    return model_reqs[0]["body"], proc.stdout


def text_of(content):
    if isinstance(content, str):
        return [content]
    return [c.get("text", "") for c in content or [] if isinstance(c, dict)]


# ---------------------------------------------------------------- Claude Code
def claude_case(preset, claude_bin, tmp):
    spec = P.CLAUDE[preset]
    prompt_file = tmp / "system-prompt.txt"
    prompt_file.write_text(P.BARE_PROMPT)
    flags = [str(prompt_file) if f == P.CLAUDE_PROMPT_PATH else f for f in spec["flags"]]
    cfg = tmp / "claude-config"
    cfg.mkdir()
    cmd = [
        claude_bin, "--verbose", "--output-format=stream-json",
        "--disallowedTools", "WebSearch,WebFetch", "--permission-mode=bypassPermissions",
        "--model", CLAUDE_MODEL,
        # The task container has no user settings; mirror that on this host.
        "--setting-sources", "",
        *flags,
    ]  # fmt: skip
    if spec["settings"] is not None:
        cmd += ["--settings", json.dumps(spec["settings"])]
    cmd += ["--print"]
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN")
    }
    env.update(
        ANTHROPIC_API_KEY="sk-ant-mock-not-a-key",
        ANTHROPIC_BASE_URL="http://127.0.0.1:{PORT}",
        CLAUDE_CONFIG_DIR=str(cfg),
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        IS_SANDBOX="1",
    )
    work = tmp / "work"
    work.mkdir()
    body, stdout = capture(cmd, env, work, str(tmp / "req.jsonl"))
    system = text_of(body.get("system"))
    tools = sorted(t.get("name") for t in body.get("tools") or [] if t.get("name"))
    tools = [t for t in tools if t != "DeferredToolPlaceholder"]
    init = next(
        (json.loads(x) for x in stdout.splitlines() if '"subtype":"init"' in x.replace(" ", "")),
        {},
    )
    first_user = " ".join(
        t for m in body.get("messages", []) if m["role"] == "user" for t in text_of(m["content"])
    )
    checks = {}
    if preset == "bare":
        checks["bare prompt delivered verbatim"] = P.BARE_PROMPT in system
        checks["stock prompt absent"] = sum(map(len, system)) < 1000
        checks["tools are exactly the bare set"] = set(tools) == set(P.CLAUDE_BARE_TOOLS)
        checks["no attribution reminder"] = "Co-Authored-By" not in first_user
    else:
        checks["stock prompt present"] = sum(map(len, system)) > 2000
        checks["stock-only tools present"] = bool(P.CLAUDE_FULL_MARKERS & set(tools))
    return {
        "harness": "claude",
        "preset": preset,
        "cli_version": init.get("claude_code_version"),
        "system_chars": sum(map(len, system)),
        "system_blocks": [s[:70] for s in system],
        "tools": tools,
        "checks": checks,
    }


# ---------------------------------------------------------------- Codex
def nested_tools(tools, prefix=""):
    out = []
    for t in tools or []:
        name = t.get("name") or t.get("type")
        out += nested_tools(t["tools"], prefix + name + ".") if t.get("tools") else [prefix + name]
    return out


def codex_case(preset, codex_bin, tmp):
    prompt_file = tmp / "instructions.md"
    prompt_file.write_text(P.BARE_PROMPT)
    config = {**P.CODEX_COMMON, **P.CODEX[preset]["config"]}
    if "model_instructions_file" in config:
        config["model_instructions_file"] = str(prompt_file)
    home = tmp / "codex-home"
    home.mkdir()
    (home / "config.toml").write_text(toml.dumps(config))
    cmd = [
        codex_bin, "exec", "--dangerously-bypass-approvals-and-sandbox", "--skip-git-repo-check",
        "--model", CODEX_MODEL, "--json", "--enable", "unified_exec",
        "-c", "model_reasoning_effort=high", "-c", "web_search=disabled",
        "-c", 'openai_base_url="http://127.0.0.1:{PORT}/v1"', "-",
    ]  # fmt: skip
    env = {k: v for k, v in os.environ.items() if k not in ("OPENAI_API_KEY", "CODEX_API_KEY")}
    env.update(CODEX_HOME=str(home), CODEX_API_KEY="sk-mock-not-a-key")
    work = tmp / "work"
    work.mkdir()
    body, stdout = capture(cmd, env, work, str(tmp / "req.jsonl"))
    developer = []
    tools = []
    for item in body.get("input", []):
        if item.get("type") == "message" and item.get("role") == "developer":
            developer += text_of(item.get("content"))
        if item.get("type") == "additional_tools":
            tools += nested_tools(item.get("tools"))
    tools += nested_tools(body.get("tools"))
    base = (body.get("instructions") or "") or (developer[0] if developer else "")
    blocks = [d.split("\n", 1)[0][:60] for d in developer]
    version = subprocess.run([codex_bin, "--version"], capture_output=True, text=True).stdout
    namespaces = {t.split(".")[0] for t in tools}
    checks = {}
    if preset == "bare":
        checks["bare prompt delivered verbatim"] = base.strip() == P.BARE_PROMPT.strip()
        checks["no multi-agent tools"] = not (P.CODEX_FULL_MARKERS & namespaces)
        checks["no multi-agent or skills blocks"] = not any(
            b.startswith(("<multi_agent", "<skills_instructions")) for b in blocks
        )
        checks["no plan tool"] = not any(t.endswith("update_plan") for t in tools)
    else:
        checks["stock prompt present"] = len(base) > 2000
        checks["stock-only tools present"] = bool(P.CODEX_FULL_MARKERS & namespaces)
    return {
        "harness": "codex",
        "preset": preset,
        "cli_version": version.strip().split()[-1] if version else None,
        "base_prompt_chars": len(base),
        "developer_blocks": blocks,
        "tools": tools,
        "checks": checks,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--claude-bin", default=shutil.which("claude"))
    local_codex = HERE.parent / ".local" / "codex" / "node_modules" / ".bin" / "codex"
    ap.add_argument(
        "--codex-bin", default=str(local_codex) if local_codex.exists() else shutil.which("codex")
    )
    ap.add_argument("--only", choices=["claude", "codex"])
    args = ap.parse_args()

    results, failed = [], False
    cases = []
    if args.only in (None, "claude"):
        cases += [(claude_case, p, args.claude_bin) for p in ("full", "bare")]
    if args.only in (None, "codex"):
        cases += [(codex_case, p, args.codex_bin) for p in ("full", "bare")]
    for fn, preset, binary in cases:
        name = fn.__name__.replace("_case", "")
        if not binary:
            print(f"SKIP {name} {preset}: CLI not found")
            failed = True
            continue
        with tempfile.TemporaryDirectory(prefix="native-validate-") as tmp:
            try:
                r = fn(preset, binary, Path(tmp))
            except Exception as e:
                print(f"FAIL {name} {preset}: {e}")
                failed = True
                continue
        pinned = P.CLAUDE_CODE_VERSION if name == "claude" else P.CODEX_VERSION
        r["checks"][f"CLI version is pinned {pinned}"] = r["cli_version"] == pinned
        results.append(r)
        ok = all(r["checks"].values())
        failed |= not ok
        size = r.get("system_chars", r.get("base_prompt_chars"))
        print(f"{'PASS' if ok else 'FAIL'} {name:6} {preset:4}  prompt {size:>6} chars  "
              f"version {r['cli_version']}  tools {r['tools']}")  # fmt: skip
        for check, passed in r["checks"].items():
            print(f"       [{'x' if passed else ' '}] {check}")
    with open(HERE / "report.json", "w") as f:
        json.dump(results, f, indent=1)
    print(f"\nwrote {HERE / 'report.json'}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
