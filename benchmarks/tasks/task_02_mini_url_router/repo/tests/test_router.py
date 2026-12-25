from mini_router.router import Router


def test_static_beats_param_route():
    router = Router()
    router.add("/users/{id}", "user_detail")
    router.add("/users/me", "current_user")

    m = router.resolve("/users/me")
    assert m is not None
    assert m.handler == "current_user"
    assert m.params == {}


def test_query_plus_decoded_as_space():
    router = Router()
    router.add("/search", "search")

    m = router.resolve("/search?q=hello+world")
    assert m is not None
    assert m.query == {"q": ["hello world"]}
