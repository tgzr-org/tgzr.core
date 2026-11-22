"""Everything home_manager raises."""

from __future__ import annotations


class HomeError(Exception):
    """Base class of the home_manager errors."""


class NotAHome(HomeError):
    """The folder holds no ``tgzr_home.json``."""


class LayoutTooNew(HomeError):
    """The home was written by a newer home_manager (its ``layout`` is higher)."""


class UnknownOrg(HomeError):
    """The home has no record (``org.json``) for this org."""


class AmbiguousOrg(HomeError):
    """Several orgs of the home have this name: only a URL tells them apart."""


class AlreadyRunning(HomeError):
    """Another process holds the (org, client) instance lock."""


class LaunchInProgress(HomeError):
    """Another launcher is still launching this (org, client)."""


class BuildError(HomeError):
    """A venv could not be built; the folder is removed, ``current`` is unchanged."""


class MissingEnv(HomeError):
    """A ``TGZR_*`` environment variable that is needed is not set."""


class OrgUnreachable(HomeError):
    """The URL did not answer as a tgzr org (its public ``/info``)."""


class NoLink(HomeError):
    """A running client could not give a link to its UI."""


class NoSuchProcess(HomeError):
    """A running client could not be stopped (pid unknown, or it did not exit)."""


class NoSuchVenv(HomeError):
    """The chain has no usable venv with this number."""
