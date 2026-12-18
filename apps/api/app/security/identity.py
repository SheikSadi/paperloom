"""Request-scoped user identity. Local mode leaves these unset."""

from contextvars import ContextVar

current_uid: ContextVar[str | None] = ContextVar("paperloom_uid", default=None)
current_email: ContextVar[str | None] = ContextVar("paperloom_email", default=None)
lease_owner: ContextVar[str | None] = ContextVar("paperloom_lease_owner", default=None)


class AuthRequired(PermissionError):
    """Raised when a hosted read or write has no verified user."""


def require_uid() -> str:
    uid = current_uid.get()
    if not uid:
        raise AuthRequired("Authentication required.")
    return uid
