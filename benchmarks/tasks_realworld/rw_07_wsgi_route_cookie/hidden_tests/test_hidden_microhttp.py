import pytest

from microhttp import (
    BadRouteError,
    Cookie,
    CookieJar,
    MethodNotAllowedError,
    NotFoundError,
    Router,
    WSGIApp,
    split_path,
)


def test_specificity_static_typed_param_wildcard():
    router = Router()
    router.add_route("/items/<path:rest>", lambda rest: f"wild:{rest}")
    router.add_route("/items/<name>", lambda name: f"param:{name}")
    router.add_route("/items/<int:id>", lambda id: f"int:{id}")
    router.add_route("/items/featured", lambda: "featured")

    assert router.match("/items/featured").route.pattern == "/items/featured"
    m_int = router.match("/items/123")
    assert m_int.route.pattern == "/items/<int:id>" and m_int.params == {"id": 123}
    assert router.match("/items/widget").route.pattern == "/items/<name>"
    m_wild = router.match("/items/a/b/c")
    assert m_wild.route.pattern == "/items/<path:rest>" and m_wild.params == {"rest": "a/b/c"}


def test_specificity_with_trailing_slash_and_mixed_segments():
    router = Router()
    router.add_route("/api/<v>/users/<id>", lambda v, id: "generic")
    router.add_route("/api/v1/users/<id>", lambda id: "v1_param")
    router.add_route("/api/<v>/users/admin", lambda v: "any_admin")
    router.add_route("/api/v1/users/admin", lambda: "v1_admin")

    assert router.match("/api/v1/users/admin/").route.pattern == "/api/v1/users/admin"
    assert router.match("/api/v1/users/99").route.pattern == "/api/v1/users/<id>"
    assert router.match("/api/v2/users/admin").route.pattern == "/api/<v>/users/admin"
    assert router.match("/api/v2/users/99").route.pattern == "/api/<v>/users/<id>"


def test_encoded_slash_lowercase_and_multiple_encodings():
    assert split_path("/repo/org%2fname/issues/1") == ["repo", "org/name", "issues", "1"]
    assert split_path("/a%2fb%2Fc/") == ["a/b/c"]
    assert split_path("/files/hello%20world%2Ftest.txt") == ["files", "hello world/test.txt"]

    router = Router()
    router.add_route("/files/<name>", lambda name: name)
    router.add_route("/files/<path:rest>", lambda rest: rest)
    m = router.match("/files/2026%2F01%2Freport.csv")
    assert m.route.pattern == "/files/<name>"
    assert m.params == {"name": "2026/01/report.csv"}


def test_method_not_allowed_vs_not_found_and_wsgi():
    router = Router()
    router.add_route("/users/<id>", lambda id: f"get:{id}", methods=["GET"])
    router.add_route("/users/me", lambda: "post:me", methods=["POST"])

    # Static route matches path with POST; param route matches GET.
    # For GET /users/me, verify method resolution cleanly falls back to matching GET route or 405.
    app = WSGIApp(router)
    captured = {}

    def start_response(status, headers):
        captured["status"] = status
        captured["headers"] = dict(headers)

    body = app({"RAW_URI": "/users/me", "REQUEST_METHOD": "POST"}, start_response)
    assert captured["status"] == "200 OK"
    assert body == [b"post:me"]

    with pytest.raises(NotFoundError):
        router.match("/nonexistent")

    router2 = Router()
    router2.add_route("/only-get", lambda: "ok", methods=["GET"])
    with pytest.raises(MethodNotAllowedError):
        router2.match("/only-get", method="DELETE")


def test_invalid_wildcard_placement_rejected():
    router = Router()
    with pytest.raises(BadRouteError):
        router.add_route("/a/<path:rest>/b", lambda rest: rest)


def test_cookie_samesite_and_subdomain():
    jar = CookieJar()
    jar.add(Cookie("auth", "tok", domain=".example.com", path="/", secure=True, same_site="Strict"))
    assert jar.header_for_request(host="api.example.com", path="/v1", scheme="https", same_site_context=True) == "auth=tok"
    assert jar.header_for_request(host="api.example.com", path="/v1", scheme="https", same_site_context=False) == ""
    assert jar.header_for_request(host="evil.com", path="/v1", scheme="https") == ""
