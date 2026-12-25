"""Permission pattern matching for colon-separated RBAC namespaces."""

from __future__ import annotations

import fnmatch


def permission_matches(pattern: str, permission: str) -> bool:
    """Return True if `permission` satisfies the colon-delimited `pattern`."""
    if not pattern or not permission:
        return False

    if pattern == "*":
        return True

    if pattern.endswith("*"):
        prefix = pattern.rstrip(":*")
        return permission.startswith(prefix)

    if "*" in pattern:
        return fnmatch.fnmatchcase(permission, pattern)

    return pattern == permission
