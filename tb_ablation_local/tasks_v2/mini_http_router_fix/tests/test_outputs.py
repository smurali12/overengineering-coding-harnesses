import subprocess
import sys
sys.path.insert(0, "/app")

from router.router import Router


def test_smoke_passes():
    r = subprocess.run(["pytest", "/app/router/test_smoke.py"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_static_precedence_over_param():
    r = Router()
    r.add("GET", "/users/:id", "user_by_id")
    r.add("GET", "/users/me", "user_me")
    assert r.resolve("GET", "/users/me") == (200, {}, "user_me", {}, {})
    assert r.resolve("GET", "/users/99") == (200, {}, "user_by_id", {"id": "99"}, {})


def test_wildcard_and_url_decoding():
    r = Router()
    r.add("GET", "/files/*filepath", "serve_file")
    assert r.resolve("GET", "/files/docs/my%20report.pdf") == (
        200, {}, "serve_file", {"filepath": "docs/my report.pdf"}, {}
    )


def test_method_not_allowed_405():
    r = Router()
    r.add("POST", "/items", "create_item")
    r.add("GET", "/items", "list_items")
    status, headers, handler, params, query = r.resolve("DELETE", "/items")
    assert status == 405
    assert headers == {"Allow": "GET, POST"}
    assert handler is None


def test_not_found_404():
    r = Router()
    r.add("GET", "/items", "list_items")
    assert r.resolve("GET", "/unknown/path") == (404, {}, None, {}, {})


def test_query_string_stripping_and_parsing():
    r = Router()
    r.add("GET", "/search", "search")
    assert r.resolve("GET", "/search?q=hello%20world&page=2") == (
        200, {}, "search", {}, {"q": "hello world", "page": "2"}
    )


def test_trailing_slash_normalization():
    r = Router()
    r.add("GET", "/", "root")
    r.add("GET", "/users", "list_users")
    assert r.resolve("GET", "/") == (200, {}, "root", {}, {})
    assert r.resolve("GET", "/users/") == (200, {}, "list_users", {}, {})


def test_combined_precedence_and_query():
    r = Router()
    r.add("GET", "/api/*rest", "catch_all")
    r.add("GET", "/api/:v/status", "ver_status")
    r.add("GET", "/api/v1/status", "v1_status")
    assert r.resolve("GET", "/api/v1/status/?verbose=1") == (200, {}, "v1_status", {}, {"verbose": "1"})
    assert r.resolve("GET", "/api/v2/status") == (200, {}, "ver_status", {"v": "v2"}, {})
    assert r.resolve("GET", "/api/v2/other/a%20b") == (200, {}, "catch_all", {"rest": "v2/other/a b"}, {})
