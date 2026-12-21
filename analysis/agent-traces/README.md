# Sanitized agent execution traces

This collection describes **observable actions** in custom Sol, native Codex and OpenCode runs. It preserves tool names, coarse command categories, outcomes and reported usage. It contains no prompt, model text, command string, file contents, tool output, private reasoning, user identity or original session identifier. You can study sequences and reconcile scores. You cannot replay commands or reconstruct an agent conversation.

## Reading the inventory

Start with [manifest.csv](manifest.csv). Each path is relative to the publication repository root. The one-based `runs_row` is the **data row** of the original 848-row inventory, excluding the header. Only records with this field populated belonged to that inventory. A trace file name is a public surrogate, independent of the original session.

| Directory | Records | Meaning |
|---|---:|---|
| listed | 299 | Existing inventory entries with no published path, including six invalid attempts |
| extensions | 129 | Additional scored traces outside that inventory, including 108 transfer assignments, 20 earlier OpenCode assignments and one post-cutoff custom assignment |
| excluded | 8 | Additional invalid attempts retained to account for interruptions and treatment rejection |

Filter on `official` before using any scores. For the original study, also require nonempty `runs_row` and respect the paper's pairing and cohort rules. A scored observation is not automatically a main-analysis observation. The 117 primary and nine supplementary Phase 2 observations remain separate. The 72 original full and bare trials appear once. They are the controls for 72 crossed trials. The 108 transfer trials are a different period and have their own native controls.

| Study | Scored | Diagnostic | Comparison |
|---|---:|---:|---|
| custom-sol | 24 | 7 | High effort, custom full and bare, pilot and horizon |
| codex-paired | 72 | 0 | Full versus bare |
| codex-crossed | 72 | 1 | Short base or reduced auxiliary features |
| codex-transfer | 108 | 4 | Native Sol, native Luna or minimal base, recipient features held fixed |
| oc-baseline | 4 | 1 | Production baseline |
| oc-persistence | 16 | 0 | Persistence present versus absent, two repetitions |
| oc-phase2 | 126 | 1 | Model-specific instruction removals across efforts |

One additional early OpenCode infrastructure attempt had no event stream. It is outside the file counts. Engineering diagnostics are outside scope.

## Fields and semantics

Each JSON contains an assignment, an ordered event list, verifier statuses by ordinal and optional behavior counts or flags. Configuration is represented by a public experimental label. No instruction bodies are included. Pair within a study design on model, task, effort and repetition. Use the two native Codex paired and crossed groups together for the factorial. The auxiliary switch changes associated instructions as well as tools. For transfer, the preset names the source of the base text. `native` in Phase 2 refers to the recipient's own unmodified template.

- `attempt` is local to an assignment. `position` is the scored order within a Codex factorial wave, the frozen transfer queue position or the Phase 2 within-block position. It is not a universal time index. `controller` identifies an available version or operational policy. `budget_seconds` is the original execution cap. `seconds` is reported active or agent time. Time for excluded Codex attempts is based on rounded minutes.
- `official` includes valid zero rewards. `reward` is the official complete solve. `passed` and `checks` describe the terminal verifier report. `checks_by_ordinal` preserves order, including repeated criteria, without names, code or output. For WAL, use the final report only. Four official 1/2 preliminary gate failures have reward zero and unknown behavioral fraction. Diagnostic checks never constitute a score.
- Input includes cached input. Output includes numeric reasoning usage. Total tokens are input plus output. A null is unknown. A numeric reasoning count conveys no reasoning text. `recorded` refers to usage receipts in the retained evidence. `completed_steps` refers to OpenCode step receipts. `partial` flags interrupted accounting. Extra step starts do not reveal the tokens of an unfinished step. No estimate of money, paid allowance or hardware work is implied.
- **Custom Sol.** A plan marker, shell invocation, no-command turn, gate or finish appears in trajectory order. Separate `call_usage` records follow in provider-call order. These are two streams, with no assumed one-to-one alignment. Six missing call receipts retain null fields. The verifier result and provider totals were checked independently.
- **Native Codex.** A `tool` and its `tool_return` share an ordinal local to the file. Command and edit operations are nested execution evidence and must not be counted as additional top-level calls. Offsets in milliseconds start at the first observed operation. Usage events follow the retained event order. A returned call need not indicate success. No original arguments, code, identifiers or returned values are present.
- **OpenCode.** The event stream preserves step starts, completed usage and tool outcomes in recorded order. A shell tool can complete while its command exits nonzero. Two observed calls without a terminal result are marked `tool_unfinished` and excluded from completed tool counts. Missing exits stay null. An extra start is flagged even if the run eventually completed.
- **Behavior.** Command tags are nonexclusive literal-pattern indicators for tests, assertions, builds, inspection, search, possible writes and scripts. A command can mention a test without executing it. Repeat and retry indicate identical command text within the trace and a prior nonzero exit, respectively. They ignore the working directory and do not establish intent. The separate native Codex behavior counts preserve the original detector, including context-sensitive retry, overlap and final-edit checks. No detected edit anchor can leave post-edit verification unknown. OpenCode behavior counts use recorded controller metrics. No free-form grader or investigator judgments are included.

## Validation

From the repository root run `python3 -B analysis/agent-traces/validate.py`. The validator uses the standard library and checks structure, allowed values, event and receipt totals, official rewards, group coverage and per-file SHA-256. With an optional argument pointing to the **original, unmodified** RUNS.csv it also checks all 299 prior blank paths and assignment labels. Do not supply a subsequently updated inventory in that mode.

The release target is a structured projection. Source archives and the original crosswalk remain private. The same task, model, configuration and score may permit linking back to a public result. These are de-identified records, not a guarantee of anonymity. Do not infer that a command was useful from its frequency or that the model knew a solution from a successful tool exit.
