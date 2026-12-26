"""RFC-4180 compliant CSV serializer with quoting strategies and dict helpers."""

from __future__ import annotations

from enum import Enum
from typing import Mapping, Sequence

from csvstream.dialect import CSVDialect


class QuoteMode(str, Enum):
    MINIMAL = "minimal"
    ALL = "all"
    NONNUMERIC = "nonnumeric"


def _format_field(value: object, dialect: CSVDialect, quote_mode: QuoteMode) -> str:
    q = dialect.quotechar
    text = "" if value is None else str(value)
    if quote_mode == QuoteMode.ALL:
        escaped = text.replace(q, q + q)
        return f"{q}{escaped}{q}"
    if quote_mode == QuoteMode.NONNUMERIC and not isinstance(value, (int, float)):
        escaped = text.replace(q, q + q)
        return f"{q}{escaped}{q}"

    needs_quotes = (
        dialect.delimiter in text
        or q in text
        or "\n" in text
        or "\r" in text
    )
    if not needs_quotes:
        return text
    escaped = text.replace(q, q + q)
    return f"{q}{escaped}{q}"


def format_csv(
    rows: Sequence[Sequence[object]],
    *,
    dialect: CSVDialect | None = None,
    include_bom: bool = False,
    quote_mode: QuoteMode = QuoteMode.MINIMAL,
) -> str:
    """Serialize a sequence of rows into an RFC-4180 CSV string."""
    d = dialect or CSVDialect()
    lines = [
        d.delimiter.join(_format_field(cell, d, quote_mode) for cell in row)
        for row in rows
    ]
    body = d.lineterminator.join(lines)
    if lines:
        body += d.lineterminator
    return ("\ufeff" + body) if include_bom else body


def format_csv_dicts(
    records: Sequence[Mapping[str, object]],
    fieldnames: Sequence[str],
    *,
    dialect: CSVDialect | None = None,
    include_bom: bool = False,
    quote_mode: QuoteMode = QuoteMode.MINIMAL,
    restval: str = "",
) -> str:
    """Serialize mapping records into RFC-4180 CSV using explicit `fieldnames`."""
    rows: list[list[object]] = [list(fieldnames)]
    for rec in records:
        rows.append([rec.get(name, restval) for name in fieldnames])
    return format_csv(
        rows,
        dialect=dialect,
        include_bom=include_bom,
        quote_mode=quote_mode,
    )


def summarize_columns(rows: Sequence[Sequence[str]]) -> dict[str, dict[str, int]]:
    """Compute column fill and empty-cell statistics for a headered CSV table."""
    if not rows:
        return {}
    headers = list(rows[0])
    stats: dict[str, dict[str, int]] = {
        h: {"non_empty": 0, "empty": 0, "max_len": 0} for h in headers
    }
    for row in rows[1:]:
        for idx, h in enumerate(headers):
            val = row[idx] if idx < len(row) else ""
            if val:
                stats[h]["non_empty"] += 1
                if len(val) > stats[h]["max_len"]:
                    stats[h]["max_len"] = len(val)
            else:
                stats[h]["empty"] += 1
    return stats
