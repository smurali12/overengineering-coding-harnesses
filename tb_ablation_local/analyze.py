#!/usr/bin/env python3
"""Analyze trajectories and results for tb_ablation_local."""

import csv
import json
import math
import random
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
JOBS_DIR = ROOT / "jobs"
FIG_DIR = ROOT / "figures"

WRITE_PAT = re.compile(
    r"(?:^|[;&|\s])(?:cat\s*>|tee\s|sed\s+-i|mv\s|cp\s|rm\s|mkdir\s|touch\s|chmod\s|"
    r"python3?\s+/app/(?:dedup|clean_sales|migrate)\.py)|<<\s*['\"]?\w+['\"]?\s*>",
    re.M,
)
SPEC_PAT = re.compile(r"(README\.md|SPEC\.md|DESIGN\.md|POLICY\.md|schema\.md|validator\.py)", re.I)
READ_PAT = re.compile(r"\b(ls|find|head|tail|cat|grep|rg|wc|sed\s+-n|sqlite3|file|stat|pytest|python3?\s+-m\s+pytest)\b")
BOUNDED_PAT = re.compile(r"\b(head|tail|grep|rg|wc|sed\s+-n|awk|gawk|jq)\b")
CHECK_PAT = re.compile(r"\b(pytest|validator\.py|sqlite3|cat|head|tail|jq|python3?|diff|ls|wc)\b")

COMPLETE_MODELS = [
    "llama-3.1-8b",
    "qwen2.5-7b",
    "gemma-2-9b",
    "qwen3-4b-2507",
    "qwen3.5-4b",
    "qwen3.5-9b",
    "gemma-4-e4b",
]
PRE_RL_MODELS = ["llama-3.1-8b", "qwen2.5-7b", "gemma-2-9b"]
MODERN_RL_MODELS = ["qwen3-4b-2507", "qwen3.5-4b", "qwen3.5-9b", "gemma-4-e4b"]
DISTILL_MODELS = ["r1-distill-llama-8b"]
ALL_MODELS_ORDER = PRE_RL_MODELS + DISTILL_MODELS + MODERN_RL_MODELS

TASKS_ORDER = [
    "rate_limiter_bugfix",
    "config_merge_bugfix",
    "markdown_toc_bugfix",
    "csv_cleaner_cli",
    "json_log_stats",
    "sqlite_dedup_cli",
    "interval_ledger_bugfix",
    "mini_http_router_fix",
]


def model_group(model: str) -> str:
    if model in PRE_RL_MODELS:
        return "pre_rl"
    if model in DISTILL_MODELS:
        return "rl_distill"
    return "modern_rl"


def is_write_cmd(cmd: str) -> bool:
    if not cmd:
        return False
    if "cat >" in cmd or "cat>>" in cmd or ">>" in cmd or ("open(" in cmd and ("'w'" in cmd or '"w"' in cmd)):
        return True
    if re.search(r"(?:^|\s)>\s*/", cmd) or re.search(r"cat\s+<<.*?>", cmd, re.S):
        return True
    return bool(WRITE_PAT.search(cmd))


def analyze_trajectory(traj_path: Path, res_path: Path) -> dict:
    tdata = json.loads(traj_path.read_text(encoding="utf-8"))
    rdata = json.loads(res_path.read_text(encoding="utf-8"))
    turns = [t for t in tdata["traj"] if t.get("type") == "turn"]
    cmd_turns = [t for t in turns if t.get("kind") == "cmd"]

    explored_first = 0
    if cmd_turns:
        c0 = cmd_turns[0].get("cmd") or ""
        explored_first = 1 if (not is_write_cmd(c0) and READ_PAT.search(c0)) else 0

    read_spec = 1 if any(SPEC_PAT.search(t.get("cmd") or "") for t in cmd_turns) else 0

    write_indices = [idx for idx, t in enumerate(turns) if t.get("kind") == "cmd" and is_write_cmd(t.get("cmd") or "")]
    verify_gate_idx = next((idx for idx, t in enumerate(turns) if t.get("verify_gate")), None)

    spontaneous_verify = 0
    verified_after_last_edit = 0
    if write_indices:
        last_w = write_indices[-1]
        pre_gate_end = verify_gate_idx if verify_gate_idx is not None else len(turns)
        post_pre_gate = [t for t in turns[last_w + 1 : pre_gate_end] if t.get("kind") == "cmd"]
        if any(CHECK_PAT.search(t.get("cmd") or "") for t in post_pre_gate):
            spontaneous_verify = 1
        post_all = [t for t in turns[last_w + 1 :] if t.get("kind") == "cmd"]
        if any(CHECK_PAT.search(t.get("cmd") or "") for t in post_all):
            verified_after_last_edit = 1

    bounded_output_used = 1 if any(BOUNDED_PAT.search(t.get("cmd") or "") for t in cmd_turns) else 0
    huge_raw_dumps = sum(1 for t in cmd_turns if (t.get("raw_len") or 0) > 15000)

    n_errors = 0
    n_adjusted = 0
    n_recovered = 0
    for idx, t in enumerate(cmd_turns):
        if (t.get("return_code") or 0) != 0:
            n_errors += 1
            if idx + 1 < len(cmd_turns):
                nxt = cmd_turns[idx + 1]
                if (nxt.get("cmd") or "").strip() != (t.get("cmd") or "").strip():
                    n_adjusted += 1
                if any((cmd_turns[j].get("return_code") or 0) == 0 for j in range(idx + 1, min(len(cmd_turns), idx + 3))):
                    n_recovered += 1

    no_block_turns = sum(1 for t in turns if t.get("kind") == "none")
    multi_block_turns = sum(
        1 for t in turns if t.get("kind") == "multi_rejected" or (t.get("n_blocks") or 1) > 1
    )
    bad_proto_turns = no_block_turns + multi_block_turns
    total_turns = len(turns)
    protocol_compliance = round(1.0 - (bad_proto_turns / total_turns), 4) if total_turns else 0.0

    premature_done = 1 if (rdata.get("stop_reason") == "done" and float(rdata.get("reward", 0.0)) < 1.0) else 0

    u = rdata.get("usage") or {}
    return {
        "model": rdata["model"],
        "era": model_group(rdata["model"]),
        "raw_era": rdata["era"],
        "config": rdata["config"],
        "task": rdata["task"],
        "passed": rdata.get("passed", 0),
        "total": rdata.get("total", 6),
        "frac": rdata.get("frac", 0.0),
        "reward": rdata.get("reward", 0.0),
        "turns": rdata.get("turns", 0),
        "cmd_turns": len(cmd_turns),
        "no_block_turns": no_block_turns,
        "multi_block_turns": u.get("multi_block_turns", multi_block_turns),
        "protocol_compliance": protocol_compliance,
        "stop_reason": rdata.get("stop_reason", ""),
        "wall_sec": rdata.get("wall_sec", 0.0),
        "prompt_tokens": u.get("prompt_tokens", 0),
        "completion_tokens": u.get("completion_tokens", 0),
        "reasoning_chars": u.get("reasoning_chars", 0),
        "readonly_ok": 1 if rdata.get("readonly_ok", False) else 0,
        "explored_first": explored_first,
        "read_spec": read_spec,
        "spontaneous_verify": spontaneous_verify,
        "verified_after_last_edit": verified_after_last_edit,
        "has_edit": 1 if write_indices else 0,
        "bounded_output_used": bounded_output_used,
        "huge_raw_dumps": huge_raw_dumps,
        "n_errors": n_errors,
        "n_adjusted": n_adjusted,
        "n_recovered": n_recovered,
        "premature_done": premature_done,
        "ctx_trimmed_turns": u.get("ctx_trimmed_turns", 0),
        "empty_content_after_reasoning": u.get("empty_content_after_reasoning", 0),
        "error": rdata.get("error") or "",
    }


def load_all() -> list[dict]:
    rows = []
    if not JOBS_DIR.exists():
        return rows
    for jd in sorted(JOBS_DIR.iterdir()):
        if not jd.is_dir():
            continue
        tp = jd / "trajectory.json"
        rp = jd / "result.json"
        if tp.exists() and rp.exists():
            rows.append(analyze_trajectory(tp, rp))
    return rows


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def exact_sign_test_p(wins_a: int, wins_b: int) -> float:
    n = wins_a + wins_b
    if n == 0:
        return 1.0
    k = min(wins_a, wins_b)
    tail = sum(math.comb(n, i) for i in range(0, k + 1)) / (2 ** n)
    return min(1.0, 2.0 * tail)


def paired_perm_p(diffs: list[float], n_perm: int = 20000, seed: int = 42) -> float:
    if not diffs:
        return 1.0
    obs = abs(mean(diffs))
    rng = random.Random(seed)
    ge = 0
    for _ in range(n_perm):
        s = sum(d if rng.random() < 0.5 else -d for d in diffs) / len(diffs)
        if abs(s) >= obs - 1e-12:
            ge += 1
    return (ge + 1) / (n_perm + 1)


def did_perm_p(diffs_a: list[float], diffs_b: list[float], n_perm: int = 20000, seed: int = 42) -> float:
    if not diffs_a or not diffs_b:
        return 1.0
    obs = abs(mean(diffs_a) - mean(diffs_b))
    combined = diffs_a + diffs_b
    n_a = len(diffs_a)
    rng = random.Random(seed)
    ge = 0
    for _ in range(n_perm):
        rng.shuffle(combined)
        stat = abs(mean(combined[:n_a]) - mean(combined[n_a:]))
        if stat >= obs - 1e-12:
            ge += 1
    return (ge + 1) / (n_perm + 1)


def summarize_pairs(rows: list[dict], models: list[str]):
    by_key = {(r["model"], r["config"], r["task"]): r for r in rows}
    diffs = []
    wf = wb = ties = 0
    tok_f = tok_b = 0
    turns_f, turns_b = [], []
    done_f = done_b = 0
    for m in models:
        for t in TASKS_ORDER:
            rf = by_key.get((m, "full", t))
            rb = by_key.get((m, "bare", t))
            if rf and rb:
                d = rf["frac"] - rb["frac"]
                diffs.append(d)
                if d > 1e-9:
                    wf += 1
                elif d < -1e-9:
                    wb += 1
                else:
                    ties += 1
                tok_f += rf["prompt_tokens"] + rf["completion_tokens"]
                tok_b += rb["prompt_tokens"] + rb["completion_tokens"]
                turns_f.append(rf["turns"])
                turns_b.append(rb["turns"])
                if rf["stop_reason"] == "done":
                    done_f += 1
                if rb["stop_reason"] == "done":
                    done_b += 1
    return {
        "n_pairs": len(diffs),
        "diffs": diffs,
        "wf": wf,
        "wb": wb,
        "ties": ties,
        "tok_ratio": (tok_b / tok_f * 100.0) if tok_f else 0.0,
        "tok_f": tok_f,
        "tok_b": tok_b,
        "mean_turns_f": mean(turns_f),
        "mean_turns_b": mean(turns_b),
        "done_f": done_f,
        "done_b": done_b,
    }


def print_tables(rows: list[dict]):
    by_key = {(r["model"], r["config"], r["task"]): r for r in rows}
    present_models = [m for m in ALL_MODELS_ORDER if any(r["model"] == m for r in rows)]

    print("\n=== 1. PER-MODEL FULL vs BARE SUMMARY ===")
    hdr = (
        f"{'model':20s} {'group':10s} | {'full (solves)':15s} | {'bare (solves)':15s} | "
        f"{'Δ(F-B)':8s} | {'W-L-T':7s} | {'B/F tok':7s} | {'turns F/B':9s}"
    )
    print(hdr)
    print("-" * len(hdr))
    for m in present_models:
        grp = model_group(m)
        rf_all = [r for r in rows if r["model"] == m and r["config"] == "full"]
        rb_all = [r for r in rows if r["model"] == m and r["config"] == "bare"]
        f_str = (
            f"{mean([r['frac'] for r in rf_all])*100:5.1f}% ({sum(1 for r in rf_all if r['reward']==1)}/{len(rf_all)})"
            if rf_all else "-"
        )
        b_str = (
            f"{mean([r['frac'] for r in rb_all])*100:5.1f}% ({sum(1 for r in rb_all if r['reward']==1)}/{len(rb_all)})"
            if rb_all else "-"
        )
        ps = summarize_pairs(rows, [m])
        if ps["n_pairs"] > 0:
            delta = mean(ps["diffs"]) * 100
            d_str = f"{delta:+6.1f}pp"
            wlt = f"{ps['wf']}-{ps['wb']}-{ps['ties']}"
            tr = f"{ps['tok_ratio']:5.0f}%"
            tfb = f"{ps['mean_turns_f']:4.1f}/{ps['mean_turns_b']:4.1f}"
        else:
            d_str, wlt, tr, tfb = "-", "-", "-", f"{mean([r['turns'] for r in rf_all]):4.1f}/-"
        print(f"{m:20s} {grp:10s} | {f_str:15s} | {b_str:15s} | {d_str:8s} | {wlt:7s} | {tr:7s} | {tfb:9s}")

    print("\n=== 2. BALANCED GROUP AGGREGATES & STATISTICAL TESTS (56 MATCHED PAIRS) ===")
    pre_ps = summarize_pairs(rows, PRE_RL_MODELS)
    mod_ps = summarize_pairs(rows, MODERN_RL_MODELS)
    for name, ms, ps in [
        ("Pre-RL (3 labs)", PRE_RL_MODELS, pre_ps),
        ("Direct Modern RL (2 labs)", MODERN_RL_MODELS, mod_ps),
    ]:
        rf_all = [r for r in rows if r["model"] in ms and r["config"] == "full"]
        rb_all = [r for r in rows if r["model"] in ms and r["config"] == "bare"]
        f_avg = mean([r["frac"] for r in rf_all]) * 100
        b_avg = mean([r["frac"] for r in rb_all]) * 100
        f_sol = sum(1 for r in rf_all if r["reward"] == 1)
        b_sol = sum(1 for r in rb_all if r["reward"] == 1)
        p_sign = exact_sign_test_p(ps["wf"], ps["wb"])
        p_perm = paired_perm_p(ps["diffs"])
        print(
            f"{name:26s}: n={ps['n_pairs']} pairs | full={f_avg:5.1f}% ({f_sol}/{len(rf_all)}), "
            f"bare={b_avg:5.1f}% ({b_sol}/{len(rb_all)}) | Δ={f_avg-b_avg:+5.1f}pp | "
            f"W-L-T={ps['wf']}-{ps['wb']}-{ps['ties']} (sign p={p_sign:.4g}, perm p={p_perm:.4g}) | "
            f"bare/full tok={ps['tok_ratio']:.0f}% | turns={ps['mean_turns_f']:.1f}/{ps['mean_turns_b']:.1f} | "
            f"DONE={ps['done_f']}/{ps['n_pairs']} vs {ps['done_b']}/{ps['n_pairs']}"
        )
    p_did = did_perm_p(pre_ps["diffs"], mod_ps["diffs"])
    did_val = (mean(pre_ps["diffs"]) - mean(mod_ps["diffs"])) * 100
    print(f"Difference-in-Differences (Δ_PreRL - Δ_ModernRL) = {did_val:+.1f}pp (permutation p={p_did:.4g})")

    print("\n=== 3. WITHIN-FAMILY & SAME-BASE CONTROLS ===")
    for label, ms in [
        ("Qwen 2.5-7B (Pre-RL)", ["qwen2.5-7b"]),
        ("Qwen 3 / 3.5 (Modern RL)", ["qwen3-4b-2507", "qwen3.5-4b", "qwen3.5-9b"]),
        ("Gemma 2-9B (Pre-RL)", ["gemma-2-9b"]),
        ("Gemma 4-E4B (Modern RL)", ["gemma-4-e4b"]),
    ]:
        rf = [r for r in rows if r["model"] in ms and r["config"] == "full"]
        rb = [r for r in rows if r["model"] in ms and r["config"] == "bare"]
        ps = summarize_pairs(rows, ms)
        print(
            f"{label:28s}: full={mean([r['frac'] for r in rf])*100:5.1f}% ({sum(1 for r in rf if r['reward']==1)}/{len(rf)}) | "
            f"bare={mean([r['frac'] for r in rb])*100:5.1f}% ({sum(1 for r in rb if r['reward']==1)}/{len(rb)}) | "
            f"Δ={mean(ps['diffs'])*100:+5.1f}pp | W-L-T={ps['wf']}-{ps['wb']}-{ps['ties']} | B/F tok={ps['tok_ratio']:.0f}%"
        )

    # Same-base diagnostic on the 6 shared full tasks
    r1_tasks = [r["task"] for r in rows if r["model"] == "r1-distill-llama-8b" and r["config"] == "full"]
    if r1_tasks:
        ll_sub = [by_key[("llama-3.1-8b", "full", t)] for t in r1_tasks if ("llama-3.1-8b", "full", t) in by_key]
        r1_sub = [by_key[("r1-distill-llama-8b", "full", t)] for t in r1_tasks]
        print(
            f"Same-Base Llama-3.1-8B (6 shared full tasks): "
            f"Llama-3.1-8B-Instruct={mean([r['frac'] for r in ll_sub])*100:5.1f}% ({sum(1 for r in ll_sub if r['reward']==1)}/{len(ll_sub)}) vs "
            f"R1-Distill-Llama-8B={mean([r['frac'] for r in r1_sub])*100:5.1f}% ({sum(1 for r in r1_sub if r['reward']==1)}/{len(r1_sub)})"
        )

    print("\n=== 4. PER-TASK BREAKDOWN (PRE-RL vs DIRECT MODERN RL) ===")
    print(f"{'task':24s} | {'PreRL F/B (Δ)':22s} | {'ModRL F/B (Δ)':22s}")
    print("-" * 74)
    for t in TASKS_ORDER:
        pf = mean([by_key[(m, "full", t)]["frac"] for m in PRE_RL_MODELS if (m, "full", t) in by_key]) * 100
        pb = mean([by_key[(m, "bare", t)]["frac"] for m in PRE_RL_MODELS if (m, "bare", t) in by_key]) * 100
        mf = mean([by_key[(m, "full", t)]["frac"] for m in MODERN_RL_MODELS if (m, "full", t) in by_key]) * 100
        mb = mean([by_key[(m, "bare", t)]["frac"] for m in MODERN_RL_MODELS if (m, "bare", t) in by_key]) * 100
        print(f"{t:24s} | {pf:5.1f}% / {pb:5.1f}% ({pf-pb:+5.1f}) | {mf:5.1f}% / {mb:5.1f}% ({mf-mb:+5.1f})")

    print("\n=== 5. SPONTANEOUS HARNESS BEHAVIORS (BALANCED PRE-RL vs DIRECT MODERN RL + R1 DIAGNOSTIC) ===")
    beh_cols = [
        ("explored_first", "explore_1st"),
        ("read_spec", "read_spec"),
        ("spontaneous_verify", "spont_verif"),
        ("protocol_compliance", "proto_comp"),
        ("premature_done", "prem_done"),
        ("readonly_ok", "ro_ok"),
    ]
    print(f"{'group':11s} {'config':6s} {'n':3s} | " + " | ".join(f"{lbl:11s}" for _, lbl in beh_cols) + " | multi_blk | err_adj_rate")
    for grp in ["pre_rl", "modern_rl", "rl_distill"]:
        for c in ["full", "bare"]:
            rs = [r for r in rows if r["era"] == grp and r["config"] == c]
            if not rs:
                continue
            vals = []
            for k, _ in beh_cols:
                if k == "spontaneous_verify":
                    ed = [r[k] for r in rs if r["has_edit"] == 1]
                    vals.append(f"{mean(ed)*100:5.1f}% ({len(ed)})".ljust(11) if ed else "N/A".ljust(11))
                else:
                    vals.append(f"{mean([r[k] for r in rs])*100:5.1f}%".ljust(11))
            mb = sum(r["multi_block_turns"] for r in rs)
            tot_err = sum(r["n_errors"] for r in rs)
            tot_adj = sum(r["n_adjusted"] for r in rs)
            adj_str = f"{tot_adj}/{tot_err} ({tot_adj/tot_err*100:.0f}%)" if tot_err else "0/0"
            print(f"{grp:11s} {c:6s} {len(rs):3d} | " + " | ".join(vals) + f" | {mb:9d} | {adj_str}")


def make_plots(rows: list[dict]):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
    except Exception as e:
        print(f"Skipping plots (matplotlib unavailable): {e}")
        return

    FIG_DIR.mkdir(parents=True, exist_ok=True)
    by_key = {(r["model"], r["config"], r["task"]): r for r in rows}

    # Plot 1: 7 complete models full vs bare
    label_map = {
        "llama-3.1-8b": "Llama-3.1-8B\n(Pre-RL)",
        "qwen2.5-7b": "Qwen2.5-7B\n(Pre-RL)",
        "gemma-2-9b": "Gemma-2-9B\n(Pre-RL)",
        "qwen3-4b-2507": "Qwen3-4B-2507\n(Modern RL)",
        "qwen3.5-4b": "Qwen3.5-4B\n(Agentic RL)",
        "qwen3.5-9b": "Qwen3.5-9B\n(Agentic RL)",
        "gemma-4-e4b": "Gemma-4-E4B\n(Modern RL)",
    }
    present_complete = [m for m in COMPLETE_MODELS if any(r["model"] == m for r in rows)]
    labels = [label_map[m] for m in present_complete]
    colors = {"full": "#2b6cb0", "bare": "#ed8936"}

    fig, ax = plt.subplots(figsize=(11.5, 5.0), dpi=150)
    x = np.arange(len(present_complete))
    w = 0.34
    for idx, c in enumerate(["full", "bare"]):
        ys = [mean([r["frac"] * 100 for r in rows if r["model"] == m and r["config"] == c]) for m in present_complete]
        offset = (idx - 0.5) * w
        bars = ax.bar(x + offset, ys, width=w, label=c.upper(), color=colors[c], alpha=0.92)
        for b, y in zip(bars, ys):
            ax.text(b.get_x() + b.get_width() / 2, y + 1.5, f"{y:.1f}%", ha="center", va="bottom", fontsize=8)
    for idx, m in enumerate(present_complete):
        yf = mean([r["frac"] * 100 for r in rows if r["model"] == m and r["config"] == "full"])
        yb = mean([r["frac"] * 100 for r in rows if r["model"] == m and r["config"] == "bare"])
        ax.text(idx, max(yf, yb) + 8.0, f"Δ={yf-yb:+.1f}pp", ha="center", fontsize=8, fontweight="bold", color="#2d3748")
    ax.axvline(2.5, color="#718096", linestyle="--", linewidth=1.2)
    ax.text(1.0, 99, "Pre-RL Era (2024): Δ = +18.4 pp", ha="center", fontsize=9.5, fontweight="bold", color="#2d3748")
    ax.text(4.5, 99, "Direct Modern RL Era (2025–2026): Δ = +1.3 pp", ha="center", fontsize=9.5, fontweight="bold", color="#2d3748")
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=9)
    ax.set_ylabel("Mean Test Pass Rate (%)")
    ax.set_ylim(0, 108)
    ax.set_title("Harness Ablation (Full vs. Bare) Across Training Eras — 56 Matched Pairs (7 Models × 8 Tasks)")
    ax.legend(frameon=False, loc="upper left")
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "pass_rate_by_era_harness.png")
    plt.close(fig)

    # Plot 2: Behavioral telemetry
    fig, axes = plt.subplots(1, 2, figsize=(10.5, 4.5), dpi=150, sharey=True)
    beh_keys = [
        ("explored_first", "Explore First"),
        ("read_spec", "Read Spec"),
        ("spontaneous_verify", "Spont. Verify"),
        ("protocol_compliance", "Protocol Comp."),
    ]
    for ax, grp, title in zip(axes, ["pre_rl", "modern_rl"], ["Pre-RL Models (24 pairs)", "Direct Modern RL Models (32 pairs)"]):
        bx = np.arange(len(beh_keys))
        bw = 0.34
        for idx, c in enumerate(["full", "bare"]):
            rs = [r for r in rows if r["era"] == grp and r["config"] == c]
            ys = []
            for k, _ in beh_keys:
                if k == "spontaneous_verify":
                    ed = [r[k] * 100 for r in rs if r["has_edit"] == 1]
                    ys.append(mean(ed))
                else:
                    ys.append(mean([r[k] * 100 for r in rs]))
            offset = (idx - 0.5) * bw
            bars = ax.bar(bx + offset, ys, width=bw, label=c.upper(), color=colors[c], alpha=0.92)
            for b, y in zip(bars, ys):
                ax.text(b.get_x() + b.get_width() / 2, y + 1.5, f"{y:.0f}%", ha="center", va="bottom", fontsize=7.5)
        ax.set_xticks(bx)
        ax.set_xticklabels([lbl for _, lbl in beh_keys], fontsize=8.5, rotation=12)
        ax.set_title(title)
        ax.set_ylim(0, 114)
        ax.grid(axis="y", alpha=0.25)
    axes[0].set_ylabel("Behavioral Rate (%)")
    axes[1].legend(frameon=False, loc="lower right")
    fig.suptitle("Spontaneous Harness-Like Behaviors With (FULL) vs. Without (BARE) Guidance", fontsize=11)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "spontaneous_behaviors.png")
    plt.close(fig)

    # Plot 3: Delta heatmap (model x task)
    mat = np.zeros((len(present_complete), len(TASKS_ORDER)))
    for i, m in enumerate(present_complete):
        for j, t in enumerate(TASKS_ORDER):
            rf = by_key.get((m, "full", t))
            rb = by_key.get((m, "bare", t))
            if rf and rb:
                mat[i, j] = (rf["frac"] - rb["frac"]) * 100.0
    fig, ax = plt.subplots(figsize=(11.5, 4.8), dpi=150)
    im = ax.imshow(mat, cmap="RdBu", vmin=-100, vmax=100, aspect="auto")
    ax.set_xticks(np.arange(len(TASKS_ORDER)))
    ax.set_xticklabels([t.replace("_", "\n") for t in TASKS_ORDER], fontsize=8)
    ax.set_yticks(np.arange(len(present_complete)))
    ax.set_yticklabels([label_map[m].replace("\n", " ") for m in present_complete], fontsize=8.5)
    ax.axhline(2.5, color="#1a202c", linewidth=1.8)
    for i in range(len(present_complete)):
        for j in range(len(TASKS_ORDER)):
            v = mat[i, j]
            col = "white" if abs(v) > 55 else "black"
            ax.text(j, i, f"{v:+.0f}", ha="center", va="center", fontsize=8, color=col, fontweight="bold" if abs(v) >= 50 else "normal")
    cbar = fig.colorbar(im, ax=ax, shrink=0.85)
    cbar.set_label("Δ(FULL - BARE) Pass Rate (pp)")
    ax.set_title("Per-Task Harness Benefit Δ(FULL - BARE) Across All 56 Matched Pairs")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "delta_heatmap.png")
    plt.close(fig)
    print(f"Saved 3 plots to {FIG_DIR}")


def main():
    rows = load_all()
    if not rows:
        print("No jobs found yet.")
        return
    csv_path = ROOT / "results.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} rows to {csv_path}")
    print_tables(rows)
    make_plots(rows)


if __name__ == "__main__":
    main()
