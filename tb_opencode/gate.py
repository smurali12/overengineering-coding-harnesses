"""Validate authentication evidence from original artifacts before scheduling."""

import hashlib
import json
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def binding(root, profile):
    return {
        "launcher": sha(root / "release.json"),
        "benchmark": sha(root / "protocol.json"),
        "profile": str(profile.resolve()),
    }


def rows(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def fresh_boot(agent):
    receipts = rows(agent / "session-startup.jsonl")
    return len(receipts) == 1 and receipts[0].get("event") == "prior_session_recovery_disabled"


def dispatch_evidence(agent):
    ledger = rows(agent / "inference.jsonl")
    terminal = rows(agent / "controller-result.jsonl")
    if any(x.get("event") in ("http.dispatch", "ws.dispatch") for x in ledger) or any(
        x.get("inference_dispatch_observed") is True for x in terminal
    ):
        return "dispatch_observed"
    if any(x.get("termination") == "auth_preflight_inference_blocked" for x in terminal):
        return "attempt_blocked"
    if any(x.get("event") == "model.request.hook" for x in rows(agent / "auth-debug.jsonl")):
        return "request_attempt_observed"

    # A missing ledger by itself cannot prove that a preflight completed.
    proofs = rows(agent / "authentication-preflight.jsonl")
    if (
        not ledger and proofs and proofs[-1].get("status") == "PASS"
        and proofs[-1].get("inferenceDispatched") is False
        and len(terminal) == 1
        and terminal[0].get("inference_dispatch_observed") is False
        and terminal[0].get("status") == "authentication_preflight_completed"
    ):
        return "verified_zero"
    return "unverified"


def _discovery_only(row):
    return (
        row.get("host") == "api.openai.com" and row.get("path") == "/v1/models"
        and (row.get("method") == "GET" or (
            row.get("event") == "response" and 200 <= row.get("status", 0) < 300
        ))
    )


def evidence_checks(agent, cell):
    auth = rows(agent / "authentication-preflight.jsonl")
    proof = auth[-1] if auth else {}
    lifecycle = rows(agent / "authentication.jsonl")
    terminal = rows(agent / "controller-result.jsonl")
    network = rows(agent / "authentication-network.jsonl")
    isolation = agent / "controller-isolation.json"
    expected = {
        "status": "PASS", "phase": "complete", "provider": "openai",
        "model": cell["model"], "variant": "high", "method": "chatgpt-token-sharing",
        "baseURL": "https://api.openai.com/v1", "transport": "http", "highAvailable": True,
    }
    return {
        "fresh_attempt_boot": fresh_boot(agent),
        "profile_access": any(
            x.get("profileReadable") is True and x.get("dataDirectoryWritable") is True for x in auth
        ),
        "native_preinference_boundary": all(proof.get(k) == v for k, v in expected.items()),
        "native_credential": any(
            x.get("phase") == "native_connection_resolved" and x.get("resolutionSucceeded") is True
            for x in lifecycle
        ) and any(
            x.get("phase") == "stored_native_credential" and x.get("type") == "oauth"
            and x.get("methodID") == "chatgpt-token-sharing" for x in lifecycle
        ),
        "policy_ready": any(x.get("location") == "/app" for x in rows(agent / "policy-ready.jsonl")),
        "controller_terminal": (
            len(terminal) == 1 and terminal[0].get("status") == "authentication_preflight_completed"
            and terminal[0].get("phase") == "complete"
            and terminal[0].get("termination") == "inference_not_requested"
            and terminal[0].get("inference_dispatch_observed") is False
        ),
        "discovery_only": bool(network) and all(map(_discovery_only, network)),
        "isolation": isolation.is_file() and json.loads(isolation.read_text()) == {
            "network": "bridge", "docker_socket": False,
            "profile_scope": "trusted native process only", "task_network": "none",
        },
    }


def evidence_hashes(folder):
    return {
        str(path.relative_to(folder)): sha(path)
        for path in sorted(folder.rglob("*"))
        if path.is_file() and path.name != "preflight-result.json"
    }


def validate_report(path, expected, manifest):
    report = json.loads(path.read_text())
    reports = report.get("reports", [])
    if (
        report.get("status") != "PASS" or report.get("binding") != expected
        or report.get("scientific_model_observation") is not False or len(reports) != 2
    ):
        raise RuntimeError("Missing or stale preflight")

    for cell, item in zip(manifest["cells"][:2], reports, strict=True):
        folder = path.resolve().parent / cell["model"]
        trials = list((folder / "harbor").glob("*/*/result.json"))
        if (
            len(trials) != 1 or item.get("cell") != cell or item.get("status") != "PASS"
            or item.get("scientific_model_observation") is not False
            or item.get("evidence") != evidence_hashes(folder)
        ):
            raise RuntimeError("Preflight evidence mismatch")

        agent = trials[0].parent / "agent"
        ids = json.loads((agent / "controller-identities.json").read_text())
        task = json.loads((agent / "container-resolution.json").read_text())
        supervisor = Path(__file__).parent / "backend/container-process.py"
        if (
            not task.get("running") or not ids.get("task") or ids["task"] != task.get("container_id")
            or json.loads(trials[0].read_text()).get("exception_info") is not None
            or json.loads((agent / "controller-cleanup.json").read_text()).get("all_removed") is not True
            or sha(supervisor) not in (agent / "task-dependencies.txt").read_text()
            or (agent / "scripted.jsonl").exists()
        ):
            raise RuntimeError("Invalid preflight lifecycle")
        if item.get("dispatch_evidence") != "verified_zero" or dispatch_evidence(agent) != "verified_zero":
            raise RuntimeError("Unverified authentication-only execution")

        fresh = evidence_checks(agent, cell)
        required = (
            *fresh, "harbor_process_success", "no_agent_exception", "designated_task_resolved",
            "no_inference_dispatch", "controller_broker_removed", "task_removed",
        )
        if not all(fresh.values()) or not all(item.get("checks", {}).get(k) is True for k in required):
            raise RuntimeError("Preflight acceptance failed")
