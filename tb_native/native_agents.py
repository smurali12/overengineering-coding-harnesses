"""Harbor agents that run the real Claude Code and Codex CLIs inside the task container.

Both subclass Harbor 0.28.0's built-in agents and add one kwarg, `preset` (full | bare, with
optional _rN repeat suffix), whose meaning is defined in presets.py. Everything else (install,
auth, trajectory conversion, token accounting) is Harbor's own code.

    harbor run -p <task> -a native_agents:NativeClaudeCode --ak preset=bare -m anthropic/claude-opus-5-5
    harbor run -p <task> -a native_agents:NativeCodex      --ak preset=full -m openai/gpt-6.3-astra

Subscription auth comes from the environment Harbor runs in (run.py sets it):
  Claude Code  CLAUDE_CODE_OAUTH_TOKEN (from `claude setup-token`) and CLAUDE_FORCE_OAUTH=1
  Codex        CODEX_AUTH_JSON_PATH (a ChatGPT-login auth.json) and CODEX_FORCE_AUTH_JSON=1
"""

import json
import os
import shlex
import tempfile
from pathlib import Path

from harbor.agents.installed.claude_code import ClaudeCode, ClaudeCodeOptions
from harbor.agents.installed.codex import Codex, CodexOptions
from pydantic import Field

from presets import (
    BARE_PROMPT,
    CLAUDE,
    CLAUDE_CODE_VERSION,
    CLAUDE_PROMPT_PATH,
    CODEX,
    CODEX_COMMON,
    CODEX_PROMPT_PATH,
    CODEX_VERSION,
    base_preset,
)


async def _upload_prompt(agent, environment, remote_path):
    """Put BARE_PROMPT at remote_path, readable by the agent user."""
    folder = shlex.quote(os.path.dirname(remote_path))
    await agent.exec_as_root(environment, command=f"mkdir -p {folder} && chmod 755 {folder}")
    await agent._upload_config_text(
        environment, content=BARE_PROMPT, remote_path=remote_path, filename="prompt.txt"
    )


PRESET_FIELD = Field(default="full", description="full | bare, optionally with an _rN suffix")


class NativeClaudeCodeOptions(ClaudeCodeOptions):
    preset: str = PRESET_FIELD


class NativeCodexOptions(CodexOptions):
    preset: str = PRESET_FIELD


class NativeClaudeCode(ClaudeCode):
    options_model = NativeClaudeCodeOptions

    def __init__(self, logs_dir, *args, **kwargs):
        self.preset = base_preset(kwargs.get("preset", "full"))
        spec = CLAUDE[self.preset]
        kwargs.setdefault("version", CLAUDE_CODE_VERSION)
        kwargs["disable_web_search"] = True
        if spec["settings"] is not None:
            kwargs["config"] = spec["settings"]
        super().__init__(logs_dir, *args, **kwargs)

    def build_cli_flags(self) -> str:
        extra = " ".join(shlex.quote(x) for x in CLAUDE[self.preset]["flags"])
        return " ".join(p for p in (super().build_cli_flags(), extra) if p)

    async def run(self, instruction, environment, context):
        if self.preset == "bare":
            await _upload_prompt(self, environment, CLAUDE_PROMPT_PATH)
        await super().run(instruction, environment, context)


class NativeCodex(Codex):
    options_model = NativeCodexOptions

    def __init__(self, logs_dir, *args, **kwargs):
        self.preset = base_preset(kwargs.get("preset", "full"))
        kwargs.setdefault("version", CODEX_VERSION)
        kwargs["disable_web_search"] = True
        kwargs["config"] = {**CODEX_COMMON, **CODEX[self.preset]["config"]}
        super().__init__(logs_dir, *args, **kwargs)

    async def run(self, instruction, environment, context):
        if self.preset == "bare":
            await _upload_prompt(self, environment, CODEX_PROMPT_PATH)
        await super().run(instruction, environment, context)

    async def exec_as_root(self, environment, command, *args, **kwargs):
        # Harbor's Codex run() ends by deleting the container's secrets folder. Just before
        # that, bring back a refreshed login (see _return_refreshed_auth).
        secrets = shlex.quote(self._REMOTE_CODEX_SECRETS_DIR.as_posix())
        if command.startswith(f"rm -rf {secrets} "):
            await self._return_refreshed_auth(environment)
        return await super().exec_as_root(environment, command, *args, **kwargs)

    async def _return_refreshed_auth(self, environment):
        """Copy auth.json back to the host if Codex refreshed it inside the container.

        ChatGPT logins rotate their refresh token. Without this, the first container that
        refreshes would leave the host copy stale and later cells would fail to sign in.
        Only safe with one Codex cell at a time, which run.py enforces by default.
        """
        host = self._resolve_auth_json_path()
        if host is None:
            return
        live = shlex.quote((self._REMOTE_CODEX_HOME / "auth.json").as_posix())
        staged_remote = "/tmp/native-codex-auth-return.json"
        try:
            # cp -L: Codex may write through Harbor's symlink or replace it with a file.
            await super().exec_as_root(
                environment,
                f"cp -L {live} {staged_remote} && chmod 600 {staged_remote}",
                timeout_sec=30,
            )
            with tempfile.TemporaryDirectory() as tmp:
                local = Path(tmp) / "auth.json"
                await environment.download_file(staged_remote, local)
                newer = refreshed(json.loads(local.read_text()), json.loads(Path(host).read_text()))
                if newer is not None:
                    staged = Path(str(host) + ".new")
                    staged.write_text(json.dumps(newer, indent=2))
                    os.chmod(staged, 0o600)
                    os.replace(staged, host)
                    self.logger.info("Codex refreshed its login in the container; host copy updated")
        except Exception as exc:  # the run's result matters more than this bookkeeping
            self.logger.warning(f"could not check for a refreshed Codex login: {exc}")
        finally:
            try:
                await super().exec_as_root(environment, f"rm -f {staged_remote}", timeout_sec=30)
            except Exception:
                pass


def refreshed(container, host):
    """The container's auth.json if it holds a newer login than the host's, else None."""
    if not container.get("tokens"):
        return None
    if str(container.get("last_refresh") or "") > str(host.get("last_refresh") or ""):
        return container
    return None
