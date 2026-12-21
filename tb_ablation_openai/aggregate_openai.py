"""Build an allowlisted table from local ResearchEval run artifacts.

Only completed attempt records are read. The export contains no prompts, model
responses, commands, verifier names, system paths, or account metadata.
"""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REVISION = "4070d6cef56a7d20cb5dc98d5e10ada88a6b9440"
COHORTS = {"pilot": {"embedding-drift-monitor", "session-window-debug"},
           "horizon": {"ontology-kg-querying", "fin-saccr-rwa", "batched-eval-parity", "rs-archive-clone"}}
MODELS = {"gpt-6-sol", "gpt-6.2-sol"}
PRESETS = {"full", "bare"}
STOPS = {"done", "max_turns", "active_deadline", "quota_stop", "protocol_error",
         "interrupted", "infrastructure_error", "wall_clock"}


def read(path):
    return json.loads(path.read_text())


def provider_totals(attempt):
    totals = Counter()
    for path in sorted(attempt.glob("call-*.jsonl")):
        finish = None
        with path.open() as file:
            for line in file:
                record = json.loads(line)
                if record.get("kind") == "finish":
                    finish = record
        raw = ((finish or {}).get("usage") or {}).get("total")
        totals["logged_calls"] += 1
        if raw is None:
            totals["missing_usage_calls"] += 1
            continue
        for dest, field in (("in_tok", "inputTokens"), ("cache_read", "cachedInputTokens"),
                            ("cache_write", "cacheWriteInputTokens"), ("out_tok", "outputTokens"),
                            ("reasoning_tok", "reasoningOutputTokens")):
            totals[dest] += raw.get(field, 0)
    return totals


def verifier(attempt):
    paths = list(attempt.glob("harbor/trial/*/result.json"))
    if len(paths) != 1:
        return None, 0, 0
    path = paths[0]
    files = sorted((path.parent / "verifier").glob("ctrf*.json"))
    counts = Counter()
    for file in files:
        tests = read(file)["results"]["tests"]
        counts.update(test["status"] for test in tests)
    reward = ((read(path).get("verifier_result") or {}).get("rewards") or {}).get("reward")
    return reward, counts["passed"], counts.total()


def collect(directory, cohort):
    manifest = read(directory / "manifest.json")
    config = manifest["config"]
    fingerprint = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    if (manifest["benchmark_revision"] != REVISION or manifest["sha256"] != fingerprint
        or set(config["tasks"]) != COHORTS[cohort] or set(config["models"]) != MODELS
        or set(config["presets"]) != PRESETS or config["efforts"] != ["high"]
        or config["trials"] != 1 or config["harness"] != "research_eval"):
        raise ValueError(f"Unexpected manifest in {cohort}")
    # Read completion markers once, before opening any closed attempt.
    completed = {p.parent.name: read(p) for p in directory.glob("*/complete.json")}
    rows = []
    for path in sorted(directory.glob("*/attempt-*/outcome.json")):
        attempt = path.parent
        cell = attempt.parent.name
        data = read(path)
        meta = read(attempt / "cell.json")
        task, model, preset = (meta[key] for key in ("task", "model", "preset"))
        policy = meta.get("execution_policy")
        if (task not in COHORTS[cohort] or model not in MODELS or preset not in PRESETS
            or meta["effort"] != "high" or meta["task_digest"] != config["task_digests"][task]
            or meta["rollout_id"] != f"{fingerprint}:{int(cell)}"
            or policy != config.get("horizon")):
            raise ValueError(f"Attempt identity mismatch in {cell}")
        official = (completed.get(cell, {}).get("attempt") == attempt.name
                    and data["status"] == "scored")
        if data["status"] == "scored" and not official:
            # May be between atomic outcome and completion writes at the cutoff.
            continue
        reward, passed, tests = verifier(attempt)
        if official and (reward not in (0, 1) or reward != data["rewards"]["reward"] or not tests):
            raise ValueError(f"Official verifier disagreement in {cell}")
        usage = data.get("usage", {})
        totals = provider_totals(attempt)
        for key, field in (("in_tok", "input_total"), ("cache_read", "cache_read"),
                           ("cache_write", "cache_write"), ("out_tok", "output"),
                           ("reasoning_tok", "reasoning"), ("missing_usage_calls", "missing_usage_calls"),
                           ("logged_calls", "attempted_calls")):
            if totals[key] != (usage.get(field) or 0):
                raise ValueError(f"Usage mismatch in {cell}/{attempt.name}: {field}")
        raw_stop = data.get("stop_reason")
        stop = raw_stop if official else data["status"]
        trajectories = list(attempt.glob("harbor/trial/*/agent/trajectory.json"))
        turns = read(trajectories[0])["summary"]["turns"] if len(trajectories) == 1 else None
        rows.append(dict(
            cohort=cohort, cell=cell, attempt=attempt.name, task=task, model=model,
            config=preset, effort="high", revision=REVISION, task_digest=meta["task_digest"],
            budget_seconds=policy["active_seconds"] if policy else 1500,
            max_turns=policy["max_turns"] if policy else 30,
            resources="declared_limits" if policy else "ignore_cpu_memory",
            official=int(official), reward=reward if official else None, endpoint_reward=reward,
            tests_passed=passed if tests else None, tests_total=tests if tests else None,
            frac=passed/tests if tests else None, stop=stop if stop in STOPS else "other",
            recorded_stop=raw_stop if raw_stop in STOPS else "other",
            turns=turns, shell_actions=data.get("tool_calls"), calls=usage.get("calls"),
            failed_commands=data.get("failed_tool_calls"),
            active_seconds=data.get("active_seconds"), trial_seconds=data.get("trial_execution_seconds"),
            quota_seconds=data.get("quota_seconds"), quota_retry_seconds=data.get("quota_retry_seconds"),
            snapshot_seconds=data.get("snapshot_seconds"),
            uncached_input=totals["in_tok"]-totals["cache_read"],
            **{key: totals[key] for key in ("in_tok", "cache_read", "cache_write", "out_tok",
                                          "reasoning_tok", "missing_usage_calls", "logged_calls")}
        ))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=HERE / "results.csv")
    args = parser.parse_args()
    rows = collect(args.runs / "research-eval-pilot", "pilot")
    rows += collect(args.runs / "research-eval-horizon-exploratory", "horizon")
    pending = set((cohort, task, model, preset) for cohort, tasks in COHORTS.items()
                  for task in tasks for model in MODELS for preset in PRESETS)
    for row in rows:
        if row["official"]:
            pending.remove((row["cohort"], row["task"], row["model"], row["config"]))
    with args.output.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{sum(r['official'] for r in rows)} scored, {sum(not r['official'] for r in rows)} interrupted")
    print("Pending:", sorted(pending))


if __name__ == "__main__":
    main()
