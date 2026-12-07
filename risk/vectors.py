"""Production Vector Store and Azure AI Foundry text-embedding-3-small (768d) client.

Zero-mock production implementation:
- Calls Azure AI Foundry / Azure OpenAI embeddings REST API with dimensions=768
  (matches existing PostgreSQL pgvector(768) schema with zero migration).
- Retries transient 429 / 5xx responses with exponential backoff.
- Uses AZURE_OPENAI_API_KEY or Entra ID (AzureCliCredential -> DefaultAzureCredential).
- Never silently falls back to fake hash embeddings when unconfigured.
"""

import asyncio
import json
import logging
import os
from typing import Any, Protocol
import asyncpg
import httpx

from risk.models import SearchResult, VectorDocument

logger = logging.getLogger("risk.vectors")

DEFAULT_EMBEDDING_DIM = 768
DEFAULT_EMBEDDING_DEPLOYMENT = "text-embedding-3-small"
DEFAULT_API_VERSION = "2024-10-21"


class EmbeddingProvider(Protocol):
    """Protocol for 768-dim text embedding generation (enables clean unit-test injection)."""

    async def embed_text(self, text: str) -> list[float]:
        """Generate a 768-dimensional embedding vector for a single text string."""
        ...

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Generate 768-dimensional embedding vectors for a batch of texts."""
        ...


class AzureFoundryEmbeddingClient:
    """Async Azure AI Foundry / Azure OpenAI embedding client (text-embedding-3-small, 768d)."""

    def __init__(
        self,
        endpoint: str | None = None,
        deployment: str | None = None,
        api_version: str | None = None,
        api_key: str | None = None,
        dimensions: int = DEFAULT_EMBEDDING_DIM,
        timeout_seconds: float = 20.0,
        max_retries: int = 3,
    ) -> None:
        self.endpoint: str = (
            endpoint or os.getenv("AZURE_OPENAI_ENDPOINT") or ""
        ).strip().rstrip("/")
        self.deployment: str = (
            deployment
            or os.getenv("AZURE_EMBEDDING_DEPLOYMENT")
            or DEFAULT_EMBEDDING_DEPLOYMENT
        ).strip()
        self.api_version: str = (
            api_version or os.getenv("AZURE_OPENAI_API_VERSION") or DEFAULT_API_VERSION
        ).strip()
        self._api_key: str = (api_key or os.getenv("AZURE_OPENAI_API_KEY") or "").strip()
        self.dimensions = dimensions
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._cached_bearer_token: str | None = None

    def _build_headers(self) -> dict[str, str]:
        if self._api_key:
            return {"api-key": self._api_key, "Content-Type": "application/json"}

        if not self._cached_bearer_token:
            from azure.identity import (
                AzureCliCredential,
                ChainedTokenCredential,
                DefaultAzureCredential,
            )

            credential = ChainedTokenCredential(
                AzureCliCredential(process_timeout=90),
                DefaultAzureCredential(),
            )
            token = credential.get_token("https://cognitiveservices.azure.com/.default")
            self._cached_bearer_token = token.token

        return {
            "Authorization": f"Bearer {self._cached_bearer_token}",
            "Content-Type": "application/json",
        }

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Call Azure AI Foundry /embeddings endpoint with retries on 429/5xx."""
        if not texts:
            return []

        if not self.endpoint:
            raise RuntimeError(
                "AZURE_OPENAI_ENDPOINT is not configured; cannot generate production embeddings."
            )

        url = (
            f"{self.endpoint}/openai/deployments/{self.deployment}"
            f"/embeddings?api-version={self.api_version}"
        )
        cleaned_inputs = [t.strip() if t and t.strip() else "empty" for t in texts]
        payload = {"input": cleaned_inputs, "dimensions": self.dimensions}

        last_error: Exception | None = None
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    headers = self._build_headers()
                    resp = await client.post(url, headers=headers, json=payload)
                    if resp.status_code == 401 and not self._api_key and attempt == 0:
                        # Refresh cached Entra token once on 401
                        self._cached_bearer_token = None
                        continue
                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                        backoff = float(2**attempt)
                        logger.warning(
                            "Embedding API returned HTTP %s (attempt %d/%d); backing off %.1fs",
                            resp.status_code,
                            attempt + 1,
                            self.max_retries,
                            backoff,
                        )
                        await asyncio.sleep(backoff)
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    items = sorted(data["data"], key=lambda x: int(x["index"]))
                    vectors: list[list[float]] = []
                    for item in items:
                        vec = [float(v) for v in item["embedding"]]
                        if len(vec) != self.dimensions:
                            raise ValueError(
                                f"Expected {self.dimensions}-dim embedding, got {len(vec)}."
                            )
                        vectors.append(vec)
                    return vectors
                except (httpx.HTTPError, ValueError, KeyError) as exc:
                    last_error = exc
                    if attempt < self.max_retries:
                        await asyncio.sleep(float(2**attempt))
                        continue
                    raise

        raise RuntimeError(f"Embedding generation failed after retries: {last_error}")

    async def embed_text(self, text: str) -> list[float]:
        """Generate a single 768-dimensional embedding vector."""
        if not text or not text.strip():
            return [0.0] * self.dimensions
        batch = await self.embed_batch([text])
        return batch[0]


# Global injectable embedding provider
_embedding_client: EmbeddingProvider | None = None


def get_embedding_client() -> EmbeddingProvider:
    """Return active production embedding provider."""
    global _embedding_client
    if _embedding_client is None:
        _embedding_client = AzureFoundryEmbeddingClient()
    return _embedding_client


def set_embedding_client(client: EmbeddingProvider | None) -> None:
    """Override active embedding provider (used by unit tests)."""
    global _embedding_client
    _embedding_client = client


async def embed_text(text: str) -> list[float]:
    """Convenience async helper calling the active EmbeddingProvider."""
    return await get_embedding_client().embed_text(text)


def format_pgvector(embedding: list[float]) -> str:
    """Format a float list into PostgreSQL pgvector literal string '[v1,v2,...]'."""
    return "[" + ",".join(f"{x:.6f}" for x in embedding) + "]"


class VectorStore:
    """Manages pgvector persistence and cosine similarity queries."""

    def __init__(
        self,
        conn: asyncpg.Connection,
        embedding_client: EmbeddingProvider | None = None,
    ) -> None:
        self.conn = conn
        self.embedding_client = embedding_client

    async def _embed(self, text: str) -> list[float]:
        provider = self.embedding_client or get_embedding_client()
        return await provider.embed_text(text)

    async def upsert_document(self, doc: VectorDocument) -> int:
        """Insert or replace a remediation intelligence document with its 768-dim embedding."""
        combined_text = f"{doc.title}\n{doc.content}"
        embedding = await self._embed(combined_text)
        pg_vec_str = format_pgvector(embedding)

        meta = dict(doc.metadata)
        meta["doc_id"] = doc.doc_id
        meta["title"] = doc.title
        meta_json = json.dumps(meta, sort_keys=True)

        await self.conn.execute(
            """
            DELETE FROM embeddings
            WHERE tenant_id = $1 AND metadata->>'doc_id' = $2;
            """,
            doc.tenant_id,
            doc.doc_id,
        )

        row = await self.conn.fetchrow(
            """
            INSERT INTO embeddings (
                tenant_id, ci_id, service_name, doc_type, content, embedding, metadata
            ) VALUES ($1, $2, $3, $4, $5, $6::vector, $7::jsonb)
            RETURNING id;
            """,
            doc.tenant_id,
            doc.ci_id,
            doc.service_name,
            doc.doc_type,
            doc.content,
            pg_vec_str,
            meta_json,
        )
        return int(row["id"])

    async def search_similar(
        self,
        query_text: str,
        tenant_id: str = "t1",
        k: int = 3,
        doc_types: list[str] | None = None,
    ) -> list[SearchResult]:
        """Perform cosine similarity search (<=>) against pgvector embeddings."""
        query_vec = await self._embed(query_text)
        pg_vec_str = format_pgvector(query_vec)

        if doc_types:
            rows = await self.conn.fetch(
                """
                SELECT id, tenant_id, doc_type, content, service_name, ci_id, metadata,
                       1.0 - (embedding <=> $1::vector) AS similarity
                FROM embeddings
                WHERE tenant_id = $2 AND doc_type = ANY($3::text[])
                ORDER BY embedding <=> $1::vector
                LIMIT $4;
                """,
                pg_vec_str,
                tenant_id,
                doc_types,
                k,
            )
        else:
            rows = await self.conn.fetch(
                """
                SELECT id, tenant_id, doc_type, content, service_name, ci_id, metadata,
                       1.0 - (embedding <=> $1::vector) AS similarity
                FROM embeddings
                WHERE tenant_id = $2
                ORDER BY embedding <=> $1::vector
                LIMIT $3;
                """,
                pg_vec_str,
                tenant_id,
                k,
            )

        results: list[SearchResult] = []
        for r in rows:
            raw_meta = r["metadata"]
            parsed_meta: dict[str, Any] = (
                json.loads(raw_meta) if isinstance(raw_meta, str) else dict(raw_meta or {})
            )
            results.append(
                SearchResult(
                    id=int(r["id"]),
                    tenant_id=str(r["tenant_id"]),
                    doc_type=str(r["doc_type"]),
                    content=str(r["content"]),
                    service_name=r["service_name"],
                    ci_id=r["ci_id"],
                    metadata=parsed_meta,
                    similarity=round(float(r["similarity"]), 4),
                )
            )
        return results
