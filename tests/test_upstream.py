"""Offline checks for importing and replaying a pinned upstream task."""

import base64
import hashlib
import io
import json
import re
import sys
from pathlib import Path

import pytest

from scripts import verify_upstream as upstream
from tracecode.eval import discover_tasks


def test_manifest_pins_both_revisions():
    case = json.loads(upstream.MANIFEST.read_text(encoding="utf-8"))
    assert case["base"]["commit"] != case["fix"]["commit"]
    for key in ("base", "fix"):
        assert re.fullmatch("[0-9a-f]{40}", case[key]["commit"])
        hashes = case[key]["sha256"]
        assert set(hashes) == ({"LICENSE", "boltons/__init__.py"} if key == "base" else set()) | {
            upstream.SOURCE, case["hidden_tests"]["source"]
        }
        assert all(re.fullmatch("[0-9a-f]{64}", digest) for digest in hashes.values())


def test_hash_mismatch_aborts_before_execution(monkeypatch, tmp_path):
    case = json.loads(upstream.MANIFEST.read_text(encoding="utf-8"))
    monkeypatch.setattr(upstream.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b'{"content":"YWJj"}'))
    monkeypatch.setattr(upstream, "run_suite", lambda *a: pytest.fail("executed an unverified file"))
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        upstream.verify(case, tmp_path, tmp_path / "export")
    assert not (tmp_path / "export").exists()


def test_reject_incomplete_regression_extraction():
    with pytest.raises(ValueError, match="test diff"):
        upstream.regression_suite(b"original\n", b"changed\nnew\n", [[2, 2]])


def test_replay_and_export_preserve_pristine_repo(monkeypatch, tmp_path):
    case = json.loads(upstream.MANIFEST.read_text(encoding="utf-8"))
    visible = (
        b"import unittest\nfrom boltons import ioutils\n"
        b"class TestVisible(unittest.TestCase):\n"
        b"    def test_visible(self): self.assertTrue(ioutils.value)\n"
    )
    new = b"    def test_new(self): self.assertEqual(ioutils.value, 2)\n"
    base = {"LICENSE": b"terms", "boltons/__init__.py": b"", upstream.SOURCE: b"value = 1\n",
            "tests/test_ioutils.py": visible}
    fix = {upstream.SOURCE: b"value = 2\n", "tests/test_ioutils.py": visible + new}
    case["visible_test_count"] = 1
    case["hidden_tests"].update(fix_lines_inclusive=[[5, 5]], expected_failures_on_base=["test_new"])

    responses = {}
    for key, files in (("base", base), ("fix", fix)):
        revision = case[key]
        for path, data in files.items():
            revision["sha256"][path] = hashlib.sha256(data).hexdigest()
            responses[f"{path}?ref={revision['commit']}"] = base64.b64encode(data).decode()

    def offline(url, timeout):
        payload = responses[url.split("/contents/")[1]]
        return io.BytesIO(json.dumps({"content": payload}).encode())

    monkeypatch.setattr(upstream.urllib.request, "urlopen", offline)
    export = tmp_path / "suite"
    upstream.verify(case, tmp_path / "work", export)
    task, = discover_tasks(export)
    repo = Path(task.repo_dir)
    assert {p.relative_to(repo).as_posix(): p.read_bytes() for p in repo.rglob("*") if p.is_file()} == base
    assert (Path(task.hidden_tests_dir) / "test_regression.py").read_bytes().endswith(new)
    assert {p.name for p in repo.parent.iterdir()} == {"task.json", "repo", "hidden_tests"}
    with pytest.raises(RuntimeError, match="Unexpected"):
        upstream.run_suite(repo, Path(task.hidden_tests_dir), 1, ["test_other"])


def test_existing_export_is_rejected_before_fetch(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", ["verify_upstream.py", "--tasks-dir", str(tmp_path)])
    monkeypatch.setattr(upstream, "fetch", lambda *a: pytest.fail("unexpected download"))
    with pytest.raises(SystemExit) as exc:
        upstream.main()
    assert exc.value.code == 2
