import pytest

from backend.app.config import Settings


def pilot_settings(**overrides):
    defaults = {
        "azure_pilot": True,
        "demo_mode": False,
        "schema_auto_create": False,
        "auth_provider": "entra",
        "auth_cookie_secure": True,
        "entra_tenant_id": "11111111-1111-1111-1111-111111111111",
        "entra_client_id": "22222222-2222-2222-2222-222222222222",
        "database_url": "postgresql+psycopg://owner@database.example.test/db?sslmode=verify-full",
        "cors_origins": "https://pilot.example.test",
    }
    return Settings(_env_file=None, **(defaults | overrides))


def test_pilot_accepts_valid_settings():
    pilot_settings().validate_azure_pilot()


@pytest.mark.parametrize(("name", "value"), [
    ("demo_mode", True),
    ("schema_auto_create", True),
    ("auth_provider", "local"),
    ("auth_cookie_secure", False),
    ("entra_tenant_id", ""),
    ("entra_client_id", "bad-id"),
    ("database_url", "sqlite:///demo.db"),
    ("database_url", "postgresql://owner@database.example.test/db?sslmode=require"),
    ("cors_origins", "*"),
    ("cors_origins", "http://pilot.example.test"),
    ("cors_origins", "https://pilot.example.test,https://other.example.test"),
])
def test_pilot_rejects_unsafe_settings(name, value):
    with pytest.raises(RuntimeError, match="Azure pilot requires"):
        pilot_settings(**{name: value}).validate_azure_pilot()
