# What was held fixed, and what was manipulated?

[Overview](README.md) · [Results](results.md) · [Data dictionary](data/README.md)

## Unit and setting

One observation is one independently graded rollout in a fresh task environment and native session. The model is OpenAI GPT-6 Sol or GPT-6.2 Sol. Low, medium and high are requested provider-defined reasoning settings. The release checked serialized primary model, effort, native instruction fingerprints, HTTP subscription route and Standard service selection for each scored cell. This verifies outbound configuration. It cannot independently identify server weights, speed or compute allocation.

The pinned stack comprised OpenCode 2.5.1 (commit `d98c6c183c72d0f9aa66108721b2a27c04936df2`), Terminal-Bench 4.1.0 (`4070d6cef56a7d20cb5dc98d5e10ada88a6b9440`) and Harbor 0.28.0. OpenCode ran the Build agent, native tool selection, prompts outside the stated edits, context management, summary compaction policy, retries and completion loop. A trusted controller handled native ChatGPT subscription sharing. The execution path prohibited paid API fallback, model changes and effort substitution. Independent Harbor grading ran after agent execution. No model judged answers. We did not change the official verifiers.

This deployment differs from a stock local session. The workspace driver delegates to a restricted broker and isolated Linux task containers. Authentication stays controller-side. The session title is fixed to avoid auxiliary naming requests. The unattended policy cancels interactive forms and rejects permission requests rather than providing help. Background process survival and reaping may differ from local execution. One rollout ran at a time. These constraints and the scientific time cap were shared across arms.

## Exact edits

Source locations are relative to `packages/core/src/plugin/system-prompt/` at the pinned commit. The optimizer selects `gpt.txt` or `gpt-6.2.txt`. [instructions.json](data/instructions.json) preserves exact whitespace. The span IDs describe changes to text. They do not mean a behavior was disabled.

**P · persistence.** GPT-6.2 lines 12–13. Remove this text and its two trailing LF bytes on GPT-6.2, or insert it immediately before the Communication heading on GPT-6. The original paragraph is 520 UTF-8 bytes, SHA-256 `a07b1e1792fd9bea84d849bc1f2dbd07413ac1244943e3e5a0281c8aa68e9172`.

> Persist until you've completed the task the user asked for. Avoid stopping to end the turn while the task is incomplete or if there is an authorized next step you can take, and instead take the next steps within task scope to progress the user's request. Make sure that you have accounted for every part of the user's request, and persist until you've delivered a result that fully satisfies the user's goal. Clarify with the user only if there is significant task scope change or for irreversible destructive actions.

**Q · parallel execution.** Both templates, line 7. Remove the following list item including its final LF. Concurrent tools remain available.

```text
- Run independent tool calls in parallel. They run at the same time, so they can't depend on each other.
```

**GPT-6.2-specific edits** preserve surrounding text.

| ID and source line | Original | Replacement |
|---|---|---|
| V55, verification | Keep the code easy to read and verify that the user-requested outcome works as they intend. | Keep the code easy to read. |
| R44, blocker recovery | Work through blockers (errors, timeouts, failed attempts) by diagnosing the failure and retrying permitted approaches within scope. | Delete the sentence and following space. |
| M24, correction | When you make a meaningful mistake, acknowledge it plainly and correct it. | When you make a meaningful mistake, acknowledge it plainly. |

Other task-completion and anti-handoff instructions remain, as do the request for thorough and correct code, guidance about later clarification after blockers, mistake acknowledgment, task instructions, tool descriptions, test constraints and functional error feedback. Build had no independently active pre-implementation plan requirement to remove. Conditional compaction or invalid-argument guidance stayed intact. A null effect cannot establish that the model learned the behavior without other support.

| Condition | GPT-6 (P,Q) | GPT-6.2 (P,Q) | Other GPT-6.2 text removed |
|---|---|---|---|
| native | 01 | 11 | None |
| toggle_p | 11 | 01 | None |
| remove_q | 00 | 10 | None |
| toggle_p_remove_q | 10 | 00 | None |
| V55 | — | 11 | V55 |
| R44 | — | 11 | R44 |
| M24 | — | 11 | M24 |
| R44_M24 | — | 11 | R44 and M24 |
| ALL | — | 00 | V55, R44 and M24 |

A 1 indicates presence. The GPT-6 native-minus-all-eligible-removals comparison is already native versus remove_q. There is no GPT-6 equivalent of the five-span bundle. Cross-model estimates use the same P and Q spans on different native backgrounds.

## Allocation and calendar

The original 468 assignments comprised six tasks × three efforts × 13 model-specific configurations × two repetitions. The schedule used Python's seeded random generator (20261219). Within model, condition labels were shuffled and rotated in alternating Williams-style offsets across task–effort blocks. Model–task–effort blocks were shuffled within repetition, avoiding an immediate block repeat across waves. Repetition two reversed the within-block sequences. The public [order](data/order.csv) includes the full original order. Unobserved entries have no outcome.

Resource limits motivated reduction **after inspection of interim results**. At the first clean stop (2026-12-15 03:41:09 UTC), the scheduler had completed the first 42 cells, 0000–0041. Count valid completed checkpoints in each original horizon, including zero rewards. Select the highest count with ascending canonical task ID breaking ties. Correctness, verifier details, time and tokens were excluded from the ranking. No ties occurred.

| Horizon and cap | Kept task (completed) | Other task (completed) | Imported + new |
|---|---|---|---:|
| Short, 1,500 s | pretrain-shard-corruption (11) | interleaved-vigenere (9) | 11 + 28 |
| Medium, 2,700 s | mvcc-lsm-compaction (9) | sound-change-cascade (0) | 9 + 30 |
| Long, 5,400 s | telecom-entity-resolution (13) | data-anonymization (0) | 13 + 26 |

The first task concerns remediating corrupted training data, the second storage compaction under multiple visible versions and the third linking telecom records. The supplementary task concerns breaking an interleaved cipher. The horizon bands reflect estimated expert duration, a rough proxy for dependency complexity.

The first repetition of each selected task contributed 39 cells. Thirty-three historical observations were referenced without rerunning. The remaining 84 retained their original identities and relative order. Cells 0031–0039 form the separate nine-run supplementary block. No second repetition was run. Losing the reversed order removes counterbalancing. The selected tasks had unusually early coverage by construction. Completion counts can depend on order, duration and failures. Selection can be biased even though its formal input excludes scores.

Only the benchmark's deadline sentence changed for delivery to the model. The original 28,800 seconds was replaced with the corresponding enforced active cap. Controller initialization, requests and tools count against the budget. Provisioning, grading and waits between attempts do not. The outer watchdog allowed 25 seconds for shutdown only. Cap exhaustion was graded and kept distinct from a normal stop. Fixed caps can constrain higher effort more severely.

## Amendments and attempted work

The first controller treated a failed model step as terminal even when native OpenCode scheduled recovery. In 0035 attempt 1 the response stream ended unexpectedly. This adjudicated provider interruption remained unscored, with separate usage. Attempt 2 ran fresh. The stream-recovery-v1 amendment allowed the exact incomplete-stream error to proceed only through the matching native retry schedule under the same deadline. It added no independent inference loop or model guidance. The telemetry projection accounts for the replacement assistant and retry ordinal. Valid observations, including zeros, were never retried. The allocation amendment retained that controller.

The original controller supplied 31 primary and four supplementary scores. The successor supplied 86 primary and five supplementary scores. The controller change occurred during the cipher block. All primary GPT-6.2 low-effort observations on telecom and shard repair and medium-effort MVCC were early, as was GPT-6 high-effort telecom. This creates associations between calendar period, task, model and effort. Temporal effects cannot be separated by comparing controller averages. [Provenance](data/provenance.json) binds both journal identities and the selection cutoff. The separate first attempt does not enter a contrast. For a first-attempt sensitivity on the cipher block one can replace the native outcome by any value from zero through one. This leaves all primary results unchanged.

## Estimands and precision

The primary outcomes are binary official success, the fraction of named verifier checks passed within a rollout, and observed completed-root-step tokens. For each model, task and effort, write Ypq for the outcome at P=p and Q=q, with all other instructions native.

- P = [(Y11 − Y01) + (Y10 − Y00)] / 2. Q = [(Y11 − Y10) + (Y01 − Y00)] / 2.
- Joint P,Q = Y11 − Y00. Interaction = Y11 − Y10 − Y01 + Y00.
- On GPT-6.2, compare native minus each extra arm. With P,Q,V fixed, R × M = native − R44 − M24 + R44_M24. Average the two simple effects for each marginal effect. The all-five comparison cannot identify five-way interactions.
- Compare GPT-6.2 minus GPT-6 only on the common square. Effort interactions subtract lower-effort effects from higher-effort effects. Effort is a provider setting, not a measure of internal compute.
- Each task gets equal weight. Overall estimates also weight each effort equally. Nine blocks underlie an overall effect, with only three distinct tasks. Contrasts reuse controls. Checks within an observation are never independent replicates. MVCC has 15 reported checks and 13 distinct names. The biased-interleavings name occurs three times. Each report entry receives its original weight even when labels coincide.

The original analysis emphasized P and Q generation interactions and high-minus-low changes for P, Q, V, R and M. Practical flags were 10 percentage points binary, 5 fractional and 15% consumption. These are discussion thresholds. The analysis is exploratory with many dependent comparisons and no confirmatory significance tests. The same 2,000 seeded whole-task resamples feed all effects. Reported pointwise bounds are order statistics 50 and 1,950. We also omit each task once. With three selected tasks these measures show fragility, not population precision. A single differing result changes a direct nine-pair contrast by 11.11 points.

## Resource accounting

Add uncached input, cache writes, cached reads and output once. Output already includes reported reasoning. A retry may consume resources without a completed step. Every complete dispatch-level total is unknown in this export. Interrupted usage is separate. Preserve native caching. Fresh sessions do not establish cache isolation, and history growth can make caching a consequence of treatment.

The sensitivity proxy is C(α, β) = uncached + writes + α × cached + β × output. Use α ∈ {0, 0.1, 0.25, 0.5, 1} and β ∈ {1, 2, 4}. The primary sensitivity fixes β = 1. Weights are assumptions. Subscription allowance, hardware computation, money and total tokens are distinct. The frontier and utility analysis are descriptive comparisons of means. Tool counts cannot establish semantic verification, productive persistence, recovery strategy or actual parallel overlap. No blinded trajectory coding dataset accompanies this release.
