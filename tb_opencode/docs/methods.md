# Baseline research protocol

The hypothesis is that more capable models can independently perform some functions of externally supplied scaffolding. A custom harness may introduce its own inefficiencies. This baseline establishes an independent production setting in which to test that hypothesis later.

[protocol.json](../protocol.json) fixes one trial per cell, sequential execution, high reasoning effort and the original Terminal-Bench 4.1.0 task digests.

| Cell | Task | Requested primary |
|---|---|---|
| 0000 | embedding-drift-monitor | gpt-6-sol |
| 0001 | embedding-drift-monitor | gpt-6.2-sol |
| 0002 | session-window-debug | gpt-6-sol |
| 0003 | session-window-debug | gpt-6.2-sol |

All four use the native Build baseline. Harbor ignores task CPU and memory overrides to match the short pilot. The trusted controller has one CPU and 1 GiB. The 1,500-second controller budget includes embedded initialization, inference and tools. The host watchdog allows an additional 25 seconds for startup and teardown. A watchdog failure is infrastructure failure. Harbor retains its independent agent and verifier limits.

## Outcomes

- [metrics.py](../metrics.py) joins a single attempt's manifest, controller records and Harbor result. Only a verified normal stop or legitimate execution-budget exhaustion with a valid independent reward can count. Preserve zero as an observed score. Diagnostic, authentication, quota, transport, containment and user interruptions are excluded. Report their frequency and partial consumption separately.
- Binary success is reward equal to one. Verifier test fraction uses passed tests divided by reported CTRF tests when available. Keep missing test information null. Aggregate task fractions with equal task weights and report denominators.
- [telemetry.py](../telemetry.py) reconstructs root step usage. Native input is uncached input plus cache reads and writes. Native output and reasoning are separate. Provider total input already includes caches, and provider output already includes reasoning. When complete, use usage matched by dispatch ID across primary and auxiliary calls. Never add these totals to root-step usage. Incomplete coverage may leave only root estimates or partial usage. Absent detail counters may be represented by zero. Zero reported reasoning does not establish an absence of reasoning.
- Compare completed steps, instrumented dispatches, retries, auxiliary calls, nonzero shell exits and failed tool events separately. A dispatch is a client-side observation, not proof of provider acceptance. Requested, serialized and response-reported settings are distinct. Missing provider identity or effort remains unknown. Tokens and reported cost do not establish monetary or physical compute cost.

## Interpretation

These observations are conditional on the [execution and lifecycle policies](architecture.md). Questions, denied permissions, background processes and context growth may interact with model behavior. Retain per-dispatch tool inventories and schema hashes. A model-specific inventory difference can confound a generation comparison. Restarting interrupted trials can select for shorter or luckier trajectories. One trial per cell cannot estimate variance, the causal effect of scaffolding or a capability threshold. Do not pool these cells with custom-harness cohorts.

Future studies could remove one client-side planning reminder or recovery instruction at a time. First verify the actual assembled request difference, match task revisions and budgets, check tool schemas and route settings, randomize matched blocks and repeat trials. Keep context-management interventions separate. No ablation is enabled here.
