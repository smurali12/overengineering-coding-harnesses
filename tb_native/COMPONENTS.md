# Native Codex component replication

The [factorial study](../analysis/native-codex-components/README.md) crosses the base instruction file with the auxiliary feature profile. [Offline reproduction](../analysis/native-codex-components/REPRODUCE.md) uses only the included exports. The following execution instructions are for independent replications.

## Allocation and validation

The original [full and bare wave](SOL_LUNA.md) provides the two diagonals. The second wave replaces each full slot with no_instructions and each bare slot with no_tools. Each wave consists of 72 distinct cells across Sol, Luna, three efforts and six Terminal-Bench 4.1 tasks. The schedule keeps task order, within-task model and effort order, alternation of the two conditions, one repetition, the one-hour cap, isolated remote execution and independent scoring.

The no_instructions preset replaces the stock base with the original short bare directive. The no_tools preset removes the same features as bare while retaining the stock base. They include agent delegation and skills, related instructions and schema text. Both profiles retain the execution and editing interface. The full and bare definitions remain in [presets.py](presets.py).

The preview and mock checks use the pinned CLI and both the bundled and authenticated model templates. Historical mock requests include continuations. Live validation compares the recorded session to the authenticated reference. The two catalogs may have different stock base text. The observed tool schemas, supplementary messages, task text and checksums must match the corresponding parent. The archive audit pins the original two manifests, accepted receipts and checkpoint sets. In a fresh replication the second wave binds its manifest to the new first wave's checksums and controller image. Both launchers share one exclusive lock. A changed catalog or an incomplete first wave blocks replication.

## Commands

Use a clean checkout and the prerequisites in [SOL_LUNA.md](SOL_LUNA.md). Run from tb_native and set TASKS_DIR and HARBOR as described there. Unset SOL_LUNA_ARCHIVE, COMPONENT_ARCHIVE and SOL_LUNA_SOURCE for a new study. These commands are offline.

```sh
./sol-luna.sh plan
./components.sh plan
LITELLM_LOCAL_MODEL_COST_MAP=True python -B -m unittest discover -s tests
```

For a separately authorized replication only, the sequence is below. Check uses synthetic requests in Docker. Go uses live subscription inference. Complete the first wave before checking the crossed conditions. Keep the model catalog and feature inventory stable. Only run with automatic overage, credit reloads and paid resets disabled. The account must have no credit balance or purchased resets. Account-side switches require manual confirmation.

```sh
./sol-luna.sh check
caffeinate -is ./sol-luna.sh go
./components.sh check
caffeinate -is ./components.sh go
```

The second launcher reads the first wave in .local/sol-luna and writes only the new trials to .local/sol-luna-components-v1. Use the same go command after a normal stop. Quota waiting, completed checkpoint protection and controller cleanup are inherited from the base runner. An invalid treatment requires adjudication. Never reuse an archive for a new run.

## Historical exceptions

The first original trial was recovered after a bundled versus authenticated prompt audit discrepancy. Its original reward was retained. In the crossed wave the initial Luna low MVCC short-base attempt lacked the remote skill catalog. It was quarantined, including its 74,828 reported tokens, before a conforming replacement. The retained evidence has 73 crossed attempts and 72 accepted outcomes. [Recovery checks](recovery/mvcc55.py) are read-only and restricted to that attempt.

One accepted Luna low WAL no_tools trial failed the second preliminary gate. The official reward is zero. Its raw gate fraction remains separate from the missing behavioral score. The [report](../analysis/native-codex-components/README.md) includes both endpoint bounds and complete-block sensitivity. Do not combine the gate denominator with the 97-test behavioral suite.
