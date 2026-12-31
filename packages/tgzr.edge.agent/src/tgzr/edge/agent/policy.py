"""Indexes named by a lock, the publisher policy and index credentials.

**Lock header.** ``compile_lock`` records the indexes in the lock's header
comment. This module reads every form it may take, so the agent does not
depend on the exact wording:

* ``# index: <url>`` / ``# index: <name>=<url>`` / ``# indexes: <url>, <name>=<url>``
* pip directives: ``--index-url``, ``-i``, ``--extra-index-url``, ``--index``,
  ``--default-index`` (``<url>`` or ``<name>=<url>``)

**Publisher policy** (cross-org.md "Publisher policy", V3-D26): before any
build, every index of the lock must be accepted by the member's managing org.
:class:`PublisherPolicy` is pluggable; :class:`AcceptedIndexes` is the
default: ``{publisher name: index url}`` (the managing org's trusted
publishers, or its ``org.PublisherPolicy``).

**Credentials:** private indexes get ``UV_INDEX_<NAME>_USERNAME`` and
``UV_INDEX_<NAME>_PASSWORD`` from the keyring (service
``tgzr.agent.index``, key the index URL, value ``{"username", "password"}``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlparse

__all__ = [
    "INDEX_KEYRING_SERVICE",
    "AcceptAll",
    "AcceptedIndexes",
    "IndexRef",
    "PolicyRefused",
    "PublisherPolicy",
    "index_env",
    "keyring_credentials",
    "lock_indexes",
    "lock_other_sources",
    "normalize_index_url",
]

INDEX_KEYRING_SERVICE = "tgzr.agent.index"

_COMMENT = re.compile(r"^#\s*(?:index|indexes|index-url|indexes-urls)\s*:\s*(.+)$", re.IGNORECASE)
_DIRECTIVE = re.compile(r"^(--index-url|-i|--extra-index-url|--index|--default-index)[ =]\s*(\S+)")


_FIND_LINKS = re.compile(r"^(-f|--find-links)[ =]\s*(\S+)")
_DIRECT_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[^\]]*\])?\s*@\s*(\S+)")


@dataclass(frozen=True)
class IndexRef:
    name: str
    url: str

    @property
    def env_name(self) -> str:
        """The ``<NAME>`` uv uses in ``UV_INDEX_<NAME>_USERNAME``."""
        return re.sub(r"[^A-Z0-9]", "_", self.name.upper())


def normalize_index_url(url: str) -> str:
    return url.strip().rstrip("/").lower()


def _name_for(url: str) -> str:
    parsed = urlparse(url)
    raw = f"{parsed.hostname or 'index'}{parsed.path}".strip("/")
    return re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-") or "index"


def _ref(token: str) -> IndexRef:
    token = token.strip().strip(",")
    name, sep, url = token.partition("=")
    if sep and "://" not in name:
        return IndexRef(name.strip(), url.strip())
    return IndexRef(_name_for(token), token)


def lock_other_sources(lock_text: str) -> list[str]:
    """Package sources a lock names outside its indexes: ``--find-links`` lines and
    direct references (``name @ <url or path>``). The org never resolves to these (specs
    refuse URL requirements), so a lock that has them was not made by ``compile_lock``:
    the publisher policy cannot vouch for them and the agent refuses it."""
    out: list[str] = []
    for line in lock_text.splitlines():
        line = line.strip()
        if m := _FIND_LINKS.match(line):
            out.append(m.group(2))
        elif not line.startswith(("#", "-")) and (m := _DIRECT_REF.match(line)):
            out.append(m.group(2).rstrip("\\").strip())
    return out


def lock_indexes(lock_text: str) -> list[IndexRef]:
    """The indexes a lock names, in order, without duplicates."""
    found: dict[str, IndexRef] = {}
    for line in lock_text.splitlines():
        line = line.strip()
        tokens: list[str] = []
        if m := _COMMENT.match(line):
            tokens = [t for t in re.split(r"[,\s]+", m.group(1)) if t]
        elif m := _DIRECTIVE.match(line):
            tokens = [m.group(2)]
        for token in tokens:
            ref = _ref(token)
            if "://" in ref.url:
                found.setdefault(normalize_index_url(ref.url), ref)
    return list(found.values())


class PolicyRefused(Exception):
    """A lock needs indexes that are not accepted on this computer (``indexes``; none when it
    is refused for another reason, such as a policy that cannot be read)."""

    approvable = False  # the user may approve ``indexes`` (a home without a managing org)

    def __init__(self, message: str, indexes: Sequence[IndexRef] = ()) -> None:
        super().__init__(message)
        self.indexes = list(indexes)


def needs(indexes: Sequence[IndexRef]) -> str:
    """ "needs packages from publisher <name> (<url>)", for one index or several."""
    named = " and ".join(f"{i.name} ({i.url})" for i in indexes)
    return f"needs packages from publisher{'s' if len(indexes) > 1 else ''} {named}"


class PublisherPolicy(Protocol):
    def check(self, indexes: Sequence[IndexRef], *, org: str, what: str) -> None:
        """Raise :class:`PolicyRefused` when an index is not accepted.
        ``org``: the org whose environment it is; ``what``: a label for the message."""
        ...


class AcceptAll:
    """No policy (tests, development homes)."""

    def check(self, indexes: Sequence[IndexRef], *, org: str, what: str) -> None:
        return None


class AcceptedIndexes:
    """Accepts the indexes of ``accepted`` (``{publisher: url}``), set by the managing org."""

    def __init__(self, accepted: Mapping[str, str], managing_org: str) -> None:
        self.accepted = {normalize_index_url(url): publisher for publisher, url in accepted.items()}
        self.managing_org = managing_org

    def check(self, indexes: Sequence[IndexRef], *, org: str, what: str) -> None:
        refused = [i for i in indexes if normalize_index_url(i.url) not in self.accepted]
        if refused:
            raise PolicyRefused(
                f"{what} of {org} {needs(refused)}, which {self.managing_org} does not accept. "
                f"{self.managing_org} is this computer's managing org: ask its admin to accept "
                f"{'them' if len(refused) > 1 else 'it'} (Publishers page), or choose another managing org in "
                "TGZR's Manage > Publishers.",
                refused,
            )


CredentialLookup = Callable[[IndexRef], "tuple[str, str] | None"]


def keyring_credentials(index: IndexRef) -> tuple[str, str] | None:
    """``(username, password)`` for ``index`` from the keyring, or ``None``."""
    import keyring

    raw: Any = keyring.get_password(INDEX_KEYRING_SERVICE, normalize_index_url(index.url))
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return str(data["username"]), str(data["password"])
    except (ValueError, KeyError, TypeError):
        return None


def index_env(indexes: Sequence[IndexRef], lookup: CredentialLookup = keyring_credentials) -> dict[str, str]:
    """The ``UV_INDEX_<NAME>_USERNAME/PASSWORD`` variables for the indexes that have credentials."""
    env: dict[str, str] = {}
    for index in indexes:
        creds = lookup(index)
        if creds is not None:
            env[f"UV_INDEX_{index.env_name}_USERNAME"] = creds[0]
            env[f"UV_INDEX_{index.env_name}_PASSWORD"] = creds[1]
    return env
