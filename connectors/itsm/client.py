"""Read-only ServiceNow Table API client.

Hard Safety Rule 2: Never log or print credentials.
Hard Safety Rule 3: Strictly GET-only; any other HTTP method raises PermissionError.
"""

import asyncio
import json
import logging
import os
from typing import Any
import httpx

from connectors.itsm.models import ServiceNowCredentials

logger = logging.getLogger("connector.itsm.client")


def load_servicenow_credentials(
    default_url: str = "https://dev503536.service-now.com",
) -> ServiceNowCredentials:
    """Load ServiceNow credentials from env var or Key Vault CSI secret mount."""
    raw = os.getenv("ITSM_CREDENTIALS_JSON") or os.getenv("ITSM_CREDENTIALS")
    secret_file = os.getenv("ITSM_CREDENTIALS_FILE", "/mnt/secrets-store/itsm-credentials")

    if not raw and os.path.exists(secret_file):
        with open(secret_file, "r", encoding="utf-8") as f:
            raw = f.read().strip()

    url = (os.getenv("ITSM_INSTANCE_URL") or default_url).strip().rstrip("/")
    username = (os.getenv("ITSM_USERNAME") or "").strip()
    password = (os.getenv("ITSM_PASSWORD") or "").strip()

    if raw:
        text = raw.strip()
        if text.startswith("{"):
            parsed = json.loads(text)
            url = str(parsed.get("url") or url).strip().rstrip("/")
            username = str(parsed.get("username") or parsed.get("user") or username).strip()
            password = str(parsed.get("password") or parsed.get("pass") or password).strip()
        elif ":" in text:
            u_part, p_part = text.split(":", 1)
            username = username or u_part.strip()
            password = password or p_part.strip()

    if not username or not password:
        raise RuntimeError(
            "ServiceNow credentials missing (expected JSON with username/password in "
            "ITSM_CREDENTIALS_JSON or /mnt/secrets-store/itsm-credentials)."
        )

    return ServiceNowCredentials(url=url, username=username, password=password)


class ServiceNowReadOnlyClient:
    """Async GET-only ServiceNow Table API client with pagination and exponential backoff."""

    def __init__(
        self,
        credentials: ServiceNowCredentials,
        timeout_seconds: float = 30.0,
        max_retries: int = 3,
        page_size: int = 100,
    ) -> None:
        self.base_url = credentials.url.rstrip("/")
        self._auth = httpx.BasicAuth(credentials.username, credentials.password)
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.page_size = page_size
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "ServiceNowReadOnlyClient":
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            auth=self._auth,
            headers={"Accept": "application/json"},
            timeout=self.timeout_seconds,
        )
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _request(self, method: str, path: str, params: dict[str, Any]) -> dict[str, Any]:
        """Execute a strictly GET-only HTTP request with exponential backoff on 429/5xx."""
        if method.upper() != "GET":
            raise PermissionError(
                f"Hard Safety Rule 3 violation: ServiceNow connector is strictly read-only "
                f"(attempted {method.upper()})."
            )

        if self._client is None:
            raise RuntimeError("ServiceNowReadOnlyClient must be used as an async context manager.")

        for attempt in range(self.max_retries + 1):
            resp = await self._client.get(path, params=params)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                retry_after = resp.headers.get("Retry-After")
                wait_sec = float(retry_after) if (retry_after and retry_after.isdigit()) else float(2**attempt)
                logger.warning(
                    "ServiceNow GET %s returned HTTP %s (attempt %d/%d); retrying in %.1fs",
                    path,
                    resp.status_code,
                    attempt + 1,
                    self.max_retries,
                    wait_sec,
                )
                await asyncio.sleep(wait_sec)
                continue
            resp.raise_for_status()
            return dict(resp.json())

        raise RuntimeError(f"ServiceNow GET {path} exhausted retries.")

    async def fetch_table(
        self,
        table: str,
        *,
        watermark: str | None = None,
        max_records: int = 500,
        fields: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Paginate through a ServiceNow table using GET-only incremental queries."""
        records: list[dict[str, Any]] = []
        offset = 0

        while len(records) < max_records:
            batch_limit = min(self.page_size, max_records - len(records))
            params: dict[str, Any] = {
                "sysparm_limit": batch_limit,
                "sysparm_offset": offset,
                "sysparm_display_value": "all",
                "sysparm_exclude_reference_link": "true",
            }
            if watermark:
                params["sysparm_query"] = f"sys_updated_on>{watermark}^ORDERBYsys_updated_on"
            else:
                params["sysparm_query"] = "ORDERBYsys_updated_on"
            if fields:
                params["sysparm_fields"] = ",".join(fields)

            data = await self._request("GET", f"/api/now/table/{table}", params=params)
            batch = data.get("result") or []
            if not isinstance(batch, list) or not batch:
                break

            records.extend(batch)
            if len(batch) < batch_limit:
                break
            offset += len(batch)

        return records
