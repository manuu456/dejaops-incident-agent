"""Contract tests for the Easy Auth/DejaOps claims boundary (no Azure access)."""

import base64
import json

import pytest
from fastapi import HTTPException, Request

from backend.app.identity import entra_principal


TENANT = "11111111-1111-1111-1111-111111111111"
CLIENT = "22222222-2222-2222-2222-222222222222"
OBJECT = "33333333-3333-3333-3333-333333333333"


def header(**overrides):
    claims = {
        "tid": TENANT,
        "aud": CLIENT,
        "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
        "oid": OBJECT,
        "preferred_username": "person@example.test",
        "roles": ["DejaOps.Operator"],
    }
    claims.update(overrides)
    values = [
        {"typ": name, "val": item}
        for name, value in claims.items()
        for item in (value if isinstance(value, list) else [value])
    ]
    return base64.b64encode(json.dumps({"auth_typ": "aad", "claims": values}).encode()).decode()


def request_with(principal):
    return Request({"type": "http", "headers": [(b"x-ms-client-principal", principal.encode())]})


def test_expected_role_and_stable_subject():
    first = entra_principal(request_with(header()), TENANT, CLIENT)
    renamed = entra_principal(
        request_with(header(preferred_username="renamed@example.test", roles=["DejaOps.Viewer"])),
        TENANT, CLIENT,
    )
    assert first.id == renamed.id
    assert first.role == "operator"
    assert renamed.role == "viewer"
    assert renamed.email == "renamed@example.test"
    assert entra_principal(
        request_with(header(roles=["DejaOps.Viewer", "DejaOps.Admin"])), TENANT, CLIENT
    ).role == "admin"


def test_microsoft_mapped_claim_names():
    raw = json.loads(base64.b64decode(header()))
    aliases = {
        "tid": "http://schemas.microsoft.com/identity/claims/tenantid",
        "oid": "http://schemas.microsoft.com/identity/claims/objectidentifier",
        "roles": "http://schemas.microsoft.com/ws/2008/06/identity/claims/role",
        "preferred_username": "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/upn",
    }
    for claim in raw["claims"]:
        claim["typ"] = aliases.get(claim["typ"], claim["typ"])
    principal = entra_principal(
        request_with(base64.b64encode(json.dumps(raw).encode()).decode()), TENANT, CLIENT
    )
    assert principal.role == "operator"
    assert principal.email == "person@example.test"


@pytest.mark.parametrize("override", [
    {"tid": "44444444-4444-4444-4444-444444444444"},
    {"aud": "44444444-4444-4444-4444-444444444444"},
    {"iss": "https://untrusted.example.test"},
    {"roles": ["Other.Admin"]},
    {"idtyp": "app"},
    {"preferred_username": []},
    {"oid": ["bad", OBJECT]},
    {"oid": "bad"},
    {"tid": []},
])
def test_untrusted_or_insufficient_claims_rejected(override):
    with pytest.raises(HTTPException) as exc:
        entra_principal(request_with(header(**override)), TENANT, CLIENT)
    assert exc.value.status_code in (401, 403)


@pytest.mark.parametrize("bad", ["", "not-base64", "eyJhdXRoX3R5cCI6ImZhY2Vib29rIn0="])
def test_invalid_principal_header_rejected(bad):
    with pytest.raises(HTTPException) as exc:
        entra_principal(request_with(bad), TENANT, CLIENT)
    assert exc.value.status_code == 401


def test_entra_auth_disables_local_passwords_and_cookies(client, login, monkeypatch):
    from backend.app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "auth_provider", "local")
    login("operator")
    monkeypatch.setattr(settings, "auth_provider", "entra")
    monkeypatch.setattr(settings, "entra_tenant_id", TENANT)
    monkeypatch.setattr(settings, "entra_client_id", CLIENT)
    assert client.get("/auth/config").json()["provider"] == "entra"
    assert client.get("/auth/me").status_code == 401
    assert client.post("/auth/login", json={
        "email": "operator@example.test", "password": "Test-only long passphrase"
    }).status_code == 403
    assert client.get("/auth/me", headers={"x-ms-client-principal": header()}).json()["role"] == "operator"
    assert client.get("/auth/me", headers={
        "x-ms-client-principal": header(roles=["DejaOps.Viewer"])
    }).json()["role"] == "viewer"
    assert client.post("/incidents/INC-3001/diagnose", headers={
        "x-ms-client-principal": header(roles=["DejaOps.Viewer"])
    }).status_code == 403
    # Email equality must never authenticate or modify the existing local user.
    assert client.get("/auth/me", headers={
        "x-ms-client-principal": header(oid="55555555-5555-5555-5555-555555555555",
                                        preferred_username="operator@example.test")
    }).status_code == 403
