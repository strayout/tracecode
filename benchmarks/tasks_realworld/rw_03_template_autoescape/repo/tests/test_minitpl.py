from minitpl import Environment, Markup, Template


def test_basic_autoescape_and_if_block():
    tpl = Template("Hello {{ name }}{% if admin %}!{% endif %}")
    assert tpl.render(name="<script>alert(1)</script>", admin=True) == (
        "Hello &lt;script&gt;alert(1)&lt;/script&gt;!"
    )


def test_template_inheritance():
    env = Environment(
        templates={
            "base.html": "<div>{% block body %}default{% endblock %}</div>",
            "page.html": '{% extends "base.html" %}{% block body %}hi {{ user }}{% endblock %}',
        }
    )
    assert env.get_template("page.html").render(user="<b>bob</b>") == (
        "<div>hi &lt;b&gt;bob&lt;/b&gt;</div>"
    )


def test_for_loop_does_not_leak_scope():
    tpl = Template("{{ x }}:[{% for x in items %}{{ x }}{% if not loop.last %},{% endif %}{% endfor %}]:{{ x }}")
    assert tpl.render(x="OUTER", items=[1, 2, 3]) == "OUTER:[1,2,3]:OUTER"


def test_safe_and_escape_filter_semantics():
    t_safe = Template("{{ body|safe }}")
    assert t_safe.render(body="<b>ok</b>") == "<b>ok</b>"

    t_escape = Template("{{ body|escape }}")
    assert t_escape.render(body="<b>ok</b>") == "&lt;b&gt;ok&lt;/b&gt;"

    t_markup = Template("{{ body }}")
    assert t_markup.render(body=Markup("<em>hi</em>")) == "<em>hi</em>"

    t_tainted_safe = Template('{{ body|replace("x", "<script>")|safe }}')
    assert t_tainted_safe.render(body="x") == "&lt;script&gt;"
