"""The builtins' contracts: importable without the org, names well formed."""

from __future__ import annotations

import subprocess
import sys

from tgzr.orgs.contract import CommandRef, QueryRef
from tgzr.orgs.contract.builtins import org, services, user_documents


def test_builtin_contracts_import_without_the_server():
    code = (
        "import sys\n"
        "import tgzr.orgs.contract.builtins.org, tgzr.orgs.contract.builtins.services, "
        "tgzr.orgs.contract.builtins.user_documents\n"
        "bad = [m for m in ('tgzr.orgs.org', 'sqlalchemy', 'fastapi') if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_handles_are_typed_and_named_after_their_module():
    for mod, ns in ((org, "org"), (services, "org"), (user_documents, "user_documents")):
        refs = [v for v in vars(mod).values() if isinstance(v, (CommandRef, QueryRef))]
        assert refs, mod.__name__
        for ref in refs:
            assert ref.namespace == ns, ref
    assert org.invite_member.creates and org.invite_member.payload_model is org.InviteMember
    assert org.InviteMember(email="a@b.c", roles="member, reader").roles == ["member", "reader"]  # type: ignore[arg-type]
    assert user_documents.list_documents.parse_result([]) == []
