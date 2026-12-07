"""Unit tests for production Entra ID RS256 JWT auth and elimination of POC backdoors."""

from datetime import datetime, timedelta, timezone
from typing import Any
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt
import pytest
from starlette.testclient import TestClient

from context_graph.auth import EntraJWTValidator, set_jwt_validator
from context_graph.server import app

TEST_ENTRA_TENANT = "0c0696f6-cda5-4908-bedf-af3381b78d93"
TEST_AUDIENCE = "api://context-graph-mcp"


@pytest.fixture(scope="module")
def rsa_keypair() -> tuple[Any, Any]:
    """Generate an ephemeral RSA-2048 keypair for real RS256 JWT tests."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private_key, private_key.public_key()


@pytest.fixture
def client(rsa_keypair: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch) -> Any:
    _, public_key = rsa_keypair
    monkeypatch.delenv("ALLOW_LEGACY_KV_TOKEN", raising=False)
    validator = EntraJWTValidator(
        entra_tenant_id=TEST_ENTRA_TENANT,
        audience=TEST_AUDIENCE,
        required_role="ContextGraph.Read",
        static_public_key=public_key,
    )
    set_jwt_validator(validator)
    with TestClient(app) as c:
        yield c
    set_jwt_validator(None)


def _sign_token(
    private_key: Any,
    *,
    audience: str = TEST_AUDIENCE,
    issuer: str = f"https://login.microsoftonline.com/{TEST_ENTRA_TENANT}/v2.0",
    tenant_id: str | None = "t1",
    tid: str = TEST_ENTRA_TENANT,
    roles: list[str] | None = None,
    expires_delta: timedelta = timedelta(minutes=15),
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "iss": issuer,
        "aud": audience,
        "tid": tid,
        "azp": "app-bigfix-aex-test",
        "iat": int(now.timestamp()),
        "exp": int((now + expires_delta).timestamp()),
        "roles": roles if roles is not None else ["ContextGraph.Read"],
    }
    if tenant_id is not None:
        payload["tenant_id"] = tenant_id
    return str(jwt.encode(payload, private_key, algorithm="RS256"))


def test_healthz_unauthenticated(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["tools_registered"] == 7


def test_mcp_missing_authorization_header(client: TestClient) -> None:
    response = client.post("/mcp", json={"jsonrpc": "2.0", "method": "tools/list", "id": 1})
    assert response.status_code == 401
    assert "Missing or malformed Authorization header" in response.json()["detail"]


def test_mcp_malformed_authorization_header(client: TestClient) -> None:
    response = client.post(
        "/mcp",
        headers={"Authorization": "Basic dXNlcjpwYXNz"},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )
    assert response.status_code == 401


def test_poc_test_token_backdoor_permanently_rejected(client: TestClient) -> None:
    """Hardening check: legacy 'test-token-t1' must ALWAYS yield 401 Unauthorized."""
    response = client.post(
        "/mcp",
        headers={"Authorization": "Bearer test-token-t1"},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )
    assert response.status_code == 401


def test_valid_entra_rs256_jwt_passes(
    client: TestClient, rsa_keypair: tuple[Any, Any]
) -> None:
    private_key, _ = rsa_keypair
    token = _sign_token(private_key, tenant_id="t1")
    response = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )
    assert response.status_code != 401


def test_expired_jwt_rejected(
    client: TestClient, rsa_keypair: tuple[Any, Any]
) -> None:
    private_key, _ = rsa_keypair
    token = _sign_token(private_key, expires_delta=timedelta(minutes=-5))
    response = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )
    assert response.status_code == 401


def test_wrong_audience_jwt_rejected(
    client: TestClient, rsa_keypair: tuple[Any, Any]
) -> None:
    private_key, _ = rsa_keypair
    token = _sign_token(private_key, audience="api://wrong-audience")
    response = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )
    assert response.status_code == 401


def test_missing_required_role_jwt_rejected(
    client: TestClient, rsa_keypair: tuple[Any, Any]
) -> None:
    private_key, _ = rsa_keypair
    token = _sign_token(private_key, roles=[])
    response = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )
    assert response.status_code == 401


def test_legacy_kv_token_rejected_by_default_and_allowed_only_when_opted_in(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MCP_AUTH_TOKEN", "kv-transition-secret-999")

    # Disabled by default -> 401
    resp_disabled = client.post(
        "/mcp",
        headers={"Authorization": "Bearer kv-transition-secret-999"},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )
    assert resp_disabled.status_code == 401

    # Explicitly opted in -> passes
    monkeypatch.setenv("ALLOW_LEGACY_KV_TOKEN", "true")
    resp_enabled = client.post(
        "/mcp",
        headers={"Authorization": "Bearer kv-transition-secret-999"},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )
    assert resp_enabled.status_code != 401
