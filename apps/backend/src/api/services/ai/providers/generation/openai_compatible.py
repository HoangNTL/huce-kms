import json
import logging
from collections.abc import AsyncGenerator
import httpx

from api.core.config import settings
from api.services.ai.fallback.error_classifier import ErrorClassifier
from api.services.ai.interfaces.generation import BaseGenerationProvider
from api.services.ai.schemas.ai import (
    GenerationRequest,
    GenerationResult,
    StreamToken,
)

logger = logging.getLogger("huce_kms.ai.openai_compatible")


def extract_openai_usage(payload: dict) -> dict[str, int]:
    """Extract token usage counts from OpenAI-compatible/Groq/OpenRouter payloads without estimating."""
    raw_usage = payload.get("usage")
    if not isinstance(raw_usage, dict):
        x_groq = payload.get("x_groq")
        if isinstance(x_groq, dict) and isinstance(x_groq.get("usage"), dict):
            raw_usage = x_groq["usage"]
        else:
            return {}
    usage: dict[str, int] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        val = raw_usage.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            usage[key] = val
    return usage


class OpenAICompatibleGenerationProvider(BaseGenerationProvider):
    """Shared generation adapter for OpenAI-compatible chat completion APIs."""

    def __init__(
        self,
        provider_name: str,
        api_key: str | None,
        default_model: str,
        base_url: str,
        timeout: float = 30.0,
        extra_headers: dict[str, str] | None = None,
    ):
        self.provider_name = provider_name
        self.api_key = api_key
        self.default_model = default_model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.extra_headers = extra_headers or {}
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self.timeout)
        return self._client

    def is_available(self) -> bool:
        return bool(self.api_key)

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        headers.update(self.extra_headers)
        return headers

    def _build_payload(
        self,
        request: GenerationRequest,
        model: str,
        stream: bool,
        *,
        include_usage: bool = False,
    ) -> dict:
        messages = []
        if request.system_instruction:
            messages.append({"role": "system", "content": request.system_instruction})
        messages.append({"role": "user", "content": request.prompt})
        payload: dict = {
            "model": model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "stream": stream,
        }
        if stream and include_usage:
            payload["stream_options"] = {"include_usage": True}
        return payload

    def _classify_error(self, exc: Exception, model: str, action: str) -> Exception:
        status_code = getattr(getattr(exc, "response", None), "status_code", None)
        classified = ErrorClassifier.classify(
            self.provider_name, exc, model=model, status_code=status_code
        )
        logger.warning("[%s] %s failed: %s", self.__class__.__name__, action, classified)
        return classified

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        model = request.model or self.default_model
        try:
            res = await self.client.post(
                f"{self.base_url}/chat/completions",
                headers=self._build_headers(),
                json=self._build_payload(request, model, stream=False),
            )
            res.raise_for_status()
            data = res.json()
            choices = data.get("choices", [])
            text = choices[0].get("message", {}).get("content", "") if choices else ""
            return GenerationResult(
                text=text,
                provider=self.provider_name,
                model=model,
                finish_reason=choices[0].get("finish_reason") if choices else None,
                usage=extract_openai_usage(data),
            )
        except Exception as exc:
            raise self._classify_error(exc, model, "Generate") from exc

    async def _stream_once(
        self,
        request: GenerationRequest,
        model: str,
        *,
        include_usage: bool,
    ) -> AsyncGenerator[StreamToken, None]:
        last_usage: dict[str, int] = {}
        async with self.client.stream(
            "POST",
            f"{self.base_url}/chat/completions",
            headers=self._build_headers(),
            json=self._build_payload(request, model, stream=True, include_usage=include_usage),
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                line = line.strip()
                if not line.startswith("data: "):
                    continue
                data_str = line[6:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if not isinstance(chunk, dict):
                    continue
                chunk_usage = extract_openai_usage(chunk)
                if chunk_usage:
                    last_usage = chunk_usage
                choices = chunk.get("choices") or []
                if not choices or not isinstance(choices[0], dict):
                    continue
                delta = choices[0].get("delta") or {}
                content = delta.get("content", "") if isinstance(delta, dict) else ""
                if content:
                    yield StreamToken(
                        content=content,
                        provider=self.provider_name,
                        model=model,
                        is_final=False,
                    )

        yield StreamToken(
            content="",
            provider=self.provider_name,
            model=model,
            is_final=True,
            usage=last_usage or None,
        )

    async def generate_stream(
        self, request: GenerationRequest
    ) -> AsyncGenerator[StreamToken, None]:
        model = request.model or self.default_model
        yielded_any = False
        try:
            async for token in self._stream_once(request, model, include_usage=True):
                if token.content:
                    yielded_any = True
                yield token
        except httpx.HTTPStatusError as exc:
            # Some OpenAI-compatible gateways reject stream_options with 400/422; fallback safely without usage
            if not yielded_any and exc.response is not None and exc.response.status_code in (400, 422):
                logger.info(
                    "[%s] Provider rejected stream_options (HTTP %d); retrying stream without usage metadata.",
                    self.__class__.__name__,
                    exc.response.status_code,
                )
                try:
                    async for token in self._stream_once(request, model, include_usage=False):
                        yield token
                    return
                except Exception as retry_exc:
                    raise self._classify_error(retry_exc, model, "Streaming") from retry_exc
            raise self._classify_error(exc, model, "Streaming") from exc
        except Exception as exc:
            raise self._classify_error(exc, model, "Streaming") from exc


class GroqGenerationProvider(OpenAICompatibleGenerationProvider):
    """Groq LLM generation adapter via OpenAI-compatible REST API."""

    def __init__(
        self,
        api_key: str | None = None,
        default_model: str | None = None,
        base_url: str = "https://api.groq.com/openai/v1",
        timeout: float = 30.0,
    ):
        super().__init__(
            provider_name="groq",
            api_key=api_key or getattr(settings, "GROQ_API_KEY", None),
            default_model=default_model or getattr(settings, "GROQ_MODEL", "llama-3.3-70b-versatile"),
            base_url=base_url,
            timeout=timeout,
        )


class OpenRouterGenerationProvider(OpenAICompatibleGenerationProvider):
    """OpenRouter multi-model LLM gateway adapter via OpenAI-compatible REST API."""

    def __init__(
        self,
        api_key: str | None = None,
        default_model: str | None = None,
        base_url: str = "https://openrouter.ai/api/v1",
        timeout: float = 35.0,
    ):
        super().__init__(
            provider_name="openrouter",
            api_key=api_key or getattr(settings, "OPENROUTER_API_KEY", None),
            default_model=default_model or getattr(settings, "OPENROUTER_MODEL", "deepseek/deepseek-chat"),
            base_url=base_url,
            timeout=timeout,
            extra_headers={
                "HTTP-Referer": "https://huce.edu.vn",
                "X-Title": "HUCE KMS Academic Assistant",
            },
        )
