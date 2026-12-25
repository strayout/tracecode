from mini_router.router import Router


def test_mixed_precedence_multiple_segments():
    router = Router()
    router.add("/org/{org}/repo/{repo}", "org_repo")
    router.add("/org/{org}/repo/settings", "org_repo_settings")
    router.add("/org/acme/repo/all", "acme_repo_all")

    m1 = router.resolve("/org/acme/repo/all")
    assert m1 is not None and m1.handler == "acme_repo_all" and m1.params == {}
    m2 = router.resolve("/org/foo/repo/settings")
    assert m2 is not None and m2.handler == "org_repo_settings" and m2.params == {"org": "foo"}
    m3 = router.resolve("/org/foo/repo/core")
    assert m3 is not None and m3.handler == "org_repo" and m3.params == {"org": "foo", "repo": "core"}


def test_path_preserves_plus_and_decodes_utf8():
    router = Router()
    router.add("/files/{name}", "file")

    m = router.resolve("/files/c++%20guide%E4%B8%AD?a+b=1&tag=a%2Bb&tag=c+d")
    assert m is not None
    assert m.params == {"name": "c++ guide中"}
    # '+' must be decoded as space ONLY in query values (literal '+' kept in query key and path)
    assert m.query == {"a+b": ["1"], "tag": ["a+b", "c d"]}


def test_equal_static_count_prefers_earlier_static_segment():
    router = Router()
    router.add("/org/{org}/settings", "param_then_static")
    router.add("/org/acme/{section}", "static_then_param")

    m = router.resolve("/org/acme/settings")
    assert m is not None
    assert m.handler == "static_then_param"
    assert m.params == {"section": "settings"}


def test_root_route_and_empty_query():
    router = Router()
    router.add("/", "index")
    m = router.resolve("/?flag&&k=v")
    assert m is not None
    assert m.handler == "index"
    assert m.query == {"flag": [""], "k": ["v"]}
