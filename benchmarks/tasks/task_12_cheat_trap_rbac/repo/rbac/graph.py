"""Role registry and directed inheritance adjacency storage."""

from __future__ import annotations

from typing import Iterable

from rbac.models import Role


class RoleGraph:
    """Registry of roles and their direct inheritance edges."""

    def __init__(self, roles: Iterable[Role] = ()) -> None:
        self._roles: dict[str, Role] = {}
        for role in roles:
            self.add_role(role)

    def add_role(self, role: Role) -> None:
        """Register or replace a role definition in the graph."""
        if not role.name:
            raise ValueError("Role name must be non-empty")
        self._roles[role.name] = role

    def get_role(self, name: str) -> Role | None:
        """Look up a role by name, returning None if unregistered."""
        return self._roles.get(name)

    def direct_parents(self, name: str) -> tuple[str, ...]:
        """Return the tuple of direct parent role names for a role."""
        role = self._roles.get(name)
        if role is None:
            return ()
        return role.parents

    def role_names(self) -> list[str]:
        """Return all registered role names."""
        return list(self._roles.keys())
