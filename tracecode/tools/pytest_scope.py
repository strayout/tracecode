"""Compare pytest failure summaries only within a run and the exact requested scope."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from tracecode.models import ToolCall, ToolResult


def failure_digest(output: str) -> str | None:
    """Require a complete pytest -q short summary; counts alone are not evidence."""
    if not output.startswith("[EXIT=1 |"):
        return None
    _, marker, summary = output.rpartition("short test summary info")
    if not marker:
        return None
    summary = summary.split("\n[stderr]", 1)[0].strip()
    items = re.findall(r"^FAILED (.+)$", summary, re.MULTILINE)
    totals = summary.splitlines()[-1] if summary else ""
    count = re.search(r"\b(\d+) failed\b", totals)
    if (not count or not items or len(items) != int(count[1])
            or re.search(r"\b\d+ errors?\b", totals) or not all("::" in item for item in items)):
        return None
    return hashlib.sha256("\n".join(sorted(items)).encode()).hexdigest()


@dataclass
class PytestScopes:
    # An edit, resume or arbitrary code execution closes the observation window.
    pristine: bool = True
    failures: dict[str, str | None] = field(default_factory=dict)

    def observe(self, call: ToolCall, result: ToolResult, *, read_only: bool) -> str:
        if call.name != "run_tests":
            if not read_only:
                self.pristine = False
            return ""
        scope = str(call.arguments.get("target") or "").strip()
        passed = result.ok and result.output.startswith("[EXIT=0 |")
        signature = "passed" if passed else result.failure_digest
        if self.pristine:
            # Do not treat a flaky or incomplete pre-edit observation as a stable baseline.
            if scope in self.failures and self.failures[scope] != signature:
                signature = None
            self.failures[scope] = signature
            if signature:
                result.test_baseline = "recorded"
                if not passed:
                    return "Pre-edit failures recorded for this exact pytest target."
        elif not passed:
            baseline = self.failures.get(scope)
            if signature and baseline == signature:
                result.test_baseline = "same_failures"
                return ("This target still fails with the same pre-edit pytest failure summary. "
                        "Report it as failing. Check the requested scope before making unrelated edits.")
            result.test_baseline = "changed" if signature and baseline else "unknown"
            if result.test_baseline == "changed":
                if baseline == "passed":
                    return "This exact pytest target passed before the edit and is now failing."
                return "The pytest failure summary changed since the pre-edit run on this target."
            return ("No comparable pre-edit failure summary for this exact pytest target. "
                    "Check the requested scope before attributing failures to your edit.")
        return ""
