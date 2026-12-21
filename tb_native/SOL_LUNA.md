# Native Codex Sol and Luna

This extension uses the existing runner, full/bare presets, parley6 task order,
60-minute cap and Harbor 0.28 verifier. Each task gets adjacent full/bare
pairs at low, medium and high for GPT-6.2 Sol and GPT-6 Luna. The first live
full cell counts. Only one trial runs at a time. Legacy jobs keep their
four-field IDs. New IDs include effort before preset.

For the completed study, use the [published report](../analysis/native-codex-sol-luna/README.md)
and [offline analysis](../analysis/native-codex-sol-luna/REPRODUCE.md).
No inference or Docker access is needed to regenerate the figures and tables.

## Runner reproduction

Run from `tb_native` with Python 3.12 and Harbor 0.28.0. The required
shared helpers are included under `study/` and `phase3/`. Use the pinned
Terminal-Bench revision `4070d6cef56a7d20cb5dc98d5e10ada88a6b9440`.
Set `TASKS_DIR` to its tasks directory and `HARBOR` to the Harbor executable
in an environment that also provides toml. Run offline regression tests with
`LITELLM_LOCAL_MODEL_COST_MAP=True python -B -m unittest discover -s tests`.
The launcher defaults to the local Harbor uv tool path and the Terminal-Bench
checkout used by tb_opencode. The session reader requires the pinned CLI
at the path in `subscription.py` and an identical supported model catalog.

The following commands describe the original protocol. Only plan is offline.
Check runs mock Docker trials. Go launches live inference and requires
separate authorization, eligible subscription access, Docker Desktop with
no other running containers and an awake host. Do not run another scheduler
using the same login profile concurrently.

    ./sol-luna.sh plan
    ./sol-luna.sh check
    caffeinate -is ./sol-luna.sh go

The go command includes check and reuses verified mock receipts. The checks
use a network-disabled mock controller and an independent Harbor trial per
model/effort/preset. A fresh random marker must come back from the task via a
native tool. The task has no external network, host mounts or capabilities.
A dedicated controller runs codex exec with a loopback route to the task's
native exec-server through Docker stdio. Only the live controller receives
the dedicated ChatGPT login in tmpfs. Never run the legacy in-task login path
for this study. No live cell is permitted after a failed check.

The mock uses Codex's bundled instructions. ChatGPT can supply different
stock instructions for the same CLI and model. The chatgpt-catalog-v1 audit
replays the pinned renderer offline against both sources, checks the original
wire proof against the bundled render, and checks the science rollout against
the independently pinned ChatGPT render. The bare prompt and top-level tool
names must agree across sources. Full can advertise additional account
skills, deferred tools and tool descriptions. The live evidence is the root
session metadata and developer message, not an authenticated HTTP capture.
Keep the private .local/sol-luna/audits/chatgpt-catalog-v1 directory with the
original manifest and checkpoints. It binds the two audit source revisions,
the pre-trial catalog projection and the original evidence inventory. Catalog
drift requires review. Never learn a new prompt pin from a science rollout.

On first launch sign into the existing ChatGPT plan in the dedicated login
flow. Verify in Usage & Billing that automatic reload, paid overage and
automatic use of resets are off. The rate-limit endpoint cannot attest these
settings. Enter OFF only after checking them. If unavailable, exit. The
runner separately requires Pro, ordinary usage authorization, zero credit
balance, no available reset credits and catalog support. No reset or purchase
calls are made. Shared account usage can change during a cell. Keep other
clients from changing billing settings or adding credits. The runner waits
at 70% usage or a limit, rechecking before dispatch. A limit attempt is
archived and retried fresh. Suspect evidence, login failures, abandoned
containers and ambiguous unfinished jobs halt for inspection.

    tail -f .local/sol-luna/science/logs/runner.log
    touch STOP

After the runner exits, remove only the STOP marker you created and run
the same go command. Checkpoints are reverified against the original trial
evidence. Never delete a failed attempt to force a retry.

Private outputs live in .local/sol-luna/science/. observations.csv includes
scored timeouts. paired.csv and effects.csv report both timeout policies,
full minus bare with common-task effort and model contrasts. Blank fields
mean unavailable. Read attempts/ for quota and interrupted usage. Input
includes cached tokens and output includes reasoning. The OpenCode comparison
uses only GPT-6.2 Sol and historical native minus ALL. Different tools,
tasks and protocols limit interpretation to directional comparisons.
