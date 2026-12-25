"""Visible tests for qengine."""

from qengine import execute_query

TABLES = {
    "users": [
        {"id": 1, "name": "Alice", "role": "admin", "region": "us"},
        {"id": 2, "name": "Bob", "role": None, "region": "eu"},
        {"id": 3, "name": "Cara", "role": "guest", "region": "us"},
        {"id": 4, "name": "Dan", "role": "member", "region": "apac"},
    ],
    "orders": [
        {"id": 10, "user_id": 1, "amount": 120, "status": "paid"},
        {"id": 11, "user_id": 2, "amount": 50, "status": "pending"},
        {"id": 12, "user_id": 3, "amount": 80, "status": "paid"},
        {"id": 13, "user_id": 4, "amount": 200, "status": "cancelled"},
    ],
}


def test_not_equal_three_valued_logic_excludes_null():
    rows = execute_query(
        "SELECT id, name FROM users WHERE role != 'admin' ORDER BY id",
        TABLES,
    )
    assert [r["id"] for r in rows] == [3, 4]


def test_not_in_with_null_in_list_evaluates_unknown():
    rows = execute_query(
        "SELECT id FROM users WHERE role NOT IN ('admin', NULL) ORDER BY id",
        TABLES,
    )
    assert rows == []


def test_join_pushdown_preserves_negated_predicate_and_de_morgan():
    rows = execute_query(
        "SELECT u.id, o.id AS order_id "
        "FROM users u INNER JOIN orders o ON u.id = o.user_id "
        "WHERE NOT (u.region = 'us' AND o.status = 'paid') "
        "ORDER BY u.id",
        TABLES,
    )
    assert [r["id"] for r in rows] == [2, 4]
