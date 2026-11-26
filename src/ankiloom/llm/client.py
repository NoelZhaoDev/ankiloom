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

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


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
    examples: list[GeneratedExampleItem] = Field(default_factory=list)


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    match = _CODE_FENCE_RE.match(cleaned)
    if match:
        return match.group(1).strip()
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

    def resolve_provider(self, task_name: str | None = None) -> LLMProviderConfig:
        provider_name = (
            self.config.task_routing.get(task_name, self.config.default_provider)
            if task_name
            else self.config.default_provider
        )
        if provider_name not in self.config.providers:
            if not self.config.providers:
                raise RuntimeError("No LLM providers configured")
            provider_name = next(iter(self.config.providers))
        return self.config.providers[provider_name]

    async def _post_chat(
        self,
        provider: LLMProviderConfig,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = True,
        max_tokens: int | None = None,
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

        if self._injected_client is not None:
            resp = await self._injected_client.post(
                url, headers=headers, json=payload, timeout=provider.timeout_sec
            )
            resp.raise_for_status()
            data = resp.json()
        else:
            async with httpx.AsyncClient(timeout=provider.timeout_sec) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()

        choices = data.get("choices") or []
        if not choices:
            raise LLMFormatError("LLM returned empty choices array")
        content = choices[0].get("message", {}).get("content", "")
        if not isinstance(content, str):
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
        provider = self.resolve_provider(task_name)
        retries = provider.max_retries if max_retries is None else max_retries

        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        last_raw = ""
        last_err: Exception | None = None

        for attempt in range(retries + 1):
            last_raw = await self._post_chat(provider, messages, json_mode=True)
            cleaned = _strip_json_fences(last_raw)
            try:
                return response_model.model_validate_json(cleaned)
            except (ValidationError, ValueError) as exc:
                last_err = exc
                logger.warning(
                    "LLM JSON validation failed (task=%s, attempt=%d/%d): %s",
                    task_name,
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
            )
            for idx, item in enumerate(parsed.examples[:count], start=1)
            if item.text.strip()
        ]
