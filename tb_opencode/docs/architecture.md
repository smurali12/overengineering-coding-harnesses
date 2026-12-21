# Architecture and trust boundaries

Each attempt has one trusted host and three distinct container roles.

| Role | Authority | Restrictions |
|---|---|---|
| Harbor host | Creates the task, starts the broker and controller, collects logs and invokes the official verifier | Checks the project-scoped Compose service, full container ID, running state, mounts, networking and PID mode before execution |
| Controller | Native Build session, dedicated OAuth profile, provider network, private broker capability | No Docker socket. Model-generated workspace tools target the attached Harbor location. Code Mode's controller API is unavailable |
| Execution broker | Docker Unix socket and authenticated command channel for one fixed task ID | No profile or network. Constructs only file, run, cancel, verify and emergency kill operations |
| Task | Writable `/app`, native tool subprocesses, Python support and ripgrep | No network, profile, broker socket, host workspace, Docker socket or verifier installation during the agent phase |

The Docker socket gives the **broker** substantial host authority even when mounted read-only. The broker, SDK, plugins, Linux controller and host are trusted. The controller uses bridge networking, so the route checks cover instrumented model dispatch, not arbitrary process egress. This is not a sandbox for malicious plugins. Do not run unreviewed tasks, images or modified controllers with a personal profile.

## Execution

1. [protocol.py](../protocol.py) checks the portable release, Harbor version, upstream revisions and both task digests. [image_builder.py](../image_builder.py) stages an explicit allowlist plus a Git archive of the pinned source. The Linux build installs frozen Bun dependencies. The host profile is never in the build context.
2. [agent.py](../agent.py) uses Harbor 0.28.0's project-scoped Compose command and checks the Docker inspection result. The host resolves Docker context before stripping the controller environment. The task receives only the execution helpers and search runtime. Harbor controls the verifier separately.
3. [controller.py](../controller.py) starts the restricted broker and passes a per-attempt capability through a private volume and controller environment. It mounts only profile data read-write and config read-only on the trusted controller. The broker's socket is absent from the task. The controller starts with a small environment allowlist.
4. [native-live-session.ts](../native/native-live-session.ts) registers the Harbor workspace provider, attaches a fresh workspace and creates a new session at `/app`. OpenCode owns model selection, Build instructions, parsing, planning, native tools, context, compaction and completion. [harbor-driver.mjs](../backend/harbor-driver.mjs) implements the SDK environment contract. Paths and argument arrays travel to [execution-broker.mjs](../backend/execution-broker.mjs). Files and subprocesses operate in the same container.
5. [unattended.ts](../native/unattended.ts) replaces server startup recovery with a receipt. A shared credential database can contain unfinished turns. A fresh experiment must never resume them. The policy cancels questions without an answer and rejects permission prompts using upstream noninteractive messages. Unhandled forms stop the attempt. No automatic approval is granted.
6. The controller records events before teardown. The host collects output, removes controller and broker, and checks for surviving containers. Harbor owns task teardown and independent verification. A verifier reward alone does not establish a valid observation.

## Subscription boundary

The approved production combination is OpenCode 2.5.1, OpenAI `chatgpt-token-sharing` OAuth, native HTTP and summary compaction. The pinned [provider transform](https://github.com/anomalyco/opencode/blob/d98c6c183c72d0f9aa66108721b2a27c04936df2/packages/core/src/plugin/provider/chatgpt.ts#L303-L318) uses the OpenAI API host for this ChatGPT connection. A hostname alone does not prove which credential or plan served a request.

[native-live-plugin.ts](../native/native-live-plugin.ts) resolves the active connection through native services, reads back the credential, validates the method and checks the outgoing bearer against the current value. Native resolution handles the five-minute refresh window. Expiration zero means unknown lifetime. A changed credential does not prove a refresh HTTP request was observed. Failed authentication interrupts the attempt.

[native-live-policy.mjs](../native/native-live-policy.mjs) checks provider, destination, root model and high effort against serialized requests. Native auxiliary selections are recorded separately. Browser/headless and WebSocket policy tests cover other upstream variants. They are not fallback options for this protocol. Production acceptance requires token sharing over HTTP. No credit purchase, key substitution or provider switching is implemented.

## Known differences

The title is fixed to avoid an extra naming request. Internal Code Mode API access and old-session recovery are disabled. Permission and question handling are unattended. Cancellation and detached descendants can differ from stock local execution. Same-user cleanup markers provide cooperative evidence only. The public remote filesystem lacks some local canonicalization, streaming and mode-preserving replacement paths. Controller limits, bundled utilities and task network isolation also constrain execution. Keep these controls identical across treatments.
