# Native OpenCode on Terminal-Bench

Run the OpenCode Build agent against a fresh Harbor task while keeping the OpenAI subscription profile in a separate Linux controller. Harbor grades after the controller exits. This directory is self-contained. It does not require the Claude or Gemini runners, private run logs, a collaborator's login, or an API key.

The [protocol](protocol.json) schedules four baseline cells, one per task and model. It uses the OpenCode agent loop and native tools. It does **not** run a custom full/bare ablation. See [architecture and trust boundaries](docs/architecture.md), [validation and recovery](docs/validation.md) and [research methods](docs/methods.md).

The scored four-cell baseline and the separate 16-rollout persistence-v1 study are documented in the native OpenCode persistence-v1 supplement, and the 126-rollout instruction-removal and reasoning-effort study is documented in the [phase 2 results supplement](research/native-opencode-phase2-results/README.md). They contain normalized results and offline analysis, not raw task transcripts or credentials.

## Install

Use a Unix host with Git, Python 3.12, uv, Docker with Compose and a local Unix socket, Node 24 with npm, Bun 1.4.4, and ripgrep. The reference host used Docker Desktop 29.10.1 on Apple Silicon. The Linux task must support Python 3 and the controller's bundled search binaries. Use a dedicated Docker engine with no sensitive workloads.

On macOS, start Docker Desktop and install host ripgrep with `brew install ripgrep` if `command -v rg` fails. The offline simulator uses the host executable. Installing ripgrep in the Docker image alone is insufficient. For a standard Bun installation, run `export PATH="$HOME/.bun/bin:$PATH"` in the current shell.

Start at the repository root. Keep the virtual environment active and run the remaining commands from `tb_opencode`.

```sh
cd tb_opencode
umask 077
uv venv --python 3.12
. .venv/bin/activate
uv pip install 'harbor==0.28.0'
export LITELLM_LOCAL_MODEL_COST_MAP=True
mkdir -p .local
git clone https://github.com/anomalyco/opencode.git .local/opencode
git -C .local/opencode checkout --detach d98c6c183c72d0f9aa66108721b2a27c04936df2
git clone https://github.com/harbor-framework/terminal-bench.git .local/terminal-bench
git -C .local/terminal-bench checkout --detach 4070d6cef56a7d20cb5dc98d5e10ada88a6b9440
test "$(bun --version)" = 1.4.4 && (cd .local/opencode && bun install --frozen-lockfile)
python run.py
```

The last command verifies the file inventory, both Git revisions, task content hashes and Python package. It prints a four-cell preview without opening the profile or calling a model. It does not grant approval. Run the [offline tests](docs/validation.md#offline-tests) before continuing.

## Sign in once

Use a new, dedicated profile **outside Git**. The native CLI must be the same version as the embedded SDK. Keep API keys, unrelated provider accounts, config overrides, external plugins and custom instructions out of this profile. Do not reuse your everyday OpenCode database.

```sh
npm install --prefix .local/cli --no-save '@opencode/cli@2.5.1'
cli="$PWD/.local/cli/node_modules/.bin/opencode"
profile="$HOME/.local/share/researcheval-opencode-2.5.1"
umask 077
mkdir -p "$profile"/data "$profile"/config "$profile"/state "$profile"/cache "$profile"/empty
(
  cd "$profile/empty" || exit 1
  native() {
    env -i PATH="$PATH" HOME="$profile" XDG_DATA_HOME="$profile/data" \
      XDG_CONFIG_HOME="$profile/config" XDG_STATE_HOME="$profile/state" \
      XDG_CACHE_HOME="$profile/cache" "$cli" "$@"
  }
  test "$(native --version)" = 'opencode v2.5.1' || exit 1
  native auth login openai --method chatgpt-token-sharing --standalone
)
```

Complete **Sign in with ChatGPT** in the browser. The native resolver manages OAuth storage and refresh. Do not export credentials. Close other processes using the profile. If the method or either requested high variant is unavailable to your account, stop. No alternative model or API-key route is approved. Check subscription usage and disable paid overage in your account where applicable. The controller cannot guarantee provider billing treatment or remaining allowance.

## Validate without model inference

```sh
sh validate.sh
```

This runs the Python and Bun suites, builds the driver image, runs all Node tests with Docker enabled, then runs seven scripted Harbor diagnostics and two authentication-only checks. A failed suite or skipped Node test blocks acceptance. Installation, image builds, catalog discovery and possible native OAuth refresh use the network. Model inference is blocked in these checks. Inspect the printed directory and require the [acceptance criteria](docs/validation.md#docker-acceptance). No previous acceptance bundle ships with this release.

## Run only after explicit approval

Replace the example directory with the one printed by validation. Use the same profile and checkout. This command is still a preview.

```sh
checks=runs/check.REPLACE_ME
baseline() {
  python run.py --acceptance "$checks/scripted/acceptance.json" \
    --preflight "$checks/auth/preflight-result.json" "$@"
}
baseline
```

Only after reviewing the preview and obtaining approval, use `baseline --run`. That requests live subscription inference. To continue an interrupted study after resolving the cause, review `baseline --resume`, then use `baseline --resume --run` with approval. Recreate the function in a new shell. Do not start a new output directory to recover a run. [Recovery](docs/validation.md#quota-and-recovery) explains the checkpoint rules.

Everything under `runs/` is private, including raw task output, native events, provider metadata and verifier records. Share only reviewed, sanitized summaries.
