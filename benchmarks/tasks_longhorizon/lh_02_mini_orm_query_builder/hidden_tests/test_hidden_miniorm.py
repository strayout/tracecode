"""Hidden regression and edge-case tests for miniorm."""

from miniorm import (
    Column,
    DatabaseExecutor,
    QueryBuilder,
    SchemaBuilder,
    Table,
    count,
    sum_,
)


def _setup_enterprise_db():
    orgs = Table(
        "organizations",
        [
            Column("id", "INTEGER", primary_key=True),
            Column("name", "TEXT", nullable=False),
            Column("tier", "TEXT", nullable=False),
        ],
    )
    orders = Table(
        "orders",
        [
            Column("id", "INTEGER", primary_key=True),
            Column("org_id", "INTEGER", nullable=False),
            Column("status", "TEXT", nullable=False),
            Column("total", "INTEGER", nullable=False),
        ],
    )
    order_items = Table(
        "order_items",
        [
            Column("id", "INTEGER", primary_key=True),
            Column("order_id", "INTEGER", nullable=False),
            Column("kind", "TEXT", nullable=False),
            Column("price", "INTEGER", nullable=False),
        ],
    )
    order_audits = Table(
        "order_audits",
        [
            Column("id", "INTEGER", primary_key=True),
            Column("order_id", "INTEGER", nullable=False),
            Column("reviewer", "TEXT", nullable=False),
            Column("approved", "INTEGER", nullable=False),
        ],
    )
    ex = DatabaseExecutor()
    sb = SchemaBuilder(ex.connection)
    sb.create_all([orgs, orders, order_items, order_audits])
    sb.insert_rows(
        orgs,
        [
            {"id": 1, "name": "Acme", "tier": "enterprise"},
            {"id": 2, "name": "Beta", "tier": "starter"},
            {"id": 3, "name": "Gamma", "tier": "enterprise"},
        ],
    )
    sb.insert_rows(
        orders,
        [
            {"id": 10, "org_id": 1, "status": "paid", "total": 500},
            {"id": 11, "org_id": 1, "status": "refunded", "total": 200},
            {"id": 12, "org_id": 2, "status": "paid", "total": 100},
            {"id": 13, "org_id": 3, "status": "paid", "total": 800},
        ],
    )
    sb.insert_rows(
        order_items,
        [
            {"id": 100, "order_id": 10, "kind": "seat", "price": 300},
            {"id": 101, "order_id": 10, "kind": "addon", "price": 200},
            {"id": 102, "order_id": 12, "kind": "seat", "price": 100},
            {"id": 103, "order_id": 13, "kind": "seat", "price": 800},
        ],
    )
    sb.insert_rows(
        order_audits,
        [
            {"id": 1, "order_id": 10, "reviewer": "sec-bot", "approved": 1},
            {"id": 2, "order_id": 13, "reviewer": "sec-bot", "approved": 0},
        ],
    )
    return ex, orgs, orders, order_items, order_audits


def test_four_o_prefix_tables_with_multi_clause_params():
    ex, orgs, orders, order_items, order_audits = _setup_enterprise_db()
    q = (
        QueryBuilder.from_(orgs)
        .select(
            orgs.c.name.label("org"),
            sum_(order_items.c.price).label("seat_spend"),
            count(order_audits.c.id).label("approved_audits"),
        )
        .left_join(
            orders,
            on=(orders.c.org_id == orgs.c.id) & (orders.c.status == "paid"),
        )
        .left_join(
            order_items,
            on=(order_items.c.order_id == orders.c.id) & (order_items.c.kind == "seat"),
        )
        .left_join(
            order_audits,
            on=(order_audits.c.order_id == orders.c.id) & (order_audits.c.approved == 1),
        )
        .where(orgs.c.tier == "enterprise")
        .group_by(orgs.c.id, orgs.c.name)
        .having(sum_(order_items.c.price) >= 250)
        .order_by(orgs.c.id.asc())
        .limit(5)
        .offset(0)
    )
    compiled = q.compile()
    assert compiled.params == ("paid", "seat", 1, "enterprise", 250, 5, 0)
    rows = ex.fetch_all(q)
    assert rows == [
        {"org": "Acme", "seat_spend": 300, "approved_audits": 1},
        {"org": "Gamma", "seat_spend": 800, "approved_audits": 0},
    ]


def test_triple_self_join_hierarchy_with_where_and_on_params():
    nodes = Table(
        "nodes",
        [
            Column("id", "INTEGER", primary_key=True),
            Column("name", "TEXT", nullable=False),
            Column("kind", "TEXT", nullable=False),
            Column("parent_id", "INTEGER", nullable=True),
        ],
    )
    ex = DatabaseExecutor()
    sb = SchemaBuilder(ex.connection)
    sb.create_all([nodes])
    sb.insert_rows(
        nodes,
        [
            {"id": 1, "name": "root", "kind": "dir", "parent_id": None},
            {"id": 2, "name": "src", "kind": "dir", "parent_id": 1},
            {"id": 3, "name": "app.py", "kind": "file", "parent_id": 2},
            {"id": 4, "name": "tmp.log", "kind": "temp", "parent_id": 2},
        ],
    )
    parent = nodes.as_("p")
    grandparent = nodes.as_("gp")

    q = (
        QueryBuilder.from_(nodes)
        .select(
            nodes.c.name.label("leaf"),
            parent.c.name.label("parent"),
            grandparent.c.name.label("grandparent"),
        )
        .join(parent, on=(nodes.c.parent_id == parent.c.id) & (parent.c.kind == "dir"))
        .join(
            grandparent,
            on=(parent.c.parent_id == grandparent.c.id) & (grandparent.c.kind == "dir"),
        )
        .where(nodes.c.kind == "file")
        .order_by(nodes.c.id.asc())
    )
    rows = ex.fetch_all(q)
    assert rows == [{"leaf": "app.py", "parent": "src", "grandparent": "root"}]


def test_aliased_base_table_self_join_with_in_and_between():
    employees = Table(
        "employees",
        [
            Column("id", "INTEGER", primary_key=True),
            Column("name", "TEXT", nullable=False),
            Column("dept", "TEXT", nullable=False),
            Column("level", "INTEGER", nullable=False),
            Column("manager_id", "INTEGER", nullable=True),
        ],
    )
    ex = DatabaseExecutor()
    sb = SchemaBuilder(ex.connection)
    sb.create_all([employees])
    sb.insert_rows(
        employees,
        [
            {"id": 1, "name": "L7", "dept": "eng", "level": 7, "manager_id": None},
            {"id": 2, "name": "L5", "dept": "eng", "level": 5, "manager_id": 1},
            {"id": 3, "name": "L4", "dept": "eng", "level": 4, "manager_id": 2},
            {"id": 4, "name": "L3", "dept": "ops", "level": 3, "manager_id": 1},
        ],
    )
    e = employees.as_("e")
    m = employees.as_("m")
    q = (
        QueryBuilder.from_(e)
        .select(e.c.name.label("emp"), m.c.name.label("mgr"))
        .join(m, on=(e.c.manager_id == m.c.id) & (m.c.level >= 5))
        .where(e.c.dept.in_(["eng", "ops"]), e.c.level.between(3, 5))
        .order_by(e.c.id.asc())
    )
    rows = ex.fetch_all(q)
    assert rows == [
        {"emp": "L5", "mgr": "L7"},
        {"emp": "L4", "mgr": "L5"},
        {"emp": "L3", "mgr": "L7"},
    ]
