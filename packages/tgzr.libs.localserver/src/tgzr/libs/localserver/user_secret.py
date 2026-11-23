"""The per-user secret of the ``tgzr`` command line (identity.md).

It lives in the OS keyring, entry ``tgzr.agent``, never in the home. The
agent accepts it as a bearer secret; the command line reads it to call the
agent. The first reader creates it.
"""

from __future__ import annotations

import secrets
from typing import Any

__all__ = ["KEYRING_SERVICE", "KEYRING_USER", "user_secret", "forget_user_secret"]

KEYRING_SERVICE = "tgzr.agent"
KEYRING_USER = "user-secret"


def _keyring() -> Any:
    import keyring

    return keyring


def user_secret(create: bool = True) -> str | None:
    """The per-user secret; a new one is stored when missing and ``create``."""
    kr = _keyring()
    value = kr.get_password(KEYRING_SERVICE, KEYRING_USER)
    if value or not create:
        return value or None
    value = secrets.token_urlsafe(32)
    kr.set_password(KEYRING_SERVICE, KEYRING_USER, value)
    # Two processes creating it at once: whoever wrote last wins, so read it back.
    return kr.get_password(KEYRING_SERVICE, KEYRING_USER) or value


def forget_user_secret() -> None:
    kr = _keyring()
    try:
        kr.delete_password(KEYRING_SERVICE, KEYRING_USER)
    except kr.errors.PasswordDeleteError:
        pass
