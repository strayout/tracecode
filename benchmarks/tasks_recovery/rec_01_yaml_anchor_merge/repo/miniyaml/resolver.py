"""Anchor registry, alias expansion, and YAML merge-key (`<<`) resolution."""

from __future__ import annotations

from typing import Any

from miniyaml.parser import AliasNode, MappingNode, ScalarNode, SequenceNode


class YAMLResolveError(ValueError):
    """Raised when an alias cannot be found or a merge key targets a non-mapping."""


class _NodeResolver:
    def __init__(self) -> None:
        self._anchors: dict[str, Any] = {}

    def resolve(self, node: Any) -> Any:
        if node is None:
            return None

        if isinstance(node, AliasNode):
            if node.name not in self._anchors:
                raise YAMLResolveError(f"Undefined YAML alias: *{node.name}")
            return self._anchors[node.name]

        if isinstance(node, ScalarNode):
            val = node.value
            if node.anchor:
                self._anchors[node.anchor] = val
            return val

        if isinstance(node, SequenceNode):
            items = [self.resolve(item) for item in node.items]
            if node.anchor:
                self._anchors[node.anchor] = items
            return items

        if isinstance(node, MappingNode):
            result: dict[str, Any] = {}
            pending_merges: list[Any] = []

            for key, raw_val in node.entries:
                if key == "<<":
                    pending_merges.append(self.resolve(raw_val))
                else:
                    result[key] = self.resolve(raw_val)

            for merge_target in pending_merges:
                self._apply_merge(result, merge_target)

            if node.anchor:
                self._anchors[node.anchor] = result
            return result

        return node

    def _apply_merge(self, target: dict[str, Any], merge_val: Any) -> None:
        if isinstance(merge_val, dict):
            target.update(merge_val)
            return
        if isinstance(merge_val, list):
            for entry in merge_val:
                if not isinstance(entry, dict):
                    raise YAMLResolveError(
                        f"Merge list item must be a mapping, got {type(entry).__name__}"
                    )
                target.update(entry)
            return
        raise YAMLResolveError(
            f"Merge key '<<' requires a mapping or list of mappings, got {type(merge_val).__name__}"
        )


def resolve_nodes(ast: Any) -> Any:
    return _NodeResolver().resolve(ast)
