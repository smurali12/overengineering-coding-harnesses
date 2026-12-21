"""Experiment 6: how far below `bare` can the harness go? Configs (see orchestrate.CONFIGS and
ablation_agent.py):

  none   bare minus the 90-word system prompt (one sentence instead), the per-turn instruction
         line and output truncation (only the 30k+30k-character safety cap remains)
  short  like none, but a 3-sentence system prompt with the loop essentials
  lean   bare (90-word prompt, end-of-turn line and truncation kept) minus prompt labels and the
         exit-code line, minus recovery nudges, with only the last 10 turns resent
All three get looser limits (200 turns, 60 min active time, 10 min per command) and run the CLI
from a neutral folder (AGENT_CWD) so the host path isn't shown to the model.

Every phase runs under the usage guard in orchestrate.run_guarded: nothing starts at or above
44% of the 5-hour session or the week used, and everything stops at 48%.

Logs: logs/runners/exp6{a,b,c,d}_*.log.
Usage: python3 experiments/exp6_minimal_harness.py {none|short|lean|lean_multi}
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import orchestrate as O  # noqa: E402

PILOT_TASK = "embedding-drift-monitor"  # both Haiku models passed it under full
PHASES = {
    # 6a-6c: the two Haiku models on one task
    "none": [("haiku-5-5", "none", PILOT_TASK), ("haiku-4-5", "none", PILOT_TASK)],
    "short": [("haiku-5-5", "short", PILOT_TASK), ("haiku-4-5", "short", PILOT_TASK)],
    "lean": [("haiku-5-5", "lean", PILOT_TASK), ("haiku-4-5", "lean", PILOT_TASK)],
    # 6d: lean on more tasks and models that already have full and bare results
    "lean_multi": [
        ("sonnet-5-5", "lean", "embedding-drift-monitor"),
        ("opus-5-5", "lean", "embedding-drift-monitor"),
        ("haiku-5-5", "lean", "bun-sourcemap-leak"),
        ("sonnet-5-5", "lean", "bun-sourcemap-leak"),
        ("opus-5-5", "lean", "bun-sourcemap-leak"),
        ("haiku-5-5", "lean", "session-window-debug"),
        ("sonnet-5-5", "lean", "session-window-debug"),
        ("opus-5-5", "lean", "session-window-debug"),
        ("opus-5-5", "lean", "cargo-flight-dispatch"),
        ("opus-5-5", "lean", "mvcc-lsm-compaction"),
        ("haiku-5-5", "lean", "wal-recovery-ordering"),
        ("sonnet-5-5", "lean", "wal-recovery-ordering"),
        ("opus-5-5", "lean", "wal-recovery-ordering"),
    ],
}
PAR = {"lean_multi": 3}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in PHASES:
        sys.exit(f"usage: {sys.argv[0]} {{{'|'.join(PHASES)}}}")
    phase = sys.argv[1]
    asyncio.run(O.run_guarded(PHASES[phase], PAR.get(phase, 2), phase))
