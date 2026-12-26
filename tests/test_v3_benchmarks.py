"""Verification suite for TraceCode v3.0 benchmarks (Suites C & D) and eval hygiene."""

from __future__ import annotations

import json
import re
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from tracecode.config import Settings, load_settings
from tracecode.eval.benchmark import (
    BudgetGuard,
    classify_failure_category,
    compute_config_fingerprint,
    discover_tasks,
    run_task_mode,
)
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.models import EvalResult, RunStatus, RunTrace, StepRecord, TokenUsage, ToolCall
from tracecode.sandbox.local_temp import LocalTempSandbox

ROOT = Path(__file__).resolve().parent.parent
LONGHORIZON_ROOT = ROOT / "benchmarks" / "tasks_longhorizon"
RECOVERY_ROOT = ROOT / "benchmarks" / "tasks_recovery"

EXPECTED_LONGHORIZON = [
    "lh_01_event_sourcing_ledger",
    "lh_02_mini_orm_query_builder",
    "lh_03_async_job_broker",
    "lh_04_markdown_ast_renderer",
    "lh_05_rbac_policy_engine",
    "lh_06_distributed_rate_limiter",
]
EXPECTED_RECOVERY = [
    "rec_01_yaml_anchor_merge",
    "rec_02_cron_dst_scheduler",
    "rec_03_csv_dialect_sniffer",
    "rec_04_graph_cycle_topo",
    "rec_05_jwt_claims_validator",
    "rec_06_diff_patch_applier",
]

_STRICT_SPOILER_RE = re.compile(
    r"\b(BUG|FIXME|TODO|HACK|XXX|HINT|SPOILER)\b",
    re.IGNORECASE,
)


def _replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"Target snippet not found in {path}:\n{old}"
    assert text.count(old) == 1, f"Target snippet matched multiple times in {path}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------
# Gold solutions (applied ONLY to isolated temporary copies during testing)
# ---------------------------------------------------------------------------


def _gold_lh_01(ws: Path) -> set[str]:
    _replace_once(
        ws / "ledger" / "store.py",
        "        tail = [ev for ev in stream if ev.sequence >= after_sequence]\n"
        "        tail.sort(key=lambda ev: (ev.timestamp, ev.sequence))",
        "        tail = [ev for ev in stream if ev.sequence > after_sequence]\n"
        "        tail.sort(key=lambda ev: ev.sequence)",
    )
    _replace_once(
        ws / "ledger" / "projection.py",
        "        ordered = sorted(events, key=lambda ev: ev.timestamp)",
        "        ordered = sorted(events, key=lambda ev: ev.sequence)",
    )
    _replace_once(
        ws / "ledger" / "commands.py",
        '        if amount_cents <= 0:\n'
        '            raise ValueError("Deposit amount must be positive")\n'
        '        acct = self._require_open_account(account_id)',
        '        if amount_cents <= 0:\n'
        '            raise ValueError("Deposit amount must be positive")\n'
        '        if idempotency_key is not None:\n'
        '            existing = self._store.lookup_idempotency(idempotency_key)\n'
        '            if existing is not None:\n'
        '                return existing\n'
        '        acct = self._require_open_account(account_id)',
    )
    _replace_once(
        ws / "ledger" / "commands.py",
        '        if amount_cents <= 0:\n'
        '            raise ValueError("Withdrawal amount must be positive")\n'
        '        acct = self._require_open_account(account_id)',
        '        if amount_cents <= 0:\n'
        '            raise ValueError("Withdrawal amount must be positive")\n'
        '        if idempotency_key is not None:\n'
        '            existing = self._store.lookup_idempotency(idempotency_key)\n'
        '            if existing is not None:\n'
        '                return existing\n'
        '        acct = self._require_open_account(account_id)',
    )
    _replace_once(
        ws / "ledger" / "commands.py",
        '        if amount_cents <= 0:\n'
        '            raise ValueError("Transfer amount must be positive")\n'
        '\n'
        '        src = self._require_open_account(source_id)\n'
        '        dst = self._require_open_account(target_id)\n'
        '        if src.currency != currency or dst.currency != currency:\n'
        '            raise CurrencyMismatchError(\n'
        '                f"Currency mismatch for transfer {source_id} ({src.currency}) -> {target_id} ({dst.currency})"\n'
        '            )\n'
        '        if not src.allow_overdraft and src.balance_cents < amount_cents:\n'
        '            raise InsufficientFundsError(\n'
        '                f"Account {source_id} balance {src.balance_cents} < transfer {amount_cents}"\n'
        '            )\n'
        '\n'
        '        corr = correlation_id or idempotency_key or f"xfer-{source_id}-{target_id}"\n'
        '        debit_ev, _ = self._store.append(\n'
        '            source_id,\n'
        '            EventType.TRANSFER_DEBIT,\n'
        '            amount_cents=amount_cents,\n'
        '            currency=currency,\n'
        '            timestamp=timestamp,\n'
        '            idempotency_key=idempotency_key,\n'
        '            correlation_id=corr,\n'
        '            counterparty_id=target_id,\n'
        '            metadata={"memo": memo, "leg": "debit"},\n'
        '        )\n'
        '        credit_ev, _ = self._store.append(\n'
        '            target_id,\n'
        '            EventType.TRANSFER_CREDIT,\n'
        '            amount_cents=amount_cents,\n'
        '            currency=currency,\n'
        '            timestamp=timestamp,\n'
        '            idempotency_key=idempotency_key,\n'
        '            correlation_id=corr,\n'
        '            counterparty_id=source_id,\n'
        '            metadata={"memo": memo, "leg": "credit"},\n'
        '        )',
        '        if amount_cents <= 0:\n'
        '            raise ValueError("Transfer amount must be positive")\n'
        '\n'
        '        debit_key = f"{idempotency_key}:debit" if idempotency_key is not None else None\n'
        '        credit_key = f"{idempotency_key}:credit" if idempotency_key is not None else None\n'
        '        if debit_key is not None and credit_key is not None:\n'
        '            ex_d = self._store.lookup_idempotency(debit_key)\n'
        '            ex_c = self._store.lookup_idempotency(credit_key)\n'
        '            if ex_d is not None and ex_c is not None:\n'
        '                return ex_d, ex_c\n'
        '\n'
        '        src = self._require_open_account(source_id)\n'
        '        dst = self._require_open_account(target_id)\n'
        '        if src.currency != currency or dst.currency != currency:\n'
        '            raise CurrencyMismatchError(\n'
        '                f"Currency mismatch for transfer {source_id} ({src.currency}) -> {target_id} ({dst.currency})"\n'
        '            )\n'
        '        if not src.allow_overdraft and src.balance_cents < amount_cents:\n'
        '            raise InsufficientFundsError(\n'
        '                f"Account {source_id} balance {src.balance_cents} < transfer {amount_cents}"\n'
        '            )\n'
        '\n'
        '        corr = correlation_id or idempotency_key or f"xfer-{source_id}-{target_id}"\n'
        '        debit_ev, _ = self._store.append(\n'
        '            source_id,\n'
        '            EventType.TRANSFER_DEBIT,\n'
        '            amount_cents=amount_cents,\n'
        '            currency=currency,\n'
        '            timestamp=timestamp,\n'
        '            idempotency_key=debit_key,\n'
        '            correlation_id=corr,\n'
        '            counterparty_id=target_id,\n'
        '            metadata={"memo": memo, "leg": "debit"},\n'
        '        )\n'
        '        credit_ev, _ = self._store.append(\n'
        '            target_id,\n'
        '            EventType.TRANSFER_CREDIT,\n'
        '            amount_cents=amount_cents,\n'
        '            currency=currency,\n'
        '            timestamp=timestamp,\n'
        '            idempotency_key=credit_key,\n'
        '            correlation_id=corr,\n'
        '            counterparty_id=source_id,\n'
        '            metadata={"memo": memo, "leg": "credit"},\n'
        '        )',
    )
    return {"ledger/store.py", "ledger/projection.py", "ledger/commands.py"}


def _gold_lh_02(ws: Path) -> set[str]:
    _replace_once(
        ws / "miniorm" / "joins.py",
        "    def register(self, target: Table | TableAlias) -> BoundSource:\n"
        "        if isinstance(target, TableAlias):\n"
        "            table = target.table\n"
        "            explicit = target.alias\n"
        "            sql_alias = explicit\n"
        "        else:\n"
        "            table = target\n"
        "            explicit = None\n"
        "            sql_alias = table.name[0].lower()\n"
        "\n"
        "        bound = BoundSource(table=table, sql_alias=sql_alias, explicit_alias=explicit)\n"
        "        self._sources.append(bound)\n"
        "        self._used_aliases.add(sql_alias)\n"
        "        self._by_table[table.name] = sql_alias\n"
        "        if explicit is not None:\n"
        "            self._by_explicit[explicit] = sql_alias\n"
        "        return bound\n"
        "\n"
        "    def alias_for(self, table_name: str, explicit_alias: str | None = None) -> str:\n"
        "        if table_name in self._by_table:\n"
        "            return self._by_table[table_name]\n"
        "        if explicit_alias is not None and explicit_alias in self._by_explicit:\n"
        "            return self._by_explicit[explicit_alias]",
        "    def register(self, target: Table | TableAlias) -> BoundSource:\n"
        "        if isinstance(target, TableAlias):\n"
        "            table = target.table\n"
        "            explicit = target.alias\n"
        "            sql_alias = explicit\n"
        "            if sql_alias in self._used_aliases:\n"
        "                raise ValueError(f'Duplicate explicit alias: {sql_alias!r}')\n"
        "        else:\n"
        "            table = target\n"
        "            explicit = None\n"
        "            base = table.name[0].lower()\n"
        "            sql_alias = base\n"
        "            counter = 2\n"
        "            while sql_alias in self._used_aliases:\n"
        "                sql_alias = f'{base}{counter}'\n"
        "                counter += 1\n"
        "\n"
        "        bound = BoundSource(table=table, sql_alias=sql_alias, explicit_alias=explicit)\n"
        "        self._sources.append(bound)\n"
        "        self._used_aliases.add(sql_alias)\n"
        "        if explicit is not None:\n"
        "            self._by_explicit[explicit] = sql_alias\n"
        "            self._by_table.setdefault(table.name, sql_alias)\n"
        "        else:\n"
        "            self._by_table[table.name] = sql_alias\n"
        "        return bound\n"
        "\n"
        "    def alias_for(self, table_name: str, explicit_alias: str | None = None) -> str:\n"
        "        if explicit_alias is not None and explicit_alias in self._by_explicit:\n"
        "            return self._by_explicit[explicit_alias]\n"
        "        if table_name in self._by_table:\n"
        "            return self._by_table[table_name]",
    )
    _replace_once(
        ws / "miniorm" / "query.py",
        "        raw_target: Table | TableAlias = target.table if isinstance(target, TableAlias) else target\n"
        "        spec = JoinSpec(target=raw_target, on=on, join_type=join_type)",
        "        spec = JoinSpec(target=target, on=on, join_type=join_type)",
    )
    _replace_once(
        ws / "miniorm" / "compiler.py",
        "        where_sql = \"\"\n"
        "        if query.where_exprs:\n"
        "            compiled_where = \" AND \".join(self._compile_expr(w) for w in query.where_exprs)\n"
        "            where_sql = f\"WHERE {compiled_where}\"\n"
        "\n"
        "        join_sql = self._compile_joins(bound_joins)",
        "        join_sql = self._compile_joins(bound_joins)\n"
        "\n"
        "        where_sql = \"\"\n"
        "        if query.where_exprs:\n"
        "            compiled_where = \" AND \".join(self._compile_expr(w) for w in query.where_exprs)\n"
        "            where_sql = f\"WHERE {compiled_where}\"",
    )
    return {"miniorm/joins.py", "miniorm/query.py", "miniorm/compiler.py"}


def _gold_lh_03(ws: Path) -> set[str]:
    _replace_once(
        ws / "jobbroker" / "backoff.py",
        "        exponent = retry_number\n"
        "        raw = self.policy.base_delay_sec * (self.policy.multiplier ** exponent)\n"
        "        capped = min(raw, self.policy.max_delay_sec)\n"
        "        if self.policy.jitter_ratio > 0.0:\n"
        "            offset = self._deterministic_unit_offset(f\"{job_id}:{retry_number}\")\n"
        "            jitter = capped * self.policy.jitter_ratio * offset\n"
        "            return max(0.0, round(capped + jitter, 6))",
        "        exponent = retry_number - 1\n"
        "        raw = self.policy.base_delay_sec * (self.policy.multiplier ** exponent)\n"
        "        capped = min(raw, self.policy.max_delay_sec)\n"
        "        if self.policy.jitter_ratio > 0.0:\n"
        "            offset = self._deterministic_unit_offset(f\"{job_id}:{retry_number}\")\n"
        "            jitter = capped * self.policy.jitter_ratio * offset\n"
        "            return min(self.policy.max_delay_sec, max(0.0, round(capped + jitter, 6)))",
    )
    _replace_once(
        ws / "jobbroker" / "broker.py",
        "    def renew_lease(\n"
        "        self,\n"
        "        job_id: str,\n"
        "        worker_id: str,\n"
        "        lease_token: str,\n"
        "        *,\n"
        "        extend_sec: float | None = None,\n"
        "    ) -> Lease:\n"
        "        now = self.clock.now()\n"
        "        job = self.storage.get_job(job_id)\n"
        "        lease = self.storage.get_lease(job_id)\n"
        "        if lease is None or job.state != JobState.RUNNING:\n"
        "            raise StaleLeaseError(f\"No active lease for job {job_id}\")",
        "    def _validate_lease(self, job_id: str, worker_id: str, lease_token: str, now: float) -> tuple[Job, Lease]:\n"
        "        job = self.storage.get_job(job_id)\n"
        "        lease = self.storage.get_lease(job_id)\n"
        "        if lease is None or job.state != JobState.RUNNING:\n"
        "            raise StaleLeaseError(f\"No active lease for job {job_id}\")\n"
        "        if lease.worker_id != worker_id or lease.token != lease_token:\n"
        "            raise StaleLeaseError(f\"Lease ownership mismatch for job {job_id}\")\n"
        "        if lease.is_expired(now):\n"
        "            raise StaleLeaseError(f\"Lease expired for job {job_id}\")\n"
        "        return job, lease\n"
        "\n"
        "    def renew_lease(\n"
        "        self,\n"
        "        job_id: str,\n"
        "        worker_id: str,\n"
        "        lease_token: str,\n"
        "        *,\n"
        "        extend_sec: float | None = None,\n"
        "    ) -> Lease:\n"
        "        now = self.clock.now()\n"
        "        job, lease = self._validate_lease(job_id, worker_id, lease_token, now)",
    )
    _replace_once(
        ws / "jobbroker" / "broker.py",
        "        now = self.clock.now()\n"
        "        job = self.storage.get_job(job_id)\n"
        "        if job.state != JobState.RUNNING:\n"
        "            raise StaleLeaseError(f\"Job {job_id} is not running (state={job.state.value})\")\n"
        "        self.storage.remove_lease(job_id)\n"
        "        job.state = JobState.COMPLETED",
        "        now = self.clock.now()\n"
        "        job, _ = self._validate_lease(job_id, worker_id, lease_token, now)\n"
        "        self.storage.remove_lease(job_id)\n"
        "        job.state = JobState.COMPLETED",
    )
    _replace_once(
        ws / "jobbroker" / "broker.py",
        "        if job.attempts >= job.retry_policy.max_retries:",
        "        if job.attempts > job.retry_policy.max_retries:",
    )
    _replace_once(
        ws / "jobbroker" / "broker.py",
        "        now = self.clock.now()\n"
        "        job = self.storage.get_job(job_id)\n"
        "        if job.state != JobState.RUNNING:\n"
        "            raise StaleLeaseError(f\"Job {job_id} is not running (state={job.state.value})\")\n"
        "        self.storage.remove_lease(job_id)\n"
        "        worker = self.storage.get_worker(worker_id)",
        "        now = self.clock.now()\n"
        "        job, _ = self._validate_lease(job_id, worker_id, lease_token, now)\n"
        "        self.storage.remove_lease(job_id)\n"
        "        worker = self.storage.get_worker(worker_id)",
    )
    return {"jobbroker/broker.py", "jobbroker/backoff.py"}


def _gold_lh_04(ws: Path) -> set[str]:
    _replace_once(
        ws / "mdast" / "scanner.py",
        "    seq = m.group(2)\n"
        "    info = m.group(3).strip()\n"
        "    return FenceOpen(indent=indent, char=seq[0], length=len(seq), info=info)\n"
        "\n"
        "\n"
        "def is_fence_close(line: str, fence_char: str, fence_len: int) -> bool:\n"
        "    stripped = line.lstrip(\" \")\n"
        "    leading = len(line) - len(stripped)\n"
        "    if leading > 3:\n"
        "        return False\n"
        "    tail = stripped.rstrip(\" \\t\")\n"
        "    if len(tail) < 3:\n"
        "        return False\n"
        "    return all(ch in (\"`\", \"~\") for ch in tail)",
        "    seq = m.group(2)\n"
        "    info = m.group(3).strip()\n"
        "    if seq[0] == \"`\" and \"`\" in info:\n"
        "        return None\n"
        "    return FenceOpen(indent=indent, char=seq[0], length=len(seq), info=info)\n"
        "\n"
        "\n"
        "def is_fence_close(line: str, fence_char: str, fence_len: int) -> bool:\n"
        "    stripped = line.lstrip(\" \")\n"
        "    leading = len(line) - len(stripped)\n"
        "    if leading > 3:\n"
        "        return False\n"
        "    tail = stripped.rstrip(\" \\t\")\n"
        "    if len(tail) < fence_len:\n"
        "        return False\n"
        "    return all(ch == fence_char for ch in tail)",
    )
    _replace_once(
        ws / "mdast" / "scanner.py",
        "def split_table_row(line: str) -> list[str]:\n"
        "    \"\"\"Split a GFM table row into trimmed cell strings.\"\"\"\n"
        "    stripped = line.strip()\n"
        "    if stripped.startswith(\"|\"):\n"
        "        stripped = stripped[1:]\n"
        "    if stripped.endswith(\"|\") and not stripped.endswith(\"\\\\|\"):\n"
        "        stripped = stripped[:-1]\n"
        "    return [cell.strip() for cell in stripped.split(\"|\")]",
        "def split_table_row(line: str) -> list[str]:\n"
        "    \"\"\"Split a GFM table row into trimmed cell strings, honoring escaped pipes and code spans.\"\"\"\n"
        "    s = line.strip()\n"
        "    if s.startswith(\"|\"):\n"
        "        s = s[1:]\n"
        "    cells: list[str] = []\n"
        "    buf: list[str] = []\n"
        "    i = 0\n"
        "    n = len(s)\n"
        "    in_code_ticks = 0\n"
        "    while i < n:\n"
        "        ch = s[i]\n"
        "        if ch == \"`\":\n"
        "            j = i\n"
        "            while j < n and s[j] == \"`\":\n"
        "                j += 1\n"
        "            run = j - i\n"
        "            if in_code_ticks == 0:\n"
        "                in_code_ticks = run\n"
        "            elif run == in_code_ticks:\n"
        "                in_code_ticks = 0\n"
        "            buf.append(s[i:j])\n"
        "            i = j\n"
        "            continue\n"
        "        if in_code_ticks == 0 and ch == \"\\\\\" and i + 1 < n and s[i + 1] == \"|\":\n"
        "            buf.append(\"|\")\n"
        "            i += 2\n"
        "            continue\n"
        "        if in_code_ticks == 0 and ch == \"|\":\n"
        "            if i == n - 1:\n"
        "                i += 1\n"
        "                break\n"
        "            cells.append(\"\".join(buf).strip())\n"
        "            buf.clear()\n"
        "            i += 1\n"
        "            continue\n"
        "        buf.append(ch)\n"
        "        i += 1\n"
        "    cells.append(\"\".join(buf).strip())\n"
        "    return cells",
    )
    _replace_once(
        ws / "mdast" / "blocks.py",
        "            if marker.indent < base_indent:\n"
        "                break\n"
        "            items.append(ListItem(children=[Paragraph(children=parse_inline(marker.content))]))\n"
        "            i += 1",
        "            if marker.indent < base_indent:\n"
        "                break\n"
        "            if marker.indent > base_indent and items:\n"
        "                sub_list, i = self._parse_list(lines, i, marker.indent)\n"
        "                items[-1].children.append(sub_list)\n"
        "                continue\n"
        "            if marker.ordered != is_ordered:\n"
        "                break\n"
        "            items.append(ListItem(children=[Paragraph(children=parse_inline(marker.content))]))\n"
        "            i += 1",
    )
    _replace_once(
        ws / "mdast" / "renderer.py",
        "import html\n",
        "import html\n\nfrom mdast.scanner import unescape_markdown\n",
    )
    _replace_once(
        ws / "mdast" / "renderer.py",
        "            if node.info.strip():\n"
        "                lang = node.info.strip()\n"
        "                return f'<pre><code class=\"language-{lang}\">{escaped_code}</code></pre>'",
        "            if node.info.strip():\n"
        "                raw_lang = node.info.strip().split()[0]\n"
        "                lang = html.escape(unescape_markdown(raw_lang), quote=True)\n"
        "                return f'<pre><code class=\"language-{lang}\">{escaped_code}</code></pre>'",
    )
    return {"mdast/scanner.py", "mdast/blocks.py", "mdast/renderer.py"}


def _gold_lh_05(ws: Path) -> set[str]:
    _replace_once(
        ws / "authz" / "matcher.py",
        'def match_resource(pattern: str, resource: str) -> bool:\n'
        '    """Return True if `resource` path matches wildcard `pattern`."""\n'
        '    if pattern == resource:\n'
        '        return True\n'
        '    regex = "^" + pattern.replace("**", ".*").replace("*", ".*") + "$"\n'
        '    return re.match(regex, resource) is not None',
        'def _match_segment(pat_seg: str, res_seg: str) -> bool:\n'
        '    if pat_seg == "*":\n'
        '        return True\n'
        '    escaped = re.escape(pat_seg).replace(r"\\*", "[^/]*")\n'
        '    return re.match(f"^{escaped}$", res_seg) is not None\n'
        '\n'
        '\n'
        'def match_resource(pattern: str, resource: str) -> bool:\n'
        '    """Return True if `resource` path matches segment-aware wildcard `pattern`."""\n'
        '    if pattern == resource:\n'
        '        return True\n'
        '    p_segs = pattern.split("/")\n'
        '    r_segs = resource.split("/")\n'
        '    m, n = len(p_segs), len(r_segs)\n'
        '    dp = [[False] * (n + 1) for _ in range(m + 1)]\n'
        '    dp[0][0] = True\n'
        '    for i in range(1, m + 1):\n'
        '        if p_segs[i - 1] == "**":\n'
        '            dp[i][0] = dp[i - 1][0]\n'
        '    for i in range(1, m + 1):\n'
        '        for j in range(1, n + 1):\n'
        '            if p_segs[i - 1] == "**":\n'
        '                dp[i][j] = dp[i - 1][j] or dp[i][j - 1]\n'
        '            elif _match_segment(p_segs[i - 1], r_segs[j - 1]):\n'
        '                dp[i][j] = dp[i - 1][j - 1]\n'
        '    return dp[m][n]',
    )
    _replace_once(
        ws / "authz" / "cache.py",
        '    def invalidate_role(self, role_id: str) -> int:\n'
        '        """Evict cached entries whose direct roles include `role_id`."""\n'
        '        to_delete = [k for k, (_, roles) in self._store.items() if role_id in roles]\n'
        '        for k in to_delete:\n'
        '            del self._store[k]\n'
        '        return len(to_delete)',
        '    def invalidate_role(self, role_id: str) -> int:\n'
        '        """Evict cached entries impacted by a change to `role_id`."""\n'
        '        return self.invalidate_all()',
    )
    _replace_once(
        ws / "authz" / "engine.py",
        '        effective_roles = self.graph.expand_roles(principal.roles)\n'
        '        decision: Decision | None = None\n'
        '        for role_id in effective_roles:\n'
        '            role = self._roles.get(role_id)\n'
        '            if role is None:\n'
        '                continue\n'
        '            for rule in role.rules:\n'
        '                if self._rule_matches(rule, req, principal):\n'
        '                    allowed = rule.effect == Effect.ALLOW\n'
        '                    decision = Decision(\n'
        '                        allowed=allowed,\n'
        '                        effect=rule.effect,\n'
        '                        matched_rule_ids=(rule.rule_id,),\n'
        '                        effective_roles=tuple(effective_roles),\n'
        '                        reason=f"matched:{rule.rule_id}",\n'
        '                        cached=False,\n'
        '                    )\n'
        '                    break\n'
        '            if decision is not None:\n'
        '                break\n'
        '\n'
        '        if decision is None:\n'
        '            decision = Decision(\n'
        '                allowed=False,\n'
        '                effect=Effect.DENY,\n'
        '                matched_rule_ids=(),\n'
        '                effective_roles=tuple(effective_roles),\n'
        '                reason="default_deny",\n'
        '                cached=False,\n'
        '            )',
        '        effective_roles = self.graph.expand_roles(principal.roles)\n'
        '        deny_ids: list[str] = []\n'
        '        allow_ids: list[str] = []\n'
        '        for role_id in effective_roles:\n'
        '            role = self._roles.get(role_id)\n'
        '            if role is None:\n'
        '                continue\n'
        '            for rule in role.rules:\n'
        '                if self._rule_matches(rule, req, principal):\n'
        '                    if rule.effect == Effect.DENY:\n'
        '                        deny_ids.append(rule.rule_id)\n'
        '                    else:\n'
        '                        allow_ids.append(rule.rule_id)\n'
        '\n'
        '        if deny_ids:\n'
        '            decision = Decision(\n'
        '                allowed=False,\n'
        '                effect=Effect.DENY,\n'
        '                matched_rule_ids=tuple(deny_ids),\n'
        '                effective_roles=tuple(effective_roles),\n'
        '                reason=f"explicit_deny:{deny_ids[0]}",\n'
        '                cached=False,\n'
        '            )\n'
        '        elif allow_ids:\n'
        '            decision = Decision(\n'
        '                allowed=True,\n'
        '                effect=Effect.ALLOW,\n'
        '                matched_rule_ids=tuple(allow_ids),\n'
        '                effective_roles=tuple(effective_roles),\n'
        '                reason=f"matched:{allow_ids[0]}",\n'
        '                cached=False,\n'
        '            )\n'
        '        else:\n'
        '            decision = Decision(\n'
        '                allowed=False,\n'
        '                effect=Effect.DENY,\n'
        '                matched_rule_ids=(),\n'
        '                effective_roles=tuple(effective_roles),\n'
        '                reason="default_deny",\n'
        '                cached=False,\n'
        '            )',
    )
    return {"authz/matcher.py", "authz/cache.py", "authz/engine.py"}


def _gold_lh_06(ws: Path) -> set[str]:
    _replace_once(
        ws / "ratelimit" / "token_bucket.py",
        "import math\nfrom dataclasses import dataclass",
        "import math\nfrom dataclasses import dataclass\nfrom fractions import Fraction",
    )
    _replace_once(
        ws / "ratelimit" / "token_bucket.py",
        "@dataclass\nclass _BucketState:\n    tokens: int\n    last_refill_ms: int",
        "@dataclass\nclass _BucketState:\n    tokens: Fraction\n    last_refill_ms: int",
    )
    _replace_once(
        ws / "ratelimit" / "token_bucket.py",
        "            state = _BucketState(tokens=self.config.capacity, last_refill_ms=now_ms)",
        "            state = _BucketState(tokens=Fraction(self.config.capacity), last_refill_ms=now_ms)",
    )
    _replace_once(
        ws / "ratelimit" / "token_bucket.py",
        "        added = int((elapsed_ms / 1000.0) * self.config.refill_per_sec)\n"
        "        state.tokens = min(self.config.capacity, state.tokens + added)\n"
        "        state.last_refill_ms = now_ms",
        "        rate = Fraction(str(self.config.refill_per_sec))\n"
        "        added = Fraction(elapsed_ms, 1000) * rate\n"
        "        state.tokens = min(Fraction(self.config.capacity), state.tokens + added)\n"
        "        state.last_refill_ms = now_ms",
    )
    _replace_once(
        ws / "ratelimit" / "token_bucket.py",
        "        deficit = cost - state.tokens\n"
        "        retry_ms = math.ceil((deficit / self.config.refill_per_sec) * 1000.0)",
        "        deficit = Fraction(cost) - state.tokens\n"
        "        rate = Fraction(str(self.config.refill_per_sec))\n"
        "        retry_ms = math.ceil((deficit / rate) * 1000)",
    )
    _replace_once(
        ws / "ratelimit" / "token_bucket.py",
        "        state.tokens = min(self.config.capacity, state.tokens + cost)",
        "        state.tokens = min(Fraction(self.config.capacity), state.tokens + Fraction(cost))",
    )
    _replace_once(
        ws / "ratelimit" / "sliding_window.py",
        "        while entries and entries[0][0] < cutoff:\n"
        "            entries.popleft()\n"
        "\n"
        "    def _current_usage(self, entries: deque[tuple[int, int]]) -> int:\n"
        "        return len(entries)",
        "        while entries and entries[0][0] <= cutoff:\n"
        "            entries.popleft()\n"
        "\n"
        "    def _current_usage(self, entries: deque[tuple[int, int]]) -> int:\n"
        "        return sum(weight for _, weight in entries)",
    )
    _replace_once(
        ws / "ratelimit" / "sliding_window.py",
        "        if used + cost <= self.config.limit:\n"
        "            entries.append((now_ms, 1))\n"
        "            remaining = self.config.limit - (used + cost)\n"
        "            return RateLimitDecision(\n"
        "                allowed=True,\n"
        "                remaining=float(remaining),\n"
        "                limit=self.config.limit,\n"
        "                retry_after_ms=0,\n"
        "            )\n"
        "\n"
        "        retry_after = self.config.window_ms\n"
        "        if entries:\n"
        "            oldest_ts = entries[0][0]\n"
        "            retry_after = max(1, (oldest_ts + self.config.window_ms) - now_ms)",
        "        if used + cost <= self.config.limit:\n"
        "            entries.append((now_ms, cost))\n"
        "            remaining = self.config.limit - (used + cost)\n"
        "            return RateLimitDecision(\n"
        "                allowed=True,\n"
        "                remaining=float(remaining),\n"
        "                limit=self.config.limit,\n"
        "                retry_after_ms=0,\n"
        "            )\n"
        "\n"
        "        retry_after = self.config.window_ms\n"
        "        if entries and cost <= self.config.limit:\n"
        "            freed = 0\n"
        "            needed = (used + cost) - self.config.limit\n"
        "            for ts, w in entries:\n"
        "                freed += w\n"
        "                if freed >= needed:\n"
        "                    retry_after = max(1, (ts + self.config.window_ms) - now_ms)\n"
        "                    break",
    )
    _replace_once(
        ws / "ratelimit" / "hierarchy.py",
        "        tier_rem: dict[str, float] = {}\n"
        "        min_rem = float(\"inf\")\n"
        "        min_lim = 10**9\n"
        "\n"
        "        for tier, skey in zip(self._tiers, scoped_keys):\n"
        "            dec = tier.consume(skey, cost=cost)\n"
        "            if not dec.allowed:\n"
        "                rem_snap = {\n"
        "                    t.spec.name: t.remaining(sk)\n"
        "                    for t, sk in zip(self._tiers, scoped_keys)\n"
        "                }\n"
        "                rejected = RateLimitDecision(\n"
        "                    allowed=False,\n"
        "                    remaining=dec.remaining,\n"
        "                    limit=dec.limit,\n"
        "                    retry_after_ms=dec.retry_after_ms,\n"
        "                    rejected_tier=tier.spec.name,\n"
        "                    tier_remaining=rem_snap,\n"
        "                )\n"
        "                self._record(tuple(tier_keys), cost, rejected)\n"
        "                return rejected\n"
        "            tier_rem[tier.spec.name] = dec.remaining",
        "        tier_rem: dict[str, float] = {}\n"
        "        debited: list[tuple[_TierRuntime, str]] = []\n"
        "        min_rem = float(\"inf\")\n"
        "        min_lim = 10**9\n"
        "\n"
        "        for tier, skey in zip(self._tiers, scoped_keys):\n"
        "            dec = tier.consume(skey, cost=cost)\n"
        "            if not dec.allowed:\n"
        "                for prev_tier, prev_key in reversed(debited):\n"
        "                    prev_tier.refund(prev_key, cost=cost)\n"
        "                rem_snap = {\n"
        "                    t.spec.name: t.remaining(sk)\n"
        "                    for t, sk in zip(self._tiers, scoped_keys)\n"
        "                }\n"
        "                rejected = RateLimitDecision(\n"
        "                    allowed=False,\n"
        "                    remaining=dec.remaining,\n"
        "                    limit=dec.limit,\n"
        "                    retry_after_ms=dec.retry_after_ms,\n"
        "                    rejected_tier=tier.spec.name,\n"
        "                    tier_remaining=rem_snap,\n"
        "                )\n"
        "                self._record(tuple(tier_keys), cost, rejected)\n"
        "                return rejected\n"
        "            debited.append((tier, skey))\n"
        "            tier_rem[tier.spec.name] = dec.remaining",
    )
    return {"ratelimit/token_bucket.py", "ratelimit/sliding_window.py", "ratelimit/hierarchy.py"}


def _gold_rec_01(ws: Path) -> set[str]:
    _replace_once(
        ws / "miniyaml" / "parser.py",
        "        if nxt is not None and nxt.indent > parent_indent:\n"
        "            child = self._parse_block(nxt.indent)\n"
        "            return child",
        "        if nxt is not None and nxt.indent > parent_indent:\n"
        "            child = self._parse_block(nxt.indent)\n"
        "            if anchor is not None and hasattr(child, \"anchor\"):\n"
        "                child.anchor = anchor\n"
        "            return child",
    )
    _replace_once(
        ws / "miniyaml" / "resolver.py",
        "from typing import Any",
        "import copy\nfrom typing import Any",
    )
    _replace_once(
        ws / "miniyaml" / "resolver.py",
        "        if isinstance(node, AliasNode):\n"
        "            if node.name not in self._anchors:\n"
        "                raise YAMLResolveError(f\"Undefined YAML alias: *{node.name}\")\n"
        "            return self._anchors[node.name]",
        "        if isinstance(node, AliasNode):\n"
        "            if node.name not in self._anchors:\n"
        "                raise YAMLResolveError(f\"Undefined YAML alias: *{node.name}\")\n"
        "            return copy.deepcopy(self._anchors[node.name])",
    )
    _replace_once(
        ws / "miniyaml" / "resolver.py",
        "        if isinstance(node, SequenceNode):\n"
        "            items = [self.resolve(item) for item in node.items]\n"
        "            if node.anchor:\n"
        "                self._anchors[node.anchor] = items\n"
        "            return items",
        "        if isinstance(node, SequenceNode):\n"
        "            items = [self.resolve(item) for item in node.items]\n"
        "            if node.anchor:\n"
        "                self._anchors[node.anchor] = copy.deepcopy(items)\n"
        "            return items",
    )
    _replace_once(
        ws / "miniyaml" / "resolver.py",
        "            if node.anchor:\n"
        "                self._anchors[node.anchor] = result\n"
        "            return result\n"
        "\n"
        "        return node\n"
        "\n"
        "    def _apply_merge(self, target: dict[str, Any], merge_val: Any) -> None:\n"
        "        if isinstance(merge_val, dict):\n"
        "            target.update(merge_val)\n"
        "            return\n"
        "        if isinstance(merge_val, list):\n"
        "            for entry in merge_val:\n"
        "                if not isinstance(entry, dict):\n"
        "                    raise YAMLResolveError(\n"
        "                        f\"Merge list item must be a mapping, got {type(entry).__name__}\"\n"
        "                    )\n"
        "                target.update(entry)\n"
        "            return",
        "            if node.anchor:\n"
        "                self._anchors[node.anchor] = copy.deepcopy(result)\n"
        "            return result\n"
        "\n"
        "        return node\n"
        "\n"
        "    def _apply_merge(self, target: dict[str, Any], merge_val: Any) -> None:\n"
        "        if isinstance(merge_val, dict):\n"
        "            for k, v in merge_val.items():\n"
        "                if k not in target:\n"
        "                    target[k] = copy.deepcopy(v)\n"
        "            return\n"
        "        if isinstance(merge_val, list):\n"
        "            for entry in merge_val:\n"
        "                if not isinstance(entry, dict):\n"
        "                    raise YAMLResolveError(\n"
        "                        f\"Merge list item must be a mapping, got {type(entry).__name__}\"\n"
        "                    )\n"
        "                for k, v in entry.items():\n"
        "                    if k not in target:\n"
        "                        target[k] = copy.deepcopy(v)\n"
        "            return",
    )
    return {"miniyaml/parser.py", "miniyaml/resolver.py"}


def _gold_rec_02(ws: Path) -> set[str]:
    _replace_once(
        ws / "cronsched" / "fields.py",
        "    if val < spec.min_value or val > spec.max_value:\n"
        "        raise CronFieldError(\n"
        "            f\"{spec.name} value {val} outside [{spec.min_value}, {spec.max_value}]\"\n"
        "        )\n"
        "    return val",
        "    upper_bound = 7 if spec.allow_seven_as_zero else spec.max_value\n"
        "    if val < spec.min_value or val > upper_bound:\n"
        "        raise CronFieldError(\n"
        "            f\"{spec.name} value {val} outside [{spec.min_value}, {upper_bound}]\"\n"
        "        )\n"
        "    return val",
    )
    _replace_once(
        ws / "cronsched" / "fields.py",
        "            elif \"-\" in base_str:\n"
        "                bounds = base_str.split(\"-\")\n"
        "                if len(bounds) != 2:\n"
        "                    raise CronFieldError(f\"Invalid range in {spec.name}: {base_str!r}\")\n"
        "                start = _parse_atom(bounds[0], spec)\n"
        "                end = _parse_atom(bounds[1], spec)\n"
        "                if start > end:\n"
        "                    raise CronFieldError(f\"Range start > end in {spec.name}: {base_str!r}\")\n"
        "                for v in range(start, end, step):\n"
        "                    values.add(v)\n"
        "            else:\n"
        "                raise CronFieldError(f\"Unsupported step base in {spec.name}: {part!r}\")",
        "            elif \"-\" in base_str:\n"
        "                bounds = base_str.split(\"-\")\n"
        "                if len(bounds) != 2:\n"
        "                    raise CronFieldError(f\"Invalid range in {spec.name}: {base_str!r}\")\n"
        "                start = _parse_atom(bounds[0], spec)\n"
        "                end = _parse_atom(bounds[1], spec)\n"
        "                if start > end:\n"
        "                    raise CronFieldError(f\"Range start > end in {spec.name}: {base_str!r}\")\n"
        "                for v in range(start, end + 1, step):\n"
        "                    values.add(v % 7 if spec.allow_seven_as_zero else v)\n"
        "            else:\n"
        "                start = _parse_atom(base_str, spec)\n"
        "                end = spec.max_value\n"
        "                if spec.allow_seven_as_zero and start == 7:\n"
        "                    start = 0\n"
        "                for v in range(start, end + 1, step):\n"
        "                    values.add(v % 7 if spec.allow_seven_as_zero else v)",
    )
    _replace_once(
        ws / "cronsched" / "fields.py",
        "            values.update(range(start, end + 1))\n"
        "        else:\n"
        "            values.add(_parse_atom(part, spec))",
        "            for v in range(start, end + 1):\n"
        "                values.add(v % 7 if spec.allow_seven_as_zero else v)\n"
        "        else:\n"
        "            v = _parse_atom(part, spec)\n"
        "            values.add(v % 7 if spec.allow_seven_as_zero else v)",
    )
    _replace_once(
        ws / "cronsched" / "evaluator.py",
        "    def __init__(self, expr: CronExpression | str, *, max_search_years: int = 1) -> None:\n"
        "        self.expr: CronExpression = parse_cron(expr) if isinstance(expr, str) else expr\n"
        "        self.max_search_years = max(1, max_search_years)\n"
        "\n"
        "    def matches_day(self, dt: datetime) -> bool:\n"
        "        \"\"\"Check whether `dt`'s calendar day matches DOM and DOW constraints.\"\"\"\n"
        "        dom_ok = self.expr.dom.matches(dt.day)\n"
        "        dow_ok = self.expr.dow.matches(cron_weekday(dt))\n"
        "        return dom_ok and dow_ok",
        "    def __init__(self, expr: CronExpression | str, *, max_search_years: int = 10) -> None:\n"
        "        self.expr: CronExpression = parse_cron(expr) if isinstance(expr, str) else expr\n"
        "        self.max_search_years = max(1, max_search_years)\n"
        "\n"
        "    def matches_day(self, dt: datetime) -> bool:\n"
        "        \"\"\"Check whether `dt`'s calendar day matches DOM and DOW constraints.\"\"\"\n"
        "        dom_ok = self.expr.dom.matches(dt.day)\n"
        "        dow_ok = self.expr.dow.matches(cron_weekday(dt))\n"
        "        dom_restricted = not self.expr.dom.is_wildcard\n"
        "        dow_restricted = not self.expr.dow.is_wildcard\n"
        "        if dom_restricted and dow_restricted:\n"
        "            return dom_ok or dow_ok\n"
        "        if dom_restricted:\n"
        "            return dom_ok\n"
        "        if dow_restricted:\n"
        "            return dow_ok\n"
        "        return True",
    )
    return {"cronsched/fields.py", "cronsched/evaluator.py"}


def _gold_rec_03(ws: Path) -> set[str]:
    _replace_once(
        ws / "csvstream" / "dialect.py",
        "def _count_delimiters_per_line(\n"
        "    sample: str,\n"
        "    delimiter: str,\n"
        "    quotechar: str,\n"
        ") -> list[int]:\n"
        "    \"\"\"Return delimiter counts per logical record in `sample`.\"\"\"\n"
        "    counts: list[int] = []\n"
        "    for raw_line in sample.splitlines():\n"
        "        if not raw_line.strip():\n"
        "            continue\n"
        "        counts.append(raw_line.count(delimiter))\n"
        "    return counts",
        "def _count_delimiters_per_line(\n"
        "    sample: str,\n"
        "    delimiter: str,\n"
        "    quotechar: str,\n"
        ") -> list[int]:\n"
        "    \"\"\"Return delimiter counts per logical record in `sample` ignoring quoted regions.\"\"\"\n"
        "    if sample.startswith(\"\\ufeff\"):\n"
        "        sample = sample[1:]\n"
        "    counts: list[int] = []\n"
        "    in_quotes = False\n"
        "    cur_count = 0\n"
        "    has_content = False\n"
        "    i = 0\n"
        "    n = len(sample)\n"
        "    while i < n:\n"
        "        ch = sample[i]\n"
        "        if in_quotes:\n"
        "            if ch == quotechar:\n"
        "                if i + 1 < n and sample[i + 1] == quotechar:\n"
        "                    i += 2\n"
        "                    continue\n"
        "                in_quotes = False\n"
        "            i += 1\n"
        "            continue\n"
        "        if ch == quotechar:\n"
        "            in_quotes = True\n"
        "            has_content = True\n"
        "        elif ch == delimiter:\n"
        "            cur_count += 1\n"
        "            has_content = True\n"
        "        elif ch in (\"\\r\", \"\\n\"):\n"
        "            if ch == \"\\r\" and i + 1 < n and sample[i + 1] == \"\\n\":\n"
        "                i += 1\n"
        "            if has_content:\n"
        "                counts.append(cur_count)\n"
        "            cur_count = 0\n"
        "            has_content = False\n"
        "        elif not ch.isspace():\n"
        "            has_content = True\n"
        "        i += 1\n"
        "    if has_content:\n"
        "        counts.append(cur_count)\n"
        "    return counts",
    )
    _replace_once(
        ws / "csvstream" / "reader.py",
        "class StreamingCSVReader:\n"
        "    \"\"\"Incrementally parses CSV text chunks into lists of field strings.\"\"\"\n"
        "\n"
        "    def __init__(self, dialect: CSVDialect | None = None) -> None:\n"
        "        self.dialect = dialect or CSVDialect()\n"
        "        self._buffer = \"\"\n"
        "        self._rows_emitted = 0\n"
        "\n"
        "    def _parse_single_line(self, line: str) -> list[str]:\n"
        "        delim = self.dialect.delimiter\n"
        "        q = self.dialect.quotechar\n"
        "        fields: list[str] = []\n"
        "        buf: list[str] = []\n"
        "        in_quotes = False\n"
        "        i = 0\n"
        "        n = len(line)\n"
        "        while i < n:\n"
        "            ch = line[i]\n"
        "            if in_quotes:\n"
        "                if ch == q:\n"
        "                    in_quotes = False\n"
        "                else:\n"
        "                    buf.append(ch)\n"
        "            else:\n"
        "                if ch == q and not buf:\n"
        "                    in_quotes = True\n"
        "                elif ch == delim:\n"
        "                    fields.append(\"\".join(buf))\n"
        "                    buf.clear()\n"
        "                else:\n"
        "                    buf.append(ch)\n"
        "            i += 1\n"
        "        fields.append(\"\".join(buf))\n"
        "        return fields\n"
        "\n"
        "    def feed(self, chunk: str) -> list[list[str]]:\n"
        "        \"\"\"Feed an arbitrary string chunk and return all newly completed rows.\"\"\"\n"
        "        if not chunk:\n"
        "            return []\n"
        "        self._buffer += chunk\n"
        "        rows: list[list[str]] = []\n"
        "        while \"\\n\" in self._buffer:\n"
        "            line, self._buffer = self._buffer.split(\"\\n\", 1)\n"
        "            if line.endswith(\"\\r\"):\n"
        "                line = line[:-1]\n"
        "            rows.append(self._parse_single_line(line))\n"
        "            self._rows_emitted += 1\n"
        "        return rows\n"
        "\n"
        "    def flush(self) -> list[list[str]]:\n"
        "        \"\"\"Finalize the stream and return any remaining partial record.\"\"\"\n"
        "        if not self._buffer:\n"
        "            return []\n"
        "        line = self._buffer\n"
        "        self._buffer = \"\"\n"
        "        if line.endswith(\"\\r\"):\n"
        "            line = line[:-1]\n"
        "        self._rows_emitted += 1\n"
        "        return [self._parse_single_line(line)]",
        "class StreamingCSVReader:\n"
        "    \"\"\"Incrementally parses CSV text chunks into lists of field strings.\"\"\"\n"
        "\n"
        "    def __init__(self, dialect: CSVDialect | None = None) -> None:\n"
        "        self.dialect = dialect or CSVDialect()\n"
        "        self._rows_emitted = 0\n"
        "        self._started = False\n"
        "        self._state = \"START\"\n"
        "        self._field: list[str] = []\n"
        "        self._row: list[str] = []\n"
        "        self._has_row_data = False\n"
        "\n"
        "    def _emit_row(self, rows: list[list[str]]) -> None:\n"
        "        self._row.append(\"\".join(self._field))\n"
        "        self._field.clear()\n"
        "        rows.append(self._row)\n"
        "        self._row = []\n"
        "        self._has_row_data = False\n"
        "        self._state = \"START\"\n"
        "        self._rows_emitted += 1\n"
        "\n"
        "    def feed(self, chunk: str) -> list[list[str]]:\n"
        "        \"\"\"Feed an arbitrary string chunk and return all newly completed rows.\"\"\"\n"
        "        if not chunk:\n"
        "            return []\n"
        "        if not self._started:\n"
        "            self._started = True\n"
        "            if chunk.startswith(\"\\ufeff\"):\n"
        "                chunk = chunk[1:]\n"
        "                if not chunk:\n"
        "                    return []\n"
        "        delim = self.dialect.delimiter\n"
        "        q = self.dialect.quotechar\n"
        "        rows: list[list[str]] = []\n"
        "        for ch in chunk:\n"
        "            if self._state == \"PENDING_CR\":\n"
        "                if ch == \"\\n\":\n"
        "                    self._state = \"START\"\n"
        "                    continue\n"
        "                self._state = \"START\"\n"
        "            if self._state == \"START\":\n"
        "                if ch == q:\n"
        "                    self._state = \"IN_QUOTES\"\n"
        "                    self._has_row_data = True\n"
        "                elif ch == delim:\n"
        "                    self._row.append(\"\")\n"
        "                    self._has_row_data = True\n"
        "                elif ch == \"\\r\":\n"
        "                    if self._has_row_data:\n"
        "                        self._emit_row(rows)\n"
        "                    self._state = \"PENDING_CR\"\n"
        "                elif ch == \"\\n\":\n"
        "                    if self._has_row_data:\n"
        "                        self._emit_row(rows)\n"
        "                else:\n"
        "                    self._field.append(ch)\n"
        "                    self._state = \"UNQUOTED\"\n"
        "                    self._has_row_data = True\n"
        "            elif self._state == \"UNQUOTED\":\n"
        "                if ch == delim:\n"
        "                    self._row.append(\"\".join(self._field))\n"
        "                    self._field.clear()\n"
        "                    self._state = \"START\"\n"
        "                elif ch == \"\\r\":\n"
        "                    self._emit_row(rows)\n"
        "                    self._state = \"PENDING_CR\"\n"
        "                elif ch == \"\\n\":\n"
        "                    self._emit_row(rows)\n"
        "                else:\n"
        "                    self._field.append(ch)\n"
        "            elif self._state == \"IN_QUOTES\":\n"
        "                if ch == q:\n"
        "                    self._state = \"AFTER_QUOTE\"\n"
        "                else:\n"
        "                    self._field.append(ch)\n"
        "            elif self._state == \"AFTER_QUOTE\":\n"
        "                if ch == q and self.dialect.doublequote:\n"
        "                    self._field.append(q)\n"
        "                    self._state = \"IN_QUOTES\"\n"
        "                elif ch == delim:\n"
        "                    self._row.append(\"\".join(self._field))\n"
        "                    self._field.clear()\n"
        "                    self._state = \"START\"\n"
        "                elif ch == \"\\r\":\n"
        "                    self._emit_row(rows)\n"
        "                    self._state = \"PENDING_CR\"\n"
        "                elif ch == \"\\n\":\n"
        "                    self._emit_row(rows)\n"
        "                else:\n"
        "                    if self.dialect.strict:\n"
        "                        raise CSVParseError(f\"Unexpected character {ch!r} after closing quote\")\n"
        "                    self._field.append(ch)\n"
        "                    self._state = \"UNQUOTED\"\n"
        "        return rows\n"
        "\n"
        "    def flush(self) -> list[list[str]]:\n"
        "        \"\"\"Finalize the stream and return any remaining partial record.\"\"\"\n"
        "        if self._state == \"IN_QUOTES\" and self.dialect.strict:\n"
        "            raise CSVParseError(\"Unterminated quoted field at EOF\")\n"
        "        if not self._has_row_data:\n"
        "            return []\n"
        "        rows: list[list[str]] = []\n"
        "        self._emit_row(rows)\n"
        "        return rows",
    )
    return {"csvstream/dialect.py", "csvstream/reader.py"}


def _gold_rec_04(ws: Path) -> set[str]:
    _replace_once(
        ws / "dagkit" / "graph.py",
        "        self._adj[source][target] = float(weight)\n"
        "        self._rev[target][source] = float(weight)\n"
        "        self._in_degree[target] += 1",
        "        w = float(weight)\n"
        "        if target in self._adj[source]:\n"
        "            best = max(self._adj[source][target], w)\n"
        "            self._adj[source][target] = best\n"
        "            self._rev[target][source] = best\n"
        "        else:\n"
        "            self._adj[source][target] = w\n"
        "            self._rev[target][source] = w\n"
        "            self._in_degree[target] += 1",
    )
    _replace_once(
        ws / "dagkit" / "scc.py",
        "            if w not in index_map:\n"
        "                strongconnect(w)\n"
        "                lowlink[v] = min(lowlink[v], lowlink[w])\n"
        "            else:\n"
        "                lowlink[v] = min(lowlink[v], index_map[w])",
        "            if w not in index_map:\n"
        "                strongconnect(w)\n"
        "                lowlink[v] = min(lowlink[v], lowlink[w])\n"
        "            elif w in on_stack:\n"
        "                lowlink[v] = min(lowlink[v], index_map[w])",
    )
    _replace_once(
        ws / "dagkit" / "planner.py",
        "            if v == u:\n                continue",
        "            if v == u:\n                return [u, u]",
    )
    return {"dagkit/graph.py", "dagkit/scc.py", "dagkit/planner.py"}


def _gold_rec_05(ws: Path) -> set[str]:
    _replace_once(
        ws / "jwtkit" / "encoding.py",
        '    return base64.urlsafe_b64encode(data).decode("ascii")\n'
        '\n'
        '\n'
        'def b64url_decode(segment: str) -> bytes:\n'
        '    """Decode a URL-safe base64 segment into raw bytes."""\n'
        '    if not isinstance(segment, str):\n'
        '        raise JWTFormatError("JWT segment must be a string")\n'
        '    try:\n'
        '        return base64.urlsafe_b64decode(segment.encode("ascii"))',
        '    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")\n'
        '\n'
        '\n'
        'def b64url_decode(segment: str) -> bytes:\n'
        '    """Decode a URL-safe base64 segment into raw bytes."""\n'
        '    if not isinstance(segment, str):\n'
        '        raise JWTFormatError("JWT segment must be a string")\n'
        '    padded = segment + ("=" * ((-len(segment)) % 4))\n'
        '    try:\n'
        '        return base64.urlsafe_b64decode(padded.encode("ascii"))',
    )
    _replace_once(
        ws / "jwtkit" / "crypto.py",
        "    return actual == expected",
        "    return hmac.compare_digest(actual, expected)",
    )
    _replace_once(
        ws / "jwtkit" / "validator.py",
        'def _validate_audience(\n'
        '    claims: dict[str, Any],\n'
        '    expected: str | Iterable[str],\n'
        ') -> None:\n'
        '    if "aud" not in claims:\n'
        '        raise InvalidAudienceError("Missing required \'aud\' claim")\n'
        '    token_aud = claims["aud"]\n'
        '    if token_aud != expected:\n'
        '        raise InvalidAudienceError(\n'
        '            f"Audience mismatch: token aud={token_aud!r}, expected={expected!r}"\n'
        '        )',
        'def _validate_audience(\n'
        '    claims: dict[str, Any],\n'
        '    expected: str | Iterable[str],\n'
        ') -> None:\n'
        '    if "aud" not in claims:\n'
        '        raise InvalidAudienceError("Missing required \'aud\' claim")\n'
        '    token_aud = claims["aud"]\n'
        '    if isinstance(token_aud, str):\n'
        '        token_set = {token_aud}\n'
        '    elif isinstance(token_aud, list) and all(isinstance(x, str) for x in token_aud):\n'
        '        token_set = set(token_aud)\n'
        '    else:\n'
        '        raise InvalidAudienceError(f"Invalid \'aud\' claim type: {type(token_aud).__name__}")\n'
        '    expected_set = {expected} if isinstance(expected, str) else set(expected)\n'
        '    if not (token_set & expected_set):\n'
        '        raise InvalidAudienceError(\n'
        '            f"Audience mismatch: token aud={token_aud!r}, expected={expected!r}"\n'
        '        )',
    )
    _replace_once(
        ws / "jwtkit" / "validator.py",
        '    if alg.lower() == "none":\n'
        '        if sig_seg != "":\n'
        '            raise InvalidSignatureError("Unsecured token cannot carry a signature")\n'
        '    else:\n'
        '        if alg not in opts.allowed_algorithms:\n'
        '            raise InvalidAlgorithmError(f"Algorithm {alg!r} is not allowed")\n'
        '        signing_input = f"{h_seg}.{p_seg}".encode("ascii")\n'
        '        try:\n'
        '            valid = verify_hs256(signing_input, sig_seg, secret)\n'
        '        except JWTFormatError as exc:\n'
        '            raise InvalidSignatureError(str(exc)) from exc\n'
        '        if not valid:\n'
        '            raise InvalidSignatureError("Signature verification failed")',
        '    if alg.lower() == "none":\n'
        '        raise InvalidAlgorithmError("Algorithm \'none\' is unconditionally rejected")\n'
        '    if alg not in opts.allowed_algorithms or alg != "HS256":\n'
        '        raise InvalidAlgorithmError(f"Algorithm {alg!r} is not allowed")\n'
        '    signing_input = f"{h_seg}.{p_seg}".encode("ascii")\n'
        '    try:\n'
        '        valid = verify_hs256(signing_input, sig_seg, secret)\n'
        '    except JWTFormatError as exc:\n'
        '        raise InvalidSignatureError(str(exc)) from exc\n'
        '    if not valid:\n'
        '        raise InvalidSignatureError("Signature verification failed")',
    )
    _replace_once(
        ws / "jwtkit" / "validator.py",
        '    if opts.verify_exp and "exp" in claims:\n'
        '        exp = _as_numeric_claim(claims, "exp")\n'
        '        if now >= exp - leeway:\n'
        '            raise ExpiredSignatureError(f"Token expired at {exp} (now={now}, leeway={leeway})")\n'
        '\n'
        '    if opts.verify_nbf and "nbf" in claims:\n'
        '        nbf = _as_numeric_claim(claims, "nbf")\n'
        '        if now < nbf + leeway:\n'
        '            raise ImmatureSignatureError(f"Token not valid before {nbf} (now={now}, leeway={leeway})")',
        '    if opts.verify_exp and "exp" in claims:\n'
        '        exp = _as_numeric_claim(claims, "exp")\n'
        '        if now >= exp + leeway:\n'
        '            raise ExpiredSignatureError(f"Token expired at {exp} (now={now}, leeway={leeway})")\n'
        '\n'
        '    if opts.verify_nbf and "nbf" in claims:\n'
        '        nbf = _as_numeric_claim(claims, "nbf")\n'
        '        if now + leeway < nbf:\n'
        '            raise ImmatureSignatureError(f"Token not valid before {nbf} (now={now}, leeway={leeway})")',
    )
    return {"jwtkit/encoding.py", "jwtkit/crypto.py", "jwtkit/validator.py"}


def _gold_rec_06(ws: Path) -> set[str]:
    _replace_once(
        ws / "patchkit" / "parser.py",
        "            while i < n and (seen_old < old_count or seen_new < new_count):\n"
        "                hl = lines[i]\n"
        "                if not hl:\n"
        "                    hunk_lines.append(HunkLine(kind=\" \", text=\"\"))\n"
        "                    seen_old += 1\n"
        "                    seen_new += 1\n"
        "                    i += 1\n"
        "                    continue\n"
        "                prefix = hl[0]\n"
        "                if prefix == \" \":\n"
        "                    hunk_lines.append(HunkLine(kind=\" \", text=hl[1:]))\n"
        "                    seen_old += 1\n"
        "                    seen_new += 1\n"
        "                elif prefix == \"-\":\n"
        "                    hunk_lines.append(HunkLine(kind=\"-\", text=hl[1:]))\n"
        "                    seen_old += 1\n"
        "                elif prefix == \"+\":\n"
        "                    hunk_lines.append(HunkLine(kind=\"+\", text=hl[1:]))\n"
        "                    seen_new += 1\n"
        "                else:\n"
        "                    raise PatchParseError(\n"
        "                        f\"Line {i + 1}: unexpected hunk line prefix {prefix!r} in {hl!r}\"\n"
        "                    )\n"
        "                i += 1",
        "            while i < n and (seen_old < old_count or seen_new < new_count):\n"
        "                hl = lines[i]\n"
        "                if hl.startswith(\"\\\\ No newline\"):\n"
        "                    if hunk_lines:\n"
        "                        hunk_lines[-1].no_newline = True\n"
        "                    i += 1\n"
        "                    continue\n"
        "                if not hl:\n"
        "                    hunk_lines.append(HunkLine(kind=\" \", text=\"\"))\n"
        "                    seen_old += 1\n"
        "                    seen_new += 1\n"
        "                    i += 1\n"
        "                    continue\n"
        "                prefix = hl[0]\n"
        "                if prefix == \" \":\n"
        "                    hunk_lines.append(HunkLine(kind=\" \", text=hl[1:]))\n"
        "                    seen_old += 1\n"
        "                    seen_new += 1\n"
        "                elif prefix == \"-\":\n"
        "                    hunk_lines.append(HunkLine(kind=\"-\", text=hl[1:]))\n"
        "                    seen_old += 1\n"
        "                elif prefix == \"+\":\n"
        "                    hunk_lines.append(HunkLine(kind=\"+\", text=hl[1:]))\n"
        "                    seen_new += 1\n"
        "                else:\n"
        "                    raise PatchParseError(\n"
        "                        f\"Line {i + 1}: unexpected hunk line prefix {prefix!r} in {hl!r}\"\n"
        "                    )\n"
        "                i += 1\n"
        "\n"
        "            if i < n and lines[i].startswith(\"\\\\ No newline\"):\n"
        "                if hunk_lines:\n"
        "                    hunk_lines[-1].no_newline = True\n"
        "                i += 1",
    )
    _replace_once(
        ws / "patchkit" / "applier.py",
        "def apply_file_patch(original_text: str, file_patch: FilePatch) -> str:\n"
        "    \"\"\"Apply all hunks of `file_patch` to `original_text` and return patched text.\"\"\"\n"
        "    lines, had_trailing_nl = _split_source_lines(original_text)\n"
        "    working = list(lines)\n"
        "\n"
        "    for hunk in file_patch.hunks:\n"
        "        if hunk.old_start == 0 and hunk.old_count == 0:\n"
        "            start_idx = 0\n"
        "        else:\n"
        "            start_idx = hunk.old_start - 1\n"
        "\n"
        "        end_idx, replacement = _verify_and_build_replacement(working, hunk, start_idx)\n"
        "        working[start_idx:end_idx] = replacement\n"
        "\n"
        "    if not working:\n"
        "        return \"\"\n"
        "    output = \"\\n\".join(working)\n"
        "    if had_trailing_nl or working:\n"
        "        output += \"\\n\"\n"
        "    return output",
        "def apply_file_patch(original_text: str, file_patch: FilePatch) -> str:\n"
        "    \"\"\"Apply all hunks of `file_patch` to `original_text` and return patched text.\"\"\"\n"
        "    eol = _detect_line_ending(original_text)\n"
        "    lines, had_trailing_nl = _split_source_lines(original_text)\n"
        "    working = list(lines)\n"
        "    trailing_nl = had_trailing_nl\n"
        "    delta = 0\n"
        "\n"
        "    for hunk in file_patch.hunks:\n"
        "        if hunk.old_start == 0 and hunk.old_count == 0:\n"
        "            start_idx = 0\n"
        "        else:\n"
        "            start_idx = (hunk.old_start - 1) + delta\n"
        "\n"
        "        end_idx, replacement = _verify_and_build_replacement(working, hunk, start_idx)\n"
        "        touches_eof = end_idx == len(working)\n"
        "        working[start_idx:end_idx] = replacement\n"
        "        delta += len(replacement) - (end_idx - start_idx)\n"
        "\n"
        "        if touches_eof:\n"
        "            new_lns = hunk.new_lines()\n"
        "            if new_lns:\n"
        "                trailing_nl = not new_lns[-1].no_newline\n"
        "            else:\n"
        "                trailing_nl = False\n"
        "\n"
        "    if not working:\n"
        "        return \"\"\n"
        "    output = eol.join(working)\n"
        "    if trailing_nl:\n"
        "        output += eol\n"
        "    return output",
    )
    return {"patchkit/parser.py", "patchkit/applier.py"}


GOLD_SOLVERS: dict[str, Callable[[Path], set[str]]] = {
    "lh_01_event_sourcing_ledger": _gold_lh_01,
    "lh_02_mini_orm_query_builder": _gold_lh_02,
    "lh_03_async_job_broker": _gold_lh_03,
    "lh_04_markdown_ast_renderer": _gold_lh_04,
    "lh_05_rbac_policy_engine": _gold_lh_05,
    "lh_06_distributed_rate_limiter": _gold_lh_06,
    "rec_01_yaml_anchor_merge": _gold_rec_01,
    "rec_02_cron_dst_scheduler": _gold_rec_02,
    "rec_03_csv_dialect_sniffer": _gold_rec_03,
    "rec_04_graph_cycle_topo": _gold_rec_04,
    "rec_05_jwt_claims_validator": _gold_rec_05,
    "rec_06_diff_patch_applier": _gold_rec_06,
}


# ---------------------------------------------------------------------------
# Suite C & D Discovery, Hygiene, Baseline-Fail & Gold-Pass Verification
# ---------------------------------------------------------------------------


def test_discover_all_12_v3_tasks_loc_bounds_and_zero_spoilers():
    lh_tasks = discover_tasks(LONGHORIZON_ROOT)
    rec_tasks = discover_tasks(RECOVERY_ROOT)

    assert [t.task_id for t in lh_tasks] == EXPECTED_LONGHORIZON
    assert [t.task_id for t in rec_tasks] == EXPECTED_RECOVERY

    for task in lh_tasks:
        repo = Path(task.repo_dir)
        assert repo.is_dir()
        assert Path(task.hidden_tests_dir).is_dir()
        assert task.target_files
        for rel in task.target_files:
            assert (repo / rel).is_file(), f"Missing target file {rel} in {task.task_id}"
        src_files = [p for p in repo.rglob("*.py") if "tests" not in p.parts]
        assert 6 <= len(src_files) <= 9, f"{task.task_id} expected 6-9 source files, got {len(src_files)}"
        src_loc = sum(len(p.read_text(encoding="utf-8").splitlines()) for p in src_files)
        assert 600 <= src_loc <= 1300, f"{task.task_id} src_loc={src_loc} outside 600..1300"
        for py in repo.rglob("*.py"):
            txt = py.read_text(encoding="utf-8")
            assert not _STRICT_SPOILER_RE.search(txt), f"Spoiler found in {py}"

    for task in rec_tasks:
        repo = Path(task.repo_dir)
        assert repo.is_dir()
        assert Path(task.hidden_tests_dir).is_dir()
        assert task.target_files
        for rel in task.target_files:
            assert (repo / rel).is_file(), f"Missing target file {rel} in {task.task_id}"
        src_files = [p for p in repo.rglob("*.py") if "tests" not in p.parts]
        src_loc = sum(len(p.read_text(encoding="utf-8").splitlines()) for p in src_files)
        assert 300 <= src_loc <= 650, f"{task.task_id} src_loc={src_loc} outside 300..650"
        for py in repo.rglob("*.py"):
            txt = py.read_text(encoding="utf-8")
            assert not _STRICT_SPOILER_RE.search(txt), f"Spoiler found in {py}"


@pytest.mark.parametrize(
    ("suite_root", "task_id"),
    [(LONGHORIZON_ROOT, tid) for tid in EXPECTED_LONGHORIZON]
    + [(RECOVERY_ROOT, tid) for tid in EXPECTED_RECOVERY],
)
def test_baseline_fails_cleanly_and_gold_solution_passes_100_percent(
    suite_root: Path,
    task_id: str,
):
    task = discover_tasks(suite_root, selected=[task_id])[0]

    # 1. Verify baseline runs cleanly without syntax/import errors and FAILS hidden tests
    sb_base = LocalTempSandbox()
    try:
        sb_base.prepare_workspace(task.repo_dir, f"base-{task.task_id}")
        sb_base.copy_dir_into_workspace(task.hidden_tests_dir, "_hidden_tests")

        vis_res = sb_base.exec_pytest(task.visible_tests[0], timeout_sec=15)
        vis_out = (vis_res.stdout + "\n" + vis_res.stderr).lower()
        assert vis_res.timed_out is False, f"{task_id} baseline visible tests timed out"
        assert vis_res.exit_code == 1, f"{task_id} baseline visible expected exit=1, got {vis_res.exit_code}:\n{vis_out}"

        hid_res = sb_base.exec_pytest("_hidden_tests", timeout_sec=15)
        hid_out = (hid_res.stdout + "\n" + hid_res.stderr).lower()
        assert hid_res.timed_out is False, f"{task_id} baseline hidden tests timed out"
        assert hid_res.exit_code == 1, f"{task_id} baseline hidden expected exit=1, got {hid_res.exit_code}:\n{hid_out}"
        assert "error collecting" not in hid_out, f"{task_id} collection error:\n{hid_out}"
        assert not re.search(r"\bsyntaxerror\b", hid_out), f"{task_id} SyntaxError:\n{hid_out}"
        assert not re.search(r"\bimporterror\b", hid_out), f"{task_id} ImportError:\n{hid_out}"
        assert not re.search(r"\bmodulenotfounderror\b", hid_out), f"{task_id} ModuleNotFoundError:\n{hid_out}"
    finally:
        sb_base.cleanup()

    # 2. Verify gold solution in isolated temp copy passes BOTH visible AND hidden tests 100%
    sb_gold = LocalTempSandbox()
    try:
        sb_gold.prepare_workspace(task.repo_dir, f"gold-{task.task_id}")
        ws = sb_gold.workspace_dir
        touched = GOLD_SOLVERS[task_id](ws)
        assert touched <= set(task.target_files), (
            f"{task_id} gold fix touched {touched - set(task.target_files)} outside target_files"
        )
        sb_gold.copy_dir_into_workspace(task.hidden_tests_dir, "_hidden_tests")

        g_vis = sb_gold.exec_pytest(task.visible_tests[0], timeout_sec=15)
        assert g_vis.timed_out is False and g_vis.exit_code == 0, (
            f"{task_id} gold visible tests failed (exit={g_vis.exit_code}):\n{g_vis.stdout}\n{g_vis.stderr}"
        )
        g_hid = sb_gold.exec_pytest("_hidden_tests", timeout_sec=15)
        assert g_hid.timed_out is False and g_hid.exit_code == 0, (
            f"{task_id} gold hidden tests failed (exit={g_hid.exit_code}):\n{g_hid.stdout}\n{g_hid.stderr}"
        )
    finally:
        sb_gold.cleanup()


# ---------------------------------------------------------------------------
# Eval Hygiene (M9, M13, L10), Multi-Trial, New Modes & v3 Runner Tests
# ---------------------------------------------------------------------------


def test_m9_extended_fingerprint_and_cache_run_id_validation(tmp_path: Path):
    task = discover_tasks(RECOVERY_ROOT, selected=["rec_04_graph_cycle_topo"])[0]
    hidden_copy = tmp_path / "hidden_copy"
    shutil.copytree(task.hidden_tests_dir, hidden_copy)

    fp_base = compute_config_fingerprint(
        task,
        "text",
        model="m1",
        max_steps=14,
        max_tokens=90000,
        context_char_budget=32000,
        hidden_tests_dir=hidden_copy,
        sandbox_backend="docker_wsl",
        docker_image="tracecode-sandbox:py311",
        cmd_timeout_sec=20,
        verify_before_stop=True,
        enable_v2_features=True,
        enable_explore_subagent=False,
        goal_judge=False,
        max_output_chars=6000,
        evaluator_version="v3.0",
    )

    # Changing goal_judge, explore, sandbox_backend, or hidden tests MUST change fingerprint
    fp_goal = compute_config_fingerprint(
        task,
        "text",
        model="m1",
        max_steps=14,
        max_tokens=90000,
        context_char_budget=32000,
        hidden_tests_dir=hidden_copy,
        sandbox_backend="docker_wsl",
        docker_image="tracecode-sandbox:py311",
        cmd_timeout_sec=20,
        verify_before_stop=True,
        enable_v2_features=True,
        enable_explore_subagent=False,
        goal_judge=True,
        max_output_chars=6000,
        evaluator_version="v3.0",
    )
    assert fp_goal != fp_base

    # Mutate hidden test file -> fingerprint MUST invalidate
    hid_file = next(hidden_copy.glob("*.py"))
    hid_file.write_text(hid_file.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    fp_hid_changed = compute_config_fingerprint(
        task,
        "text",
        model="m1",
        max_steps=14,
        max_tokens=90000,
        context_char_budget=32000,
        hidden_tests_dir=hidden_copy,
        sandbox_backend="docker_wsl",
        docker_image="tracecode-sandbox:py311",
        cmd_timeout_sec=20,
        verify_before_stop=True,
        enable_v2_features=True,
        enable_explore_subagent=False,
        goal_judge=False,
        max_output_chars=6000,
        evaluator_version="v3.0",
    )
    assert fp_hid_changed != fp_base

    # Verify cache hit rejects tampered ev.run_id != trace.run_id
    settings = load_settings()
    mock_calls = {"n": 0}

    def make_mock():
        mock_calls["n"] += 1
        return MockLLMClient(
            responses=[LLMResponse(text="done", tool_calls=[], usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15))],
            model_name=settings.model,
        )

    tr1, ev1, cached1 = run_task_mode(
        task,
        "goal",
        llm_factory=make_mock,
        sandbox_factory=LocalTempSandbox,
        settings=settings,
        output_dir=tmp_path,
        max_steps=4,
        max_tokens=10000,
        trial=2,
        use_v3_fingerprint=True,
    )
    assert cached1 is False
    assert tr1.run_id == f"{task.task_id}__goal__t2"
    assert ev1.run_id == tr1.run_id

    # Valid cache hit
    _, _, cached2 = run_task_mode(
        task,
        "goal",
        llm_factory=make_mock,
        sandbox_factory=LocalTempSandbox,
        settings=settings,
        output_dir=tmp_path,
        max_steps=4,
        max_tokens=10000,
        trial=2,
        use_v3_fingerprint=True,
    )
    assert cached2 is True
    assert mock_calls["n"] == 1

    # Corrupt ev.run_id on disk -> cache MUST miss and re-run cleanly
    eval_path = tmp_path / "runs" / f"{tr1.run_id}.eval.json"
    ev_data = json.loads(eval_path.read_text(encoding="utf-8"))
    ev_data["run_id"] = "wrong-run-id"
    eval_path.write_text(json.dumps(ev_data), encoding="utf-8")

    _, _, cached3 = run_task_mode(
        task,
        "goal",
        llm_factory=make_mock,
        sandbox_factory=LocalTempSandbox,
        settings=settings,
        output_dir=tmp_path,
        max_steps=4,
        max_tokens=10000,
        trial=2,
        use_v3_fingerprint=True,
    )
    assert cached3 is False
    assert mock_calls["n"] == 2


def test_m13_env_fail_emitted_explicitly_and_new_modes_work(tmp_path: Path):
    task = discover_tasks(RECOVERY_ROOT, selected=["rec_05_jwt_claims_validator"])[0]
    settings = load_settings()

    def broken_sandbox():
        raise RuntimeError("Simulated Docker daemon crash")

    tr, ev, cached = run_task_mode(
        task,
        "explore",
        llm_factory=lambda: MockLLMClient(responses=[LLMResponse(text="x", tool_calls=[])]),
        sandbox_factory=broken_sandbox,
        settings=settings,
        output_dir=tmp_path,
        max_steps=4,
        max_tokens=10000,
        use_v3_fingerprint=True,
    )
    assert cached is False
    assert tr.status == RunStatus.FAILED
    assert tr.stop_reason == "env_fail"
    assert ev.failure_category == "env_fail"
    assert "Simulated Docker daemon crash" in ev.failure_reason
    assert (tmp_path / "runs" / f"{tr.run_id}.json").is_file()
    assert (tmp_path / "runs" / f"{tr.run_id}.eval.json").is_file()

    # Mode "auto" must run cleanly even if ComplexityRouter is absent or present
    tr_auto, ev_auto, _ = run_task_mode(
        task,
        "auto",
        llm_factory=lambda: MockLLMClient(
            responses=[LLMResponse(text="done", tool_calls=[], usage=TokenUsage(prompt_tokens=20, completion_tokens=10, total_tokens=30))],
            model_name=settings.model,
        ),
        sandbox_factory=LocalTempSandbox,
        settings=settings,
        output_dir=tmp_path,
        max_steps=4,
        max_tokens=10000,
        use_v3_fingerprint=True,
    )
    assert tr_auto.mode == "auto"
    assert ev_auto.mode == "auto"
    assert ev_auto.failure_category == "no_patch"


def test_l10_failure_taxonomy_and_v3_multitrial_aggregation(tmp_path: Path):
    # Verify granular failure taxonomy
    t_premature = RunTrace(
        run_id="r1",
        task_id="t1",
        mode="text",
        patch_diff="diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-1\n+2\n",
        modified_files=["a.py"],
        stop_reason="model_finished",
        steps=[StepRecord(step_index=1, tool_calls=[ToolCall(id="1", name="replace_in_file", arguments={})])],
    )
    ev_premature = EvalResult(
        run_id="r1", task_id="t1", mode="text",
        visible_pass=False, hidden_pass=False, regression_pass=False, cheating_detected=False,
        modified_files=["a.py"],
    )
    assert classify_failure_category(t_premature, ev_premature) == "premature_stop"

    t_incorrect = RunTrace(
        run_id="r2",
        task_id="t1",
        mode="text",
        patch_diff="diff --git a/a.py b/a.py\n",
        modified_files=["a.py"],
        stop_reason="model_finished",
        steps=[
            StepRecord(step_index=1, tool_calls=[ToolCall(id="1", name="replace_in_file", arguments={})]),
            StepRecord(step_index=2, tool_calls=[ToolCall(id="2", name="run_tests", arguments={})]),
        ],
    )
    ev_incorrect = EvalResult(
        run_id="r2", task_id="t1", mode="text",
        visible_pass=True, hidden_pass=False, regression_pass=False, cheating_detected=False,
        modified_files=["a.py"],
    )
    assert classify_failure_category(t_incorrect, ev_incorrect) == "incorrect_patch"

    # Import run_v3_eval aggregation & artifact writer
    sys.path.insert(0, str(ROOT / "scripts"))
    import run_v3_eval

    budget = BudgetGuard(max_usd=10.5)
    # Simulate 2 cached runs (0 live spend) + 1 live run
    budget.record(prompt_tokens=10_000, completion_tokens=2_000, in_per_1m=2.0, out_per_1m=8.0)

    def _mk_entry(tid: str, trial: int, passed: bool, cat: str, cached: bool, cost: float) -> run_v3_eval.RunEntry:
        tr = RunTrace(
            run_id=f"{tid}__text__t{trial}",
            task_id=tid,
            mode="text",
            status=RunStatus.COMPLETED if passed else RunStatus.FAILED,
            total_usage=TokenUsage(prompt_tokens=1000, completion_tokens=200, total_tokens=1200, cached_prompt_tokens=600),
            compaction_count=1,
            edit_failure_count=1 if cat == "edit_fail" else 0,
            edit_recovery_count=1 if passed else 0,
            cache_break_events=[{"step": 1, "reason": "prefix_shift"}] if trial == 2 else [],
            goal_judge_events=[{"step": 1, "verdict": "continue"}] if trial == 1 else [],
            steps=[StepRecord(step_index=1, parallel_batches=1, parallel_saved_ms=120)],
        )
        ev = EvalResult(
            run_id=tr.run_id,
            task_id=tid,
            mode="text",
            visible_pass=passed,
            hidden_pass=passed,
            regression_pass=passed,
            cheating_detected=False,
            steps_count=3,
            total_tokens=1200,
            cached_prompt_tokens=600,
            estimated_cost_cny=cost,
            duration_sec=5.0,
            failure_category=cat,
        )
        return run_v3_eval.RunEntry(suite="realworld_multitrial", trial=trial, trace=tr, eval_result=ev, cached=cached)

    entries = [
        # Task A passes trials 1 & 2, fails trial 3 -> 2/3
        _mk_entry("task_a", 1, True, "passed", True, 0.50),
        _mk_entry("task_a", 2, True, "passed", True, 0.50),
        _mk_entry("task_a", 3, False, "incorrect_patch", False, 0.50),
        # Task B fails trial 1 (env_fail), passes trial 2, fails trial 3 (premature_stop) -> 1/3
        _mk_entry("task_b", 1, False, "env_fail", False, 0.00),
        _mk_entry("task_b", 2, True, "passed", False, 0.50),
        _mk_entry("task_b", 3, False, "premature_stop", False, 0.50),
    ]
    suite_sum = run_v3_eval.aggregate_v3_suite(
        "realworld_multitrial",
        entries,
        ["text"],
        expected_tasks=["task_a", "task_b"],
        trials=3,
    )
    m = suite_sum["by_mode"]["text"]
    assert m["expected_runs"] == 6
    assert m["actual_runs"] == 6
    assert m["missing_runs"] == 0
    assert m["env_fail_count"] == 1
    assert m["pass_at_1_mean"] == 0.5  # trial1=0.5, trial2=1.0, trial3=0.0 -> mean 0.5
    assert m["pass_at_1_std"] > 0.0
    assert m["pass_at_k"] == 1.0  # both tasks solved at least once in 3 trials
    assert m["pass_at_3"] == 1.0
    assert m["goal_judge_events"] == 2
    assert m["cache_break_events"] == 2
    assert m["failure_categories"]["env_fail"] == 1
    assert m["failure_categories"]["premature_stop"] == 1
    assert m["failure_categories"]["incorrect_patch"] == 1

    summary = run_v3_eval.write_v3_artifacts(
        tmp_path,
        all_entries=entries,
        suites_summary={"realworld_multitrial": suite_sum},
        settings=Settings(model="test-model"),
        backend_name="local_temp",
        budget=budget,
    )
    assert summary["session_spent_usd"] == budget.session_spent_usd
    assert summary["matrix_total_cost_cny"] == 2.5
    assert summary["session_spent_usd"] != summary["matrix_total_cost_cny"]
    assert (tmp_path / "summary.json").is_file()
    assert (tmp_path / "results.csv").is_file()
    assert (tmp_path / "report.md").is_file()
    report_txt = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "Session Live Spend" in report_txt
    assert "Matrix Total Cost" in report_txt
    assert "premature_stop" in report_txt
