"""Production Entra ID OAuth 2.0 JWT authentication and tenant resolution middleware.

Hard Safety Rule 2: Never log or print secret/token values.
Hard Safety Rule 6: tenant_id comes strictly from verified JWT claims (or explicit
Key Vault secret during non-prod transition), never from tool arguments.
Zero POC backdoors: test-token-* and MCP_ENV=test bypasses are permanently removed.
"""

import contextvars
import hmac
import logging
import os
from typing import Any, Callable, Optional
import jwt
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

logger = logging.getLogger(__name__)

# Scoped context variables for tenant isolation and auditing across async execution
tenant_context: contextvars.ContextVar[str] = contextvars.ContextVar("current_tenant", default="")
actor_context: contextvars.ContextVar[str] = contextvars.ContextVar("current_actor", default="unknown")


def get_current_tenant() -> str:
    """Return the authenticated tenant_id for the current async task context."""
    tenant = tenant_context.get()
    if not tenant:
        raise PermissionError("Unauthenticated request: no active tenant context found.")
    return tenant


def get_current_actor() -> str:
    """Return the authenticated caller identity for auditing."""
    return actor_context.get() or "unknown"


def load_expected_kv_token() -> Optional[str]:
    """Load the Key Vault MCP Bearer token only when legacy transition mode is opted in."""
    token = os.getenv("MCP_AUTH_TOKEN")
    if token and token.strip():
        return token.strip()

    token_file = os.getenv("MCP_AUTH_TOKEN_FILE", "/mnt/secrets-store/mcp-auth-token")
    if os.path.exists(token_file):
        try:
            with open(token_file, "r", encoding="utf-8") as f:
                val = f.read().strip()
                if val:
                    return val
        except Exception as e:
            logger.warning("Failed to read token file %s: %s", token_file, type(e).__name__)
    return None


class EntraJWTValidator:
    """Cryptographically verifies Microsoft Entra ID RS256 JWTs using OIDC JWKS."""

    def __init__(
        self,
        entra_tenant_id: Optional[str] = None,
        audience: Optional[str] = None,
        required_role: Optional[str] = None,
        default_tenant_id: str = "t1",
        jwks_url: Optional[str] = None,
        static_public_key: Optional[Any] = None,
    ) -> None:
        self.entra_tenant_id: str = (
            entra_tenant_id
            or os.getenv("ENTRA_TENANT_ID")
            or "0c0696f6-cda5-4908-bedf-af3381b78d93"
        ).strip()
        self.audience: str = (
            audience or os.getenv("ENTRA_AUDIENCE") or "api://context-graph-mcp"
        ).strip()
        self.required_role: str = (
            required_role
            if required_role is not None
            else (os.getenv("ENTRA_REQUIRED_ROLE") or "")
        ).strip()
        self.default_tenant_id = default_tenant_id
        self.jwks_url: str = (
            jwks_url
            or os.getenv("ENTRA_JWKS_URL")
            or f"https://login.microsoftonline.com/{self.entra_tenant_id}/discovery/v2.0/keys"
        )
        self._static_public_key = static_public_key
        self._jwks_client: Optional[jwt.PyJWKClient] = None

    @property
    def allowed_issuers(self) -> list[str]:
        return [
            f"https://login.microsoftonline.com/{self.entra_tenant_id}/v2.0",
            f"https://sts.windows.net/{self.entra_tenant_id}/",
        ]

    def _get_verification_key(self, token: str) -> Any:
        if self._static_public_key is not None:
            return self._static_public_key
        if self._jwks_client is None:
            self._jwks_client = jwt.PyJWKClient(self.jwks_url, cache_keys=True, lifespan=3600)
        return self._jwks_client.get_signing_key_from_jwt(token).key

    def validate(self, token: str) -> tuple[str, str]:
        """Validate JWT and return (tenant_id, actor). Raises jwt.PyJWTError / ValueError on failure."""
        key = self._get_verification_key(token)
        claims: dict[str, Any] = jwt.decode(
            token,
            key=key,
            algorithms=["RS256"],
            audience=self.audience,
            issuer=self.allowed_issuers,
            options={"require": ["exp", "iss", "aud"]},
        )

        # Enforce required RBAC role claim if configured
        if self.required_role:
            roles = claims.get("roles") or []
            if isinstance(roles, str):
                roles = [roles]
            if self.required_role not in roles:
                raise PermissionError(f"Token missing required role '{self.required_role}'.")

        # Extract tenant_id strictly from verified claims
        raw_tenant = claims.get("tenant_id")
        if isinstance(raw_tenant, str) and raw_tenant.strip():
            resolved_tenant = raw_tenant.strip()
        elif claims.get("tid") == self.entra_tenant_id:
            resolved_tenant = self.default_tenant_id
        else:
            raise PermissionError("Token does not contain an authorized tenant_id or tid claim.")

        actor = str(
            claims.get("azp")
            or claims.get("appid")
            or claims.get("preferred_username")
            or claims.get("oid")
            or claims.get("sub")
            or "entra-principal"
        )
        return resolved_tenant, actor


# Global injectable validator (used by unit tests with ephemeral RSA keys)
_jwt_validator: Optional[EntraJWTValidator] = None


def get_jwt_validator() -> EntraJWTValidator:
    """Return active EntraJWTValidator instance."""
    global _jwt_validator
    if _jwt_validator is None:
        _jwt_validator = EntraJWTValidator()
    return _jwt_validator


def set_jwt_validator(validator: Optional[EntraJWTValidator]) -> None:
    """Override active EntraJWTValidator (for dependency injection / unit tests)."""
    global _jwt_validator
    _jwt_validator = validator


class BearerAuthMiddleware(BaseHTTPMiddleware):
    """Starlette middleware enforcing Entra ID JWT auth and tenant isolation (zero backdoors)."""

    def __init__(self, app: Any, default_tenant: str = "t1") -> None:
        super().__init__(app)
        self.default_tenant = default_tenant

    async def dispatch(self, request: Request, call_next: Callable[[Request], Any]) -> Response:
        path = request.url.path
        if path in ("/healthz", "/health", "/ready"):
            return await call_next(request)  # type: ignore[no-any-return]

        auth_header = request.headers.get("Authorization")
        if not auth_header or not auth_header.startswith("Bearer "):
            return JSONResponse(
                status_code=401,
                content={
                    "error": "Unauthorized",
                    "detail": "Missing or malformed Authorization header with Bearer token.",
                },
                headers={"WWW-Authenticate": "Bearer"},
            )

        token = auth_header[7:].strip()
        if not token:
            return JSONResponse(
                status_code=401,
                content={"error": "Unauthorized", "detail": "Empty Bearer token."},
                headers={"WWW-Authenticate": "Bearer"},
            )

        resolved_tenant: Optional[str] = None
        actor = "unknown"

        # 1. Primary production path: Cryptographic Entra ID RS256 JWT validation
        if token.count(".") == 2:
            try:
                validator = get_jwt_validator()
                resolved_tenant, actor = validator.validate(token)
            except (jwt.PyJWTError, PermissionError, ValueError) as exc:
                logger.warning("Rejected invalid JWT on path %s: %s", path, type(exc).__name__)
                return JSONResponse(
                    status_code=401,
                    content={"error": "Unauthorized", "detail": "Invalid or expired Bearer token."},
                    headers={"WWW-Authenticate": "Bearer"},
                )
        # 2. Optional non-prod transition path (must be explicitly enabled via ALLOW_LEGACY_KV_TOKEN=true)
        elif os.getenv("ALLOW_LEGACY_KV_TOKEN", "false").lower() == "true":
            expected_token = load_expected_kv_token()
            if expected_token and hmac.compare_digest(token, expected_token):
                resolved_tenant = self.default_tenant
                actor = "kv-transition-client"

        if not resolved_tenant:
            logger.warning("Rejected invalid Bearer token on path %s", path)
            return JSONResponse(
                status_code=401,
                content={"error": "Unauthorized", "detail": "Invalid or expired Bearer token."},
                headers={"WWW-Authenticate": "Bearer"},
            )

        t_token = tenant_context.set(resolved_tenant)
        a_token = actor_context.set(actor)
        try:
            return await call_next(request)  # type: ignore[no-any-return]
        finally:
            tenant_context.reset(t_token)
            actor_context.reset(a_token)
