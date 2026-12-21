# Reproducing the Sol/Luna results

## Public analysis

Run from the repository root with Python 3.12. The analysis uses the included CSV files and the two previously published OpenCode datasets in this repository. It needs no Codex installation, network, Docker, subscription or model access. Use an environment with NumPy 2.4.4, pandas 3.0.2, Matplotlib 3.10.9, Pillow 12.2.0 and markdown-it-py 4.2.0. Keep assertions enabled.

```sh
cd analysis/native-codex-sol-luna &&
python3 -B analyze.py &&
python3 -B figures.py &&
python3 -B render.py &&
python3 -B checks.py
```

The scripts regenerate the paired tables, statistical contrasts, sensitivity analyses, six PNG/PDF pairs and HTML. Open `report.html` alongside the `figures/` directory. Different platforms or fonts can change the image bytes. The checks validate the allocations, source counts, accounting, matched effects, report tables and asset references. The HTML includes a listing of the 36 pairs in fixed execution order.

## Method

Each of the six parley6 tasks has one observation at each model × effort × preset combination. Within a task, Sol precedes Luna, with low, medium and high effort in order. Full runs first on odd-numbered tasks and bare first on even-numbered ones. The runner preserves the native Codex loop and the original full and bare settings in [presets.py](../../tb_native/presets.py). The task executes commands remotely from a separate controller. The independent Harbor verifier runs after the agent. This design bundles base text, tool exposure and supporting instructions.

For each outcome, subtract bare from full within task, model and effort. Model and effort interactions subtract those paired contrasts on the same tasks. The unit of resampling is the task. For each of the 46,656 possible ordered resamples of six tasks, include all associated settings. Take inverse empirical CDF percentiles at 2.5% and 97.5%. Recalculate relative savings from sums within each draw. Leave-one-task-out results omit one whole task at a time. No reruns, missing outcomes or timeout exclusions enter the analysis. Task order is fixed, and uncertainty over repeat trajectories is unobserved.

## Private evidence replay

The [runner](../../tb_native/SOL_LUNA.md) and verifier code support an additional audit for custodians of the original private archive. This step is unnecessary for reproducing the published statistics. Do not supply login files. With Harbor 0.28.0, set `SOL_LUNA_SOURCE` to the absolute path of `tb_native` from commit `736c344d6511ebc17a69552e40c2a05061c0840f` in a separate checkout (the first study binds the exact runner sources). Set `SOL_LUNA_ARCHIVE` to the retained `.local/sol-luna` directory and `TASKS_DIR` to the original Terminal-Bench tasks directory at `4070d6cef56a7d20cb5dc98d5e10ada88a6b9440`. Run `python -B verify.py` from this analysis directory to re-export the sanitized tables. It reads existing data without executing the agent or rerunning the verifier. An archive with a different source binding or missing evidence must fail verification.

Original implementation base `25d8b578354c4e10e204b9231f128253dbe4c9cb`. The archive includes the original scheduler manifest and the subsequent audit binding for the first trial. The published runner carries the source files covered by that binding, plus the required shared containment, lifecycle, quota and protocol helpers packaged locally. Raw sessions, commands, account snapshots, provider identifiers and generated solutions remain private. The trace examples in the report were reviewed against that archive and cannot be reconstructed from input hashes alone.

## Data map

- `integrity.json` and `evidence.csv` bind the schedule, pinned task revision, code versions, original checksums, trial order and log reconciliation. SHA-256 file hashes identify retained evidence. Order is one-based. Raw files remain under `$SOL_LUNA_ARCHIVE/science/jobs/<cell>/<trial>/`. Trial-relative paths are `result.json`, `native-controller/sessions/**/rollout-*.jsonl`, `native-controller/codex.txt` and `verifier/ctrf.json`. The initial ChatGPT catalog and audit binding are in the adjacent audits directory. No raw messages or model outputs are required to read the report.
- `rollouts.csv` contains one verified observation per assignment in schedule order. Reward is the official binary outcome, frac the equal-weight fraction of criteria passed. Seconds cover agent execution, trial_seconds covers the complete Harbor trial. The count of router_errors covers explicit Codex tool-router diagnostics only. It is not a count of all failed shell operations.
- `checks.csv` lists every criterion and binary outcome. Position is the order within each trial. Repeated names are not deduplicated. Criterion identity across repeated names is not assumed.
- `calls.csv` records each exec call index within order, its argument length and digest. Reference counts are literal code substrings and do not establish how many subprocesses ran. Trace descriptions in the report were reviewed manually against calls and outputs.
- `tools.csv` records the top-level names offered and canonical schema hash, exec calls, completed commands, failed commands, file changes, explicit batch count, overlapping command pairs and duplicate exec inputs per observation. Join on cell or order. The batch heuristic looks for a Promise.all or Promise.allSettled array beginning with a tools call and at least two tool references in the code. Overlap requires intersecting command time intervals. These measures do not classify the usefulness of a call.
- `pairs.csv` pairs equal tasks, models and settings. All delta fields are full minus bare. Tokens sum input and output. Cache is included in input and reasoning in output. Other output equals total output minus reasoning. First and last input count the corresponding usage-bearing response. Proxy suffixes give cache weights with output fixed at weight one.
- `summary.csv` gives arm means, differences and sign counts by scope, including model by task. Positive, negative and tie count the signs of full minus bare, so positive favors full for correctness and bare for consumption. Savings use the full-arm sum as denominator. `totals.csv` sums measures within each six-run arm. Use summary for rates.
- `effects.csv` contains the paired contrasts. First and second are full and bare for arm comparisons and the two full-minus-bare effects for interactions. Three-way first and second are the high-minus-low changes in those effects for Sol and Luna. n_pairs counts all pairs entering the contrast. lo/hi are 2.5th/97.5th percentiles of the paired difference. Savings intervals are recomputed as ratios, left blank where undefined or outside scope. Correctness is in [0,1] units, differences multiply by 100 for percentage points.
- `leave_one_out.csv`, `sensitivity.csv` and `input_decomposition.csv` cover omitted tasks, secondary subsets and the exact product decomposition. All primary estimates retain all assignments. `opencode.csv` and `shared_baseline.csv` keep historical arms separate. In opencode.csv, on and off respectively mean full and bare, native and ALL, or persistence present and absent. Shared rows are subsets and must not be added to the main comparisons.
