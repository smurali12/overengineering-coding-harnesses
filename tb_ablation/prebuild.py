"""Pre-build each remaining task's environment and verifier images on this (arm64) Docker.

Tasks whose build fails for a platform reason (x86-only wheels/images, exec format errors)
are written to state/unbuildable_extra.json, which the runners read before launching a cell,
so no model usage is spent on a task that can never be graded here. Also warms the cache.
"""

import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from orchestrate import EXCLUDE, PILOT, ROOT, TASKS_DIR, UNBUILDABLE  # noqa: E402

OUT = UNBUILDABLE
LOG = os.path.join(ROOT, "logs", "runners", "prebuild.log")
PLATFORM_RE = re.compile(
    r"exec format error|no matching manifest|only has wheels|"
    r"wheel for the current platform|not supported on this platform|"
    r"unsupported architecture|does not match the detected host platform|"
    r"no match for platform",
    re.I,
)


def build(ctx):
    tag = "prebuild-check:" + re.sub(r"[^a-z0-9]+", "-", ctx.lower())[-100:].strip("-")
    p = subprocess.run(
        ["docker", "build", "--progress=plain", "-t", tag, ctx],
        capture_output=True,
        text=True,
        timeout=3600,
    )
    subprocess.run(["docker", "image", "rm", "-f", tag], capture_output=True)
    return p.returncode, (p.stdout + p.stderr)[-6000:]


def docker_gb():
    out = subprocess.run(
        ["colima", "ssh", "--", "df", "--output=used", "-B1G", "/var/lib/docker"],
        capture_output=True,
        text=True,
    ).stdout.split()
    try:
        return int(out[-1])
    except Exception:
        return 0


def check(task):
    res = {"task": task, "ok": True, "why": ""}
    if docker_gb() > 30:
        subprocess.run(["docker", "builder", "prune", "-af"], capture_output=True)
        subprocess.run(["docker", "image", "prune", "-af"], capture_output=True)
    for sub in ("environment", "tests"):
        ctx = os.path.join(TASKS_DIR, task, sub)
        if not os.path.exists(os.path.join(ctx, "Dockerfile")):
            continue
        try:
            rc, out = build(ctx)
        except subprocess.TimeoutExpired:
            continue
        if rc != 0:
            if PLATFORM_RE.search(out):
                res.update(ok=False, why=f"{sub}: " + out[-400:])
                return res
            res["why"] += f"[{sub} failed, non-platform; ignored] "
    return res


def main():
    tasks = sorted(
        d
        for d in os.listdir(TASKS_DIR)
        if os.path.isfile(os.path.join(TASKS_DIR, d, "task.toml"))
        and d not in EXCLUDE
        and d not in PILOT
    )
    bad = json.load(open(OUT)) if os.path.exists(OUT) else {}
    done = set()
    if os.path.exists(LOG):
        done = {line.split()[2] for line in open(LOG) if " ok " in line}
    done.discard("cad-model")
    tasks = [t for t in tasks if t not in done and t not in bad]
    with ThreadPoolExecutor(1) as ex:
        for r in ex.map(check, tasks):
            stamp = time.strftime("%H:%M:%S")
            if not r["ok"]:
                bad[r["task"]] = r["why"]
                json.dump(bad, open(OUT + ".tmp", "w"), indent=1)
                os.replace(OUT + ".tmp", OUT)
                print(f"[{stamp}] UNBUILDABLE {r['task']}: {r['why'][-200:]!r}", flush=True)
            else:
                print(f"[{stamp}] ok {r['task']} {r['why']}", flush=True)
    print("prebuild done", flush=True)


if __name__ == "__main__":
    main()
