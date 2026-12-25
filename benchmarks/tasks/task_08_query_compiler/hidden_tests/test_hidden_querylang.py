import pytest

from querylang import (
    QueryEngine,
    QuerySyntaxError,
    evaluate_predicate,
    parse_predicate,
)


ROWS = [
    {"id": 1, "a": True, "b": False, "c": False, "score": 90, "tag": "alpha"},
    {"id": 2, "a": False, "b": True, "c": False, "score": 50, "tag": "beta"},
    {"id": 3, "a": False, "b": True, "c": True, "score": None, "tag": None},
    {"id": 4, "a": True, "b": True, "c": False, "score": 10, "tag": "gamma"},
]


def test_precedence_not_gt_and_gt_or():
    # NOT a AND b  ==  (NOT a) AND b
    p1 = parse_predicate("NOT a AND b")
    assert evaluate_predicate(p1, {"a": True, "b": False}) is False
    assert evaluate_predicate(p1, {"a": False, "b": True}) is True
    assert evaluate_predicate(p1, {"a": False, "b": False}) is False

    # NOT a OR b  ==  (NOT a) OR b
    p2 = parse_predicate("NOT a OR b")
    assert evaluate_predicate(p2, {"a": True, "b": True}) is True
    assert evaluate_predicate(p2, {"a": True, "b": False}) is False

    # a OR b AND c  ==  a OR (b AND c)
    p3 = parse_predicate("a OR b AND c")
    assert evaluate_predicate(p3, {"a": True, "b": False, "c": False}) is True
    assert evaluate_predicate(p3, {"a": False, "b": True, "c": False}) is False
    assert evaluate_predicate(p3, {"a": False, "b": True, "c": True}) is True

    # Double negation and parentheses override
    p4 = parse_predicate("NOT NOT a")
    assert evaluate_predicate(p4, {"a": True}) is True
    assert evaluate_predicate(p4, {"a": False}) is False

    p5 = parse_predicate("(a OR b) AND c")
    assert evaluate_predicate(p5, {"a": True, "b": False, "c": False}) is False


def test_three_valued_null_truth_tables():
    row = {"x": None, "y": None, "n": 10}
    # All comparisons involving NULL yield None
    for expr in [
        "x = NULL",
        "x != NULL",
        "x <> NULL",
        "x = y",
        "x != y",
        "x < 5",
        "x <= 5",
        "x > 5",
        "x >= 5",
        "5 < x",
    ]:
        assert evaluate_predicate(parse_predicate(expr), row) is None, expr

    # NOT None -> None
    assert evaluate_predicate(parse_predicate("NOT (x = 1)"), row) is None
    assert evaluate_predicate(parse_predicate("NOT NULL"), row) is None

    # AND truth table with None
    assert evaluate_predicate(parse_predicate("NULL AND FALSE"), row) is False
    assert evaluate_predicate(parse_predicate("FALSE AND NULL"), row) is False
    assert evaluate_predicate(parse_predicate("NULL AND TRUE"), row) is None
    assert evaluate_predicate(parse_predicate("TRUE AND NULL"), row) is None
    assert evaluate_predicate(parse_predicate("NULL AND NULL"), row) is None

    # OR truth table with None
    assert evaluate_predicate(parse_predicate("NULL OR TRUE"), row) is True
    assert evaluate_predicate(parse_predicate("TRUE OR NULL"), row) is True
    assert evaluate_predicate(parse_predicate("NULL OR FALSE"), row) is None
    assert evaluate_predicate(parse_predicate("FALSE OR NULL"), row) is None
    assert evaluate_predicate(parse_predicate("NULL OR NULL"), row) is None


def test_is_null_and_where_filtering():
    engine = QueryEngine({"items": ROWS})
    null_rows = engine.execute("SELECT id FROM items WHERE score IS NULL")
    assert [r["id"] for r in null_rows] == [3]

    not_null_rows = engine.execute("SELECT id FROM items WHERE score IS NOT NULL ORDER BY score ASC")
    assert [r["id"] for r in not_null_rows] == [4, 2, 1]

    # WHERE filters out rows where predicate is None (id=3 has score=None)
    filtered = engine.execute("SELECT id FROM items WHERE NOT (score > 60) ORDER BY id ASC")
    assert [r["id"] for r in filtered] == [2, 4]

    # NULL OR TRUE still keeps row 3
    or_true = engine.execute("SELECT id FROM items WHERE score > 80 OR b = TRUE ORDER BY id ASC")
    assert [r["id"] for r in or_true] == [1, 2, 3, 4]

    # Strict bool return from IS NULL / IS NOT NULL
    assert evaluate_predicate(parse_predicate("score IS NULL"), ROWS[2]) is True
    assert evaluate_predicate(parse_predicate("score IS NOT NULL"), ROWS[2]) is False


def test_in_and_not_in_edge_cases():
    engine = QueryEngine({"items": ROWS})

    # Empty IN () is always False, even when LHS is NULL
    assert evaluate_predicate(parse_predicate("tag IN ()"), ROWS[0]) is False
    assert evaluate_predicate(parse_predicate("tag IN ()"), ROWS[2]) is False
    assert evaluate_predicate(parse_predicate("tag NOT IN ()"), ROWS[0]) is True
    assert evaluate_predicate(parse_predicate("tag NOT IN ()"), ROWS[2]) is True

    empty_res = engine.execute("SELECT id FROM items WHERE id IN ()")
    assert empty_res == []

    all_res = engine.execute("SELECT id FROM items WHERE id NOT IN () ORDER BY id ASC")
    assert [r["id"] for r in all_res] == [1, 2, 3, 4]

    # Non-empty IN with NULL follows 3VL
    assert evaluate_predicate(parse_predicate("tag IN ('alpha', NULL)"), ROWS[0]) is True
    assert evaluate_predicate(parse_predicate("tag IN ('beta', NULL)"), ROWS[0]) is None
    assert evaluate_predicate(parse_predicate("tag IN ('alpha', 'beta')"), ROWS[2]) is None
    assert evaluate_predicate(parse_predicate("tag NOT IN ('beta', NULL)"), ROWS[0]) is None
    assert evaluate_predicate(parse_predicate("tag NOT IN ('alpha', 'beta')"), ROWS[3]) is True


def test_syntax_errors_still_raised():
    with pytest.raises(QuerySyntaxError):
        parse_predicate("id IN (1, )")
    with pytest.raises(QuerySyntaxError):
        parse_predicate("SELECT FROM")
