# Are We Overengineering Coding Harnesses?

## Layout

| Figure | Study | Harness code | Agent runs | Tables |
|---|---|---|---|---|
| 1–2 | Custom harness, Claude | [tb_ablation](tb_ablation) (`ablation_agent.py`, `experiments/`) | `tb_ablation/jobs` | [all_attempts.csv](analysis/data/all_attempts.csv) |
| 1–2 | Custom harness, GPT-6.3 Astra | [tb_ablation_codex](tb_ablation_codex) (imports two files from [tb_ablation_gemini](tb_ablation_gemini)) | `tb_ablation_codex/jobs` | same |
| 1 | Custom harness, GPT-6 / 6.2 Sol | [tb_ablation_openai](tb_ablation_openai) | `tb_ablation_openai/jobs` | [tb_ablation_openai/results.csv](tb_ablation_openai/results.csv) |
| 3 | Component ablations, Claude | [tb_ablation](tb_ablation) | `tb_ablation/jobs` | [t02_component_grid.csv](analysis/tables/t02_component_grid.csv), [t06_haiku_minimal.csv](analysis/tables/t06_haiku_minimal.csv) |
| 4 | Native Codex CLI, Astra / Terra / Luna | [tb_native](tb_native) | `tb_native/jobs` | [native-codex-combined](analysis/native-codex-combined) |
| 4 | Native Codex CLI, Sol / Luna (incl. the instruction × tool factorial) | [tb_native](tb_native) | `tb_native/jobs` | [native-codex-sol-luna](analysis/native-codex-sol-luna), [native-codex-components](analysis/native-codex-components) |
| 5 | Native OpenCode instruction ablations | [tb_opencode](tb_opencode) | `tb_opencode/jobs` | [native-opencode-phase2-results](tb_opencode/research/native-opencode-phase2-results) |
| 6 | Open-weight models, local suite | [tb_ablation_local](tb_ablation_local) | `tb_ablation_local/jobs` | [tb_ablation_local/results.csv](tb_ablation_local/results.csv) |

Each Harbor trial folder (`jobs/<model>__<config>__<task>/<trial>/`) holds the agent trajectory (`agent/`), the verifier output (`verifier/`), the files the agent left in the workspace (`artifacts/`), and Harbor's config and result. The original Astra / Terra / Luna Codex trials also include CLI session logs under `agent/sessions/`.

[RUNS.csv](RUNS.csv) links 436 sanitized Sol, Luna and OpenCode trials (422 scored, 14 diagnostic). The last 137 rows cover additional experiments and attempts outside the article, including instruction transfer, the OpenCode baseline and persistence. Filter on `valid` to exclude diagnostic attempts.

The [trial manifest](analysis/trial-traces/manifest.csv) links each [sanitized trial](analysis/trial-traces/README.md) to its [structured trace](analysis/agent-traces/README.md). Both describe the same attempt. The exports omit private session data and support analysis only.
