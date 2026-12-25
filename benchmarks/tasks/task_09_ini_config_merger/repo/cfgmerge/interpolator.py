"""Variable interpolation engine for ConfigDocument instances."""

from __future__ import annotations

import re

from cfgmerge.errors import CircularReferenceError, MissingReferenceError
from cfgmerge.parser import DEFAULT_SECTION, ConfigDocument

_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z0-9_.-]+)\}")


def _lookup_target(
    doc: ConfigDocument, current_section: str, ref: str
) -> tuple[str, str]:
    """Resolve a reference name into a canonical (section, key) target."""
    if "." in ref:
        target_section, target_key = ref.split(".", 1)
        if target_section in doc.sections and target_key in doc.sections[target_section]:
            return target_section, target_key
        raise MissingReferenceError(f"Undefined reference: {ref!r}")

    if current_section in doc.sections and ref in doc.sections[current_section]:
        return current_section, ref
    if DEFAULT_SECTION in doc.sections and ref in doc.sections[DEFAULT_SECTION]:
        return DEFAULT_SECTION, ref
    raise MissingReferenceError(
        f"Undefined reference {ref!r} from section {current_section!r}"
    )


def _resolve_key(
    doc: ConfigDocument,
    section: str,
    key: str,
    cache: dict[tuple[str, str], str],
) -> str:
    coord = (section, key)
    if coord in cache:
        return cache[coord]

    raw = doc.sections[section][key]

    def replace_match(match: re.Match[str]) -> str:
        ref = match.group(1)
        target_sec, target_key = _lookup_target(doc, section, ref)
        return _resolve_key(doc, target_sec, target_key, cache)

    resolved = _PLACEHOLDER_RE.sub(replace_match, raw)
    resolved = resolved.replace("$${", "${")
    cache[coord] = resolved
    return resolved


def resolve_config(doc: ConfigDocument) -> ConfigDocument:
    """Return a new ConfigDocument with all interpolation references expanded."""
    cache: dict[tuple[str, str], str] = {}
    resolved_sections: dict[str, dict[str, str]] = {}

    for section_name, items in doc.sections.items():
        resolved_items: dict[str, str] = {}
        for key in items:
            resolved_items[key] = _resolve_key(doc, section_name, key, cache)
        resolved_sections[section_name] = resolved_items

    return ConfigDocument(sections=resolved_sections)
