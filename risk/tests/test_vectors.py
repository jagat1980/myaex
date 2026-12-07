"""Unit tests for AzureFoundryEmbeddingClient (text-embedding-3-small, 768d) and VectorStore."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
import httpx
import pytest

from risk.models import VectorDocument
from risk.vectors import AzureFoundryEmbeddingClient, VectorStore, format_pgvector


class StubEmbeddingProvider:
    async def embed_text(self, text: str) -> list[float]:
        return [0.01] * 768

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [[0.01] * 768 for _ in texts]


def test_format_pgvector() -> None:
    formatted = format_pgvector([0.1, -0.25, 0.5])
    assert formatted == "[0.100000,-0.250000,0.500000]"


@pytest.mark.asyncio
async def test_embedding_client_fails_loudly_without_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AZURE_OPENAI_ENDPOINT", raising=False)
    client = AzureFoundryEmbeddingClient(endpoint="")
    with pytest.raises(RuntimeError, match="AZURE_OPENAI_ENDPOINT is not configured"):
        await client.embed_text("high cpu alert")


@pytest.mark.asyncio
async def test_embedding_client_returns_768d_vector() -> None:
    client = AzureFoundryEmbeddingClient(
        endpoint="https://myaifoundryus.openai.azure.com",
        deployment="text-embedding-3-small",
        api_key="test-key",
    )
    fake_response = MagicMock(spec=httpx.Response)
    fake_response.status_code = 200
    fake_response.json.return_value = {
        "data": [{"index": 0, "embedding": [0.05] * 768}]
    }
    fake_response.raise_for_status.return_value = None

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=fake_response) as m:
        vec = await client.embed_text("wuauserv hung 100% CPU")
        assert len(vec) == 768
        assert vec[0] == 0.05
        called_kwargs: dict[str, Any] = m.call_args.kwargs
        assert called_kwargs["json"]["dimensions"] == 768


@pytest.mark.asyncio
async def test_embedding_client_empty_text_returns_zero_vector() -> None:
    client = AzureFoundryEmbeddingClient(
        endpoint="https://myaifoundryus.openai.azure.com",
        api_key="test-key",
    )
    vec = await client.embed_text("   ")
    assert len(vec) == 768
    assert all(v == 0.0 for v in vec)


@pytest.mark.asyncio
async def test_vector_store_upsert_and_search() -> None:
    conn = AsyncMock()
    conn.fetchrow.return_value = {"id": 42}
    conn.fetch.return_value = [
        {
            "id": 42,
            "tenant_id": "t1",
            "doc_type": "incident",
            "content": "wuauserv hung on mypcpoc",
            "service_name": "POC-Portal",
            "ci_id": None,
            "metadata": '{"doc_id": "INC-1002", "title": "High CPU"}',
            "similarity": 0.9123,
        }
    ]

    store = VectorStore(conn=conn, embedding_client=StubEmbeddingProvider())
    doc = VectorDocument(
        doc_id="INC-1002",
        doc_type="incident",
        title="High CPU",
        content="wuauserv hung on mypcpoc",
        service_name="POC-Portal",
    )
    inserted_id = await store.upsert_document(doc)
    assert inserted_id == 42

    results = await store.search_similar("wuauserv high cpu", tenant_id="t1", k=3)
    assert len(results) == 1
    assert results[0].metadata["doc_id"] == "INC-1002"
    assert results[0].similarity == 0.9123
