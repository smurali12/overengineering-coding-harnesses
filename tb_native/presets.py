"""Native-harness presets: what "full" and "bare" mean for Claude Code and Codex.

full  The CLI as shipped: its own system prompt, tool set, subagents, skills and reminders.
bare  The same CLI, model, version, effort and limits, with its guidance removed: the system
      prompt is replaced by BARE_PROMPT (the same text in both CLIs), and planning, subagent,
      goal, skill and memory features are switched off. The tools that act on the machine (shell,
      file reading and editing, search) stay.

This mirrors the custom-loop study in ../tb_ablation, where bare removed the plan call, tips and
verify gate but kept the terminal mechanics. Edit this file to change a definition; the agents,
the delivery audit and the offline checks all read it.

Both arms turn web search off, so neither can look a task up. The task container keeps
whatever network access the task gives it.
"""

BARE_PROMPT = (
    "You are an autonomous agent working in a Linux environment through the tools provided. "
    "Complete the task you are given. No one will answer questions, so make reasonable "
    "decisions yourself. Stop when the task is complete.\n"
)

# Pinned CLI versions. Harbor installs the latest release when no version is given, which would
# let cells of one comparison run on different harness builds.
CLAUDE_CODE_VERSION = "2.1.353"
CODEX_VERSION = "0.179.0"

# Paths inside the task container where the bare prompt is uploaded.
CLAUDE_PROMPT_PATH = "/tmp/native-bare/system-prompt.txt"
CODEX_PROMPT_PATH = "/tmp/native-bare/instructions.md"

# ---------------------------------------------------------------- Claude Code
# Built-in tools bare keeps: the ones stock 2.1.353 uses to act on files and the shell, so bare is
# a strict subset of full (stock has no Glob or Grep tool; it searches through Bash). Everything
# else (Agent, Skill, Workflow, ToolSearch, ListAgents, ScheduleWakeup, ReportFindings, web) is
# left out.
CLAUDE_BARE_TOOLS = ["Bash", "Read", "Edit", "Write"]

# Tools whose presence in Claude Code's init event marks the stock tool set.
CLAUDE_FULL_MARKERS = {"Agent", "Task", "Skill"}

CLAUDE = {
    "full": {
        "flags": [],
        "settings": None,
    },
    "bare": {
        "flags": [
            "--system-prompt-file", CLAUDE_PROMPT_PATH,
            "--tools", ",".join(CLAUDE_BARE_TOOLS),
            "--disable-slash-commands",
            "--strict-mcp-config",
        ],  # fmt: skip
        # Removes the git attribution reminder Claude Code otherwise adds to the first message.
        "settings": {"attribution": {"commit": "", "pr": ""}, "includeCoAuthoredBy": False},
    },
}

# ---------------------------------------------------------------- Codex
# Settings for both arms (written into $CODEX_HOME/config.toml by Harbor).
CODEX_COMMON = {"web_search": "disabled"}

CODEX = {
    "full": {"config": {}},
    "bare": {
        "config": {
            "model_instructions_file": CODEX_PROMPT_PATH,
            "include_collaboration_mode_instructions": False,
            "project_doc_max_bytes": 0,
            "agents": {"enabled": False},
            "skills": {"include_instructions": False, "bundled": {"enabled": False}},
            "tools": {"update_plan": {"enabled": False}},
            "features": {
                "goals": False,
                "apps": False,
                "plugins": False,
                "image_generation": False,
                "browser_use": False,
                "computer_use": False,
                "memories": False,
            },
        }
    },
}

# Cross the exact base instruction file with the rest of the original feature bundle.
# Feature-dependent developer messages cannot be separated from their providers.
CROSSED = ("no_instructions", "no_tools")
CODEX["no_instructions"] = {"config": {"model_instructions_file": CODEX_PROMPT_PATH}}
CODEX["no_tools"] = {"config": {k:v for k,v in CODEX["bare"]["config"].items()
                                  if k != "model_instructions_file"}}


def factors(preset):
    """Return (native base prompt, native auxiliary features)."""
    if preset not in CODEX:
        raise ValueError("unknown Codex treatment")
    return preset in ("full","no_tools"), preset in ("full","no_instructions")


# Codex tool namespaces that only the stock preset exposes (multi-agent collaboration).
CODEX_FULL_MARKERS = {"collaboration"}

HARNESSES = {"claude": CLAUDE, "codex": CODEX}


def base_preset(preset):
    """'full_r2' -> 'full'. Repeats share their base preset's definition."""
    base = preset.split("_r")[0]
    if base not in CODEX:
        raise ValueError(f"unknown preset {preset!r}")
    return base
