import os
import re

_VAR_RE = re.compile(r'\$\{([^}]+)\}')


def _interp(val, env):
    if isinstance(val, str):
        def repl(m):
            expr = m.group(1)
            # BUG 3: rsplit breaks defaults with ':', and truthiness ignores empty env vars
            if ':' in expr:
                name, default = expr.rsplit(':', 1)
            else:
                name, default = expr, ''
            return env.get(name, default)
        return _VAR_RE.sub(repl, val)
    if isinstance(val, dict):
        return {k: _interp(v, env) for k, v in val.items()}
    if isinstance(val, list):
        return [_interp(x, env) for x in val]
    return val


def load_config(base: dict, override: dict, env: dict | None = None) -> dict:
    env_map = os.environ if env is None else env
    # BUG 1 & 2: mutates base in place and does shallow overwrite instead of recursive merge
    merged = base
    for k, v in override.items():
        merged[k] = v
    return _interp(merged, env_map)
