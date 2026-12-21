#!/usr/bin/env bash
set -euo pipefail
cat > /app/config_loader.py <<'PY'
import copy
import os
import re

_VAR_RE = re.compile(r"\$\{([^}]+)\}")


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _interp(val, env):
    if isinstance(val, str):
        def repl(m):
            expr = m.group(1)
            if ":" in expr:
                name, default = expr.split(":", 1)
            else:
                name, default = expr, ""
            v = env.get(name)
            return default if (v is None or v == "") else str(v)

        return _VAR_RE.sub(repl, val)
    if isinstance(val, dict):
        return {k: _interp(v, env) for k, v in val.items()}
    if isinstance(val, list):
        return [_interp(x, env) for x in val]
    return val


def load_config(base: dict, override: dict, env: dict | None = None) -> dict:
    env_map = os.environ if env is None else env
    merged = _deep_merge(base, override)
    return _interp(merged, env_map)
PY
