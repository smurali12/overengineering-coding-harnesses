"""Zero-inference preflight and offline official grading for workspace snapshots."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

from .runner import REVISION, benchmark_checkout, checkpoint, matrix, verify_replication_checkout

AGENT = "study.snapshots:SnapshotFixture"
ORACLE = "study.snapshots:SnapshotOracle"


def docker_host():
    raw = subprocess.check_output(["docker", "info", "--format", "{{json .}}"], text=True)
    info = json.loads(raw)
    return {key: info[key] for key in ("ID", "Architecture", "NCPU", "MemTotal", "ServerVersion")}


def verify_preflight(config, path):
    if path is None:
        raise ValueError("The horizon protocol requires a passing --preflight-report")
    report = json.loads(path.read_text())
    if (report["revision"] != REVISION or report["task_digests"] != config["task_digests"]
        or report["docker"] != docker_host()
        or set(report["passed"]) != set(config["tasks"])):
        raise ValueError("Preflight report does not match the manifest or current Docker host")


def grade(checkout, task, output, *, oracle=False, **options):
    output.mkdir(parents=True, exist_ok=False)
    command = [
        "harbor", "run", "--path", str(checkout / "tasks" / task),
        "--agent", ORACLE if oracle else AGENT, "--env", "docker",
        "--cpus", "limit", "--memory", "limit", "--n-concurrent", "1",
        "--n-samples", "1", "--max-retries", "0", "--job-name", "trial",
        "--jobs-dir", str(output),
    ]
    if "capture" in options and not oracle:
        command.append("--force-build")
    if oracle:
        options["task_dir"] = checkout / "tasks" / task
    for key, value in options.items():
        command.extend(["--agent-kwarg", f"{key}={json.dumps(str(value))}"])
    with (output / "harbor.log").open("w") as log:
        subprocess.run(command, check=True, stdout=log, stderr=subprocess.STDOUT)
    paths = list((output / "trial").glob("*/result.json"))
    if len(paths) != 1:
        raise RuntimeError(f"Expected one Harbor trial result in {output}")
    result = json.loads(paths[0].read_text())
    rewards = (result.get("verifier_result") or {}).get("rewards")
    if result.get("exception_info") or not rewards:
        raise RuntimeError(f"Official verifier did not produce a score in {output}")
    tests = {}
    for report_path in sorted((paths[0].parent / "verifier").glob("ctrf*.json")):
        report = json.loads(report_path.read_text())["results"]
        tests[report_path.name] = sorted((test["name"], test["status"]) for test in report["tests"])
    return {"rewards": rewards, "tests": tests}


def snapshot_rows(directory):
    rows = [json.loads(line) for line in (directory / "index.jsonl").read_text().splitlines()]
    for row in rows:
        if (not re.fullmatch(r"[0-9]{4,}\.tar\.gz", row["file"])
            or not re.fullmatch(r"[0-9a-f]{64}", row["sha256"])):
            raise ValueError("Invalid snapshot index row")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preflight", "grade"))
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--attempt", type=Path)
    args = parser.parse_args()
    config = json.loads(args.manifest.read_text())
    matrix(config)
    checkout = args.checkout.resolve()
    benchmark_checkout(checkout, config["tasks"])
    verify_replication_checkout(checkout, config)
    out = args.out.resolve()
    if args.mode == "grade":
        if args.attempt is None:
            parser.error("grade requires --attempt")
        attempt = args.attempt.resolve()
        task = json.loads((attempt / "cell.json").read_text())
        if config["task_digests"].get(task["task"]) != task["task_digest"]:
            raise ValueError("Snapshot task digest does not match the manifest")
        directory = attempt / "snapshots"
        for row in snapshot_rows(directory):
            path = out / row["file"].removesuffix(".tar.gz")
            result = grade(checkout, task["task"], path,
                           restore=directory / row["file"], sha256=row["sha256"])
            checkpoint(path / "offline-result.json", {**row, **result})
        return

    host = docker_host()
    if host["MemTotal"] < 4096 * 1024 * 1024 or host["NCPU"] < 4:
        raise ValueError("Docker requires at least 4 GiB and four CPUs for this block")
    out.mkdir(parents=True, exist_ok=True)
    passed = {}
    for task in config["tasks"]:
        with tempfile.TemporaryDirectory(prefix="research-eval-preflight-") as temporary:
            directory = Path(temporary)
            baseline = grade(checkout, task, out / task / "baseline", capture=directory)
            row, = snapshot_rows(directory / "snapshots")
            for index in (1, 2):
                restored = grade(checkout, task, out / task / f"replay-{index}",
                                 restore=directory / "snapshots" / row["file"], sha256=row["sha256"])
                if restored != baseline:
                    raise RuntimeError(f"Baseline and replay official grading differ for {task}")
            oracle_directory = directory / "oracle"
            oracle_directory.mkdir()
            positive = grade(checkout, task, out / task / "oracle", oracle=True,
                             capture=oracle_directory)
            if positive["rewards"].get("reward") != 1 or baseline == positive:
                raise RuntimeError(f"Official oracle did not verify a positive control for {task}")
            solved, = snapshot_rows(oracle_directory / "snapshots")
            restored = grade(checkout, task, out / task / "oracle-replay",
                             restore=oracle_directory / "snapshots" / solved["file"],
                             sha256=solved["sha256"])
            if restored != positive:
                raise RuntimeError(f"Oracle and replay official grading differ for {task}")
            passed[task] = {"baseline": baseline, "oracle": positive}
    checkpoint(out / "preflight-report.json", {
        "revision": REVISION, "task_digests": config["task_digests"],
        "docker": host, "passed": passed,
    })


if __name__ == "__main__":
    main()
