from microhttp import Cookie, CookieJar, Router, split_path


def test_static_route_beats_param_route():
    router = Router()
    router.add_route("/users/<id>", lambda id: f"user:{id}")
    router.add_route("/users/me", lambda: "me")

    m = router.match("/users/me")
    assert m.route.pattern == "/users/me"
    assert m.params == {}

    m2 = router.match("/users/42")
    assert m2.route.pattern == "/users/<id>"
    assert m2.params == {"id": "42"}


def test_encoded_slash_stays_in_single_segment():
    assert split_path("/files/a%2Fb.txt") == ["files", "a/b.txt"]

    router = Router()
    router.add_route("/files/<name>", lambda name: name)
    match = router.match("/files/dir%2Freport.pdf")
    assert match.params == {"name": "dir/report.pdf"}


def test_cookie_path_and_secure_matching():
    jar = CookieJar()
    jar.add(Cookie("sid", "1", domain="example.com", path="/app", secure=True, same_site="Strict"))
    assert jar.header_for_request(host="example.com", path="/app/home", scheme="https") == "sid=1"
    assert jar.header_for_request(host="example.com", path="/apple", scheme="https") == ""
    assert jar.header_for_request(host="example.com", path="/app", scheme="http") == ""
