# GPT-6.3 Astra harness comparison

Run from this directory with Harbor 0.28.0, Docker, a Codex ChatGPT login, and the Terminal-Bench revision from ../CODEX_GUIDE.md. Set TASKS_DIR to the checkout's tasks directory and HARBOR to the executable if it is outside PATH.

```sh
PAR=4 CONTINUOUS=1 ./launch_codex.sh
```

The first trial is session-window-debug in full mode. Only a valid smoke result releases the queue. The first round covers 47 matched tasks and seven additional tasks. The queue omits atrx-vep-crispr and uses the shared exclusions for this arm64 host. Later rounds have independent directories under repeats/ so they cannot overwrite first-round scores. Omit CONTINUOUS for one round.

The adapter uses high effort, fresh read-only Codex threads and the original terminal loop. Both presets have 30 turns and 25 minutes. Only full includes tips, an initial plan and the verification gate. Input includes cache reads and output includes reasoning, so think_tok is zero. Per-call totals are saved under agent/usage.jsonl. Subscription cost is unavailable.

Check PROGRESS.md or orch.log for status. Create STOP here to interrupt this runner. Move STOP aside before resuming. On a subscription limit the queue automatically retries interrupted cells at the reset time printed by Codex. If no future timestamp is provided, it retries one cell after 60 seconds. A restart skips valid results and archives unfinished trials before retrying. The CSV and figures count only completed, verified cells with no built-in tool attempts. Paired statistics require both presets.
