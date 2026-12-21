"""Container setup and isolation probes shared by the Harbor agents."""
from harbor.models.trial.paths import EnvironmentPaths


HIDDEN_VERIFIER = "test ! -e /tests/test.sh && test ! -e /solution/solve.sh"
CREDENTIAL_ISOLATION = (
    'test -z "${OPENAI_API_KEY+x}" && test -z "${CODEX_API_KEY+x}" && '
    'test -z "${CODEX_ACCESS_TOKEN+x}" && test ! -e "$HOME/.codex/auth.json" && '
    '{ test -z "${CODEX_HOME+x}" || test ! -e "$CODEX_HOME/auth.json"; } && '
    'test ! -S /var/run/docker.sock'
)


async def prepare_agent_logs(environment, agent_log_dir):
    # Harbor copies these directories on backends without host mounts.
    result = await environment.ensure_dirs(
        [agent_log_dir, EnvironmentPaths.artifacts_dir], chmod=False,
    )
    if result is None:
        raise RuntimeError("Harbor did not initialize the container log directories")
    if result.return_code != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(
            f"Harbor container log setup failed (exit {result.return_code}): {detail}"
        )
