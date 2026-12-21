from router.router import Router


def test_smoke_basic():
    r = Router()
    r.add('GET', '/health', 'health_check')
    r.add('GET', '/users/:id', 'get_user')
    assert r.resolve('GET', '/health') == (200, {}, 'health_check', {}, {})
    assert r.resolve('GET', '/users/42') == (200, {}, 'get_user', {'id': '42'}, {})
