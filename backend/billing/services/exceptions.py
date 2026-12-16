"""Shared business exceptions and optimistic-locking helpers for billing services."""
from __future__ import annotations

from django.utils import timezone


class BusinessError(Exception):
    """A rule prevents the action; the message is shown to the user (Spanish)."""


class Conflict(BusinessError):
    """Someone else changed the record since the user loaded it."""


def check_version(obj, version) -> None:
    if version is not None and int(version) != obj.version:
        raise Conflict(
            "Otra persona guardó cambios mientras editabas. "
            "Recarga para ver la versión actual."
        )


def bump_version(obj, user) -> None:
    obj.version += 1
    obj.updated_by = user
    obj.updated_at = timezone.now()


def format_cop(amount: int) -> str:
    return "$ " + f"{amount:,}".replace(",", ".")
