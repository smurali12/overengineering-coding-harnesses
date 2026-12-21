"""What did Claude 5.5 do after the full harness's verification gate fired?

Reads the raw trajectories of every eligible full-harness Claude 5.5 run and counts, per model:
  fired     runs where the verification gate fired
  commands  of those, runs that executed at least one shell command after the gate
  edits     of those, runs whose post-gate commands look like file writes outside /tmp

The edit column is a pattern match on commands (redirects, sed -i, tee, heredocs, Python
writes, cp/mv/patch), so it is an approximation: it finds 5 of 26 Opus 5.5 runs, versus 4 of 26
in the original hand audit.
Run from the repository root:  python3 analysis/blog/verify_gate.py
"""
import json
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
WRITE = re.compile(
    r"(cat\s*>{1,2}\s*(?!/tmp)\S|tee\s+(?!/tmp)\S|sed\s+-i|perl\s+-pi|"
    r">\s*(?!/dev|/tmp|&)[\w./]+\.(py|js|ts|c|cc|h|rs|go|json|yaml|toml|md|txt|sh|tsx|jsx|v|sql|csv)\b|"
    r"open\([^)]*['\"]w|write_text|apply_patch|\bpatch\b|\bmv\s|\bcp\s)")


def main():
    runs = pd.read_csv(ROOT / "analysis/data/all_attempts.csv")
    runs = runs[(runs.study == "claude_harness") & runs.valid & (runs.config == "full") &
                runs.model.str.endswith("-5-5")]
    rows = []
    for r in runs.itertuples():
        suffix = f"_r{int(r.round)}" if r.round > 1 else ""
        trial = ROOT / Path(r.source).parent / "jobs" / f"{r.model}__{r.config}{suffix}__{r.task}" / r.run_id
        steps = json.loads((trial / "agent/trajectory.json").read_text())["traj"]
        gates = [i for i, s in enumerate(steps) if s.get("verify_gate")]
        if not gates:
            continue
        cmds = [s["cmd"] for s in steps[gates[0] + 1:] if "cmd" in s]
        rows.append(dict(model=r.model, commands=bool(cmds), edits=any(WRITE.search(c) for c in cmds)))
    table = pd.DataFrame(rows).groupby("model").agg(fired=("commands", "size"), commands=("commands", "sum"),
                                                    edits=("edits", "sum"))
    table.loc["all"] = table.sum()
    print(table.to_string())


if __name__ == "__main__":
    main()
