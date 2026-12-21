"""Read-only matched full/bare analysis of a ResearchEval replication run."""
import argparse
import json
from pathlib import Path

from .runner import matrix


def measures(row):
    usage = row.get("usage", {})
    available = usage and not usage.get("missing_usage_calls") and usage.get("calls", 0)
    inputs = usage.get("input_total") if available else None
    output = usage.get("output") if available else None
    report = row.get("verifier_reports", {}).get("ctrf.json", {}).get("summary", {})
    return {
        "success": int(row["rewards"]["reward"] >= 1),
        "test_fraction": report["passed"] / report["tests"] if report.get("tests") else None,
        "tests": report.get("tests"), "passed": report.get("passed"),
        "input": inputs, "output": output,
        "tokens": inputs + output if inputs is not None and output is not None else None,
        "tool_calls": row.get("tool_calls"), "failed_tool_calls": row.get("failed_tool_calls"),
        "active_seconds": row.get("active_seconds"),
        "trial_execution_seconds": row.get("trial_execution_seconds"),
    }


def ratio(bare, full):
    return bare / full if bare is not None and full else None


def analyze(root):
    config = json.loads((root / "manifest.json").read_text())["config"]
    if config.get("harness") != "research_eval":
        raise ValueError("Expected a ResearchEval replication run")
    cells, missing, incomplete = {}, [], []
    for index, key in enumerate(matrix(config)):
        task, model, preset, effort, trial = key
        cell = root / f"{index:04d}"
        for attempt in sorted(cell.glob("attempt-*")):
            path = attempt / "outcome.json"
            status = json.loads(path.read_text())["status"] if path.exists() else "unfinished"
            if status != "scored":
                incomplete.append({"cell": index, "attempt": attempt.name, "status": status})
        marker = cell / "complete.json"
        if not marker.exists():
            missing.append(key)
            continue
        row = json.loads(marker.read_text())
        if row.get("status") != "scored" or "reward" not in row.get("rewards", {}):
            missing.append(key)
            continue
        cells.setdefault((model, task, effort, trial), {})[preset] = measures(row)
    groups = {}
    for (model, task, effort, trial), values in cells.items():
        if not {"full", "bare"} <= values.keys():
            continue
        full, bare = values["full"], values["bare"]
        group = groups.setdefault((model, effort), [])
        group.append({"task": task, "trial": trial, "full": full, "bare": bare,
                      "token_ratio_bare_over_full": ratio(bare["tokens"], full["tokens"]),
                      "full_minus_bare_success": full["success"] - bare["success"]})

    comparisons = []
    for (model, effort), pairs in groups.items():
        summary = {"model": model, "effort": effort, "matched_pairs": pairs,
                   "full_minus_bare_success": sum(p["full_minus_bare_success"] for p in pairs) / len(pairs)}
        for metric in ("success", "test_fraction", "tool_calls", "failed_tool_calls", "active_seconds",
                       "trial_execution_seconds", "tokens", "input", "output"):
            valid = [p for p in pairs if all(p[c][metric] is not None for c in ("full", "bare"))]
            full = sum(p["full"][metric] for p in valid)
            bare = sum(p["bare"][metric] for p in valid)
            result = {"pairs": len(valid), "full_mean": full / len(valid) if valid else None,
                      "bare_mean": bare / len(valid) if valid else None}
            if metric in {"tokens", "input", "output"}:
                result["savings"] = 1 - bare / full if full else None
            summary[metric] = result
        comparisons.append(summary)
    return {"comparisons": comparisons, "missing_cells": missing, "incomplete_attempts": incomplete}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(analyze(parser.parse_args().run), indent=2))
