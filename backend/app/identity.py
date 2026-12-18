"""Authorization of claims provided by Azure Container Apps Easy Auth.

Only enable this provider when every request must traverse the authenticated
main HTTPS ingress. Easy Auth validates the original Microsoft token and strips
incoming identity headers before asserting its own. No alternate route to the
container's HTTP server may be accessible to clients.
"""

import base64
import binascii
import json
import uuid
from dataclasses import dataclass

from fastapi import HTTPException, Request


@dataclass(frozen=True)
class EntraPrincipal:
    id: str
    email: str
    role: str


_CLAIM_ALIASES = {
    "http://schemas.microsoft.com/identity/claims/tenantid": "tid",
    "http://schemas.microsoft.com/identity/claims/objectidentifier": "oid",
    "http://schemas.microsoft.com/ws/2008/06/identity/claims/role": "roles",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress": "email",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/upn": "upn",
}


def _claims(header: str) -> dict[str, set[str]]:
    try:
        if not header or len(header) > 65536:
            raise ValueError("Missing or oversized principal")
        data = json.loads(base64.b64decode(header, validate=True))
        if not isinstance(data, dict) or data.get("auth_typ") != "aad":
            raise ValueError("Unexpected identity provider")
        claims = data["claims"]
        if not isinstance(claims, list):
            raise ValueError("Invalid claims")
        result: dict[str, set[str]] = {}
        for claim in claims:
            name, value = claim["typ"], claim["val"]
            if not isinstance(name, str) or not isinstance(value, str):
                raise ValueError("Non-string claim")
            result.setdefault(_CLAIM_ALIASES.get(name, name), set()).add(value)
        return result
    except (ValueError, TypeError, KeyError, binascii.Error):
        raise HTTPException(401, "Microsoft Entra sign-in required") from None


def _single(claims: dict[str, set[str]], name: str) -> str:
    values = claims.get(name, set())
    if len(values) != 1:
        raise HTTPException(401, "Microsoft Entra identity is incomplete")
    return next(iter(values))


def entra_principal(request: Request, tenant_id: str, client_id: str) -> EntraPrincipal:
    """Enforce the configured tenant, application audience, and assigned user role."""
    try:
        tenant = str(uuid.UUID(tenant_id))
        client = str(uuid.UUID(client_id))
    except (ValueError, AttributeError):
        raise HTTPException(503, "Microsoft Entra is not configured") from None
    claims = _claims(request.headers.get("x-ms-client-principal", ""))
    if _single(claims, "tid").lower() != tenant:
        raise HTTPException(403, "Microsoft Entra tenant is not allowed")
    if _single(claims, "aud").lower() != client:
        raise HTTPException(403, "Microsoft Entra audience is not allowed")
    if _single(claims, "iss").rstrip("/") not in {
        f"https://login.microsoftonline.com/{tenant}/v2.0",
        f"https://sts.windows.net/{tenant}",
    }:
        raise HTTPException(403, "Microsoft Entra issuer is not allowed")
    try:
        object_id = str(uuid.UUID(_single(claims, "oid")))
    except ValueError:
        raise HTTPException(401, "Microsoft Entra identity is incomplete") from None

    # App-only tokens do not represent operators. Workforce user app roles
    # must be assigned to users/groups. Require a user identity claim as well.
    if "app" in claims.get("idtyp", set()):
        raise HTTPException(403, "An interactive user identity is required")
    name_claim = next((name for name in ("preferred_username", "upn", "email") if name in claims), None)
    if name_claim is None:
        raise HTTPException(403, "An interactive user identity is required")
    email = _single(claims, name_claim).strip().casefold()
    if not email or len(email) > 254 or "@" not in email or any(character.isspace() for character in email):
        raise HTTPException(401, "Microsoft Entra identity is incomplete")

    assigned_roles = claims.get("roles", set())
    role = next((role for role, value in (
        ("admin", "DejaOps.Admin"), ("operator", "DejaOps.Operator"), ("viewer", "DejaOps.Viewer")
    ) if value in assigned_roles), None)
    if role is None:
        raise HTTPException(403, "No DéjàOps application role is assigned")

    # Authorization never depends on the mutable username/email claim.
    user_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"dejaops:entra:{tenant}:{object_id}"))
    return EntraPrincipal(user_id, email, role)
