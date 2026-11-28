from __future__ import annotations

import logging
import re

from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from ankiloom.config import DictionarySourceConfig
from ankiloom.dict_engine.tier_l1 import ParsedDictEntry
from ankiloom.dict_engine.tier_l2 import sound_href_to_mdd_uri
from ankiloom.llm.client import LLMClient, LLMFormatError, LLMRequestError
from ankiloom.models import (
    DefinitionCandidate,
    ErrorCode,
    ExampleCandidate,
    ParserTier,
    PronunciationCandidate,
    RawHtmlRef,
)

logger = logging.getLogger(__name__)


class _L3ExamplePayload(BaseModel):
    text: str = Field(min_length=1)
    translation: str | None = None
    audio_uri: str | None = None


class L3ExtractionPayload(BaseModel):
    ipa: str = ""
    word_audio_uri: str | None = None
    definitions: list[str] = Field(default_factory=list)
    examples: list[_L3ExamplePayload] = Field(default_factory=list)


def extract_audio_whitelist(
    dict_id: str, raw_html: str, regex_pattern: str
) -> set[str]:
    """Regex pre-extraction of legitimate sound:// URIs converted to canonical mdd:// whitelist."""
    allowed: set[str] = set()
    for match in re.findall(regex_pattern, raw_html, flags=re.IGNORECASE):
        raw_ref = match[0] if isinstance(match, tuple) else match
        mdd_uri = sound_href_to_mdd_uri(dict_id, str(raw_ref))
        if mdd_uri:
            allowed.add(mdd_uri)
    return allowed


def strip_html_to_clean_text(raw_html: str, max_chars: int = 3500) -> str:
    soup = BeautifulSoup(raw_html, "lxml")
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = " ".join(soup.get_text(" ", strip=True).split())
    return text[:max_chars]


def _validate_uri_against_whitelist(
    uri: str | None,
    allowed_uris: set[str],
    warnings: list[str],
    *,
    field_label: str,
) -> str | None:
    """Spec §8 E-LLM-URI: Unconditionally drop any hallucinated/tampered mdd:// or audio URI."""
    if not uri:
        return None
    cleaned = uri.strip()
    if not cleaned:
        return None
    if cleaned not in allowed_uris:
        msg = f"{ErrorCode.E_LLM_URI}: dropped unauthorized audio URI on {field_label}: {cleaned}"
        logger.warning(msg)
        warnings.append(msg)
        return None
    return cleaned


class L3LlmParser:
    """L3 parser: Regex audio whitelist preservation + LLM structured JSON extraction."""

    def __init__(self, llm_client: LLMClient) -> None:
        self.llm_client = llm_client

    async def parse(
        self,
        source: DictionarySourceConfig,
        resolved_key: str,
        raw_html: str,
        *,
        context_hint: str | None = None,
    ) -> ParsedDictEntry:
        allowed_uris = extract_audio_whitelist(
            source.id, raw_html, source.regex_preserve_audio
        )
        clean_text = strip_html_to_clean_text(raw_html)
        warnings: list[str] = []

        whitelist_block = (
            "\n".join(sorted(allowed_uris)) if allowed_uris else "(none)"
        )
        hint_note = f"\nContext hint: {context_hint}" if context_hint else ""
        system_prompt = (
            "You extract structured lexicographic fields from messy dictionary entry text. "
            "Return ONLY a valid JSON object matching:\n"
            '{"ipa": "...", "word_audio_uri": null or "<allowed mdd:// URI>", '
            '"definitions": ["..."], "examples": [{"text": "...", "translation": "...", '
            '"audio_uri": null or "<allowed mdd:// URI>"}]}.\n'
            "CRITICAL RULE: Never invent or modify audio URIs. You may ONLY use exact strings "
            "from the Allowed Audio URIs list, otherwise set audio_uri to null."
        )
        user_prompt = (
            f"Headword: {resolved_key}{hint_note}\n"
            f"Allowed Audio URIs:\n{whitelist_block}\n\n"
            f"Raw dictionary text:\n{clean_text}"
        )

        try:
            payload = await self.llm_client.chat_json(
                task_name="l3_mdx_extraction",
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_model=L3ExtractionPayload,
            )
        except (LLMFormatError, LLMRequestError) as exc:
            # Spec §8 E-LLM-FMT: after retries fail, fall back to plain text & auto-open raw_html drawer
            logger.warning("L3 extraction fallback triggered for '%s': %s", resolved_key, exc)
            warnings.append(str(exc))
            fallback_defs = [clean_text[:400]] if clean_text else []
            return ParsedDictEntry(
                dict_id=source.id,
                tier=ParserTier.L3_LLM,
                resolved_key=resolved_key,
                pronunciations=[],
                definitions=fallback_defs,
                definition_items=[
                    DefinitionCandidate(text=d, source=source.id) for d in fallback_defs
                ],
                examples=[],
                raw_html_ref=RawHtmlRef(dict_id=source.id, entry_key=resolved_key),
                warnings=warnings,
                open_raw_html=True,
            )

        safe_word_audio = _validate_uri_against_whitelist(
            payload.word_audio_uri, allowed_uris, warnings, field_label="word_audio_uri"
        )
        pronunciations: list[PronunciationCandidate] = []
        if payload.ipa.strip() or safe_word_audio:
            pronunciations.append(
                PronunciationCandidate(
                    system="ipa",
                    variant=None,
                    value=payload.ipa.strip(),
                    audio_uri=safe_word_audio,
                    source=source.id,
                )
            )

        examples: list[ExampleCandidate] = []
        for idx, ex in enumerate(payload.examples, start=1):
            safe_ex_audio = _validate_uri_against_whitelist(
                ex.audio_uri, allowed_uris, warnings, field_label=f"examples[{idx - 1}].audio_uri"
            )
            examples.append(
                ExampleCandidate(
                    id=f"{source.id}_ex_{idx}",
                    text=ex.text.strip(),
                    translation=ex.translation.strip() if ex.translation else None,
                    audio_uri=safe_ex_audio,
                    source=source.id,
                )
            )

        cleaned_defs = [d.strip() for d in payload.definitions if d.strip()]
        return ParsedDictEntry(
            dict_id=source.id,
            tier=ParserTier.L3_LLM,
            resolved_key=resolved_key,
            pronunciations=pronunciations,
            definitions=cleaned_defs,
            definition_items=[
                DefinitionCandidate(text=d, source=source.id) for d in cleaned_defs
            ],
            examples=examples,
            raw_html_ref=RawHtmlRef(dict_id=source.id, entry_key=resolved_key),
            warnings=warnings,
            open_raw_html=False,
        )
