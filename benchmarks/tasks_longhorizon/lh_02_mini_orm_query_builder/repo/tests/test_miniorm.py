"""Visible tests for miniorm query builder and SQL compiler."""

from miniorm import (
    Column,
    DatabaseExecutor,
    QueryBuilder,
    SchemaBuilder,
    Table,
    count,
    sum_,
)


def _setup_commerce_db():
    orders = Table(
        "orders",
        [
            Column("id", "INTEGER", primary_key=True),
            Column("customer", "TEXT", nullable=False),
            Column("region", "TEXT", nullable=False),
            Column("status", "TEXT", nullable=False),
        ],
    )
    order_items = Table(
        "order_items",
        [
            Column("id", "INTEGER", primary_key=True),
            Column("order_id", "INTEGER", nullable=False),
            Column("sku", "TEXT", nullable=False),
            Column("category", "TEXT", nullable=False),
            Column("amount", "INTEGER", nullable=False),
        ],
    )
    ex = DatabaseExecutor()
    sb = SchemaBuilder(ex.connection)
    sb.create_all([orders, order_items])
    sb.insert_rows(
        orders,
        [
            {"id": 1, "customer": "Alice", "region": "us-east", "status": "paid"},
            {"id": 2, "customer": "Bob", "region": "eu-west", "status": "paid"},
            {"id": 3, "customer": "Cara", "region": "us-east", "status": "pending"},
        ],
    )
    sb.insert_rows(
        order_items,
        [
            {"id": 10, "order_id": 1, "sku": "A1", "category": "books", "amount": 40},
            {"id": 11, "order_id": 1, "sku": "B2", "category": "hardware", "amount": 120},
            {"id": 12, "order_id": 2, "sku": "A1", "category": "books", "amount": 30},
            {"id": 13, "order_id": 3, "sku": "B2", "category": "hardware", "amount": 90},
        ],
    )
    return ex, orders, order_items


def test_shared_prefix_tables_join_without_alias_collision():
    ex, orders, order_items = _setup_commerce_db()
    q = (
        QueryBuilder.from_(orders)
        .select(orders.c.customer.label("customer"), order_items.c.sku.label("sku"))
        .join(order_items, on=(order_items.c.order_id == orders.c.id))
        .where(orders.c.status == "paid")
        .order_by(order_items.c.id.asc())
    )
    rows = ex.fetch_all(q)
    assert rows == [
        {"customer": "Alice", "sku": "A1"},
        {"customer": "Alice", "sku": "B2"},
        {"customer": "Bob", "sku": "A1"},
    ]


def test_parameterized_left_join_and_where_binding_order():
    ex, orders, order_items = _setup_commerce_db()
    q = (
        QueryBuilder.from_(orders)
        .select(
            orders.c.customer.label("customer"),
            count(order_items.c.id).label("book_cnt"),
            sum_(order_items.c.amount).label("book_total"),
        )
        .left_join(
            order_items,
            on=(order_items.c.order_id == orders.c.id) & (order_items.c.category == "books"),
        )
        .where(orders.c.region == "us-east")
        .group_by(orders.c.id, orders.c.customer)
        .order_by(orders.c.id.asc())
    )
    rows = ex.fetch_all(q)
    assert rows == [
        {"customer": "Alice", "book_cnt": 1, "book_total": 40},
        {"customer": "Cara", "book_cnt": 0, "book_total": None},
    ]


def test_self_join_preserves_explicit_alias():
    employees = Table(
        "employees",
        [
            Column("id", "INTEGER", primary_key=True),
            Column("name", "TEXT", nullable=False),
            Column("manager_id", "INTEGER", nullable=True),
        ],
    )
    ex = DatabaseExecutor()
    sb = SchemaBuilder(ex.connection)
    sb.create_all([employees])
    sb.insert_rows(
        employees,
        [
            {"id": 1, "name": "CEO", "manager_id": None},
            {"id": 2, "name": "VP", "manager_id": 1},
            {"id": 3, "name": "Engineer", "manager_id": 2},
        ],
    )
    mgr = employees.as_("mgr")
    q = (
        QueryBuilder.from_(employees)
        .select(employees.c.name.label("emp"), mgr.c.name.label("manager"))
        .left_join(mgr, on=(employees.c.manager_id == mgr.c.id))
        .order_by(employees.c.id.asc())
    )
    rows = ex.fetch_all(q)
    assert rows == [
        {"emp": "CEO", "manager": None},
        {"emp": "VP", "manager": "CEO"},
        {"emp": "Engineer", "manager": "VP"},
    ]
