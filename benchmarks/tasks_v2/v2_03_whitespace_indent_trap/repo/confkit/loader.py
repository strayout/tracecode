"""Document resolution combining sections, includes, and overrides."""

from __future__ import annotations

from typing import Mapping

from confkit.errors import ConfigError
from confkit.models import ConfigDocument
from confkit.parser import parse_document


def _merge_doc(target: dict[str, dict[str, str]], doc: ConfigDocument) -> None:
    for name, section in doc.sections.items():
        bucket = target.setdefault(name, {})
        bucket.update(section.values)
    for override in doc.overrides:
        bucket = target.setdefault(override.target, {})
        bucket.update(override.values)


def load_config(
    text: str,
    *,
    sources: Mapping[str, str] | None = None,
    _seen: set[str] | None = None,
) -> dict[str, dict[str, str]]:
    """Parse text, resolve any [include:*] blocks from sources, and apply overrides."""
    seen = set(_seen) if _seen is not None else set()
    doc = parse_document(text)
    merged: dict[str, dict[str, str]] = {}

    for inc in doc.includes:
        path = inc.options.get("path", "")
        if not path:
            raise ConfigError(f"Include [{inc.label}] missing required 'path' option")
        if sources is None or path not in sources:
            if inc.options.get("optional", "false").lower() == "true":
                continue
            raise ConfigError(f"Included config not found: {path!r}")
        if path in seen:
            raise ConfigError(f"Circular include detected: {path!r}")
        seen.add(path)
        included = load_config(sources[path], sources=sources, _seen=seen)
        for sec_name, values in included.items():
            merged.setdefault(sec_name, {}).update(values)

    _merge_doc(merged, doc)
    return merged
