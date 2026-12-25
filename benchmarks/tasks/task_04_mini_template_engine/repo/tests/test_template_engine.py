from template_engine import Environment, Template


def test_basic_variable_and_if():
    tpl = Template("Hello, {{ name }}!{% if admin %} [admin]{% endif %}")
    assert tpl.render({"name": "Alice", "admin": True}) == "Hello, Alice! [admin]"
    assert tpl.render({"name": "Bob", "admin": False}) == "Hello, Bob!"


def test_filter_chaining_no_double_escape():
    tpl = Template("{{ tag | upper }}", autoescape=True)
    assert tpl.render({"tag": "<b>hi</b>"}) == "&lt;B&gt;HI&lt;/B&gt;"


def test_safe_filter_skips_autoescape():
    tpl = Template("{{ body | safe }}", autoescape=True)
    assert tpl.render({"body": "<em>ok</em>"}) == "<em>ok</em>"


def test_simple_for_loop():
    env = Environment(autoescape=True)
    tpl = env.from_string("{% for x in items %}{{ loop.index }}:{{ x }};{% endfor %}")
    assert tpl.render({"items": ["a", "b"]}) == "1:a;2:b;"
