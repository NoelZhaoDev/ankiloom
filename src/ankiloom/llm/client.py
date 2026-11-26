from __future__ import annotations

import json
import logging
import re
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, Field, ValidationError

from ankiloom.config import LLMConfig, LLMProviderConfig
from ankiloom.models import ErrorCode, ExampleCandidate

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_CODE_FENCE_SEARCH_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_REASONING_BLOCK_RE = re.compile(
    r"<(think|thinking|reasoning|thought|analysis)\b[^>]*>.*?</\1>",
    re.DOTALL | re.IGNORECASE,
)
_ORPHAN_REASONING_CLOSE_RE = re.compile(
    r"</(?:think|thinking|reasoning|thought|analysis)>",
    re.IGNORECASE,
)
_ZERO_WIDTH_RE = re.compile(r"[\ufeff\u200b\u200c\u200d\u2060]")
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


class LLMRequestError(RuntimeError):
    """Raised when an upstream LLM HTTP request fails (network, timeout, or non-2xx status)."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "",
        status_code: int | None = None,
        is_timeout: bool = False,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.is_timeout = is_timeout


class LLMFormatError(RuntimeError):
    """Raised when an LLM fails Pydantic JSON validation after exhausting retries (E-LLM-FMT)."""

    def __init__(self, message: str, *, last_raw_output: str = "") -> None:
        super().__init__(message)
        self.error_code = ErrorCode.E_LLM_FMT
        self.last_raw_output = last_raw_output


class GeneratedExampleItem(BaseModel):
    text: str = Field(min_length=1)
    translation: str = ""


class GeneratedExampleList(BaseModel):
    examples: list[GeneratedExampleItem] = Field(min_length=1)


def _extract_http_error_detail(resp: httpx.Response) -> str:
    try:
        payload = resp.json()
    except ValueError:
        payload = None

    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"]).strip()
        if isinstance(err, str) and err.strip():
            return err.strip()
        for key in ("detail", "message"):
            val = payload.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()

    text = resp.text.strip()
    return text[:300] if text else resp.reason_phrase or f"HTTP {resp.status_code}"


def _extract_first_json_value(text: str) -> tuple[int, str] | None:
    decoder = json.JSONDecoder()
    for opener in ("{", "["):
        pos = text.find(opener)
        while pos != -1:
            try:
                _, end = decoder.raw_decode(text, pos)
                return pos, text[pos:end].strip()
            except ValueError:
                pos = text.find(opener, pos + 1)
    return None


def _strip_json_fences(raw_text: str) -> str:
    """Clean LLM output by stripping reasoning tags, zero-width chars, markdown fences, and prose."""
    cleaned = _ZERO_WIDTH_RE.sub("", raw_text).strip()
    if not cleaned:
        return ""

    # 1. Remove reasoning/thinking tags emitted by thinking models (Qwen3, DeepSeek-R1, etc.)
    cleaned = _REASONING_BLOCK_RE.sub("", cleaned).strip()
    # Handle stray closing tags when the opening tag lived in the model chat template
    last_close: re.Match[str] | None = None
    for m in _ORPHAN_REASONING_CLOSE_RE.finditer(cleaned):
        last_close = m
    if last_close is not None:
        cleaned = cleaned[last_close.end() :].strip()

    # 2. Extract content inside markdown ```json ... ``` fences (even if wrapped in prose)
    fence_match = _CODE_FENCE_SEARCH_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    # 3. Fast path: already valid JSON
    try:
        json.loads(cleaned)
        return cleaned
    except ValueError:
        pass

    # 4. Extract outermost valid JSON object/array, preferring original over trailing-comma-repaired
    #    unless repair unlocks an outer object that started earlier than any valid inner object.
    orig_match = _extract_first_json_value(cleaned)
    repaired = _TRAILING_COMMA_RE.sub(r"\1", cleaned)
    repaired_match = _extract_first_json_value(repaired) if repaired != cleaned else None

    if orig_match is not None and repaired_match is not None:
        return repaired_match[1] if repaired_match[0] < orig_match[0] else orig_match[1]
    if orig_match is not None:
        return orig_match[1]
    if repaired_match is not None:
        return repaired_match[1]

    return cleaned


class LLMClient:
    """Unified OpenAI-compatible async client supporting Ollama and Cloud providers."""

    def __init__(
        self,
        config: LLMConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config
        self._injected_client = http_client

    def _resolve_provider_with_name(self, task_name: str | None = None) -> tuple[str, LLMProviderConfig]:
        provider_name = (
            self.config.task_routing.get(task_name, self.config.default_provider)
            if task_name
            else self.config.default_provider
        )
        if provider_name not in self.config.providers:
            if not self.config.providers:
                raise RuntimeError("No LLM providers configured")
            provider_name = next(iter(self.config.providers))
        return provider_name, self.config.providers[provider_name]

    def resolve_provider(self, task_name: str | None = None) -> LLMProviderConfig:
        _, provider = self._resolve_provider_with_name(task_name)
        return provider

    async def _post_chat(
        self,
        provider: LLMProviderConfig,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = True,
        max_tokens: int | None = None,
        provider_name: str = "",
    ) -> str:
        url = f"{provider.base_url.rstrip('/')}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if provider.api_key:
            headers["Authorization"] = f"Bearer {provider.api_key}"

        payload: dict[str, Any] = {
            "model": provider.model,
            "messages": messages,
            "temperature": 0.2,
        }
        if json_mode and provider.supports_json_schema:
            payload["response_format"] = {"type": "json_object"}
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if provider.extra_body:
            payload.update(provider.extra_body)

        label = provider_name or provider.model
        try:
            if self._injected_client is not None:
                resp = await self._injected_client.post(
                    url, headers=headers, json=payload, timeout=provider.timeout_sec
                )
            else:
                async with httpx.AsyncClient(timeout=provider.timeout_sec) as client:
                    resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LLMRequestError(
                f"LLM provider '{label}' timed out after {provider.timeout_sec}s",
                provider=label,
                is_timeout=True,
            ) from exc
        except httpx.HTTPStatusError as exc:
            detail = _extract_http_error_detail(exc.response)
            raise LLMRequestError(
                f"LLM provider '{label}' returned HTTP {exc.response.status_code}: {detail}",
                provider=label,
                status_code=exc.response.status_code,
            ) from exc
        except httpx.RequestError as exc:
            raise LLMRequestError(
                f"Failed to reach LLM provider '{label}' ({provider.base_url}): {exc}",
                provider=label,
            ) from exc

        try:
            data = resp.json()
        except ValueError as exc:
            snippet = resp.text.strip()[:200]
            raise LLMRequestError(
                f"LLM provider '{label}' returned non-JSON HTTP {resp.status_code} response: {snippet}",
                provider=label,
                status_code=resp.status_code,
            ) from exc

        choices = data.get("choices") or []
        if not choices:
            raise LLMFormatError("LLM returned empty choices array")
        message = choices[0].get("message") or {}
        content = message.get("content")
        if content is None:
            content = ""
        elif not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        return content

    async def chat_json(
        self,
        *,
        task_name: str,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        max_retries: int | None = None,
    ) -> T:
        """Call OpenAI-compatible endpoint and validate JSON against Pydantic model with retry-on-error."""
        provider_name, provider = self._resolve_provider_with_name(task_name)
        retries = provider.max_retries if max_retries is None else max_retries

        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        last_raw = ""
        last_err: Exception | None = None

        for attempt in range(retries + 1):
            last_raw = await self._post_chat(
                provider, messages, json_mode=True, provider_name=provider_name
            )
            cleaned = _strip_json_fences(last_raw)
            try:
                return response_model.model_validate_json(cleaned)
            except (ValidationError, ValueError) as exc:
                last_err = exc
                logger.warning(
                    "LLM JSON validation failed (task=%s, provider=%s, attempt=%d/%d): %s",
                    task_name,
                    provider_name,
                    attempt + 1,
                    retries + 1,
                    exc,
                )
                if attempt < retries:
                    messages.append({"role": "assistant", "content": last_raw})
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Your previous output failed strict JSON schema validation with error:\n"
                                f"{exc}\n"
                                "Return ONLY a valid JSON object matching the requested schema."
                            ),
                        }
                    )

        raise LLMFormatError(
            f"{ErrorCode.E_LLM_FMT}: LLM output failed validation after {retries + 1} attempts: {last_err}",
            last_raw_output=last_raw,
        )

    async def warmup_startup_providers(self) -> dict[str, bool]:
        """Asynchronously warm up providers configured with warmup_on_startup=True."""
        results: dict[str, bool] = {}
        for name, provider in self.config.providers.items():
            if not provider.warmup_on_startup:
                continue
            try:
                await self._post_chat(
                    provider,
                    [{"role": "user", "content": "ping"}],
                    json_mode=False,
                    max_tokens=1,
                )
                results[name] = True
            except Exception as exc:
                logger.warning("LLM startup warmup skipped for provider '%s': %s", name, exc)
                results[name] = False
        return results

    async def generate_examples(
        self,
        *,
        headword: str,
        lang: str,
        context_hint: str | None = None,
        definition: str | None = None,
        count: int = 3,
        id_prefix: str = "ai_ex",
    ) -> list[ExampleCandidate]:
        """Slow-path LLM example synthesis (triggered by G hotkey)."""
        system_prompt = (
            "You are a concise, natural language lexicographer creating Anki flashcard example sentences. "
            "Return ONLY valid JSON of the form "
            '{"examples": [{"text": "...", "translation": "..."}]}. '
            "Provide natural, idiomatic, everyday sentences with accurate Chinese translations."
        )
        hint_line = f"\nContext hint / part of speech: {context_hint}" if context_hint else ""
        def_line = f"\nTarget meaning: {definition}" if definition else ""
        user_prompt = (
            f"Target headword: {headword}\n"
            f"Language code: {lang}"
            f"{hint_line}{def_line}\n"
            f"Generate exactly {count} distinct, natural example sentences using '{headword}'."
        )

        parsed = await self.chat_json(
            task_name="example_generation",
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=GeneratedExampleList,
        )
        return [
            ExampleCandidate(
                id=f"{id_prefix}_{idx}",
                text=item.text.strip(),
                translation=item.translation.strip() or None,
                audio_uri=None,
                source="llm_generated",
                source_dict="llm_generated",
                source_label="AI 造句",
            )
            for idx, item in enumerate(parsed.examples[:count], start=1)
            if item.text.strip()
        ]

    async def probe_provider(
        self, provider_name: str, *, timeout_sec: float = 3.0
    ) -> dict[str, Any]:
        """Lightweight connectivity probe (GET /models) capped at timeout_sec for health check."""
        import time

        t0 = time.perf_counter()
        provider = self.config.providers.get(provider_name)
        if provider is None:
            return {
                "id": provider_name,
                "name": provider_name,
                "status": "error",
                "latency_ms": 0,
                "detail": "未找到该 Provider 配置",
            }

        url = f"{provider.base_url.rstrip('/')}/models"
        headers: dict[str, str] = {}
        if provider.api_key:
            headers["Authorization"] = f"Bearer {provider.api_key}"

        display_name = f"{provider_name} ({provider.model})"
        try:
            if self._injected_client is not None:
                resp = await self._injected_client.get(url, headers=headers, timeout=timeout_sec)
            else:
                async with httpx.AsyncClient(timeout=timeout_sec) as client:
                    resp = await client.get(url, headers=headers)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code < 300:
                return {
                    "id": provider_name,
                    "name": display_name,
                    "status": "ok",
                    "latency_ms": latency_ms,
                    "detail": f"HTTP {resp.status_code} · 连通正常",
                }
            if resp.status_code in (401, 403):
                return {
                    "id": provider_name,
                    "name": display_name,
                    "status": "error",
                    "latency_ms": latency_ms,
                    "detail": f"鉴权失败 (HTTP {resp.status_code})，请检查 API Key 或 .env",
                }
            return {
                "id": provider_name,
                "name": display_name,
                "status": "warn",
                "latency_ms": latency_ms,
                "detail": f"HTTP {resp.status_code} · {_extract_http_error_detail(resp)}",
            }
        except httpx.TimeoutException:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            return {
                "id": provider_name,
                "name": display_name,
                "status": "error",
                "latency_ms": latency_ms,
                "detail": f"连接超时 (>{timeout_sec:.0f}s)",
            }
        except httpx.RequestError as exc:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            return {
                "id": provider_name,
                "name": display_name,
                "status": "error",
                "latency_ms": latency_ms,
                "detail": f"无法连接 {provider.base_url}: {exc}",
            }
