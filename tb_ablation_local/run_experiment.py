#!/usr/bin/env python3
"""Orchestrator for the local open-weight Pre-RL vs Modern-RL harness ablation."""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from local_ablation_agent import LocalAblationRunner

ROOT = Path(__file__).resolve().parent
TASKS_DIR = ROOT / "tasks_v2"
JOBS_DIR = ROOT / "jobs"
LLAMA_DIR = Path(os.path.expanduser("~/.cache/local_llm_eval/llama.cpp"))
SERVER_BIN = LLAMA_DIR / "llama-server"
MODELS_DIR = Path(os.path.expanduser("~/.cache/local_llm_eval/models"))

MODEL_SPECS = {
    "qwen2.5-7b": {
        "era": "pre_rl",
        "file": "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        "extra_args": [],
        "merge_system": False,
    },
    "llama-3.1-8b": {
        "era": "pre_rl",
        "file": "Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf",
        "extra_args": [],
        "merge_system": False,
    },
    "qwen3-4b-2507": {
        "era": "modern_rl",
        "file": "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        "extra_args": [],
        "merge_system": False,
    },
    "qwen3.5-4b": {
        "era": "modern_rl",
        "file": "Qwen3.5-4B-Q4_K_M.gguf",
        "extra_args": ["--reasoning-format", "deepseek", "--reasoning-budget", "384"],
        "merge_system": False,
    },
    "qwen3.5-9b": {
        "era": "modern_rl",
        "file": "Qwen3.5-9B-Q4_K_M.gguf",
        "extra_args": ["--reasoning-format", "deepseek", "--reasoning-budget", "384"],
        "merge_system": False,
    },
    "gemma-2-9b": {
        "era": "pre_rl",
        "file": "gemma-2-9b-it-Q4_K_M.gguf",
        "extra_args": [],
        "merge_system": True,
    },
    "gemma-4-e4b": {
        "era": "modern_rl",
        "file": "gemma-4-E4B-it-Q4_K_M.gguf",
        "extra_args": ["--reasoning-format", "deepseek", "--reasoning-budget", "384"],
        "merge_system": False,
    },
    "r1-distill-llama-8b": {
        "era": "modern_rl",
        "file": "DeepSeek-R1-Distill-Llama-8B-Q4_K_M.gguf",
        "extra_args": ["--reasoning-format", "deepseek", "--reasoning-budget", "384"],
        "merge_system": False,
    },
    # Legacy v1 pilot models kept for reference
    "qwen2.5-3b": {
        "era": "pre_rl",
        "file": "qwen2.5-3b-instruct-q4_k_m.gguf",
        "extra_args": [],
        "merge_system": False,
    },
    "mistral-7b-v0.3": {
        "era": "pre_rl",
        "file": "Mistral-7B-Instruct-v0.3-Q4_K_M.gguf",
        "extra_args": [],
        "merge_system": False,
    },
}

PRIMARY_MODELS = ["qwen2.5-7b", "llama-3.1-8b", "qwen3-4b-2507", "qwen3.5-9b"]
PHASE3_MODELS = ["gemma-2-9b", "gemma-4-e4b", "r1-distill-llama-8b"]
DEFAULT_TASKS = [
    "rate_limiter_bugfix",
    "config_merge_bugfix",
    "markdown_toc_bugfix",
    "csv_cleaner_cli",
    "json_log_stats",
    "sqlite_dedup_cli",
    "interval_ledger_bugfix",
    "mini_http_router_fix",
]


def is_clean_done(job_dir: Path) -> bool:
    rp = job_dir / "result.json"
    if not rp.exists():
        return False
    try:
        d = json.loads(rp.read_text(encoding="utf-8"))
        return (
            d.get("error") is None
            and "passed" in d
            and d.get("stop_reason") != "wall_clock"
        )
    except Exception:
        return False


def wait_health(port: int = 8080, timeout: int = 180) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("llama-server did not become healthy within timeout")


def start_server(model_name: str, port: int = 8080, reasoning_budget: int | None = None):
    spec = MODEL_SPECS[model_name]
    model_path = MODELS_DIR / spec["file"]
    extra = list(spec["extra_args"])
    if model_name in ("qwen3.5-4b", "qwen3.5-9b", "gemma-4-e4b", "r1-distill-llama-8b") and reasoning_budget is not None:
        extra = ["--reasoning-format", "deepseek", "--reasoning-budget", str(reasoning_budget)]
    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = str(LLAMA_DIR) + ":" + env.get("LD_LIBRARY_PATH", "")
    cmd = [
        str(SERVER_BIN),
        "-m", str(model_path),
        "-t", "6",
        "-tb", "6",
        "-c", "8192",
        "-np", "1",
        "-fa", "on",
        "-ctk", "q8_0",
        "-ctv", "q8_0",
        "--jinja",
        "--cache-reuse", "256",
        "--repeat-penalty", "1.08",
        "--presence-penalty", "0.2",
        "--port", str(port),
        "--host", "127.0.0.1",
    ] + extra

    log_path = ROOT / "logs"
    log_path.mkdir(parents=True, exist_ok=True)
    log_f = open(log_path / f"llama_server_{model_name}.log", "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdout=log_f, stderr=subprocess.STDOUT, env=env)
    try:
        wait_health(port=port, timeout=180)
    except Exception:
        proc.kill()
        log_f.close()
        raise
    return proc, log_f


def stop_server(proc, log_f):
    if proc is not None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    if log_f is not None:
        log_f.close()


def cleanup_containers():
    r = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "name=tbeval_"],
        capture_output=True,
        text=True,
    )
    ids = [x.strip() for x in r.stdout.splitlines() if x.strip()]
    if ids:
        subprocess.run(["docker", "rm", "-f"] + ids, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_model_cells(model_name: str, cells: list[tuple[str, str]], args, done_counter: list[int], total_cells: int):
    spec = MODEL_SPECS[model_name]
    print(f"\n=== Starting llama-server for {model_name} ({spec['era']}) [{len(cells)} cells] ===", flush=True)
    proc, log_f = start_server(model_name, port=args.port, reasoning_budget=args.reasoning_budget)
    by_cfg = {}
    try:
        for c, t in cells:
            done_counter[0] += 1
            jdir = JOBS_DIR / f"{model_name}__{c}__{t}"
            runner = LocalAblationRunner(
                model_name=model_name,
                era=spec["era"],
                config_name=c,
                task_dir=Path(args.tasks_dir) / t,
                job_dir=jdir,
                server_url=f"http://127.0.0.1:{args.port}/v1/chat/completions",
                max_turns=args.max_turns,
                wall_sec=args.wall_sec,
                cmd_timeout=args.cmd_timeout,
                merge_system_for_mistral=spec["merge_system"],
            )
            res = runner.run()
            by_cfg.setdefault(c, []).append(res)
            print(
                f"[{done_counter[0]:3d}/{total_cells}] {model_name}__{c}__{t} -> "
                f"{res.get('passed', 0)}/{res.get('total', 6)} ({res.get('frac', 0):.2f}) | "
                f"turns={res.get('turns')} | stop={res.get('stop_reason')} | "
                f"ro_ok={res.get('readonly_ok')} | wall={res.get('wall_sec')}s | "
                f"err={res.get('error')}",
                flush=True,
            )
    finally:
        stop_server(proc, log_f)
        cleanup_containers()

    # Concise per-model summary
    parts = []
    for c, rs in sorted(by_cfg.items()):
        avg = sum(r.get("frac", 0.0) for r in rs) / len(rs)
        sol = sum(1 for r in rs if r.get("reward", 0.0) == 1.0)
        parts.append(f"{c}={avg*100:.1f}% ({sol}/{len(rs)})")
    print(f"--- Summary {model_name}: " + " | ".join(parts) + " ---", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wave", choices=["gate", "phase1", "phase12", "phase3_controls", "overnight", "all", "custom"], default="overnight")
    ap.add_argument("--models", nargs="+", default=PRIMARY_MODELS)
    ap.add_argument("--configs", nargs="+", default=None)
    ap.add_argument("--tasks", nargs="+", default=DEFAULT_TASKS)
    ap.add_argument("--tasks-dir", default=str(TASKS_DIR))
    ap.add_argument("--max-turns", type=int, default=15)
    ap.add_argument("--wall-sec", type=float, default=0.0)
    ap.add_argument("--cmd-timeout", type=int, default=30)
    ap.add_argument("--reasoning-budget", type=int, default=384)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    # Build ordered phases: list of (phase_name, [(model, config, task), ...])
    phases = []
    if args.wave == "gate":
        phases.append(("gate", [
            ("qwen2.5-7b", c, t)
            for c in ["full", "bare"]
            for t in ["rate_limiter_bugfix", "csv_cleaner_cli"]
        ]))
    elif args.wave == "phase1":
        phases.append(("phase1_primary_full_bare", [
            (m, c, t)
            for m in PRIMARY_MODELS
            for c in ["full", "bare"]
            for t in args.tasks
        ]))
    elif args.wave in ("overnight", "phase12"):
        phases.append(("phase1_primary_full_bare", [
            (m, c, t)
            for m in PRIMARY_MODELS
            for c in ["full", "bare"]
            for t in args.tasks
        ]))
        phases.append(("phase2_qwen35_4b_full_bare", [
            ("qwen3.5-4b", c, t)
            for c in ["full", "bare"]
            for t in args.tasks
        ]))
    elif args.wave == "phase3_controls":
        phases.append(("phase3_cross_family_and_same_base", [
            (m, c, t)
            for m in PHASE3_MODELS
            for c in ["full", "bare"]
            for t in args.tasks
        ]))
    else:
        cfgs = args.configs or ["full", "bare"]
        phases.append((args.wave, [
            (m, c, t)
            for m in args.models
            for c in cfgs
            for t in args.tasks
        ]))

    # Filter already-done
    filtered_phases = []
    total_pending = 0
    for pname, cells in phases:
        pend = [
            (m, c, t) for (m, c, t) in cells
            if args.force or not is_clean_done(JOBS_DIR / f"{m}__{c}__{t}")
        ]
        if pend:
            filtered_phases.append((pname, pend))
            total_pending += len(pend)

    print(f"Wave={args.wave} | Pending cells={total_pending}", flush=True)
    if not filtered_phases:
        return

    cleanup_containers()
    done_counter = [0]
    for pname, pend in filtered_phases:
        print(f"\n================ PHASE: {pname} ({len(pend)} cells) ================", flush=True)
        # Group by model in phase order so each model loads once per phase
        seen_models = []
        for m, _, _ in pend:
            if m not in seen_models:
                seen_models.append(m)
        for m in seen_models:
            m_cells = [(c, t) for (mm, c, t) in pend if mm == m]
            run_model_cells(m, m_cells, args, done_counter, total_pending)


if __name__ == "__main__":
    main()
