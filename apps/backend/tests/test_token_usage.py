import json
import logging
from collections.abc import AsyncGenerator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import pytest

from api.schemas.rag import SearchResultItem
from api.services.ai.providers.generation.gemini import (
    GeminiGenerationProvider,
    extract_gemini_usage,
)
from api.services.ai.providers.generation.openai_compatible import (
    OpenAICompatibleGenerationProvider,
    extract_openai_usage,
)
from api.services.ai.schemas.ai import GenerationRequest, GenerationResult, StreamToken
from api.services.rag.service import RAGService


def test_extract_gemini_usage_handles_present_and_missing():
    resp_with_usage = SimpleNamespace(
        usage_metadata=SimpleNamespace(
            prompt_token_count=320,
            candidates_token_count=110,
            total_token_count=430,
        )
    )
    assert extract_gemini_usage(resp_with_usage) == {
        "prompt_tokens": 320,
        "completion_tokens": 110,
        "total_tokens": 430,
    }
    assert extract_gemini_usage(SimpleNamespace(usage_metadata=None)) == {}
    assert extract_gemini_usage(object()) == {}


def test_extract_openai_usage_supports_standard_and_x_groq():
    assert extract_openai_usage(
        {"usage": {"prompt_tokens": 200, "completion_tokens": 80, "total_tokens": 280}}
    ) == {"prompt_tokens": 200, "completion_tokens": 80, "total_tokens": 280}

    assert extract_openai_usage(
        {"x_groq": {"usage": {"prompt_tokens": 150, "completion_tokens": 45}}}
    ) == {"prompt_tokens": 150, "completion_tokens": 45}

    assert extract_openai_usage({"choices": []}) == {}


async def test_gemini_stream_reads_usage_from_final_chunk():
    async def fake_stream():
        yield SimpleNamespace(text="Xin chào ", usage_metadata=None)
        yield SimpleNamespace(
            text="HUCE!",
            usage_metadata=SimpleNamespace(
                prompt_token_count=100,
                candidates_token_count=25,
                total_token_count=125,
            ),
        )

    provider = GeminiGenerationProvider(api_key="test-key", default_model="gemini-test")
    mock_client = MagicMock()
    mock_client.aio.models.generate_content_stream = AsyncMock(return_value=fake_stream())
    provider._client = mock_client

    tokens = [t async for t in provider.generate_stream(GenerationRequest(prompt="hi"))]
    assert [t.content for t in tokens if t.content] == ["Xin chào ", "HUCE!"]
    assert tokens[-1].is_final is True
    assert tokens[-1].usage == {
        "prompt_tokens": 100,
        "completion_tokens": 25,
        "total_tokens": 125,
    }


async def test_openai_stream_handles_empty_choices_usage_chunk_and_stream_options_fallback():
    # 1. Final usage chunk has choices: [] -> must NOT crash and must capture usage
    sse_lines = [
        f"data: {json.dumps({'choices': [{'delta': {'content': 'Hello '}}]})}",
        f"data: {json.dumps({'choices': [], 'usage': {'prompt_tokens': 50, 'completion_tokens': 12}})}",
        "data: [DONE]",
    ]

    class _FakeStreamResponse:
        def __init__(self, lines: list[str], status_code: int = 200):
            self._lines = lines
            self.status_code = status_code

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                req = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
                resp = httpx.Response(self.status_code, request=req)
                raise httpx.HTTPStatusError("bad request", request=req, response=resp)

        async def aiter_lines(self) -> AsyncGenerator[str, None]:
            for line in self._lines:
                yield line

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    provider = OpenAICompatibleGenerationProvider(
        provider_name="groq",
        api_key="test-key",
        default_model="llama-test",
        base_url="https://api.example.com/v1",
    )
    mock_http = MagicMock()
    mock_http.is_closed = False
    mock_http.stream.return_value = _FakeStreamResponse(sse_lines)
    provider._client = mock_http

    tokens = [t async for t in provider.generate_stream(GenerationRequest(prompt="hi"))]
    assert [t.content for t in tokens if t.content] == ["Hello "]
    assert tokens[-1].is_final is True
    assert tokens[-1].usage == {"prompt_tokens": 50, "completion_tokens": 12}

    # 2. Provider rejects stream_options with 400 -> retries without stream_options and yields usage=None
    mock_http.stream.reset_mock()
    fallback_lines = [
        f"data: {json.dumps({'choices': [{'delta': {'content': 'Fallback OK'}}]})}",
        "data: [DONE]",
    ]
    mock_http.stream.side_effect = [
        _FakeStreamResponse([], status_code=400),
        _FakeStreamResponse(fallback_lines, status_code=200),
    ]
    tokens_fb = [t async for t in provider.generate_stream(GenerationRequest(prompt="hi"))]
    assert [t.content for t in tokens_fb if t.content] == ["Fallback OK"]
    assert tokens_fb[-1].is_final is True
    assert tokens_fb[-1].usage is None
    assert mock_http.stream.call_count == 2
    assert "stream_options" in mock_http.stream.call_args_list[0].kwargs["json"]
    assert "stream_options" not in mock_http.stream.call_args_list[1].kwargs["json"]


async def test_rag_service_logs_token_usage_and_persists_nullable_usage(
    caplog: pytest.LogCaptureFixture,
):
    fake_retriever = AsyncMock()
    fake_retriever.search.return_value = [
        SearchResultItem(
            id=str(uuid4()),
            document_id=uuid4(),
            title="Quy chế đào tạo",
            chunk_index=0,
            content="Điều 1: Quy định chung.",
            score=0.9,
            page_number=1,
            metadata={},
        )
    ]

    fake_gen = MagicMock()
    fake_gen.generate = AsyncMock(
        return_value=GenerationResult(
            text="Theo [1], quy định chung.",
            provider="gemini",
            model="gemini-test",
            usage={"prompt_tokens": 410, "completion_tokens": 55},
        )
    )

    async def fake_stream(req):
        yield StreamToken(content="Theo [1].", provider="groq", model="llama-test")
        yield StreamToken(content="", provider="groq", model="llama-test", is_final=True, usage=None)

    fake_gen.generate_stream = fake_stream

    svc = RAGService(
        embedder=MagicMock(),
        vector_store=MagicMock(),
        generation_manager=fake_gen,
        retriever=fake_retriever,
        enable_adjacent_expansion=False,
    )

    with caplog.at_level(logging.INFO, logger="huce_kms.rag.service"):
        await svc.query("Quy định chung là gì?")
    assert any("prompt_tokens=410 completion_tokens=55" in rec.message for rec in caplog.records)

    caplog.clear()
    with (
        caplog.at_level(logging.INFO, logger="huce_kms.rag.service"),
        patch.object(RAGService, "_persist_chat_turn", new_callable=AsyncMock) as mock_persist,
    ):
        mock_persist.return_value = None
        _ = [
            chunk
            async for chunk in svc.stream_query(
                "Quy định chung là gì?",
                conversation_id=uuid4(),
                user_id=uuid4(),
            )
        ]

    assert any(
        "provider=groq model=llama-test" in rec.message
        and "prompt_tokens=n/a completion_tokens=n/a" in rec.message
        for rec in caplog.records
    )
    mock_persist.assert_awaited_once()
    kwargs = mock_persist.await_args.kwargs
    assert kwargs["provider"] == "groq"
    assert kwargs["model"] == "llama-test"
    assert kwargs["prompt_tokens"] is None
    assert kwargs["completion_tokens"] is None
