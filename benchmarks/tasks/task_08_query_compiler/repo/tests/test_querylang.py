from querylang import QueryEngine, evaluate_predicate, parse_predicate


USERS = [
    {"id": 1, "name": "alice", "role": "admin", "age": 30, "active": True},
    {"id": 2, "name": "bob", "role": "user", "age": 22, "active": False},
    {"id": 3, "name": "carol", "role": "user", "age": None, "active": True},
    {"id": 4, "name": "dave", "role": "guest", "age": 40, "active": False},
]


def test_basic_select_and_order():
    engine = QueryEngine({"users": USERS})
    rows = engine.execute("SELECT name FROM users WHERE active = TRUE ORDER BY id DESC")
    assert [r["name"] for r in rows] == ["carol", "alice"]


def test_boolean_precedence_and_over_or():
    pred = parse_predicate("role = 'admin' OR role = 'user' AND active = TRUE")
    assert evaluate_predicate(pred, {"role": "admin", "active": False}) is True
    assert evaluate_predicate(pred, USERS[1]) is False
    assert evaluate_predicate(pred, USERS[2]) is True


def test_null_comparison_returns_none():
    pred = parse_predicate("age > 20")
    assert evaluate_predicate(pred, USERS[2]) is None


def test_empty_in_list_is_false():
    pred = parse_predicate("id IN ()")
    assert evaluate_predicate(pred, USERS[0]) is False
