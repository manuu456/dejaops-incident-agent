import os
from pathlib import Path
import subprocess
import sys

import pytest


def test_production_serves_dashboard_and_api_on_same_origin(tmp_path):
    root = Path(__file__).resolve().parents[2]
    if not (root / "dist" / "index.html").exists():
        pytest.skip("Build the dashboard with npm run build first")
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'mounted.db').as_posix()}",
        "DEMO_MODE": "false",
        "AUTH_PROVIDER": "local",
        "SCHEMA_AUTO_CREATE": "true",
        "AUTH_COOKIE_SECURE": "false",
        "CORS_ORIGINS": "http://testserver",
    }
    subprocess.run([
        sys.executable, "-c",
        """from fastapi.testclient import TestClient
from backend.production import app
from backend.app.auth import create_user
from backend.app.db import SessionLocal
with TestClient(app) as client:
    assert client.get('/').status_code == 200
    assert 'text/html' in client.get('/').headers['content-type']
    assert client.get('/api/health').status_code == 200
    assert client.get('/api/ready').status_code == 200
    assert client.get('/api/incidents').status_code == 401
    with SessionLocal.begin() as db:
        create_user(db, 'pilot@example.test', 'Synthetic test password', 'operator')
    origin = {'Origin': 'http://testserver'}
    login = client.post('/api/auth/login', headers=origin, json={
        'email': 'pilot@example.test', 'password': 'Synthetic test password'
    })
    assert login.status_code == 200
    assert login.headers['cache-control'] == 'no-store'
    assert client.get('/api/incidents/summary').json()['total'] == 0
    created = client.post('/api/incidents', headers=origin, json={
        'service': 'orders', 'title': 'Test order processing', 'symptoms': 'Synthetic delay'
    })
    assert created.status_code == 200
    assert client.get('/api/incidents/summary').json()['open'] == 1
    assert client.post('/api/auth/logout', headers=origin).status_code == 204
    assert client.get('/api/incidents').status_code == 401
""",
    ], cwd=root, env=env, check=True)
