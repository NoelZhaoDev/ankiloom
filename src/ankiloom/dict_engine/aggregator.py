from __future__ import annotations

import logging
from pathlib import Path

from ankiloom.config import AppConfig, DictionarySourceConfig
from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.dict_engine.raw_index import RawDictStore
from ankiloom.dict_engine.tier_l1 import L1JsonParser, ParsedDictEntry
from ankiloom.dict_engine.tier_l2 import L2CssParser
from ankiloom.dict_engine.tier_l3 import L3LlmParser
from ankiloom.llm.client import LLMClient
from ankiloom.models import (
    CandidatePool,
    CardProposal,
    ExampleCandidate,
    ParserTrace,
    PronunciationCandidate,
    ProposalStatus,
    RawHtmlRef,
)

logger = logging.getLogger(__name__)


class DictionaryAggregator:
    """Waterfall L1 -> L2 -> L3 dictionary aggregator with parser_version cache."""

    def __init__(
        self,
        config: AppConfig,
        cache_repo: DictCacheRepo,
        llm_client: LLMClient | None = None,
    ) -> None:
        self.config = config
        self.cache_repo = cache_repo
        self.l1_parser = L1JsonParser()
        self.l2_parser = L2CssParser()
        self.l3_parser = L3LlmParser(llm_client) if llm_client is not None else None

    async def _parse_source(
        self,
        source: DictionarySourceConfig,
        headword: str,
        *,
        context_hint: str | None = None,
        allow_slow_l3: bool = True,
    ) -> tuple[ParsedDictEntry | None, bool]:
        """Return (ParsedDictEntry | None, cache_hit)."""
        cached = await self.cache_repo.get(source.id, headword, source.parser_version)
        if cached is not None:
            return ParsedDictEntry.model_validate(cached), True

        sqlite_path = Path(source.raw_sqlite_path)
        if not sqlite_path.exists():
            logger.debug("Raw SQLite missing for dict '%s': %s", source.id, sqlite_path)
            return None, False

        store = RawDictStore(sqlite_path, dict_id=source.id)
        lookup = await store.lookup(headword)
        if lookup.html is None or lookup.resolved_key is None:
            return None, False

        if source.tier == "L1_JSON":
            parsed = self.l1_parser.parse(source.id, lookup.resolved_key, lookup.html)
        elif source.tier == "L2_CSS":
            parsed = self.l2_parser.parse(source, lookup.resolved_key, lookup.html)
        elif source.tier == "L3_LLM":
            if not allow_slow_l3 or self.l3_parser is None:
                return None, False
            parsed = await self.l3_parser.parse(
                source, lookup.resolved_key, lookup.html, context_hint=context_hint
            )
        else:
            return None, False

        # Cache successful parses (avoid permanently caching transient E-LLM-FMT degraded fallbacks)
        if not parsed.open_raw_html:
            await self.cache_repo.set(
                source.id,
                headword,
                source.parser_version,
                source.tier,
                parsed.model_dump(mode="json"),
            )
        return parsed, False

    def _ordered_sources(self, lang: str, bucket: str) -> list[str]:
        lang_prio = self.config.dictionaries.priority_by_lang.get(lang.lower(), {})
        explicit = list(lang_prio.get(bucket, []))
        all_ids = [s.id for s in self.config.dictionaries.sources_for_lang(lang)]
        for sid in all_ids:
            if sid not in explicit:
                explicit.append(sid)
        return explicit

    async def enrich_proposal(
        self,
        proposal: CardProposal,
        *,
        allow_slow_l3: bool = True,
    ) -> CardProposal:
        """Enrich a CardProposal across configured dictionary sources for its language."""
        headword = proposal.selected_fields.headword
        lang = proposal.lang.strip().lower()
        sources = self.config.dictionaries.sources_for_lang(lang)

        parsed_by_id: dict[str, ParsedDictEntry] = {}
        any_cache_hit = False
        all_cache_hits = True
        tiers_used: list[str] = []
        warnings: list[str] = []
        open_raw_html = False
        raw_html_refs: list[RawHtmlRef] = []

        for src in sources:
            entry, cache_hit = await self._parse_source(
                src,
                headword,
                context_hint=proposal.context_hint,
                allow_slow_l3=allow_slow_l3,
            )
            if entry is None:
                continue
            parsed_by_id[src.id] = entry
            any_cache_hit = any_cache_hit or cache_hit
            all_cache_hits = all_cache_hits and cache_hit
            if entry.tier.value not in tiers_used:
                tiers_used.append(entry.tier.value)
            warnings.extend(entry.warnings)
            open_raw_html = open_raw_html or entry.open_raw_html
            if entry.raw_html_ref is not None:
                raw_html_refs.append(entry.raw_html_ref)

        # Merge pronunciations by ipa/word_audio priority
        pronunciations: list[PronunciationCandidate] = []
        seen_prons: set[tuple[str, str | None]] = set()
        for sid in self._ordered_sources(lang, "ipa"):
            entry = parsed_by_id.get(sid)
            if not entry:
                continue
            for p in entry.pronunciations:
                dedup_key = (p.value, p.audio_uri)
                if dedup_key not in seen_prons:
                    seen_prons.add(dedup_key)
                    pronunciations.append(p)

        # Merge definitions in source order
        definitions: list[str] = []
        for src in sources:
            entry = parsed_by_id.get(src.id)
            if not entry:
                continue
            for d in entry.definitions:
                if d not in definitions:
                    definitions.append(d)

        # Merge examples by examples priority
        examples: list[ExampleCandidate] = []
        seen_ex_text: set[str] = set()
        ex_seq = 1
        for sid in self._ordered_sources(lang, "examples"):
            entry = parsed_by_id.get(sid)
            if not entry:
                continue
            for ex in entry.examples:
                norm_txt = ex.text.strip().lower()
                if norm_txt in seen_ex_text:
                    continue
                seen_ex_text.add(norm_txt)
                examples.append(
                    ExampleCandidate(
                        id=f"ex_{ex_seq}",
                        text=ex.text,
                        translation=ex.translation,
                        audio_uri=ex.audio_uri,
                        source=ex.source,
                    )
                )
                ex_seq += 1

        # Preserve any already-generated LLM examples if re-enriching
        for existing in proposal.candidates.examples:
            if existing.source == "llm_generated" and existing.text.strip().lower() not in seen_ex_text:
                seen_ex_text.add(existing.text.strip().lower())
                examples.append(existing)

        proposal.candidates = CandidatePool(
            pronunciations=pronunciations,
            examples=examples,
            definitions=definitions,
        )
        proposal.raw_html_refs = raw_html_refs

        # Pre-fill selected_fields without clobbering user edits if already filled
        if not proposal.selected_fields.ipa:
            for p in pronunciations:
                if p.value:
                    proposal.selected_fields.ipa = p.value
                    break

        if not proposal.selected_fields.word_audio_uri:
            for sid in self._ordered_sources(lang, "word_audio"):
                entry = parsed_by_id.get(sid)
                if not entry:
                    continue
                for p in entry.pronunciations:
                    if p.audio_uri:
                        proposal.selected_fields.word_audio_uri = p.audio_uri
                        break
                if proposal.selected_fields.word_audio_uri:
                    break

        if not proposal.selected_fields.definition and definitions:
            proposal.selected_fields.definition = "; ".join(definitions[:3])

        if not proposal.selected_fields.example_text and examples:
            first_ex = examples[0]
            proposal.selected_fields.example_text = first_ex.text
            proposal.selected_fields.example_translation = first_ex.translation or ""
            proposal.selected_fields.example_audio_uri = first_ex.audio_uri

        proposal.parser_trace = ParserTrace(
            tier_used=tiers_used[0] if tiers_used else None,
            cache_hit=any_cache_hit and all_cache_hits and bool(parsed_by_id),
            warnings=warnings,
            open_raw_html=open_raw_html,
        )
        # Spec §4: Even with zero dictionary hits, transition to ENRICHED to allow manual/LLM entry
        if proposal.status == ProposalStatus.PENDING:
            proposal.status = ProposalStatus.ENRICHED
        return proposal

    async def fetch_raw_html_entries(self, proposal: CardProposal) -> list[dict[str, str]]:
        """Fetch unpolluted raw HTML from Raw Layer SQLite for the escape hatch drawer."""
        results: list[dict[str, str]] = []
        refs = proposal.raw_html_refs
        if not refs:
            # Fallback: try direct lookup on all sources for this language
            for src in self.config.dictionaries.sources_for_lang(proposal.lang):
                sqlite_path = Path(src.raw_sqlite_path)
                if not sqlite_path.exists():
                    continue
                store = RawDictStore(sqlite_path, dict_id=src.id)
                res = await store.lookup(proposal.selected_fields.headword)
                if res.html and res.resolved_key:
                    results.append(
                        {"dict_id": src.id, "entry_key": res.resolved_key, "html": res.html}
                    )
            return results

        for ref in refs:
            src = self.config.dictionaries.get_source(ref.dict_id)
            if src is None or not Path(src.raw_sqlite_path).exists():
                continue
            store = RawDictStore(src.raw_sqlite_path, dict_id=src.id)
            res = await store.lookup(ref.entry_key)
            if res.html:
                results.append(
                    {"dict_id": src.id, "entry_key": res.resolved_key or ref.entry_key, "html": res.html}
                )
        return results
