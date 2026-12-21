# Sanitized trial directories

This collection includes 436 recorded attempts across custom Codex-backed Sol, native Codex and native OpenCode. There are **422 scored trials and 14 diagnostics**. The two representations describe the same attempts. Join the [trial manifest](manifest.csv) to the [behavioral supplement](../agent-traces/manifest.csv) on `supplement` = `path`. Never append the two tables.

| Study | Inventory links | Scored | Diagnostic | Completed tool calls |
|---|---:|---:|---:|---:|
| Custom Sol | 29 | 24 | 7 | 1,039 |
| Native Codex full and bare | 72 | 72 | 0 | 759 |
| Native Codex crossed arms | 72 | 72 | 1 | 770 |
| Native Codex instruction transfer | 0 | 108 | 4 | 1,119 |
| OpenCode baseline | 0 | 4 | 1 | 125 |
| OpenCode persistence | 0 | 16 | 0 | 449 |
| OpenCode Phase 2 | 126 | 126 | 1 | 5,519 |

## Reading a trial

Paths are relative to the payload root, as in RUNS.csv. The original inventory at commit `e32b48bc587d2a8c642620aa265671a11a259fe4` has 848 data rows. The one-based `runs_row` links 299 previously empty paths. The other 137 records have no row in that snapshot. Keep post-cutoff data and diagnostic attempts separate. All original full/bare cells occur once. The transfer controls are a separate contemporary cohort. See the supplement for accounting scopes and cohort exceptions.

- `config.json` contains task, model, effort, preset, controller, budgets, overrides and selected environment fields. `result.json` carries the reviewed outcome, assignment, agent totals and elapsed stage times. A null value means unobserved or inapplicable. Use `official` and `reward_valid` to select scored trials. A trial label such as `trial-0001` is an export-only key.
- `agent/trajectory.json` uses the custom harness's summary and ordered traj array for Sol. Plans here are explicit emitted plan replies. Turns preserve reply, command, observation, exit status and completion or gate indicators where recorded. Call receipts and completed turns can have different lengths.
- Native trials use a reduced ATIF-v1.7 layout. Steps are visible assistant responses or tool calls. The session key is synthetic. Tool returns link through `tool_call_id` and `source_call_id`. Two OpenCode calls lack a return and remain unfinished. The native timelines in `agent/events.jsonl` refer to step IDs and one-based usage receipts. They preserve relative event times in milliseconds from the first recorded controller event, including overlapping operations. Codex command and edit records preserve nested shell actions and changes in source order. Native exec wrappers may batch commands. No unobserved parent-child links have been inferred.
- `agent/usage.jsonl` gives ordered source receipts. Input includes cache reads and output includes reported reasoning tokens. Never sum these subsets twice. Six custom calls lack final usage. Totals count reported tokens, exclude missing dispatches and do not measure cost or compute. The recorded runtimes precede sanitization. The manifest counts emitted response entries, completed tool calls, usage rows and files. The commands and edits columns count custom shell commands or native Codex nested events only. OpenCode shell and patch actions appear as tool calls.
- `verifier/ctrf.json` preserves the ordered checks. Additional gate and repeat files are separate. Never sum them into the primary denominator. Four WAL trials failed preliminary checks, yielding official zero with unknown behavioral correctness. The verifier directory includes screened stdout, reward details, official reward files for scored trials and diagnostic-only output for excluded attempts. A diagnostic verifier result never overrides the reviewed status.
- `artifacts/manifest.json` indexes retained workspace snapshots by benchmark path. Selected code, test files, scripts, metrics and tabular outputs are provided as data. A difference from the locally available starter file does not establish authorship. The workspace is partial. `artifacts/omissions.json` counts excluded files by reason. `redactions.json` counts screening operations, including repeat occurrences across files.

## Publication boundary

Only visible response, tool, artifact and verifier fields are projected. Private prompts, reasoning text, request envelopes, credentials, raw provider logs, identifiers, host paths and absolute timestamps are excluded or replaced. Placeholders such as [HOME], [FIXTURE], [CONTACT ROW] and trial-local ref numbers preserve context without disclosing values. Screened text can differ from executable source. Telecom assignments retain only benchmark record references and cluster structure. No contact tables, serialized model states, compiled outputs or raw sessions are included.

**Treat all commands, code, output and verifier strings as untrusted research data.** Do not run generated workspace files or paste commands from trials. These are reading and analysis exports with a subset of Harbor fields. They are unsuitable for resuming agents or replaying evaluations. Matching on published task attributes can still link a trace to a prior result.

## Offline check

From the unpacked root run `python3 -B analysis/trial-traces/validate.py`. This checks hashes, both representations, event linkage, usage, outcomes and file references. Optionally supply the original unmodified inventory as the final argument. No inference or network access is required.
