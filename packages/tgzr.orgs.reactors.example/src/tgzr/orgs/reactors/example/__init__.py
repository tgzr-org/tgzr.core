"""A reference reactor for tgzr orgs.

A *reactor* runs outside the org. It is a service of the org (client
credentials), follows the org's events over Server-Sent Events, decides, and
calls module commands through the public API, like any other client. Nothing
is installed on the org.

The reusable part (settings, checkpoint, dead letters, the loop, automatic
idempotency keys, ``check``, ``run`` and ``dead-letters``) is in
``tgzr.orgs.reactors.sdk``. This package adds:

* :mod:`.config`: the example rules' settings;
* :mod:`.rules`: the three example rules, the part you replace;
* :mod:`.cli`: ``tgzr.orgs.reactors.example check``, ``run`` and ``dead-letters``.
"""

try:
    from ._version import __version__  # written by hatch-vcs from the git tag
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"
