from datetime import datetime, timedelta

import pytest
from sqlalchemy import update

from conftest import ORIGIN, PASSWORD


@pytest.mark.parametrize(("method", "path"), [
    ("get", "/incidents"),
    ("get", "/incidents/summary"),
    ("get", "/incidents/INC-3001"),
    ("get", "/incidents/INC-3001/diagnosis"),
    ("post", "/incidents"),
    ("post", "/incidents/INC-3001/diagnose"),
    ("post", "/incidents/INC-3001/decision"),
    ("post", "/incidents/INC-3001/resolve"),
])
def test_incident_routes_require_session(client, method, path):
    response = client.request(method, path, headers={"X-API-Key": "obsolete"})
    assert response.status_code == 401, response.text


def test_login_session_and_logout(client, login):
    assert client.get("/auth/me").status_code == 401
    response = login()
    cookie = response.headers["set-cookie"]
    assert "httponly" in cookie.lower()
    assert "password" not in response.json()
    assert client.get("/auth/me").json() == response.json()
    assert client.get("/incidents").status_code == 200
    assert all("logs" not in incident for incident in client.get("/incidents").json())
    session_cookies = list(client.cookies.jar)
    assert client.post("/auth/logout").status_code == 204
    assert client.get("/auth/me").status_code == 401
    for session_cookie in session_cookies:
        client.cookies.jar.set_cookie(session_cookie)
    assert client.get("/auth/me").status_code == 401


def test_readiness_probe(client):
    assert client.get("/ready").json() == {"status": "ready"}


def test_readiness_fails_when_versioned_schema_is_missing(client, monkeypatch):
    from backend.app.config import get_settings
    monkeypatch.setattr(get_settings(), "schema_auto_create", False)
    assert client.get("/ready").status_code == 503


def test_invalid_login_returns_unauthorized(client):
    response = client.post("/auth/login", json={
        "email": "operator@example.test",
        "password": "Test-only incorrect passphrase",
    })
    assert response.status_code == 401, response.text
    assert "set-cookie" not in response.headers
    assert client.get("/auth/me").status_code == 401


def test_expired_server_session_is_rejected(client, login, database):
    from backend.app.auth import LoginSession

    login()
    _, sessions = database
    with sessions() as db:
        db.execute(update(LoginSession).values(expires_at=datetime.utcnow() - timedelta(minutes=1)))
        db.commit()
    assert client.get("/auth/me").status_code == 401


@pytest.mark.parametrize("path", [
    "/incidents",
    "/incidents/INC-3001/diagnose",
    "/incidents/INC-3001/decision",
    "/incidents/INC-3001/resolve",
])
def test_viewer_can_read_but_cannot_modify(client, login, path):
    login("viewer")
    assert client.get("/incidents").status_code == 200
    response = client.post(path)
    assert response.status_code == 403, response.text


def test_origin_enforced_for_login_and_authenticated_write(client, login):
    payload = {"email": "admin@example.test", "password": PASSWORD}
    response = client.post("/auth/login", headers={"Origin": "https://example.test"}, json=payload)
    assert response.status_code == 403, response.text
    login("admin")
    response = client.post("/incidents/INC-3001/diagnose", headers={"Origin": "https://example.test"})
    assert response.status_code == 403, response.text
    response = client.post("/incidents/INC-3001/diagnose", headers={"Origin": ORIGIN})
    assert response.status_code == 200, response.text
