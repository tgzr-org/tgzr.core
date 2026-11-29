"""Service credentials issued by the org and org-signed service tokens (V3-D55)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from org_conftest import ISSUER, add_service
from tgzr.orgs.connect import ClientCredentials
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import AuthError, NotAMember, system_principal
from tgzr.orgs.org.modules import CommandRejected
from tgzr.orgs.org.service_tokens import ORG_ISSUER, hash_secret, new_client_id, new_secret

A = system_principal("test")


def _service(org, name="bridge", roles=("member",)) -> tuple[str, str, str]:
    cid, secret = new_client_id(), new_secret()
    sid = org.commands.execute(
        A, "org.Service", "register", {"name": name, "issuer": ORG_ISSUER, "client_id": cid, "roles": list(roles)}
    ).aggregate_id
    org.commands.execute(A, "org.Service", "issue_credential", {"secret_hash": hash_secret(secret)}, sid)
    org.catch_up()
    org.service_book.refresh()
    return sid, cid, secret


def _token(http, cid, secret, *, basic=True):
    if basic:
        return http.post("/services/token", data={"grant_type": "client_credentials"}, auth=(cid, secret))
    return http.post(
        "/services/token", data={"grant_type": "client_credentials", "client_id": cid, "client_secret": secret}
    )


def test_a_credential_is_exchanged_for_a_service_token(org):
    sid, cid, secret = _service(org)
    with TestClient(create_app(org)) as http:
        for basic in (True, False):
            r = _token(http, cid, secret, basic=basic)
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["token_type"] == "Bearer" and 0 < body["expires_in"] <= 15 * 60
        p = org.authenticator.authenticate(body["access_token"])
        assert (p.kind, p.subject, p.issuer, p.app) == ("service", cid, ORG_ISSUER, cid)
        me = http.get("/me", headers={"Authorization": f"Bearer {body['access_token']}"})
        assert me.status_code == 200, me.text
        assert _token(http, cid, "wrong").status_code == 401
        assert _token(http, "tgzr-svc-unknown", secret).status_code == 401
        kids = [k["kid"] for k in http.get("/.well-known/jwks.json").json()["keys"]]
        assert org.service_tokens.kid in kids and org.job_tokens.kid in kids


def test_rotation_replaces_the_secret_and_removal_refuses_tokens_at_once(org):
    sid, cid, secret = _service(org)
    with TestClient(create_app(org)) as http:
        token = _token(http, cid, secret).json()["access_token"]
        new = new_secret()
        org.commands.execute(A, "org.Service", "issue_credential", {"secret_hash": hash_secret(new)}, sid)
        org.catch_up()
        org.service_book.refresh()
        assert _token(http, cid, secret).status_code == 401
        assert _token(http, cid, new).status_code == 200
        org.commands.execute(A, "org.Service", "remove", {}, sid)
        org.catch_up()
        org.service_book.refresh()
        with pytest.raises(NotAMember, match="removed"):
            org.authenticator.authenticate(token)  # issued before the removal
        assert _token(http, cid, new).status_code == 401


def test_idp_services_keep_their_rotation_and_cannot_get_an_org_credential(org):
    sid = add_service(org, "idp-client")
    with pytest.raises(CommandRejected, match="IdP client"):
        org.commands.execute(A, "org.Service", "issue_credential", {"secret_hash": "0" * 64}, sid)


def test_a_forged_service_token_is_refused(org):
    _, cid, secret = _service(org)
    with TestClient(create_app(org)) as http:
        token = _token(http, cid, secret).json()["access_token"]
    with pytest.raises(AuthError):
        org.authenticator.authenticate(token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB"))


def test_client_credentials_for_an_org_issued_credential_use_the_org(org):
    _, cid, secret = _service(org)
    with TestClient(create_app(org)) as http:
        tokens = ClientCredentials.for_org("http://testserver", cid, secret, http=http)
        p = org.authenticator.authenticate(tokens.access_token())
        assert p.kind == "service" and p.subject == cid


def test_services_list_marks_org_issued_credentials(org):
    _service(org)
    add_service(org, "idp-client")
    rows = {r.name: r for r in org.queries.run(A, "org", "services", {})}
    assert rows["bridge"].org_issued and not rows["idp-client"].org_issued
    assert rows["idp-client"].issuer == ISSUER
