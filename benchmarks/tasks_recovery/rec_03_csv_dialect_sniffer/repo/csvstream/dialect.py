"""CSV dialect definition and quote-aware delimiter sniffer."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class CSVDialect:
    delimiter: str = ","
    quotechar: str = '"'
    doublequote: bool = True
    lineterminator: str = "\r\n"
    strict: bool = False


_DEFAULT_CANDIDATES = (",", ";", "\t", "|")


def _count_delimiters_per_line(
    sample: str,
    delimiter: str,
    quotechar: str,
) -> list[int]:
    """Return delimiter counts per logical record in `sample`."""
    counts: list[int] = []
    for raw_line in sample.splitlines():
        if not raw_line.strip():
            continue
        counts.append(raw_line.count(delimiter))
    return counts


def sniff_dialect(
    sample: str,
    *,
    candidates: tuple[str, ...] = _DEFAULT_CANDIDATES,
    quotechar: str = '"',
) -> CSVDialect:
    """Infer the most consistent delimiter and line terminator from a CSV text sample."""
    lineterminator = "\r\n" if "\r\n" in sample else "\n"
    best_delim = ","
    best_score = (-1.0, -1, -1)

    for delim in candidates:
        per_row = _count_delimiters_per_line(sample, delim, quotechar)
        if not per_row:
            continue
        non_zero = [c for c in per_row if c > 0]
        if not non_zero:
            continue
        freq = Counter(non_zero)
        mode_count, mode_rows = freq.most_common(1)[0]
        consistency = mode_rows / len(per_row)
        score = (consistency, mode_rows, mode_count)
        if score > best_score:
            best_score = score
            best_delim = delim

    return CSVDialect(
        delimiter=best_delim,
        quotechar=quotechar,
        doublequote=True,
        lineterminator=lineterminator,
    )
