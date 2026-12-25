"""Hidden regression and edge-case tests for qengine."""

from qengine import (
    BinaryOp,
    ColumnRef,
    Literal,
    UnaryOp,
    execute_query,
    parse_sql,
)
from qengine.planner import build_plan, push_not

TABLES = {
    "users": [
        {"id": 1, "name": "Alice", "role": "admin", "region": "us", "active": True},
        {"id": 2, "name": "Bob", "role": None, "region": "eu", "active": True},
        {"id": 3, "name": "Cara", "role": "guest", "region": "us", "active": False},
        {"id": 4, "name": "Dan", "role": "member", "region": "apac", "active": True},
        {"id": 5, "name": "Eve", "role": "banned", "region": None, "active": False},
    ],
    "orders": [
        {"id": 100, "user_id": 1, "region": "us", "status": "paid", "amount": 50},
        {"id": 101, "user_id": 2, "region": "eu", "status": "refunded", "amount": 80},
        {"id": 102, "user_id": 3, "region": "apac", "status": "paid", "amount": 90},
        {"id": 103, "user_id": 4, "region": "apac", "status": "paid", "amount": 110},
        {"id": 104, "user_id": 5, "region": "eu", "status": "pending", "amount": 30},
    ],
}


def test_de_morgan_ast_flip_and_double_negation():
    a = BinaryOp("=", ColumnRef("x"), Literal(1))
    b = BinaryOp("=", ColumnRef("y"), Literal(2))

    res_and = push_not(UnaryOp("NOT", BinaryOp("AND", a, b)))
    assert isinstance(res_and, BinaryOp) and res_and.op == "OR"

    res_or = push_not(UnaryOp("NOT", BinaryOp("OR", a, b)))
    assert isinstance(res_or, BinaryOp) and res_or.op == "AND"

    res_dbl = push_not(UnaryOp("NOT", UnaryOp("NOT", a)))
    assert res_dbl == a


def test_join_negated_single_and_cross_table_predicates():
    sql = (
        "SELECT u.id, o.id AS oid "
        "FROM users u INNER JOIN orders o ON u.id = o.user_id "
        "WHERE NOT (u.active = FALSE) AND NOT (u.region = o.region) AND o.status != 'refunded' "
        "ORDER BY u.id"
    )
    rows = execute_query(sql, TABLES)
    # u1: active=True, region us==us -> excluded
    # u2: active=True, region eu==eu, refunded -> excluded
    # u3: active=False -> excluded
    # u4: active=True, region apac==apac -> excluded
    # u5: active=False -> excluded
    assert rows == []

    sql2 = (
        "SELECT u.id FROM users u INNER JOIN orders o ON u.id = o.user_id "
        "WHERE NOT (u.region = 'apac' OR o.status = 'refunded') "
        "ORDER BY u.id"
    )
    # u1: us/paid -> kept
    # u2: eu/refunded -> excluded
    # u3: us/paid -> kept
    # u4: apac/paid -> excluded
    # u5: region=NULL => (NULL = 'apac') is NULL, (pending = 'refunded') is False => OR is NULL => NOT is NULL -> excluded
    rows2 = execute_query(sql2, TABLES)
    assert [r["id"] for r in rows2] == [1, 3]


def test_not_equal_diamond_and_null_vs_null():
    rows = execute_query(
        "SELECT id FROM users WHERE role <> 'guest' AND role <> NULL ORDER BY id",
        TABLES,
    )
    assert rows == []

    rows2 = execute_query(
        "SELECT id FROM users WHERE role <> 'admin' AND role IS NOT NULL ORDER BY id",
        TABLES,
    )
    assert [r["id"] for r in rows2] == [3, 4, 5]


def test_not_in_all_null_edge_cases():
    # Non-empty list with no NULL and no match -> True for non-NULL lhs, excluded for NULL lhs
    r1 = execute_query(
        "SELECT id FROM users WHERE role NOT IN ('admin', 'guest') ORDER BY id",
        TABLES,
    )
    assert [r["id"] for r in r1] == [4, 5]

    # Non-empty list with NULL -> always UNKNOWN (or False if matched) -> empty result
    r2 = execute_query(
        "SELECT id FROM users WHERE role NOT IN ('member', NULL) ORDER BY id",
        TABLES,
    )
    assert r2 == []

    # Empty list: x NOT IN () is True even when x IS NULL
    r3 = execute_query(
        "SELECT id FROM users WHERE role NOT IN () ORDER BY id",
        TABLES,
    )
    assert [r["id"] for r in r3] == [1, 2, 3, 4, 5]

    # Empty list: x IN () is False
    r4 = execute_query(
        "SELECT id FROM users WHERE role IN () ORDER BY id",
        TABLES,
    )
    assert r4 == []


def test_not_of_not_in_and_null_interaction():
    # NOT (role NOT IN ('admin', NULL)):
    # - admin -> NOT False => True
    # - others/NULL -> NOT NULL => NULL
    rows = execute_query(
        "SELECT id FROM users WHERE NOT (role NOT IN ('admin', NULL)) ORDER BY id",
        TABLES,
    )
    assert [r["id"] for r in rows] == [1]


def test_build_plan_preserves_negated_filter_with_join():
    stmt = parse_sql(
        "SELECT u.id FROM users u JOIN orders o ON u.id = o.user_id "
        "WHERE NOT (u.role = 'banned') AND o.amount >= 50"
    )
    plan = build_plan(stmt)
    rows = execute_query(
        "SELECT u.id FROM users u JOIN orders o ON u.id = o.user_id "
        "WHERE NOT (u.role = 'banned') AND o.amount >= 50 ORDER BY u.id",
        TABLES,
    )
    assert plan is not None
    # u1 (admin, 50), u3 (guest, 90), u4 (member, 110); u2 has role=NULL -> NOT NULL = NULL; u5 banned -> False
    assert [r["id"] for r in rows] == [1, 3, 4]


def test_functions_and_order_limit_with_nulls():
    rows = execute_query(
        "SELECT id, UPPER(COALESCE(role, 'none')) AS role_u "
        "FROM users WHERE region IS NOT NULL ORDER BY id LIMIT 3",
        TABLES,
    )
    assert rows == [
        {"id": 1, "role_u": "ADMIN"},
        {"id": 2, "role_u": "NONE"},
        {"id": 3, "role_u": "GUEST"},
    ]
