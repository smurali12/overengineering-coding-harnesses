# Config Loader Specification

Fix `/app/config_loader.py` so `load_config(base: dict, override: dict, env: dict | None = None) -> dict` works as specified:

1. **Immutability**: Must NOT mutate `base` or `override` (including nested dicts/lists). Always return a fresh deep copy.
2. **Recursive dict merge**: When both `base[k]` and `override[k]` are `dict`, recursively deep-merge them instead of overwriting the whole dict. Non-dict values in `override` replace `base`.
3. **Env var interpolation**: Recursively resolve `${VAR}` and `${VAR:default}` in string values using `env` (defaulting to `os.environ` if `env is None`).
   - Split `${VAR:default}` on the **first** `:` only so defaults like `http://localhost:8080` work.
   - If `VAR` is missing from `env` OR `env[VAR] == ""`, use `default` (or `""` if no `:default` was provided).
