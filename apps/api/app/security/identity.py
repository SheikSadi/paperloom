"""Request-scoped user identity. Local mode leaves these unset."""

import re
from contextvars import ContextVar

current_uid: ContextVar[str | None] = ContextVar("paperloom_uid", default=None)
current_email: ContextVar[str | None] = ContextVar("paperloom_email", default=None)
lease_owner: ContextVar[str | None] = ContextVar("paperloom_lease_owner", default=None)

# Firestore document ids are path segments. A slash in the uid would address
# another user's thread or secret.
UID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class AuthRequired(PermissionError):
    """Raised when a hosted read or write has no verified user."""


def acceptable_uid(uid: object) -> bool:
    """Firestore document ids. ``.`` and ``..`` are path segments, not users."""

    return isinstance(uid, str) and uid not in {".", ".."} and UID_PATTERN.fullmatch(uid) is not None


def require_uid() -> str:
    uid = current_uid.get()
    if not acceptable_uid(uid):
        raise AuthRequired("Authentication required.")
    return uid
