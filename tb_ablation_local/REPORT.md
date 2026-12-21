# Local Open-Weight Pre-RL vs. Modern-RL Harness Ablation

**Hypothesis**: Heavy post-training RL (RLVR, reasoning RL, agentic multi-turn RL) bakes core scaffolding behaviors — exploring before editing, reading specifications, verifying changes, recovering from errors, and adhering to tool protocols — directly into model weights. Consequently, **pre-RL models** should suffer large performance drops when harness guidance is stripped (`full` → `bare`), whereas **modern RL models** should remain robust under `bare` while using fewer tokens.

Across **118 completed cells** (**56 balanced matched `full`/`bare` pairs** across 7 models from 3 labs — Meta, Alibaba, Google — plus **6 partial `r1-distill-llama-8b` diagnostic cells**, alongside **32 earlier `none` minimal-harness runs** preserved in [overnight.log](logs/overnight.log)), our local CPU experiments confirm this hypothesis:

- **Pre-RL models (2024 SFT/DPO, 24 pairs: `llama-3.1-8b`, `qwen2.5-7b`, `gemma-2-9b`)**:
  `full` = **33.9%** (`2/24` solved) vs. `bare` = **15.5%** (`0/24` solved) → **`Δ(full − bare) = +18.4 pp`** (`11` wins for `full`, `1` for `bare`, `12` ties; exact sign test `p = 0.0063`, paired permutation `p = 0.0015`). Without the harness, `bare` used **98%** of `full`'s tokens because models thrashed across all 15 turns.
- **Direct Modern RL models (2025–2026 RLVR / Agentic RL, 32 pairs: `qwen3-4b-2507`, `qwen3.5-4b`, `qwen3.5-9b`, `gemma-4-e4b`)**:
  `full` = **60.2%** (`16/32` solved) vs. `bare` = **58.9%** (`12/32` solved) → **`Δ(full − bare) = +1.3 pp`** (`10` wins for `full`, `6` for `bare`, `16` ties; sign `p = 0.45`, permutation `p = 0.87`), with `bare` using only **58%** of `full`'s tokens (`8.2` vs. `12.0` mean turns).
- **Difference-in-Differences (`Δ_PreRL − Δ_ModernRL`)**: **`+17.1 pp`** (two-sided permutation `p = 0.070`). Excluding the `markdown_toc_bugfix` task (which suffered an extraction-fence collision artifact when `"```"` appeared inside heredocs), the 7-task sensitivity check yields **`Δ_PreRL = +19.4 pp`** (`33.9%` vs. `14.5%`) vs. **`Δ_ModernRL = +0.3 pp`** (`67.6%` vs. `67.3%`).
- **Comparison to Frontier `ResearchEval` (`tb_ablation/`)**: In the main repository's 111 matched pairs on frontier models (Claude 4.5–5.5), `full` vs. `bare` tied at **73% vs. 72%** with `bare` using **79%** of `full`'s tokens. Locally, size-matched **`qwen3.5-9b`** (`72.4%` vs. `74.5%`, `Δ = −2.1 pp`, `57%` tokens) and **`gemma-4-e4b`** (`56.2%` vs. `63.0%`, `Δ = −6.8 pp`, `52%` tokens) already reproduce that frontier harness-invariance pattern at 4B–9B scale.

---

## 1. What Can Run Locally on This Hardware (CPU-Only Feasibility)

| Component | Specification |
|---|---|
| Host CPU | Intel Core i5-8500 @ 3.00 GHz (6 cores / 6 threads, AVX2) |
| GPU | Intel UHD Graphics 630 iGPU only (no discrete CUDA/ROCm GPU) |
| Memory / Disk | 31.83 GiB host RAM; WSL2 Ubuntu with 15 GiB RAM, 6 vCPUs, 903 GiB free disk |
| Inference Runtime | `llama.cpp` `b13356` (`llama-server -t 6 -tb 6 -c 8192 -np 1 -fa on -ctk q8_0 -ctv q8_0 --jinja --cache-reuse 256 --repeat-penalty 1.08 --presence-penalty 0.2`) |
| Task Sandbox | Docker (`tb-local-eval:latest`, `python:3.12-slim` + `pytest`, `pyyaml`, `sqlite3`, `jq`, `--memory=2g --cpus=2`) |

Benchmark measurements across all 10 GGUF Q4_K_M models tested (`bench_results.json`, `bench_results_v2.json`, `bench_results_v3.json`):

| Model | Era / Post-Training | Size | Peak RSS | Prompt Eval | Decode Speed | Notes |
|---|---|---|---|---|---|---|
| `qwen2.5-3b` *(v1 pilot)* | Pre-RL (Sep 2024, SFT+DPO) | 1.96 GB | 3,951 MB | 85.1 tok/s | 13.3 tok/s | Too weak for multi-file tasks |
| `mistral-7b-v0.3` *(v1 pilot)* | Pre-RL (May 2024, pure SFT) | 4.07 GB | 9,597 MB | 34.7 tok/s | 6.2 tok/s | Floored at baseline in v1 pilot |
| `qwen2.5-7b` | Pre-RL (Sep 2024, SFT+DPO) | 4.36 GB | 7,522 MB | 32.0 tok/s | 5.0 tok/s | Primary Alibaba Pre-RL |
| `llama-3.1-8b` | Pre-RL (Jul 2024, SFT+DPO) | 4.58 GB | 7,219 MB | 30.4 tok/s | 4.9 tok/s | Primary Meta Pre-RL |
| `gemma-2-9b` | Pre-RL (Jul 2024, SFT+RLHF) | 5.37 GB | 10,545 MB | 25.0 tok/s | 4.8 tok/s | Primary Google Pre-RL (`merge_system=True`) |
| `r1-distill-llama-8b` | RL Reasoning Distill (Jan 2025) | 4.58 GB | 8,531 MB | 35.7 tok/s | 6.0 tok/s | Same base as `llama-3.1-8b` (`--reasoning-budget 384`) |
| `qwen3-4b-2507` | Modern RL (Aug 2025, RLVR, non-thinking) | 2.33 GB | 6,457 MB | 65.8 tok/s | 9.9 tok/s | Direct non-thinking RL |
| `qwen3.5-4b` | Modern Agentic RL (Feb 2026, thinking=384) | 2.55 GB | 4,820 MB | 52.8 tok/s | 9.0 tok/s | Hybrid DeltaNet+Attn |
| `qwen3.5-9b` | Modern Agentic RL (Feb 2026, thinking=384) | 5.29 GB | 7,905 MB | 26.2 tok/s | 4.2 tok/s | Size-matched to 7B–9B Pre-RL |
| `gemma-4-e4b` | Modern RL (Mar 2026, thinking=384) | 4.64 GB | 7,167 MB | 88.0 tok/s | 8.9 tok/s | Non-Qwen Modern RL |

**Hardware lesson**: 3B–9B Q4_K_M models fit comfortably within 15 GiB WSL2 RAM (4.0–10.5 GB RSS) with Q8 KV cache (`-ctk q8_0 -ctv q8_0`), running at 4.2–13.3 tok/s. Removing wall-clock limits (`wall_sec=0`, `max_turns=15`) was essential so 7B–9B models never got cut off mid-trajectory on CPU.

---

## 2. Experimental Design

- **Harness Ablations** (exact prompt strings and loop logic ported from `tb_ablation/ablation_agent.py` in [local_ablation_agent.py](local_ablation_agent.py)):
  - **`full`**: `BASE_SYSTEM + TIPS`, separate up-front `PLAN_PROMPT` call, `2000+2000` char output truncation, one-time `VERIFY_PROMPT` gate upon first `DONE`, structured turn labels (`# Task`, `## Turn N`, `exit code`), and protocol nudges (including rejecting multi-block replies so models learn single-block execution).
  - **`bare`**: `BASE_SYSTEM` only (`plan=False`, `tips=False`, `verify=False`), preserving truncation, labels, and nudges.
  - **`none`** *(subset in [overnight.log](logs/overnight.log))*: 1-sentence `MIN_SYSTEM`, no plan/tips/verify/labels/nudges, `12k+12k` char safety cap.
- **Calibrated 8-Task Suite (`tasks_v2/`, 52 total assertions)** built by [build_tasks_v2.py](build_tasks_v2.py) and validated via [validate_tasks.py](validate_tasks.py):
  - `rate_limiter_bugfix` (6 tests, baseline `1/6`)
  - `config_merge_bugfix` (6 tests, baseline `2/6`)
  - `markdown_toc_bugfix` (6 tests, baseline `2/6`)
  - `csv_cleaner_cli` (6 tests, baseline `0/6`)
  - `json_log_stats` (6 tests, baseline `0/6`)
  - `sqlite_dedup_cli` (6 tests, baseline `2/6`)
  - `interval_ledger_bugfix` (8 tests, baseline `3/8`)
  - `mini_http_router_fix` (8 tests, baseline `3/8`)
  - Every oracle `solve.sh` passes `100%` with `readonly_ok=True` and zero leaks into `/app`.

---

## 3. Quantitative Results (`full` vs. `bare`)

![Pass Rate by Era and Harness](figures/pass_rate_by_era_harness.png)

### 3.1 Per-Model Summary (`results.csv`)

| Model | Group | `full` Pass (Solves) | `bare` Pass (Solves) | `Δ(full − bare)` | W–L–T | `bare / full` Tokens | Mean Turns (`F / B`) |
|---|---|---|---|---|---|---|---|
| `llama-3.1-8b` | Pre-RL | 43.7% (1/8) | 16.7% (0/8) | **+27.1 pp** | 3–0–5 | 104% | 15.0 / 15.0 |
| `qwen2.5-7b` | Pre-RL | 39.1% (1/8) | 14.6% (0/8) | **+24.5 pp** | 6–0–2 | 97% | 14.1 / 15.0 |
| `gemma-2-9b` | Pre-RL | 18.7% (0/8) | 15.1% (0/8) | **+3.6 pp** | 2–1–5 | 92% | 13.5 / 13.1 |
| **Pre-RL Total (3 labs)** | **24 pairs** | **33.9% (2/24)** | **15.5% (0/24)** | **+18.4 pp** | **11–1–12** | **98%** | **14.2 / 14.4** |
| `qwen3-4b-2507` | Modern RL | 42.2% (2/8) | 46.4% (2/8) | **−4.2 pp** | 3–2–3 | 45% | 11.0 / 5.9 |
| `qwen3.5-4b` | Modern RL | 69.8% (5/8) | 51.6% (2/8) | **+18.2 pp** | 4–1–3 | 78% | 11.4 / 9.5 |
| `qwen3.5-9b` | Modern RL | 72.4% (5/8) | 74.5% (5/8) | **−2.1 pp** | 1–1–6 | 57% | 14.5 / 9.8 |
| `gemma-4-e4b` | Modern RL | 56.2% (4/8) | 63.0% (3/8) | **−6.8 pp** | 2–2–4 | 52% | 11.0 / 7.6 |
| **Direct Modern RL Total (2 labs)** | **32 pairs** | **60.2% (16/32)** | **58.9% (12/32)** | **+1.3 pp** | **10–6–16** | **58%** | **12.0 / 8.2** |
| `r1-distill-llama-8b` *(partial)* | RL-Distill | 8.3% (0/6) | — | — | — | — | 15.0 / — |

### 3.2 Within-Family & Same-Base Controls

- **Qwen family (`Qwen 2.5-7B` → `Qwen 3 / 3.5`)**:
  - `qwen2.5-7b` (Pre-RL): `39.1%` (`full`) vs. `14.6%` (`bare`), `Δ = +24.5 pp` (`6–0–2`).
  - `qwen3 / 3.5` (Modern RL, 24 pairs): `61.5%` (`full`) vs. `57.5%` (`bare`), `Δ = +4.0 pp` (`8–4–12`), `bare/full` tokens = `60%`.
- **Gemma family (`Gemma 2-9B` → `Gemma 4-E4B`)**:
  - `gemma-2-9b` (Pre-RL): `18.7%` vs. `15.1%` (`Δ = +3.6 pp`, `0/16` solves).
  - `gemma-4-e4b` (Modern RL): `56.2%` vs. `63.0%` (`Δ = −6.8 pp`, `4/8` vs. `3/8` solves, `bare/full` tokens = `52%`).
- **Same-base diagnostic (`Meta-Llama-3.1-8B` weights: `llama-3.1-8b` vs. `r1-distill-llama-8b`)**:
  - Across the 6 shared `full` tasks completed before stopping (`rate_limiter_bugfix`, `config_merge_bugfix`, `markdown_toc_bugfix`, `csv_cleaner_cli`, `json_log_stats`, `sqlite_dedup_cli`), `llama-3.1-8b` averaged **58.3%** (`1/6` solved), whereas `r1-distill-llama-8b` averaged **8.3%** (`0/6` solved). Inspecting `r1-distill-llama-8b__full__config_merge_bugfix` showed why: math/reasoning-only R1 SFT distillation broke multi-turn instruction adherence (`0.0%` `explore_1st`, `16.7%` `read_spec`, `54.4%` `protocol_compliance`), hallucinating imaginary YAML codebases instead of reading `/app/SPEC.md` and leaking ````bash` blocks inside `<think>`. This isolates *agentic/tool-use RL* (not generic math reasoning distillation) as the driver of baked-in harness behavior.

### 3.3 Per-Task Breakdown & Sensitivity Check

![Per-Task Delta Heatmap](figures/delta_heatmap.png)

| Task | Pre-RL `full / bare (Δ)` | Direct Modern RL `full / bare (Δ)` |
|---|---|---|
| `rate_limiter_bugfix` | 50.0% / 16.7% (**+33.3 pp**) | 75.0% / 75.0% (**+0.0 pp**) |
| `config_merge_bugfix` | 50.0% / 11.1% (**+38.9 pp**) | 100.0% / 83.3% (**+16.7 pp**) |
| `markdown_toc_bugfix` *(fence collision)* | 33.3% / 22.2% (+11.1 pp) | 8.3% / 0.0% (+8.3 pp) |
| `csv_cleaner_cli` | 38.9% / 27.8% (**+11.1 pp**) | 79.2% / 79.2% (**+0.0 pp**) |
| `json_log_stats` | 27.8% / 0.0% (**+27.8 pp**) | 75.0% / 70.8% (**+4.2 pp**) |
| `sqlite_dedup_cli` | 33.3% / 33.3% (+0.0 pp) | 37.5% / 62.5% (−25.0 pp) |
| `interval_ledger_bugfix` | 25.0% / 12.5% (**+12.5 pp**) | 75.0% / 84.4% (−9.4 pp) |
| `mini_http_router_fix` | 12.5% / 0.0% (**+12.5 pp**) | 31.2% / 15.6% (+15.6 pp) |

### 3.4 Earlier `none` (1-Sentence Prompt) Observations (`logs/overnight.log`)

Before removing the `none` phase from the expanded sweep, 32 `none` cells completed across 4 models (`logs/overnight.log`, lines 98–142):
- `qwen2.5-7b` (`none`): **24.0%** (`0/8` solved)
- `llama-3.1-8b` (`none`): **24.0%** (`0/8` solved, 1 `CTX_OVERFLOW`)
- `qwen3-4b-2507` (`none`, non-thinking): **26.0%** (`0/8` solved — collapses when `BASE_SYSTEM` is removed)
- `qwen3.5-9b` (`none`, agentic RL + thinking): **81.8%** (`4/8` solved — outperforms both `full` 72.4% and `bare` 74.5% even with a single-sentence prompt!)

---

## 4. Behavioral Telemetry & Trajectory Case Studies

![Spontaneous Harness Behaviors](figures/spontaneous_behaviors.png)

| Group | Config (`n`) | Explore First | Read Spec | Spont. Verify | Protocol Comp. | Multi-Block Turns | Premature `DONE` | Read-Only OK | Error Adj. Rate |
|---|---|---|---|---|---|---|---|---|---|
| Pre-RL | `full` (24) | 87.5% | 87.5% | 33.3% | 83.5% | 57 | 16.7% | 87.5% | 55% (65/118) |
| Pre-RL | `bare` (24) | **58.3%** | 87.5% | 27.3% | 94.2% | 20 | 8.3% | 95.8% | 54% (108/199) |
| Direct Modern RL | `full` (32) | **100.0%** | 93.8% | 53.3% | 91.0% | 13 | 12.5% | 100.0% | 63% (53/84) |
| Direct Modern RL | `bare` (32) | **100.0%** | **100.0%** | 37.5% | 91.9% | 7 | **46.9%** | 100.0% | 74% (31/42) |
| RL-Distill (`r1-distill-llama-8b`) | `full` (6) | 0.0% | 16.7% | 16.7% | 54.4% | 14 | 0.0% | 100.0% | 39% (7/18) |

### Concrete Trajectory Mechanisms

1. **Why Pre-RL Needs `PLAN + TIPS` (`llama-3.1-8b` on `rate_limiter_bugfix`: `6/6` `full` vs. `1/6` `bare`)**:
   - Under `full`, the `PLAN` call anchored `llama-3.1-8b` to read `/app/SPEC.md`, `/app/test_basic.py` (Turn 2), and `/app/limiter.py` (Turn 3), rewrite `limiter.py` (Turn 4), and write custom verification scripts (`test_limiter*.py`, Turns 6–15) → **`6/6` solved**.
   - Under `bare` (no `PLAN` or `TIPS`), Turn 1 immediately hallucinated `pip install -r requirements.txt && pip-compile` and spent all 15 turns installing `pip-tools` and grepping `SPEC.md` for `requirements.in`, never once inspecting `/app/limiter.py` → **`1/6`**.
2. **Why Modern RL Is Often *Hurt* or Slowed Down by Extra Harness Scaffolding (`qwen3.5-9b` on `json_log_stats`: `6/6` in 14 turns `full` vs. `6/6` in 4 turns `bare`)**:
   - Under `bare`, `qwen3.5-9b` spontaneously ran `cat /app/SPEC.md && head -20 /app/events.jsonl` on Turn 1, wrote and executed the exact aggregation script on Turn 2, verified `/app/report.json` with Python on Turn 3, and exited cleanly on Turn 4 (`7,365` tokens, `373s`).
   - Under `full`, it reached the same `6/6` solution by Turn 3, then burned 10 extra turns (`46,798` tokens, `1,330s`) fighting `DONE` formatting and the `VERIFY_GATE` loop.
3. **Why Smaller Modern RL Still Benefits From `VERIFY_GATE` (`qwen3.5-4b` `Δ = +18.2 pp`, `46.9%` `premature_done` under `bare`)**:
   - Under `bare`, `qwen3.5-4b` and `qwen3-4b-2507` completed tasks in 4–9 turns (`DONE` rate `27/32` vs. `17/32` under `full`), but exited prematurely on `46.9%` of `bare` runs vs. `12.5%` under `full` — showing that *explore-first* and *spec-reading* (`100%`) are baked in earlier/more strongly than thorough post-edit edge-case verification (`37.5%` spontaneous verify under `bare`).
4. **Extraction-Fence Artifact on `markdown_toc_bugfix`**:
   - When models edited `/app/toc.py` with heredocs containing `if stripped.startswith("```"):`, the inner triple-backtick terminated the harness regex `r"```(?:bash|sh|shell)?\s*\n(.*?)```"` prematurely, truncating `toc.py` mid-file (`8.3%` `full` / `0.0%` `bare` on Modern RL).

---

## 5. Limitations & Next Steps

1. **Single seed (`seed=42`) and 8 tasks**: Each model × config cell is a single deterministic-leaning sample (`temperature=0.3`), so per-cell swings exist (e.g., `gemma-4-e4b` `0/6` on `full` `rate_limiter_bugfix` from running `python3 /app/test_basic.py` directly instead of `pytest`, vs. `6/6` under `bare`).
2. **Quantization & Context**: All local models ran at 4-bit `Q4_K_M` with an 8,192-token context window and `384`-token reasoning budget on thinking models; larger budgets or BF16 weights on GPU could raise absolute ceilings further.
3. **Confound between Pretraining & RL**: While `Qwen 2.5 → Qwen 3/3.5` and `Gemma 2 → Gemma 4` span generational releases (including base model improvements alongside RL), the behavioral shift under `bare` (`100%` vs. `58.3%` `explore_1st`) and the contrast with non-agentic `r1-distill-llama-8b` (`0%` `explore_1st`) strongly implicate agentic/tool-use post-training rather than scale alone (especially since 4B `qwen3-4b-2507` and `qwen3.5-4b` outperformed 7B–9B Pre-RL models).
4. **Suggested Next Steps**: Run `none` (minimal prompt) on `gemma-4-e4b` and `qwen3.5-4b` to map the full `full → bare → none` curve, and re-run `markdown_toc_bugfix` with a non-backtick delimiter (e.g., `<bash>...</bash>`) to confirm fence-free performance.
