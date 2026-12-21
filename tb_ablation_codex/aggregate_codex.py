"""Rebuild live tables from completed Harbor cells only."""

import csv
import io
import json
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE
MODEL = "gpt-6.3-astra"
SMOKE = MODEL + "__full__session-window-debug"
FIELDS = "model config task reward tests frac turns stop wall_min out_tok in_tok think_tok tools error".split()


def save(name, text):
    path = ROOT / name
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def read(path):
    return json.loads(path.read_text())


def inspect_cell(name):
    job = ROOT / "jobs" / name
    row = dict(zip(FIELDS[:3], name.split("__"), strict=True))
    try:
        result = read(job / "result.json")
        if not result.get("finished_at"):
            return None
        (trial,) = job.glob("*__*/result.json")
        res = read(trial)
        root = trial.parent
        ex = res.get("exception_info")
        if ex:
            row["error"] = str(ex.get("exception_message", ex))[:220]
        summary = read(root / "agent/trajectory.json")["summary"]
        u = summary["usage"]
        row.update(
            stop=summary["stop_reason"],
            turns=summary["turns"],
            wall_min=round(summary["wall_sec"] / 60, 1),
            tools=u["tool_attempts"],
            in_tok=u["input"] + u["cache_read"] + u["cache_write"],
            out_tok=u["output"],
            think_tok=0,
        )
        if summary["error"] or ex:
            row["error"] = summary["error"] or row["error"]
            return row
        events = [
            json.loads(line)["usage"]
            for line in (root / "agent/usage.jsonl").read_text().splitlines()
        ]
        if (
            not events
            or len(events) != u["calls"]
            or row["tools"]
            or not row["turns"]
            or summary["config"]["model"] != MODEL
            or any(
                summary["config"][key] != (row["config"] == "full")
                for key in ("tips", "verify", "plan")
            )
            or not summary["config"]["truncate"]
            or sum(e["input_tokens"] for e in events) != row["in_tok"]
            or sum(e["output_tokens"] for e in events) != row["out_tok"]
        ):
            raise ValueError("protocol or usage mismatch")
        s = read(root / "verifier/ctrf.json")["results"]["summary"]
        if not 0 <= s["passed"] <= s["tests"] or not s["tests"]:
            raise ValueError("invalid test counts")
        row.update(
            tests=f"{s['passed']}/{s['tests']}",
            frac=s["passed"] / s["tests"],
            reward=res["verifier_result"]["rewards"]["reward"],
            error="",
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        row.setdefault("error", str(exc)[:180] or "missing trial")
    return row


def valid(row):
    return bool(
        row
        and not row.get("error")
        and row.get("stop") in ("done", "max_turns")
        and row.get("frac") is not None
    )


def export(state):
    rows = [r for p in sorted((ROOT / "jobs").glob("*__*__*")) if (r := inspect_cell(p.name))]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, FIELDS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    save("results.csv", buf.getvalue())
    for folder in ("tb_ablation", "tb_ablation_gemini"):
        with (BASE.parent / folder / "results.csv").open() as f:
            writer.writerows(csv.DictReader(f))
    save("combined_results.csv", buf.getvalue())
    good = {(r["task"], r["config"]): r for r in rows if valid(r)}
    pairs = sorted(t for t, c in good if c == "full" and (t, "bare") in good)
    lines = [
        "# GPT-6.3 Astra · full vs. bare",
        "",
        time.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "",
        state.get("phase", ""),
        "",
        f"{len(good)} valid cells · {len(pairs)} matched pairs · {len(rows) - len(good)} excluded cells",
        "",
        "Active trials",
        "",
    ]
    for name in state.get("active", []):
        usage = next((ROOT / "jobs" / name).glob("*__*/agent/usage.jsonl"), None)
        calls = len(usage.read_text().splitlines()) if usage else 0
        lines.append(f"- {name} ({calls} calls)")
    lines += [
        "",
        "Only valid pairs contribute to the means. Input includes cache hits. Output includes reasoning.",
        "",
        "| Preset | Mean test fraction | Solved | Total tokens |",
        "|---|---:|---:|---:|",
    ]
    if pairs:
        for c in ("full", "bare"):
            group = [good[t, c] for t in pairs]
            lines.append(
                f"| {c} | {sum(r['frac'] for r in group) / len(group):.2%} | {sum(r['frac'] == 1 for r in group)}/{len(group)} | {sum(r['in_tok'] + r['out_tok'] for r in group):,} |"
            )
    lines += [
        "",
        "| Task | Preset | Tests | Stop | Turns | Tokens |",
        "|---|---|---|---|---:|---:|",
    ]
    for r in sorted(rows, key=lambda r: r["task"]):
        stop = "infra" if r.get("error") else r["stop"]
        lines.append(
            f"| {r['task']} | {r['config']} | {r.get('tests', '')} | {stop} | {r.get('turns', '')} | {r.get('in_tok', 0) + r.get('out_tok', 0):,} |"
        )
    save("PROGRESS.md", "\n".join(lines) + "\n")


if __name__ == "__main__":
    export(read(ROOT / "orch_state.json") if (ROOT / "orch_state.json").exists() else {})
