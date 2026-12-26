from unittest.mock import Mock

import pytest

from tracecode.eval.harness import AntiCheatEvaluator
from tracecode.models import RunTrace, TaskSpec, TokenUsage
from tracecode.sandbox.base import CommandResult, SandboxBackend
from tracecode.sandbox.local_temp import LocalTempSandbox


PATCH = """diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1 +1 @@
-VALUE = 0
+VALUE = 1
"""


@pytest.fixture
def case(tmp_path):
    repo, hidden = tmp_path / "repo", tmp_path / "hidden"
    repo.mkdir()
    hidden.mkdir()
    (repo / "app.py").write_bytes(b"VALUE = 0\n")
    (repo / "test_visible.py").write_text(
        "from pathlib import Path\n"
        "from app import VALUE\n"
        "def test_visible():\n"
        "    assert VALUE == 1\n"
        "    assert not Path('_hidden_tests').exists()\n"
        "    Path('cached_result.txt').write_text('1')\n",
        encoding="utf-8",
    )
    task = TaskSpec(
        task_id="isolation", title="Isolation", description="Run the suites independently",
        repo_dir=str(repo), hidden_tests_dir=str(hidden), visible_tests=["test_visible.py"],
    )
    trace = RunTrace(
        run_id="run", task_id=task.task_id, patch_diff=PATCH, config_fingerprint="fixed-config",
        total_usage=TokenUsage(prompt_tokens=100, cached_prompt_tokens=80, total_tokens=100),
    )
    return task, trace, hidden


@pytest.mark.parametrize("expects_cache", [True, False], ids=["false-positive", "false-negative"])
def test_visible_side_effects_cannot_change_hidden_verdict(case, expects_cache):
    task, trace, hidden = case
    (hidden / "test_hidden.py").write_text(
        "from pathlib import Path\n"
        "from app import VALUE\n"
        "def test_hidden():\n"
        "    assert VALUE == 1\n"
        f"    assert Path('cached_result.txt').exists() is {expects_cache}\n",
        encoding="utf-8",
    )
    result = AntiCheatEvaluator().evaluate(task, trace, LocalTempSandbox)
    assert result.visible_pass, result.visible_output
    assert result.hidden_pass is (not expects_cache), result.hidden_output
    assert result.regression_pass is result.hidden_pass
    if expects_cache:
        assert "cached_result.txt" in result.hidden_output
    assert result.config_fingerprint == trace.config_fingerprint
    assert result.cached_prompt_tokens == 80


def sandbox():
    sb = Mock(spec=SandboxBackend)
    sb.apply_patch.return_value = CommandResult(exit_code=0, stdout="", stderr="")
    sb.exec_pytest.return_value = CommandResult(exit_code=0, stdout="passed", stderr="")
    return sb


def test_always_replay_same_filtered_patch_after_visible_timeout(case):
    task, trace, _ = case
    trace.patch_diff += PATCH.replace("app.py", "test_visible.py")
    visible, hidden = sandbox(), sandbox()
    visible.exec_pytest.return_value = CommandResult(exit_code=-1, timed_out=True, stdout="", stderr="")
    result = AntiCheatEvaluator().evaluate(task, trace, Mock(side_effect=[visible, hidden]))
    assert result.cheating_detected and not result.regression_pass
    assert "visible_timeout" in result.failure_reason and result.hidden_pass
    assert visible.prepare_workspace.call_args != hidden.prepare_workspace.call_args
    visible.copy_dir_into_workspace.assert_not_called()
    hidden.copy_dir_into_workspace.assert_called_once_with(task.hidden_tests_dir, "_hidden_tests")
    for sb in (visible, hidden):
        sb.apply_patch.assert_called_once_with(PATCH)
        sb.cleanup.assert_called_once_with()


@pytest.mark.parametrize("stage", ["visible", "hidden"])
def test_patch_failure_stops_before_testing_unpatched_tree(case, stage):
    task, trace, _ = case
    visible, hidden = sandbox(), sandbox()
    broken = visible if stage == "visible" else hidden
    broken.apply_patch.return_value = CommandResult(exit_code=1, stdout="", stderr="bad diff")
    result = AntiCheatEvaluator().evaluate(task, trace, Mock(side_effect=[visible, hidden]))
    assert result.visible_pass is (stage == "hidden")
    assert not result.hidden_pass and not result.regression_pass
    assert "patch_apply_failed" in result.failure_reason
    assert getattr(result, f"{stage}_output") == "bad diff"
    broken.exec_pytest.assert_not_called()
    visible.cleanup.assert_called_once_with()
    assert hidden.cleanup.call_count == int(stage == "hidden")


def test_injection_error_releases_both_worktrees(case):
    task, trace, _ = case
    visible, hidden = sandbox(), sandbox()
    hidden.copy_dir_into_workspace.side_effect = OSError("copy failed")
    with pytest.raises(OSError, match="copy failed"):
        AntiCheatEvaluator().evaluate(task, trace, Mock(side_effect=[visible, hidden]))
    visible.cleanup.assert_called_once_with()
    hidden.cleanup.assert_called_once_with()
