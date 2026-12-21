import sys
sys.path.insert(0, '/app')
from config_loader import load_config


def test_basic_override():
    res = load_config({'port': 8000, 'host': '127.0.0.1'}, {'port': 9000}, env={})
    assert res == {'port': 9000, 'host': '127.0.0.1'}
