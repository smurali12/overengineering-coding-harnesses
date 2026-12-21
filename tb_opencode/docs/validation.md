# Validation and recovery

Run commands from `tb_opencode` with the Harbor virtual environment active. All three Python entry points default to no live inference.

## Offline tests

After installing the pinned checkouts and dependencies, these commands require no profile or network.

```sh
export LITELLM_LOCAL_MODEL_COST_MAP=True
python -m compileall -q ./*.py backend tests
python -m unittest discover -f -s tests
node --test tests/*.test.mjs
sh tests/native.sh --bail=1
python run.py
```

- The sustained search simulation requires host `rg` on PATH. The fixture resolves it before starting the broker and sets its own `SIM_RG`. Compaction, transport, quota and deadline simulations do not require a search executable.
- Python exercises the installed Harbor Compose implementation with mocked subprocess boundaries, image staging, profile separation, stale evidence, scoring and checkpoint recovery. The embedded session tests use the real SDK with synthetic HTTP and a Docker CLI simulator. If the OS denies Unix socket creation, the offline harness explicitly reports a stdio fallback that checks command construction only.
- Node covers broker authentication, Docker argument confinement, filesystem operations, command lifecycle and route policy. The detached-descendant test requires the Docker validation image. An offline skip cannot satisfy Docker acceptance.
- Bun stages tests in the pinned SDK tree with a temporary HOME and state. It checks two consecutive turns, active refresh, invalid grant, stale bearer rejection, subscription-only requests, prior-session replay and fresh startup. The fixtures use synthetic credentials and controlled network responses.
- `python run.py` checks the release inventory and upstream pins. A missing file, stale binding, conflicting observation or inconsistent checkpoint blocks execution.

## Docker acceptance

Run `sh validate.sh` after the [dedicated profile setup](../README.md#sign-in-once). The script ends at a scheduler preview. Keep the generated directory intact. Require all of the following.

| File under `runs/check.*` | Required evidence |
|---|---|
| `driver.log` | All broker, driver and policy tests passed, zero skips |
| `scripted/acceptance.json` | Seven passed cases. Four 20-step sessions plus quota, transport failure and shortened budget diagnostics |
| `auth/preflight-result.json` | Both model selectors pass all 14 checks including `fresh_attempt_boot` and `no_inference_dispatch`. Each reports `dispatch_evidence=verified_zero` |
| `preview.json` | `evidence_validated=true`, `inference_authorized=false`, four pending cells for a fresh run |

### Detached-descendant cancellation

Running `node --test tests/*.test.mjs` alone skips the detached-descendant test even with Docker running. [The test](../tests/driver.test.mjs#L96-L110) needs the **image name** in `OPENCODE_DRIVER_DOCKER_TEST`. The full `sh validate.sh` command sets it automatically. The isolated check below requires Node 24, a reachable local Linux Docker engine, and permission to build and remove a disposable container. The image supplies Python, a shell and `setsid`. It runs without task networking or an authentication profile.

```sh
(
  set -eu
  docker info >/dev/null
  image="research-eval-cancel-$$"
  docker build -t "$image" - < native/Dockerfile.base
  trap 'docker image rm "$image" >/dev/null 2>&1 || true' EXIT
  OPENCODE_DRIVER_DOCKER_TEST="$image" node --test tests/driver.test.mjs
)
```

Require four driver tests passed and zero skipped. This targeted check alone does not authorize a baseline.

### Evidence

The scripted controller has no profile or network. It exercises real Harbor tasks, native tools and independent grading. The historical missing-search regression uses [a test-only supervisor](../tests/legacy-supervisor.py) inside disposable diagnostic containers. The authentication-only controller uses the real dedicated profile and discovery path with model dispatch blocked. A blocked attempt, an absent ledger, or a false observation flag alone never proves successful preflight completion.

[release.json](../release.json) identifies this portable build separately from its validated research predecessor. It binds source, protocol, tests and container inputs. It is a consistency check, not a signature. Review the Git tree as well. [gate.py](../gate.py) and [diagnostics.py](../diagnostics.py) recheck raw artifacts and bindings. A different release requires fresh acceptance. Never edit a report to transfer approval. Published research infrastructure and private acceptance runs are not installation dependencies.

## Quota and recovery

**The scheduler exits on interruption. It does not poll, sleep until reset or resume automatically.**

| Signal | Behavior and source |
|---|---|
| HTTP 429, or captured `x-codex-*` / `x-ratelimit-*` header ending in `used-percent` at least 100 | The [HTTP response hook](../native/native-live-plugin.ts#L188-L205) records status and matching headers and interrupts with `quota_exhausted`. A 429 can be transient. It does not identify a specific exhausted allowance. |
| Native retry carrying `subscription_sharing_usage_limit_exceeded` or `subscription_sharing_workplace_individual_usage_limit_exceeded` | The [retry hook](../native/native-live-plugin.ts#L312-L327) stops further retries. |
| HTTP 401/403 or redirect | Authentication or routing interruption. Check profile access and policy before retrying. |
| WebSocket quota frames | The policy recognizes exhausted percentages, denial of ordinary usage and reported credits. The approved token-sharing experiment uses HTTP. Do not assume frame visibility on HTTP. |

These hooks cover primary and auxiliary calls. The [session](../native/native-live-session.ts) records the first fatal reason and interrupts the active execution. The fetch guard stops later requests. Already in-flight work may have consumed allowance. [controller.py](../controller.py) retains output before cleanup. Harbor can still run a verifier after an exception. [metrics.py](../metrics.py) excludes that reward, retains observed usage and records incomplete accounting. Cleanup failures or hard process termination may require operator inspection.

The native profile does not expose a guaranteed allowance reading at startup. `quota.jsonl` preserves supported response headers, including reset hints when present. No dependable percentage, reset timestamp, next-eligible time or account-wide billing audit is derived. The [session tests](../tests/test_session.py) simulate a 429 and require prompt interruption. [Record tests](../tests/test_records.py) exercise partial usage, auxiliary requests, first failure, exclusions and recovery.

1. Inspect `runs/baseline/paused.json`, the latest numbered attempt's `research-metrics.json`, and its private `harbor/*/*/agent/` records. Preserve previous attempts. A pause marker can outlive a successful resume. Use the preview to determine pending cells.
2. Confirm ordinary subscription availability through the provider's supported UI. Do not probe by sending inference. If the profile or implementation changed, repeat acceptance.
3. With the [baseline function](../README.md#run-only-after-explicit-approval) defined, run `baseline --resume`. If authorized, use `baseline --resume --run`. The [scheduler](../run.py) locks the output and profile, checks prior container IDs and starts a new task and session for the pending cell. It never splices trajectories. Valid scores including zero are retained even after a lost completion checkpoint. Duplicate scores, conflicting records or `review-required.json` require reconciliation.

**Optional follow-up** — A separate opt-in supervisor could persist the pause and wait for all known exhausted windows plus a safety buffer. Use cancellable sleeps and bounded exponential backoff for supported non-inference availability checks. When availability is ambiguous or no such interface exists, remain paused for confirmation. Recheck locks, evidence and pending cells before resuming. Never switch models, purchase credits or use paid fallback.
