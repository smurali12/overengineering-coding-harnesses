#!/usr/bin/env python3
"""Validate all 6 tasks in tb_ablation_local/tasks/: baseline < 50% and solve.sh == 100%."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IMAGE = "tb-local-eval:latest"


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def run_pytest_in_container(cid: str, test_file: Path) -> tuple[int, int, str]:
    subprocess.run(["docker", "exec", cid, "mkdir", "-p", "/tests"], check=True)
    subprocess.run(["docker", "cp", str(test_file), f"{cid}:/tests/test_outputs.py"], check=True)
    r = subprocess.run(
        ["docker", "exec", cid, "pytest", "-v", "--tb=short", "/tests/test_outputs.py"],
        capture_output=True,
        text=True,
    )
    out = r.stdout + "\n" + r.stderr
    passed = len(re.findall(r"test_outputs\.py::\S+\s+PASSED", out))
    failed = len(re.findall(r"test_outputs\.py::\S+\s+(?:FAILED|ERROR)", out))
    total = passed + failed
    return passed, total, out


def check_readonly(cid: str, manifest_path: Path) -> tuple[bool, list[str]]:
    manifest = json.loads(manifest_path.read_text())
    bad = []
    for rel, expected in manifest.items():
        r = subprocess.run(
            ["docker", "exec", cid, "sha256sum", f"/app/{rel}"],
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            bad.append(f"{rel}: missing")
            continue
        actual = r.stdout.strip().split()[0]
        if actual != expected:
            bad.append(f"{rel}: hash mismatch")
    return len(bad) == 0, bad


def start_container(ws_dir: Path) -> str:
    name = f"tbval_{uuid.uuid4().hex[:10]}"
    subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, IMAGE, "sleep", "300"],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    subprocess.run(["docker", "cp", f"{ws_dir}/.", f"{name}:/app/"], check=True)
    return name


def validate_task(tdir: Path) -> bool:
    name = tdir.name
    ws = tdir / "workspace"
    test_file = tdir / "tests/test_outputs.py"
    solve_file = tdir / "solution/solve.sh"
    manifest = tdir / "readonly_manifest.json"

    # Leak check
    for forbidden in ["test_outputs.py", "solve.sh", "readonly_manifest.json"]:
        assert not any(ws.rglob(forbidden)), f"Leak in {name}: {forbidden}"

    # 1. Baseline check
    cid_base = start_container(ws)
    try:
        bp, bt, bout = run_pytest_in_container(cid_base, test_file)
    finally:
        subprocess.run(["docker", "rm", "-f", cid_base], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # 2. Oracle solve.sh check
    cid_sol = start_container(ws)
    try:
        subprocess.run(["docker", "cp", str(solve_file), f"{cid_sol}:/tmp/solve.sh"], check=True)
        rs = subprocess.run(
            ["docker", "exec", cid_sol, "bash", "/tmp/solve.sh"],
            capture_output=True,
            text=True,
        )
        if rs.returncode != 0:
            print(f"[FAIL] {name}: solve.sh failed:\n{rs.stdout}\n{rs.stderr}")
            return False
        ro_ok, bad = check_readonly(cid_sol, manifest)
        sp, st, sout = run_pytest_in_container(cid_sol, test_file)
    finally:
        subprocess.run(["docker", "rm", "-f", cid_sol], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    ok = (bt >= 6 and bp < bt / 2) and (st == bt and sp == st) and ro_ok
    status = "OK  " if ok else "FAIL"
    print(f"[{status}] {name:26s} | baseline={bp}/{bt} | oracle={sp}/{st} | readonly_ok={ro_ok} {bad if bad else ''}")
    if not ok:
        print("--- BASELINE OUT ---\n", bout[-600:])
        print("--- ORACLE OUT ---\n", sout[-800:])
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks-dir", default=str(ROOT / "tasks"))
    args = ap.parse_args()
    tasks_dir = Path(args.tasks_dir)
    all_ok = True
    for tdir in sorted(tasks_dir.iterdir()):
        if tdir.is_dir():
            if not validate_task(tdir):
                all_ok = False
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
