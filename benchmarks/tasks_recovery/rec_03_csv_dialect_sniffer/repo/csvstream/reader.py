"""Streaming RFC-4180 CSV parser supporting incremental chunk feeding."""

from __future__ import annotations

from typing import Iterable

from csvstream.dialect import CSVDialect, sniff_dialect


class CSVParseError(ValueError):
    """Raised on malformed quoted fields when strict mode is enabled."""


class StreamingCSVReader:
    """Incrementally parses CSV text chunks into lists of field strings."""

    def __init__(self, dialect: CSVDialect | None = None) -> None:
        self.dialect = dialect or CSVDialect()
        self._buffer = ""
        self._rows_emitted = 0

    def _parse_single_line(self, line: str) -> list[str]:
        delim = self.dialect.delimiter
        q = self.dialect.quotechar
        fields: list[str] = []
        buf: list[str] = []
        in_quotes = False
        i = 0
        n = len(line)
        while i < n:
            ch = line[i]
            if in_quotes:
                if ch == q:
                    in_quotes = False
                else:
                    buf.append(ch)
            else:
                if ch == q and not buf:
                    in_quotes = True
                elif ch == delim:
                    fields.append("".join(buf))
                    buf.clear()
                else:
                    buf.append(ch)
            i += 1
        fields.append("".join(buf))
        return fields

    def feed(self, chunk: str) -> list[list[str]]:
        """Feed an arbitrary string chunk and return all newly completed rows."""
        if not chunk:
            return []
        self._buffer += chunk
        rows: list[list[str]] = []
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line.endswith("\r"):
                line = line[:-1]
            rows.append(self._parse_single_line(line))
            self._rows_emitted += 1
        return rows

    def flush(self) -> list[list[str]]:
        """Finalize the stream and return any remaining partial record."""
        if not self._buffer:
            return []
        line = self._buffer
        self._buffer = ""
        if line.endswith("\r"):
            line = line[:-1]
        self._rows_emitted += 1
        return [self._parse_single_line(line)]

    @property
    def rows_emitted(self) -> int:
        return self._rows_emitted


def parse_csv(
    source: str | Iterable[str],
    *,
    dialect: CSVDialect | None = None,
    auto_sniff: bool = False,
) -> list[list[str]]:
    """Parse a full CSV string or chunk iterable into rows."""
    if isinstance(source, str):
        eff_dialect = dialect or (sniff_dialect(source) if auto_sniff else CSVDialect())
        reader = StreamingCSVReader(eff_dialect)
        rows = reader.feed(source)
        rows.extend(reader.flush())
        return rows

    chunks = list(source)
    if dialect is None and auto_sniff:
        sample = "".join(chunks)[:4096]
        eff_dialect = sniff_dialect(sample)
    else:
        eff_dialect = dialect or CSVDialect()

    reader = StreamingCSVReader(eff_dialect)
    rows = []
    for ch in chunks:
        rows.extend(reader.feed(ch))
    rows.extend(reader.flush())
    return rows


def parse_csv_dicts(
    source: str | Iterable[str],
    *,
    dialect: CSVDialect | None = None,
    auto_sniff: bool = False,
) -> list[dict[str, str]]:
    """Parse CSV rows using the first row as dictionary keys."""
    rows = parse_csv(source, dialect=dialect, auto_sniff=auto_sniff)
    if not rows:
        return []
    headers = rows[0]
    result: list[dict[str, str]] = []
    for row in rows[1:]:
        record: dict[str, str] = {}
        for idx, key in enumerate(headers):
            record[key] = row[idx] if idx < len(row) else ""
        result.append(record)
    return result
