"""Deterministic, single-dispatch Harbor scheduler with durable attempt records."""
import argparse
import asyncio
from contextlib import contextmanager
import fcntl
import hashlib
import itertools
import json
import os
import math
from pathlib import Path
import random
import signal
import re
import subprocess
import time
import tomllib

from .protocol import AppServer, AuthenticationError, EFFORTS, MODELS, ProtocolError, discover, validate_model
from .notify import notify
from .quota import QuotaReadError, quota_state, read_quota_with_retry
from .replication_config import PRESETS
from .rollout import append

REVISION = "4070d6cef56a7d20cb5dc98d5e10ada88a6b9440"
_HELD_LOCKS = set()


def checkpoint(path, value):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w") as stream:
        json.dump(value, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


@contextmanager
def dispatch_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    key = str(path.resolve())
    if key in _HELD_LOCKS:
        yield
        return
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _HELD_LOCKS.add(key)
        try:
            yield
        finally:
            _HELD_LOCKS.remove(key)


def matrix(config):
    dimensions = (config["tasks"], config["models"], config["presets"], config["efforts"])
    for values in dimensions:
        if not values or len(values) != len(set(values)):
            raise ValueError("Each matrix dimension must be nonempty and unique")
    tasks, models, presets, efforts = dimensions
    seconds = config.get("seconds")
    harness = config.get("harness")
    if harness != "research_eval":
        raise ValueError("Unknown harness")
    if (
        seconds is not None or "continuation" in config
        or set(config.get("task_digests", {})) != set(tasks)
        or "gpt-5.6-sol" in models
    ):
        raise ValueError("ResearchEval requires task digests and uses either its historical limits or the horizon policy")
    if (not all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", task) for task in tasks)
        or not set(models) <= set(MODELS) or not set(presets) <= PRESETS.keys()
        or not set(efforts) <= EFFORTS
        or (seconds is not None and (type(seconds) is not int or seconds < 1))
        or type(config.get("continuation", True)) is not bool
        or type(config["trials"]) is not int or config["trials"] < 1):
        raise ValueError("Invalid task, model, preset, effort, time or trial count")
    horizon = config.get("horizon")
    if "horizon" in config and (
        not isinstance(horizon, dict)
        or set(horizon) != {"active_seconds", "max_turns", "snapshot_every_actions"}
        or any(type(value) is not int or value < 1 for value in horizon.values())
        or horizon["active_seconds"] > 28800
    ):
        raise ValueError("Invalid opt-in ResearchEval horizon policy")
    result = []
    if horizon:
        tasks = list(tasks)
        random.Random(f"{config['seed']}:tasks").shuffle(tasks)
    for task in tasks:
        block = list(itertools.product([task], models, presets, efforts, range(1, config["trials"] + 1)))
        random.Random(f"{config['seed']}:{task}").shuffle(block)
        result.extend(block)
    return result


def benchmark_checkout(root, tasks):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()

    if git("rev-parse", "HEAD") != REVISION or git("status", "--porcelain", "--untracked-files=all"):
        raise ValueError("Expected a clean checkout of the official Terminal-Bench 4.1.0 release")
    for task in tasks:
        path = root / "tasks" / task
        if not (path / "task.toml").is_file() or not (path / "instruction.md").is_file():
            raise ValueError(f"Task missing from pinned release: {task}")


async def preflight(home, *, text_only=False, log=None):
    async with AppServer(home, text_only=text_only) as server:
        async with asyncio.timeout(30):
            catalog = await discover(server)
        def record(event):
            if log is not None:
                append(log, event)
        return catalog, await read_quota_with_retry(server, record)


def lifecycle(out, event, **details):
    marker = os.environ.get("STUDY_LIFECYCLE_MARKER")
    if marker:
        path = Path(marker)
        path.parent.mkdir(parents=True, exist_ok=True)
        checkpoint(path, {"event": event, **details})
    if event != "running":
        message = " | ".join([out.name, *(f"{key}={value}" for key, value in details.items())])
        notify(f"ResearchEval {event}", message)


def pause(out, status, *, quota_status=None, resets_at=None, **details):
    checkpoint(out / "pause.json", {
        "status": status, "quota_status": quota_status, "resets_at": resets_at, **details,
    })
    event_status = "quota exhausted" if status in {"quota_stop", "paused"} or quota_status == "paused" else status
    lifecycle(out, "paused", reason=event_status, quota_status=quota_status, resets_at=resets_at, **details)


def wait_for_subscription(home, out, *, text_only, log, state_path, poll_seconds=300,
                          safety_seconds=60, clock=time.time, sleeper=time.sleep):
    """Wait durably and fail closed until the provider reports usable quota."""
    waiting_started = clock()
    previous = {}
    if state_path.exists():
        try:
            previous = json.loads(state_path.read_text())
            waiting_started = previous.get("waiting_started_at", waiting_started)
        except (OSError, ValueError):
            previous = {}
    backoff = 60
    notified_wait = bool(previous)
    while True:
        try:
            catalog, quota = asyncio.run(preflight(home, text_only=text_only, log=log))
            state, reset = quota_state(quota, now=clock())
        except (QuotaReadError, ProtocolError, AuthenticationError, OSError, TimeoutError) as error:
            state, reset, quota, catalog = error_status(error), None, None, None
            if state in {"authentication_error", "protocol_error"}:
                raise
        now = clock()
        if state == "ready":
            elapsed = max(0.0, now - waiting_started)
            if state_path.exists():
                state_path.unlink()
            append(log, {"event": "quota_wait_complete", "wait_seconds": elapsed,
                         "quota": quota})
            if notified_wait:
                lifecycle(out, "quota available, resuming", wait_seconds=elapsed)
            return catalog, quota, elapsed
        expected_reset = reset
        delay = (min(poll_seconds, max(1, expected_reset + safety_seconds - now))
                 if expected_reset is not None else min(backoff, poll_seconds))
        details = {"status": state, "reset_at": expected_reset,
                   "next_check_at": now + delay, "waiting_started_at": waiting_started,
                   "quota": quota, "error": state if quota is None else None}
        checkpoint(state_path, details)
        append(log, {"event": "quota_wait", **details})
        if not notified_wait or previous.get("reset_at") != expected_reset:
            lifecycle(out, "waiting for subscription quota", reset_at=expected_reset,
                      reset_in_seconds=max(0, expected_reset - now) if expected_reset else None,
                      quota_status=state)
        notified_wait = True
        previous = details
        sleeper(max(1, delay))
        backoff = min(max(60, backoff * 2), poll_seconds)



def verify_replication_checkout(root, config):
    from importlib.metadata import version
    from harbor.publisher.packager import Packager

    if version("harbor") != "0.28.0":
        raise ValueError("The replication requires Harbor 0.28.0")
    for task, digest in config["task_digests"].items():
        actual, _ = Packager.compute_content_hash(root / "tasks" / task)
        if f"sha256:{actual}" != digest:
            raise ValueError(f"Task digest mismatch: {task}")


def trial_result(directory):
    items = list((directory / "harbor" / "trial").glob("*/result.json"))
    if len(items) != 1:
        return {"status": "missing_harbor_result"}
    result = json.loads(items[0].read_text())
    rewards = (result.get("verifier_result") or {}).get("rewards") or {}
    if (result.get("exception_info") or not rewards
        or any(type(value) not in (int, float) or not math.isfinite(value) for value in rewards.values())):
        return {"status": "verifier_or_infrastructure_failure"}
    return {"status": "scored", "rewards": rewards}


def harbor_exception(directory):
    paths = list((directory / "harbor" / "trial").glob("*/result.json"))
    if len(paths) != 1:
        return None
    error = json.loads(paths[0].read_text()).get("exception_info")
    return error.get("exception_type") if error else None


def collect_verifier(directory):
    """Reference the original reports and preserve every available denominator."""
    reports = {}
    for path in sorted((directory / "harbor" / "trial").glob("*/verifier/ctrf*.json")):
        try:
            report = json.loads(path.read_text())["results"]
            reports[path.name] = {"path": str(path.relative_to(directory)), "summary": report["summary"]}
        except (ValueError, KeyError, TypeError):
            reports[path.name] = {"path": str(path.relative_to(directory)), "invalid": True}
    return reports


def run(config, args):
    cells = matrix(config)
    root, home, out = (Path(path).resolve() for path in (args.checkout, args.home, args.out))
    fingerprint = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / "manifest.json"
    with dispatch_lock(home / "benchmark-dispatch.lock"):
        benchmark_checkout(root, config["tasks"])
        verify_replication_checkout(root, config)
        if config.get("horizon"):
            from .horizon_preflight import verify_preflight
            verify_preflight(config, getattr(args, "preflight_report", None))
        expected = {"config": config, "sha256": fingerprint, "benchmark_revision": REVISION}
        if manifest.exists() and json.loads(manifest.read_text()) != expected:
            raise ValueError("Resume manifest differs from existing run")
        checkpoint(manifest, expected)
        count = sum((out / f"{index:04d}" / "complete.json").exists() for index in range(len(cells)))
        lifecycle(out, "started", completed=count, total=len(cells),
                  models=",".join(config["models"]), tasks=",".join(config["tasks"]),
                  configurations=",".join(config["presets"]))
        if getattr(args, "wait_for_quota", False):
            catalog, _quota, waited = wait_for_subscription(
                home, out, text_only=True, log=out / "quota.jsonl",
                state_path=out / "quota-wait.json", safety_seconds=args.reset_buffer,
                poll_seconds=args.max_poll,
            )
            append(out / "quota-wait.jsonl", {"event": "wait_accounting", "seconds": waited})
        else:
            catalog, _quota = asyncio.run(preflight(home, text_only=True, log=out / "quota.jsonl"))
        for model, effort in itertools.product(config["models"], config["efforts"]):
            validate_model(catalog, model, effort)
        for index, (task, model, preset, effort, trial) in enumerate(cells):
            cell = out / f"{index:04d}"
            if (cell / "complete.json").exists():
                continue
            for previous in sorted(cell.glob("attempt-*/outcome.json")):
                outcome = json.loads(previous.read_text())
                if outcome["status"] == "scored":
                    checkpoint(cell / "complete.json", {"attempt": previous.parent.name, **outcome})
                    count += 1
                    break
            if (cell / "complete.json").exists():
                continue
            details = {"model": model, "task": task, "configuration": preset,
                       "attempt": len(list(cell.glob("attempt-*"))) + 1}
            lifecycle(out, "running", completed=count, total=len(cells), **details)
            try:
                if getattr(args, "wait_for_quota", False):
                    _, quota, waited = wait_for_subscription(
                        home, out, text_only=True, log=out / "quota.jsonl",
                        state_path=out / "quota-wait.json", safety_seconds=args.reset_buffer,
                        poll_seconds=args.max_poll,
                    )
                    append(out / "quota-wait.jsonl", {"event": "wait_accounting", "seconds": waited,
                                                       "before_cell": cell.name})
                else:
                    _, quota = asyncio.run(preflight(home, text_only=True, log=out / "quota.jsonl"))
            except (QuotaReadError, ProtocolError, OSError, TimeoutError) as error:
                pause(out, error_status(error), completed=count, total=len(cells), **details)
                return
            append(out / "quota.jsonl", {"quota": quota, "before_cell": cell.name})
            state, reset = quota_state(quota)
            if state != "ready":
                pause(out, state, quota_status=state, resets_at=reset, completed=count, total=len(cells), **details)
                return
            task_path = root / "tasks" / task
            with (task_path / "task.toml").open("rb") as stream:
                official_seconds = tomllib.load(stream).get("agent", {}).get("timeout_sec")
            cell.mkdir(exist_ok=True)
            unfinished = sorted(cell.glob("attempt-*"))
            for old in unfinished:
                if not (old / "outcome.json").exists():
                    checkpoint(old / "outcome.json", {"status": "interrupted"})
            directory = cell / f"attempt-{len(unfinished) + 1:04d}"
            directory.mkdir()
            checkpoint(directory / "quota-before.json", quota)
            checkpoint(directory / "cell.json", {
                "task": task, "model": model, "preset": preset, "effort": effort, "trial": trial,
                "official_agent_timeout_seconds": official_seconds,
                "task_digest": config["task_digests"][task],
                "controller_cap_seconds": config.get("seconds"),
                **({"execution_policy": config["horizon"]} if config.get("horizon") else {}),
                "rollout_id": f"{fingerprint}:{index}", "started_at": time.time(),
            })
            if config.get("horizon"):
                agent = "study.research_eval:HorizonResearchEvalAgent"
            else:
                agent = "study.research_eval:CodexResearchEvalAgent"
            cmd = [
                "harbor", "run", "--path", str(task_path),
                "--agent", agent, "--model", model,
                "--env", "docker", "--n-concurrent", "1", "--n-samples", "1", "--max-retries", "0",
                "--job-name", "trial", "--jobs-dir", str(directory / "harbor"),
            ]
            options = {"preset": preset, "effort": effort, "controller_home": str(home),
                       "attempt_dir": str(directory)}
            if config.get("horizon"):
                options["horizon"] = config["horizon"]
                cmd.extend(["--cpus", "limit", "--memory", "limit"])
            else:
                cmd.extend(["--cpus", "ignore", "--memory", "ignore"])
            for key, value in options.items():
                cmd.extend(["--agent-kwarg", f"{key}={json.dumps(value)}"])
            env = {key: os.environ[key] for key in ("PATH", "HOME", "USER", "LANG", "TMPDIR")
                   if key in os.environ}
            env.update(STUDY_REVIEWED="1", PYTHONPATH=str(Path(__file__).resolve().parents[1]))
            trial_started = time.monotonic()
            with (directory / "harbor.log").open("w") as log:
                with subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT,
                                      start_new_session=True) as process:
                    try:
                        return_code = process.wait()
                    except BaseException:
                        if process.poll() is None:
                            os.killpg(process.pid, signal.SIGTERM)
                            try:
                                process.wait(timeout=15)
                            except subprocess.TimeoutExpired:
                                os.killpg(process.pid, signal.SIGKILL)
                                process.wait()
                        raise
            status_path = directory / "agent-result.json"
            outcome = json.loads(status_path.read_text()) if status_path.exists() else {"status": "agent_missing"}
            if outcome["status"] == "completed" and return_code == 0:
                outcome.update(trial_result(directory))
            outcome["verifier_reports"] = collect_verifier(directory)
            outcome["harbor_exception_type"] = harbor_exception(directory)
            if return_code and outcome["status"] == "completed":
                outcome["status"] = "harbor_process_failure"
            outcome["trial_execution_seconds"] = time.monotonic() - trial_started
            checkpoint(directory / "outcome.json", outcome)
            if outcome["status"] == "scored":
                checkpoint(cell / "complete.json", {"attempt": directory.name, **outcome})
                count += 1
                report = collect_verifier(directory).get("ctrf.json", {}).get("summary", {})
                fraction = f"{report['passed']}/{report['tests']}" if report.get("tests") else "unavailable"
                lifecycle(out, "cell completed", completed=count, total=len(cells),
                          reward=outcome["rewards"].get("reward"), tests=fraction,
                          elapsed_seconds=round(outcome["trial_execution_seconds"], 1), **details)
            try:
                _, quota = asyncio.run(preflight(home, text_only=True, log=out / "quota.jsonl"))
            except (QuotaReadError, ProtocolError, OSError, TimeoutError) as error:
                state, reset = error_status(error), None
                if not (state == "quota_service_unavailable"
                        and outcome["status"] in {"scored", "quota_stop"}
                        and getattr(args, "wait_for_quota", False)):
                    pause(out, outcome["status"] if outcome["status"] != "scored" else state,
                          quota_status=state, completed=count, total=len(cells), **details)
                    return
            else:
                checkpoint(directory / "quota-after.json", quota)
                append(out / "quota.jsonl", {"quota": quota, "after": directory.relative_to(out).as_posix()})
                state, reset = quota_state(quota)
            if outcome["status"] != "scored" or state != "ready":
                if (outcome["status"] == "quota_stop"
                    or outcome["status"] == "scored" and state in {"paused", "unknown", "quota_service_unavailable"}
                ) and getattr(args, "wait_for_quota", False):
                    lifecycle(out, "waiting for subscription quota", quota_status=state,
                              reset_at=reset, completed=count, total=len(cells), **details)
                    _catalog, _quota, waited = wait_for_subscription(
                        home, out, text_only=True, log=out / "quota.jsonl",
                        state_path=out / "quota-wait.json", safety_seconds=args.reset_buffer,
                        poll_seconds=args.max_poll,
                    )
                    append(out / "quota-wait.jsonl", {"event": "wait_accounting", "seconds": waited,
                                                       "after_cell": cell.name})
                    # The attempt remains immutable. The next pass allocates a fresh attempt.
                    return run(config, args)
                pause(out, outcome["status"], quota_status=state, resets_at=reset,
                      completed=count, total=len(cells), **details)
                return
        (out / "pause.json").unlink(missing_ok=True)
        lifecycle(out, "completed", completed=count, total=len(cells),
                  models=",".join(config["models"]), tasks=",".join(config["tasks"]),
                  configurations=",".join(config["presets"]))


def error_status(error):
    if isinstance(error, QuotaReadError):
        return error.status
    if isinstance(error, AuthenticationError):
        return "authentication_error"
    if isinstance(error, ProtocolError):
        return "protocol_error"
    return "infrastructure_error"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", default=".local/codex")
    sub = parser.add_subparsers(dest="action", required=True)
    discover_command = sub.add_parser("discover")
    discover_command.add_argument("--text-only", action="store_true")
    for name in ("dry-run", "run"):
        command = sub.add_parser(name)
        command.add_argument("manifest", type=Path)
        if name == "run":
            command.add_argument("--checkout", required=True)
            command.add_argument("--out", required=True)
            command.add_argument("--reviewed", action="store_true", required=True)
            command.add_argument("--preflight-report", type=Path)
            command.add_argument("--wait-for-quota", action="store_true")
            command.add_argument("--reset-buffer", type=int, default=60)
            command.add_argument("--max-poll", type=int, default=300)
    args = parser.parse_args()
    if args.action == "run" and (args.max_poll < 1 or args.reset_buffer < 0):
        parser.error("--max-poll must be positive and --reset-buffer must be nonnegative")
    if args.action == "discover":
        catalog, quota = asyncio.run(preflight(args.home, text_only=args.text_only))
        print(json.dumps({"models": catalog, "quota": quota}, indent=2))
        return
    config = json.loads(args.manifest.read_text())
    if args.action == "dry-run":
        print(json.dumps(matrix(config), indent=2))
    else:
        try:
            run(config, args)
        except (QuotaReadError, ProtocolError) as error:
            pause(Path(args.out), error_status(error))


if __name__ == "__main__":
    main()
