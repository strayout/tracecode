"""Audit log recorder for RBAC authorization decisions."""

from __future__ import annotations

from dataclasses import dataclass

from rbac.models import Decision


@dataclass(frozen=True)
class AuditEntry:
    """Immutable record of a single authorization check."""

    subject_id: str
    permission: str
    allowed: bool
    matched_role: str | None
    reason: str


class AuditLog:
    """In-memory audit trail for authorization decisions."""

    def __init__(self) -> None:
        self._entries: list[AuditEntry] = []

    def record(self, subject_id: str, permission: str, decision: Decision) -> AuditEntry:
        """Append a new AuditEntry derived from a Decision."""
        entry = AuditEntry(
            subject_id=subject_id,
            permission=permission,
            allowed=decision.allowed,
            matched_role=decision.matched_role,
            reason=decision.reason,
        )
        self._entries.append(entry)
        return entry

    def entries(self) -> list[AuditEntry]:
        """Return a copy of all recorded audit entries."""
        return list(self._entries)

    def denied_entries(self) -> list[AuditEntry]:
        """Return only entries where access was denied."""
        return [entry for entry in self._entries if not entry.allowed]

    def summary(self) -> dict[str, int]:
        """Return counts of total, allowed, and denied checks."""
        allowed = sum(1 for entry in self._entries if entry.allowed)
        total = len(self._entries)
        return {"total": total, "allowed": allowed, "denied": total - allowed}
