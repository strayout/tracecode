import pytest

from template_engine import Environment, FilterNotFoundError, Markup, Template, escape


def test_autoescape_plain_variable_escapes_once():
    tpl = Template("{{ text }}", autoescape=True)
    assert tpl.render({"text": 'a & b <c> "d" \'e\''}) == "a &amp; b &lt;c&gt; &quot;d&quot; &#x27;e&#x27;"


def test_escape_helper_is_idempotent_with_markup():
    once = escape("<b>x & y</b>")
    assert isinstance(once, Markup)
    assert str(once) == "&lt;b&gt;x &amp; y&lt;/b&gt;"
    twice = escape(once)
    assert isinstance(twice, Markup)
    assert str(twice) == "&lt;b&gt;x &amp; y&lt;/b&gt;"


def test_explicit_escape_filter_with_autoescape_on_and_off():
    on_tpl = Template("{{ val | escape }}", autoescape=True)
    off_tpl = Template("{{ val | escape }}", autoescape=False)
    raw = "<span>1 & 2</span>"
    assert on_tpl.render({"val": raw}) == "&lt;span&gt;1 &amp; 2&lt;/span&gt;"
    assert off_tpl.render({"val": raw}) == "&lt;span&gt;1 &amp; 2&lt;/span&gt;"


def test_safe_filter_after_other_filters():
    tpl = Template("{{ raw | strip | safe }}", autoescape=True)
    assert tpl.render({"raw": "  <strong>hi</strong>  "}) == "<strong>hi</strong>"


def test_markup_input_not_re_escaped():
    tpl = Template("{{ html }}", autoescape=True)
    assert tpl.render({"html": Markup("<a href='x'>go</a>")}) == "<a href='x'>go</a>"


def test_default_filter_handles_none_and_empty_preserving_falsy():
    tpl = Template("{{ a | default('N/A') }}|{{ b | default('N/A') }}|{{ c | default('N/A') }}|{{ d | default('N/A') }}")
    assert tpl.render({"a": None, "b": "", "c": 0, "d": False}) == "N/A|N/A|0|False"


def test_nested_for_loop_restores_outer_loop_and_variable():
    src = (
        "{% for x in rows %}"
        "R{{ loop.index }}({{ x }}):"
        "{% for x in cols %}{{ loop.index }}{{ x }}{% endfor %}"
        "->R{{ loop.index }}({{ x }});"
        "{% endfor %}"
        "END:{{ x }}"
    )
    tpl = Template(src)
    ctx = {"rows": ["A", "B"], "cols": ["1", "2"], "x": "OUTER"}
    rendered = tpl.render(ctx)
    assert rendered == "R1(A):1122->R1(A);R2(B):1122->R2(B);END:OUTER"
    assert ctx["x"] == "OUTER"
    assert "loop" not in ctx


def test_loop_variable_removed_when_not_previously_bound():
    tpl = Template("{% for item in items %}{{ item }}{% endfor %}[{{ item }}][{{ loop.index }}]")
    assert tpl.render({"items": ["x", "y"]}) == "xy[][]"


def test_unknown_filter_raises():
    tpl = Template("{{ x | nonexistent }}")
    with pytest.raises(FilterNotFoundError):
        tpl.render({"x": 1})


def test_autoescape_false_does_not_escape_plain_vars():
    tpl = Template("{{ text | upper }}", autoescape=False)
    assert tpl.render({"text": "<b>ok</b>"}) == "<B>OK</B>"
