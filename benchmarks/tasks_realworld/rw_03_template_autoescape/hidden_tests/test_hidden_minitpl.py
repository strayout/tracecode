import pytest

from minitpl import Environment, Markup, Template, TemplateError, escape


def test_for_loop_restores_absent_variable():
    tpl = Template("{% for item in items %}{{ item }}{% endfor %}[{{ item }}]")
    assert tpl.render(items=["a", "b"]) == "ab[]"


def test_nested_for_loop_preserves_outer_loop_and_var():
    tpl = Template(
        "{% for i in outer %}"
        "{{ i }}({{ loop.index }}/{% for i in inner %}{{ i }}{% endfor %}/{{ i }}:{{ loop.last }});"
        "{% endfor %}"
    )
    out = tpl.render(outer=["A", "B"], inner=[1, 2])
    assert out == "A(1/12/A:False);B(2/12/B:True);"


def test_for_else_does_not_leak():
    tpl = Template("{% for x in items %}{{ x }}{% else %}empty{% endfor %}:{{ x }}")
    assert tpl.render(x="keep", items=[]) == "empty:keep"


def test_escape_idempotent_no_double_escape():
    tpl = Template("{{ raw|escape }}|{{ raw|escape|safe }}|{{ raw|escape|escape }}")
    assert tpl.render(raw='<a href="x">\'&</a>') == (
        "&lt;a href=&quot;x&quot;&gt;&#x27;&amp;&lt;/a&gt;|"
        "&lt;a href=&quot;x&quot;&gt;&#x27;&amp;&lt;/a&gt;|"
        "&lt;a href=&quot;x&quot;&gt;&#x27;&amp;&lt;/a&gt;"
    )


def test_safe_after_non_safe_filter_remains_escaped():
    cases = [
        ('{{ v|upper|safe }}', {"v": "<b>x</b>"}, "&lt;B&gt;X&lt;/B&gt;"),
        ('{{ v|lower|safe }}', {"v": "<I>Y</I>"}, "&lt;i&gt;y&lt;/i&gt;"),
        ('{{ v|trim|safe }}', {"v": " <p>z</p> "}, "&lt;p&gt;z&lt;/p&gt;"),
        ('{{ v|default("<script>")|safe }}', {"v": ""}, "&lt;script&gt;"),
        ('{{ v|join("<b>")|safe }}', {"v": ["a", "b"]}, "a&lt;b&gt;b"),
        ('{{ v|replace("a", "<img>")|safe }}', {"v": "a"}, "&lt;img&gt;"),
    ]
    for src, ctx, expected in cases:
        assert Template(src).render(**ctx) == expected, f"Failed for {src}"


def test_safe_chained_after_safe_or_markup_stays_raw():
    assert Template("{{ v|safe|safe }}").render(v="<b>raw</b>") == "<b>raw</b>"
    assert Template("{{ v|safe }}").render(v=Markup("<i>m</i>")) == "<i>m</i>"
    assert Template("{{ v }}").render(v=escape("<b>e</b>")) == "&lt;b&gt;e&lt;/b&gt;"


def test_autoescape_false_outputs_raw():
    env = Environment(autoescape=False)
    assert env.from_string("{{ v }}").render(v="<b>ok</b>") == "<b>ok</b>"
    assert env.from_string("{{ v|escape }}").render(v="<b>ok</b>") == "&lt;b&gt;ok&lt;/b&gt;"


def test_unknown_filter_raises():
    with pytest.raises(TemplateError):
        Template("{{ v|nope }}").render(v="x")
