"""Layered configuration merging utilities."""

from __future__ import annotations

from typing import Sequence

from cfgmerge.interpolator import resolve_config
from cfgmerge.parser import ConfigDocument, parse_ini


def merge_configs(*docs: ConfigDocument) -> ConfigDocument:
    """Merge multiple ConfigDocument layers in order from lowest to highest priority."""
    merged: dict[str, dict[str, str]] = {}

    for doc in docs:
        for section_name, items in doc.sections.items():
            merged[section_name] = dict(items)

    return ConfigDocument(sections=merged)


def load_layered_config(
    layers: Sequence[str], *, resolve: bool = True
) -> ConfigDocument:
    """Parse multiple raw INI text layers, merge them, and optionally resolve variables."""
    parsed_docs = [parse_ini(layer_text) for layer_text in layers]
    merged = merge_configs(*parsed_docs)
    if resolve:
        return resolve_config(merged)
    return merged
