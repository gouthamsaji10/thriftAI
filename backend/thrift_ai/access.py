"""Who is making a change, and what they may do.

Today the dashboard has one shared login, and whoever holds it acts as the CTO. Every
permission check still goes through this module, so manager and employee logins can be
added later in one place:

- CTO: everything.
- Manager: budgets and alerts for their own teams (and projects those teams own).
- Employee: can look, can't change settings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from fastapi import HTTPException, Request

from thrift_ai.proxy.auth import is_admin


class Role(str, Enum):
    CTO = "cto"
    MANAGER = "manager"
    EMPLOYEE = "employee"


@dataclass(frozen=True)
class Actor:
    name: str
    role: Role
    # Teams a manager looks after. Empty for the CTO, who sees every team.
    teams: tuple[str, ...] = field(default_factory=tuple)

    @property
    def label(self) -> str:
        return f"{self.name} ({self.role.value.upper() if self.role is Role.CTO else self.role.value})"


def actor_from_request(request: Request) -> Actor:
    """The person behind a dashboard call. The shared admin login is the CTO for now."""
    if is_admin(request):
        return Actor(name="Dashboard admin", role=Role.CTO)
    raise HTTPException(status_code=401, detail="Admin token required.")


def can_manage_budget(actor: Actor, scope: str, target: str) -> bool:
    if actor.role is Role.CTO:
        return True
    if actor.role is Role.MANAGER:
        # Project budgets will need a project -> team owner mapping before managers can edit them.
        return scope == "team" and target in actor.teams
    return False


def require_budget_access(actor: Actor, scope: str, target: str) -> None:
    if not can_manage_budget(actor, scope, target):
        raise HTTPException(status_code=403, detail="You can't change budgets for this team or project.")
