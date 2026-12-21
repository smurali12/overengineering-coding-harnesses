# Native Claude Code and Codex: full vs bare on Terminal-Bench

Results: [all native Codex runs combined](../analysis/native-codex-combined/README.md), [Sol/Luna × effort](../analysis/native-codex-sol-luna/README.md), [prompt × features factorial](../analysis/native-codex-components/README.md).

The earlier studies in this repository (`tb_ablation/`, `tb_ablation_codex/`) used `claude -p` and `codex exec` only as model endpoints, with their tools turned off and a custom Python loop doing the work. Here the real CLIs run inside the Harbor task container with their own tools, prompts and agent loops, on your subscriptions. The question stays the same: what does removing the harness's guidance do?

| | full | bare |
|---|---|---|
| CLI and version | Claude Code 2.1.353 / Codex 0.179.0 | same |
| Model, reasoning effort, wall cap | Opus 5.5 (CLI default effort) / GPT-6.3 Astra (high), 60 min | same |
| System prompt | the CLI's own | `BARE_PROMPT`, 220 characters, the same text in both CLIs |
| Claude Code tools | stock set (Agent/Task, Skill, Workflow, ToolSearch, ScheduleWakeup, Monitor, …) | Bash, Read, Edit, Write |
| Codex tools | code-mode `exec` (shell and patches) and its helpers, plus multi-agent `collaboration.*` and goals | `exec` and its helpers (`wait`, user-message tools, `clock.sleep`) |
| Skills, subagents, slash commands, attribution reminder | on | off |
| Web search | off | off |

The definitions are data in [`presets.py`](presets.py); the agents, the audit and the checks all read from it. Bare keeps the tools that act on the machine, mirroring `tb_ablation`'s bare, which kept the terminal loop but dropped the plan, tips and verify gate. Stock Claude Code has no Glob or Grep tool (it searches through Bash), so bare's tools are a strict subset of full's.

Measured in the request each CLI sends ([`capture/validate.py`](capture/validate.py), [`capture/report.json`](capture/report.json)):

| | full | bare |
|---|---|---|
| Claude Code system prompt | 7,293 chars, 11 tools | 357 chars (SDK header + `BARE_PROMPT`), 4 tools |
| Codex base instructions | 18,141 chars + skills, multi-agent, goals blocks; 12 tools | 220 chars; 5 tools |

What bare keeps: Claude Code's environment block (working directory, platform, date and two short lines of advice), which no flag removes, and Codex's permissions block and environment context, which could be switched off but are left on because they describe the machine rather than tell the model how to work. Both arms get these.

## Files

- `presets.py`: what full and bare mean, plus the pinned versions.
- `native_agents.py`: `NativeClaudeCode` and `NativeCodex`, thin subclasses of Harbor 0.28.0's own agents, adding one option, `preset`.
- `run.py`: resumable queue with smoke gating, usage guards, a credential leak scan and a STOP file.
- `audit.py`: per-cell status, score, tokens, tools used, and checks that the container ran the claimed preset.
- `aggregate.py`: writes `results.csv` and prints the paired comparison.
- `capture/`: a mock model server, a host-side request check, and an end-to-end check in real containers. None of them use any subscription.
- `tests/test_offline.py`: unit tests.
- `login.sh`: saves your credentials outside the repo.

## Setup

From the repository root, with Docker (Colima) running and Terminal-Bench checked out at `tb_opencode/.local/terminal-bench` (revision `4070d6ce…`, see `../tb_opencode/README.md`; or set `TASKS_DIR`):

```sh
cd tb_native
python3.12 -m venv .venv && .venv/bin/pip install 'harbor==0.28.0'
npm install --prefix .local/codex --no-save @openai/codex@0.179.0   # for the checks and login
.venv/bin/python -m unittest discover -s tests                     # unit tests
.venv/bin/python capture/validate.py                               # what each preset sends, on this host
.venv/bin/python capture/e2e_mock.py                               # 4 real cells against the mock, ~15 min
```

The host check needs the local `claude` at 2.1.353. Task containers install the pinned versions themselves. The end-to-end check uses the same credential plumbing as real runs (an OAuth token for Claude Code, an `auth.json` file for Codex) with dummy values. It also confirms that neither value turns up in the job folder or log.

## Sign in (once)

```sh
./login.sh claude   # `claude setup-token`, then paste the token; ~/.config/researcheval-native/claude-oauth-token
./login.sh codex    # ChatGPT sign-in into a dedicated profile; ~/.config/researcheval-native/codex-home/auth.json
.venv/bin/python run.py check
```

Harbor hands the credential to the CLI inside the task container. The model in that container could read it there, so `run.py` scans every finished cell's folder and log for the token strings and stops everything if one turns up. `jobs/`, `jobs_replaced/` and `logs/` are in `.gitignore` until you have checked the first smoke cells yourself, including for account identifiers such as your email, which the token scan doesn't look for.

## Run

```sh
.venv/bin/python run.py plan --tasks pilot                    # list the cells and the first command
.venv/bin/python run.py go --tasks pilot --smoke-only         # one full cell per harness
.venv/bin/python run.py go --tasks parley6 --par 2            # the six tasks with archived Opus results
.venv/bin/python run.py go --tasks all --repeats 2 --wait     # everything, waiting out usage resets
.venv/bin/python aggregate.py
```

- **Order.** Each harness's first cell (full on the first task) is a smoke cell. The rest of that harness's queue waits until the smoke cell is valid, its preset delivery is verified and the leak scan is clean. Full and bare of the same task run back to back, alternating which goes first.
- **Claude Code usage.** Read from `claude -p /usage` every minute. No cell starts once the session or week window is `--start-max` % used (default 70). Running Claude cells are interrupted at `--stop-at` (default 85); interrupted cells are invalid and run again later. The earlier overnight runs used 44/48 to keep half the allowance free; pass those values to do the same.
- **Retries.** A cell that fails for infrastructure reasons is retried once in the same session, then skipped and listed at the end. Cells stopped by a usage limit don't use up an attempt.
- **Codex usage.** Codex has no cheap probe, so the guard is reactive. After each cell it reads the rate-limit percentages Codex recorded and pauses until the reset time once a window passes `--start-max`, or when a cell hits the limit.
- **One Codex cell at a time.** This is the default (`--codex-par 1`) because ChatGPT logins rotate their refresh token. When Codex refreshes inside a container, `NativeCodex` copies the newer `auth.json` back to your profile just before Harbor deletes the container's copy, so the next cell can still sign in. The hook is unit-tested and runs in the mock check. A real refresh will only happen on a real run.
- **Stopping.** `touch STOP` stops new cells; running ones finish. Re-running `go` skips valid cells and moves earlier attempts of a cell to `jobs_replaced/`. Interrupting running cells (at `--stop-at`, or after a credential leak) sends Harbor SIGINT. It hasn't been tested against a live cell yet, so check `docker ps` afterwards.

## Cell status

`audit.py` marks each cell; only `ok` counts in the comparison (`--include-timeouts` adds `timeout`).

| status | meaning |
|---|---|
| ok | finished and scored, preset verified |
| timeout | hit the shared wall cap and was scored |
| limit | the subscription limit stopped the agent; its score would be a false zero |
| auth_error | the CLI couldn't sign in |
| delivery_mismatch | the container's CLI version, tools or prompt don't match the preset; the runner stops |
| no_work | the agent made no tool calls; usually an unrecognized limit or sign-in message |
| build_error, harness_error, no_verifier, unfinished | infrastructure; rerun |

Limit and sign-in failures are read from the run's final outcome only (Claude Code's last `result` event, or a final Codex `turn.failed`), so an error the CLI recovered from doesn't void a finished cell. Delivery checks per cell: for Claude Code, the CLI version and the tool list from the stream-json init event; for Codex, the CLI version, the base instructions and the offered tools from the session rollout.

## Caveats

- **Wall cap.** The 60-minute cap (`WALL_CAP_SEC` in `run.py`) differs from both the custom loop's 25 minutes and the tasks' own 8 hours. Change it there; it applies to both presets.
- **Token counts.** These are Harbor's counts from each CLI's own logs. Input includes cache reads for both CLIs, so compare ratios within a harness, not across. Claude Code's counts include subagent calls when full spawns them. `subagent_calls` in `results.csv` shows how often that happened.
- **Codex tool counts.** In code mode, Codex calls `exec` with JavaScript that runs shell commands, so `tool_counts` mostly shows `exec`.
- **Cost.** `cost_est_usd` is Harbor's list-price estimate, not what the subscription charges.
- **Re-checking after upgrades.** Pinning keeps a comparison on one build. After bumping a version in `presets.py`, rerun `capture/validate.py` and `capture/e2e_mock.py`: defaults move between releases, as Glob and Grep did.
