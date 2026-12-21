"""Per-cell audit: score, usage, and whether the cell really ran the preset it claims.

A cell counts in the comparison only if its status is "ok" (or "timeout", reported separately).
Every other status is a run that says nothing about the harness:

  unfinished         no finished result.json
  build_error        the task image or the agent install failed
  limit              the subscription limit stopped the agent (its score would be a false zero)
  auth_error         the CLI could not sign in
  delivery_mismatch  the container's CLI version, tools or system prompt don't match the preset
  no_verifier        the agent finished but no reward was recorded
  no_work            the agent made no tool calls (an unrecognized limit or sign-in failure
                     looks like this)
  harness_error      any other agent exception

Limit and sign-in failures are read from the run's final outcome only (Claude Code's last
`result` event, a final Codex `turn.failed`), so an error the CLI retried past doesn't void a
finished cell.
"""

import glob
import hashlib
import json
import os
import re
from collections import Counter

import presets as P

LIMIT_RE = re.compile(
    r"usage limit|hit your limit|limit reached|rate.?limit|too many requests|out of (extra )?usage|"
    r"out of credits|weekly limit|5-hour limit|try again (at|in)|resets? (at|in)",
    re.I,
)
AUTH_RE = re.compile(
    r"not logged in|please run /login|invalid api key|authentication_error|oauth token|"
    r"401 unauthorized|\b401\b.*(auth|token)|refresh token|token.*expired|sign in again|"
    r"login required|unauthorized",
    re.I,
)


def _lines(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, errors="replace") as f:
        for line in f:
            line = line.strip()
            if line.startswith("{"):
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return out


def _read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


# ---------------------------------------------------------------- Claude Code
def claude_details(trial):
    events = _lines(os.path.join(trial, "agent", "claude-code.txt"))
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    tools = Counter()
    for e in events:
        if e.get("type") == "assistant":
            for block in (e.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tools[block.get("name")] += 1
    errors = [str(result.get("result") or result.get("subtype") or "")] if result.get("is_error") else []
    return {
        "cli_version": init.get("claude_code_version"),
        "offered_tools": sorted(init.get("tools") or []),
        "tool_counts": dict(tools),
        "subagent_calls": tools.get("Agent", 0) + tools.get("Task", 0),
        "native_turns": result.get("num_turns"),
        "native_cost_usd": result.get("total_cost_usd"),
        "end": result.get("subtype"),
        "errors": [x for x in errors if x],
    }


def claude_delivery(preset, d):
    """Problems with what the container ran, or [] if it matches the preset."""
    problems = []
    if d["cli_version"] != P.CLAUDE_CODE_VERSION:
        problems.append(f"version {d['cli_version']} != {P.CLAUDE_CODE_VERSION}")
    offered = set(d["offered_tools"])
    if not offered:
        problems.append("no init event")
    elif preset == "bare" and offered != set(P.CLAUDE_BARE_TOOLS):
        problems.append(f"tools {sorted(offered)} != bare set")
    elif preset == "full" and not (P.CLAUDE_FULL_MARKERS & offered):
        problems.append("stock tools missing")
    return problems


# ---------------------------------------------------------------- Codex
def _nested(tools, prefix=""):
    out = []
    for t in tools or []:
        name = t.get("name") or t.get("type") or "?"
        out += _nested(t["tools"], prefix + name + ".") if t.get("tools") else [prefix + name]
    return out


def codex_details(trial, directory="agent"):
    rollouts = sorted(glob.glob(os.path.join(trial, directory, "sessions", "**", "rollout-*.jsonl"),
                                recursive=True))  # fmt: skip
    meta, offered, tools, rate, root = {}, [], Counter(), None, None
    subagent_threads = 0
    contexts, reasoning = [], []
    for path in rollouts:
        events = _lines(path)
        m = next((e.get("payload") or {} for e in events if e.get("type") == "session_meta"), {})
        is_root = root is None and not m.get("parent_thread_id") and not m.get("agent_path")
        if is_root:
            root, meta = path, m
        else:
            subagent_threads += 1
        last = None
        for e in events:
            p = e.get("payload") or {}
            if e.get("type") == "turn_context":
                contexts.append((p.get("model"), p.get("effort") or p.get("reasoning_effort")))
            if p.get("type") == "token_count":
                usage = (p.get("info") or {}).get("total_token_usage")
                if usage:
                    last = usage.get("reasoning_output_tokens")
            if is_root and p.get("type") == "additional_tools" and not offered:
                offered = _nested(p.get("tools"))
            if p.get("type") in ("function_call", "custom_tool_call"):
                tools[p.get("name")] += 1
            if p.get("type") == "token_count" and p.get("rate_limits"):
                rate = p["rate_limits"]
        reasoning.append(last)
    events = _lines(os.path.join(trial, directory, "codex.txt"))
    turns = [e for e in events if e.get("type") in ("turn.completed", "turn.failed")]
    errors = []
    if turns and turns[-1]["type"] == "turn.failed":
        errors.append(str((turns[-1].get("error") or {}).get("message") or "turn failed"))
        last_error = next((e for e in reversed(events) if e.get("type") == "error"), None)
        if last_error:
            errors.append(str(last_error.get("message") or ""))
    base = meta.get("base_instructions")
    base = base.get("text") if isinstance(base, dict) else base
    return {
        "cli_version": meta.get("cli_version"),
        "contexts": contexts,
        "terminal": turns[-1]["type"] if turns else None,
        "reasoning": sum(reasoning) if reasoning and all(type(v) is int for v in reasoning) else None,
        "offered_tools": offered,
        "base_instructions": base or "",
        "tool_counts": dict(tools),
        "subagent_calls": tools.get("spawn_agent", 0) + subagent_threads,
        "rate_limits": rate,
        "errors": [x for x in errors if x and "WebSocket" not in x],
    }


def codex_delivery(preset, d):
    problems = []
    if d["cli_version"] != P.CODEX_VERSION:
        problems.append(f"version {d['cli_version']} != {P.CODEX_VERSION}")
    if not d["cli_version"]:
        return problems + ["no session rollout"]
    namespaces = {t.split(".")[0] for t in d["offered_tools"]}
    is_bare_prompt = d["base_instructions"].strip() == P.BARE_PROMPT.strip()
    stock, aux = P.factors(preset)
    if stock and (is_bare_prompt or len(d["base_instructions"]) < 2000):
        problems.append("stock prompt missing")
    if not stock and not is_bare_prompt:
        problems.append("bare prompt not delivered")
    if not aux and P.CODEX_FULL_MARKERS & namespaces:
        problems.append("multi-agent tools offered")
    if preset in P.CROSSED and aux and not P.CODEX_FULL_MARKERS & namespaces:
        problems.append("missing multi-agent tools")
    return problems


# ---------------------------------------------------------------- one cell
def cell_effort(name):
    parts = name.split("__")
    if len(parts) == 4:
        return None  # legacy effort is not attested
    if len(parts) != 5 or parts[0] != "codex" or parts[2] not in ("low", "medium", "high"):
        raise ValueError("malformed assignment")
    return parts[2]


def parse_cell(name):
    fields = name.split("__")
    if cell_effort(name):
        fields.pop(2)
    harness, model, preset, task = fields
    rep = int(preset.split("_r")[1]) if "_r" in preset else 1
    return harness, model, preset, task, rep


def inspect_cell(jobs_dir, name):
    harness, model, preset, task, rep = parse_cell(name)
    effort = cell_effort(name)
    row = {"effort": effort, "cell": name, "harness": harness, "model": model, "preset": P.base_preset(preset),
           "task": task, "rep": rep, "status": "unfinished", "reason": ""}  # fmt: skip
    job = os.path.join(jobs_dir, name)
    trials = sorted(
        d for d in glob.glob(os.path.join(job, "*__*")) if os.path.isfile(os.path.join(d, "result.json"))
    )
    if not trials:
        return row
    trial = trials[-1]
    try:
        with open(os.path.join(trial, "result.json")) as f:
            res = json.load(f)
    except (OSError, json.JSONDecodeError):
        return row
    if not res.get("finished_at"):
        return row

    vr = res.get("verifier_result") or {}
    ar = res.get("agent_result") or {}
    ex = res.get("exception_info") or {}
    ex_text = f"{ex.get('exception_type') or ''}: {ex.get('exception_message') or ''}".strip(": ")
    ctrf = os.path.join(trial, "verifier", "ctrf.json")
    passed = total = None
    if os.path.exists(ctrf):
        try:
            with open(ctrf) as f:
                s = json.load(f)["results"]["summary"]
            passed, total = s["passed"], s["tests"]
        except (OSError, KeyError, json.JSONDecodeError):
            pass
    timing = res.get("agent_execution") or {}
    wall = None
    if timing.get("started_at") and timing.get("finished_at"):
        from datetime import datetime

        t0 = datetime.fromisoformat(timing["started_at"].replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(timing["finished_at"].replace("Z", "+00:00"))
        wall = round((t1 - t0).total_seconds() / 60, 1)

    details = claude_details(trial) if harness == "claude" else codex_details(trial, "native-controller" if effort else "agent")
    delivery = (claude_delivery if harness == "claude" else codex_delivery)(
        P.base_preset(preset), details
    )
    reward = (vr.get("rewards") or {}).get("reward")
    if effort:
        if reward is not None and (res.get("reward_valid") is not True or reward not in (0, 1)):
            reward = None
        if not details["contexts"] or set(details["contexts"]) != {(model, effort)}:
            delivery.append("unverified model or effort")
        if not details["offered_tools"]:
            delivery.append("missing tool evidence")
        row["prompt_sha256"] = hashlib.sha256(details["base_instructions"].encode()).hexdigest()
        row["offered_tools"] = sorted(details["offered_tools"])
        row["terminal"] = details["terminal"]
        row["solved"] = int(reward == 1) if reward is not None else None
    row.update(
        trial=os.path.basename(trial),
        reward=reward,
        tests_passed=passed,
        tests_total=total,
        frac=round(passed / total, 3) if total and passed is not None else None,
        wall_min=wall,
        in_tok=ar.get("n_input_tokens"),
        cache_tok=ar.get("n_cache_tokens"),
        out_tok=ar.get("n_output_tokens"),
        reasoning_tok=details.get("reasoning"),
        cost_est_usd=ar.get("cost_usd"),
        cli_version=details["cli_version"],
        tool_calls=sum(details["tool_counts"].values()),
        subagent_calls=details["subagent_calls"],
        tool_counts=json.dumps(details["tool_counts"], sort_keys=True),
        exception=ex_text[:200],
    )

    agent_text = " ".join(details["errors"])
    log_text = ex_text + " " + agent_text
    trace = ex.get("exception_traceback") or ""
    if effort and ("in export_sessions" in trace or "in export_login" in trace or
                   'ctrl+":/private-home/sessions"' in trace):
        row.update(status="harness_error", reason="controller evidence export failed",
                   export_phase="controller_login_export" if "in export_login" in trace
                   else "controller_session_export")
        if not details["cli_version"]:
            row.update(tool_calls=None, subagent_calls=None, tool_counts=None, prompt_sha256=None)
    elif ex_text and re.search(r"build|compose|docker", ex_text, re.I) and not agent_text:
        row.update(status="build_error", reason=ex_text[:160])
    elif LIMIT_RE.search(agent_text) or (ex_text and LIMIT_RE.search(ex_text)):
        row.update(status="limit", reason=(agent_text or ex_text)[:160])
    elif AUTH_RE.search(log_text):  # also mid-run, e.g. a token that expired after some turns
        row.update(status="auth_error", reason=log_text.strip()[:160])
    elif delivery:
        row.update(status="delivery_mismatch", reason="; ".join(delivery))
    elif not details["tool_counts"] and (reward is not None or not ex_text):
        row.update(status="no_work", reason="no tool calls")
    elif effort and "Timeout" in (ex.get("exception_type") or "") and ex["exception_type"] != "AgentTimeoutError":
        row.update(status="harness_error", reason="infrastructure timeout")
    elif ex.get("exception_type") and "Timeout" in ex.get("exception_type"):
        row.update(status="timeout" if reward is not None else "no_verifier", reason=ex_text[:160])
    elif ex_text:
        row.update(status="harness_error", reason=ex_text[:160])
    elif effort and details["terminal"] != "turn.completed":
        row.update(status="harness_error", reason="missing normal terminal event")
    elif reward is None:
        row.update(status="no_verifier")
    else:
        row.update(status="ok")
    if effort:
        row["frac"] = passed / total if total and passed is not None else None
    if effort and row["status"] not in ("ok", "timeout"):
        row["diagnostic_reward"] = row["reward"]
        row["reward"] = row["frac"] = row["solved"] = None
    if harness == "codex":
        row["rate_limits"] = json.dumps(details.get("rate_limits"))
    return row
