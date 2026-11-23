"""Fixtures for tests against a live org (uvicorn, ``tgzr.orgs.org``'s test
fixtures). Import them in a test module with ``from nc_live import *``."""

from __future__ import annotations

import pytest
from nc_helpers import seed_entities
from org_conftest import *  # noqa: F403 - the org fixtures (org, live_org, issuer...)
from org_conftest import add_member


class FakeEnvResolver:
    """The org's lock resolver without uv: pins every requirement at 1.0."""

    def __call__(self, requirements, target, *, indexes=(), constraints=(), provided=None, spec_hash="", timeout=None):
        from tgzr.libs.package_management import LockFile, lock_hash

        lines = [f"# target: {target.python_version} {target.python_platform}"]
        lines += [f"{str(r).split('=')[0].split('>')[0].split('<')[0]}==1.0 --hash=sha256:00" for r in requirements]
        text = "\n".join(lines) + "\n"
        return LockFile(text=text, lock_hash=lock_hash(text), target=target, pins={})


@pytest.fixture
def nc_seeded(org):
    org.environments.resolver = FakeEnvResolver()
    org.edge_requirements.resolver = FakeEnvResolver()
    add_member(org, "bob")  # no role: what bob sees comes from relations only
    return seed_entities(org)


@pytest.fixture
def nc_live(nc_seeded, live_org):
    """(org url, entity ids)."""
    return live_org, nc_seeded
