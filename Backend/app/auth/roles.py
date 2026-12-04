"""Roles and the caller of a request (auth A1).

Roles are ordered: anonymous < user < contributor < admin. A route's verdict in Backend/app/stage_policy.py names the
minimum role it needs on prod. On dev nothing is enforced and every request is made by DEV_CALLER.

Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
import uuid
from dataclasses import dataclass
from enum import IntEnum
from typing import Literal


class Role(IntEnum):
    ANONYMOUS = 0
    USER = 1
    CONTRIBUTOR = 2
    ADMIN = 3


@dataclass(frozen=True)
class Caller:
    """Who makes a request. `user_id`, `display_name` and `session_id` are private: never in a log line or a metric."""

    user_id: uuid.UUID | None
    role: Role
    display_name: str | None
    session_id: uuid.UUID | None = None
    via: Literal["cookie", "bearer", "none", "dev"] = "none"


ANONYMOUS_CALLER = Caller(user_id=None, role=Role.ANONYMOUS, display_name=None)
DEV_CALLER = Caller(user_id=None, role=Role.ADMIN, display_name="dev", via="dev")
