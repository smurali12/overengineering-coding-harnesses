import subprocess
import sys
sys.path.insert(0, "/app")
from config_loader import load_config


def test_basic_passes():
    r = subprocess.run(["pytest", "/app/test_basic.py"], cwd="/app", capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_no_input_mutation():
    base = {"db": {"host": "localhost", "port": 5432}, "tags": ["a"]}
    override = {"db": {"port": 5433}}
    res = load_config(base, override, env={})
    res["tags"].append("b")
    assert base == {"db": {"host": "localhost", "port": 5432}, "tags": ["a"]}
    assert override == {"db": {"port": 5433}}


def test_recursive_deep_merge():
    base = {"a": {"b": {"x": 1, "y": 2}, "c": 3}, "d": 4}
    override = {"a": {"b": {"y": 20, "z": 30}}}
    assert load_config(base, override, env={}) == {"a": {"b": {"x": 1, "y": 20, "z": 30}, "c": 3}, "d": 4}


def test_env_default_with_colons():
    cfg = {"url": "${API_URL:http://localhost:8080/v1}", "dsn": "${DSN:postgres://u:p@h:5432/db}"}
    res = load_config(cfg, {}, env={})
    assert res["url"] == "http://localhost:8080/v1"
    assert res["dsn"] == "postgres://u:p@h:5432/db"


def test_empty_env_uses_default():
    cfg = {"mode": "${MODE:prod}", "opt": "${OPT}"}
    res = load_config(cfg, {}, env={"MODE": ""})
    assert res == {"mode": "prod", "opt": ""}


def test_override_non_dict_and_list_interp():
    base = {"auth": {"enabled": True}, "endpoints": ["http://${HOST:a}:80"]}
    override = {"auth": "disabled"}
    res = load_config(base, override, env={"HOST": "api.local"})
    assert res == {"auth": "disabled", "endpoints": ["http://api.local:80"]}
