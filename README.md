# Are We Overengineering Coding Harnesses?

Code, data and agent runs behind the blog post. The post compares a **full** coding-agent harness (upfront plan, behavioral tips, verification gate) with a **bare** one (task plus shell) on Terminal-Bench 4.1, in production harnesses (Codex CLI, OpenCode), and on open-weight models from before and after RL post-training.

- **Read the post:** https://smurali12.github.io/overengineering-coding-harnesses/ (source: [analysis/blog/REPORT.md](analysis/blog/REPORT.md); offline copy: [analysis/blog/report.html](analysis/blog/report.html)).
- **How each number was computed:** [analysis/blog/METHODS.md](analysis/blog/METHODS.md).
- **Every agent run, and where its raw record lives:** [RUNS.csv](RUNS.csv).

## Rebuild the post

```sh
pip install -r requirements.txt
python3 analysis/blog/prepare.py --refresh   # tables in analysis/blog/data (from the inventory and raw trials)
python3 analysis/blog/charts.py              # figures in analysis/blog/figures
python3 analysis/blog/render.py              # analysis/blog/report.html
python3 analysis/blog/verify_gate.py         # what Claude 5.5 did after the verification gate
```

None of these call a model or need Docker.

## Layout

| Figure | Study | Harness code | Agent runs | Tables |
|---|---|---|---|---|
| 1–2 | Custom harness, Claude | [tb_ablation](tb_ablation) (`ablation_agent.py`, `experiments/`) | `tb_ablation/jobs` | [all_attempts.csv](analysis/data/all_attempts.csv) |
| 1–2 | Custom harness, GPT-6.3 Astra | [tb_ablation_codex](tb_ablation_codex) (imports two files from [tb_ablation_gemini](tb_ablation_gemini)) | `tb_ablation_codex/jobs` | same |
| 1 | Custom harness, GPT-6 / 6.2 Sol | not included | not included | [tb_ablation_openai/results.csv](tb_ablation_openai/results.csv) |
| 3 | Component ablations, Claude | [tb_ablation](tb_ablation) | `tb_ablation/jobs` | [t02_component_grid.csv](analysis/tables/t02_component_grid.csv), [t06_haiku_minimal.csv](analysis/tables/t06_haiku_minimal.csv) |
| 4 | Native Codex CLI, Astra / Terra / Luna | [tb_native](tb_native) | `tb_native/jobs` | [native-codex-combined](analysis/native-codex-combined) |
| 4 | Native Codex CLI, Sol / Luna (incl. the instruction × tool factorial) | [tb_native](tb_native) | not included | [native-codex-sol-luna](analysis/native-codex-sol-luna), [native-codex-components](analysis/native-codex-components) |
| 5 | Native OpenCode instruction ablations | [tb_opencode](tb_opencode) | not included | [native-opencode-phase2-results](tb_opencode/research/native-opencode-phase2-results) |
| 6 | Open-weight models, local suite | [tb_ablation_local](tb_ablation_local) | `tb_ablation_local/jobs` | [tb_ablation_local/results.csv](tb_ablation_local/results.csv) |

Each Harbor trial folder (`jobs/<model>__<config>__<task>/<trial>/`) holds the agent trajectory (`agent/`), the verifier output (`verifier/`), the files the agent left in the workspace (`artifacts/`), and Harbor's config and result. Native Codex trials also keep the CLI's own session log under `agent/sessions/`.

## What is not here

- **Raw records:** the raw trajectories for the custom Sol runs, the Sol / Luna native Codex runs and the OpenCode runs are not in this repository. Their per-run records are in the tables above, and [RUNS.csv](RUNS.csv) marks them as not included.
- **Large workspace files:** six workspace tarballs over 10 MB, which are copies of task data left in `/tmp`, are listed in [RUNS_omitted_artifacts.csv](RUNS_omitted_artifacts.csv) rather than committed.
- **Runs outside the post:** Gemini, MIT Parley, long-horizon and OLMo runs are not included. The six R1-distill runs in `tb_ablation_local/jobs` are a same-base diagnostic from that study's report, not part of Figure 6.

## Run records were sanitized

- **Paths:** local paths are replaced with `<repo>` / `<home>` / `<project>`, and the local username with `<user>`.
- **Codex account fields:** in the session logs, the account fields `creator_user_id`, `creator_account_id`, `plan_type` and `rate_limits` read `[redacted]`.
- **Unchanged:** model outputs, commands, verifier results and token counts are untouched.

## Rerunning the agents

Rerunning needs Harbor 0.28.0, Docker, the Terminal-Bench 4.1 tasks and subscription logins for the CLIs. Each harness folder's README gives its entry points. Model names are recorded exactly as the runs reported them.
