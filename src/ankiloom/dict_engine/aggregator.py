from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from ankiloom.config import AppConfig, DictionarySourceConfig
from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.dict_engine.raw_index import RawDictStore
from ankiloom.dict_engine.tier_l1 import (
    L1JsonParser,
    ParsedDictEntry,
    render_l1_json_to_html,
)
from ankiloom.dict_engine.tier_l2 import L2CssParser
from ankiloom.dict_engine.tier_l3 import L3LlmParser
from ankiloom.llm.client import LLMClient
from ankiloom.models import (
    CandidatePool,
    CardProposal,
    DefinitionCandidate,
    ExampleCandidate,
    OnDemandDictInfo,
    OnDemandEnrichResult,
    ParserTrace,
    PronunciationCandidate,
    ProposalStatus,
    RawHtmlRef,
)

logger = logging.getLogger(__name__)

_PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_ALL_FALLBACK_CONDITIONS = frozenset(
    {"ipa_empty", "word_audio_empty", "definition_empty", "examples_empty"}
)


def normalize_example_text(text: str) -> str:
    """Normalize example sentence for cross-dictionary deduplication (lowercase, trim, strip punctuation)."""
    no_punct = _PUNCT_RE.sub("", text.casefold())
    return " ".join(no_punct.split())


@dataclass
class _SourceParseOutcome:
    source: DictionarySourceConfig
    entry: ParsedDictEntry | None = None
    cache_hit: bool = False
    deferred_l3: bool = False
    warning: str | None = None


def _stamp_source_metadata(
    entry: ParsedDictEntry, source: DictionarySourceConfig
) -> ParsedDictEntry:
    """Return a copy of ParsedDictEntry with up-to-date source_dict and source_label."""
    prons = [
        p.model_copy(
            update={
                "source": source.id,
                "source_dict": source.id,
                "source_label": source.label,
            }
        )
        for p in entry.pronunciations
    ]
    def_items = [
        d.model_copy(
            update={
                "source": source.id,
                "source_dict": source.id,
                "source_label": source.label,
            }
        )
        for d in entry.definition_items
    ]
    exs = [
        ex.model_copy(
            update={
                "source": source.id,
                "source_dict": source.id,
                "source_label": source.label,
            }
        )
        for ex in entry.examples
    ]
    return entry.model_copy(
        update={
            "pronunciations": prons,
            "definition_items": def_items,
            "examples": exs,
        }
    )


def _extract_entry_definition_items(
    entry: ParsedDictEntry, source_id: str, source_label: str
) -> list[DefinitionCandidate]:
    """Return structured DefinitionCandidates, falling back smoothly for legacy dict_cache entries."""
    if entry.definition_items:
        return [
            item.model_copy(
                update={
                    "text": item.text.strip(),
                    "source": source_id,
                    "source_dict": source_id,
                    "source_label": source_label,
                }
            )
            for item in entry.definition_items
            if item.text.strip()
        ]

    fallback_items: list[DefinitionCandidate] = []
    for raw in entry.definitions:
        cleaned = raw.strip()
        if not cleaned:
            continue
        translation: str | None = None
        original_text: str | None = None
        if " — " in cleaned:
            left, right = cleaned.split(" — ", 1)
            translation = left.strip() or None
            original_text = right.strip() or None
        fallback_items.append(
            DefinitionCandidate(
                text=cleaned,
                original_text=original_text,
                translation=translation,
                source=source_id,
                source_dict=source_id,
                source_label=source_label,
            )
        )
    return fallback_items


def _compute_empty_conditions(
    parsed_by_id: dict[str, ParsedDictEntry],
    active_modules_by_source: dict[str, set[str]] | None = None,
) -> set[str]:
    def _is_active(sid: str, mod: str) -> bool:
        if active_modules_by_source is None:
            return True
        return mod in active_modules_by_source.get(sid, set())

    has_ipa = any(
        p.value.strip()
        for sid, e in parsed_by_id.items()
        if _is_active(sid, "ipa")
        for p in e.pronunciations
    )
    has_word_audio = any(
        bool(p.audio_uri)
        for sid, e in parsed_by_id.items()
        if _is_active(sid, "word_audio")
        for p in e.pronunciations
    )
    has_def = any(
        d.strip()
        for sid, e in parsed_by_id.items()
        if _is_active(sid, "definition")
        for d in e.definitions
    )
    has_ex = any(
        ex.text.strip()
        for sid, e in parsed_by_id.items()
        if _is_active(sid, "examples")
        for ex in e.examples
    )

    empty: set[str] = set()
    if not has_ipa:
        empty.add("ipa_empty")
    if not has_word_audio:
        empty.add("word_audio_empty")
    if not has_def:
        empty.add("definition_empty")
    if not has_ex:
        empty.add("examples_empty")
    return empty


class DictionaryAggregator:
    """V1.1 multi-source language-grouped dictionary scheduler & aggregator.

    Execution steps per Spec V1.1 §1.2:
    1. Language routing (enabled sources in lang only; missing SQLite skipped with warning).
    2. `always` parallel pool (concurrent L1/L2 fast path; L3 via slow path / SSE).
    3. `fallback` conditional pool (evaluates fallback_when after always pool completes).
    4. `on_demand` manual trigger (never auto-run; exposed as selectable options & merged on click).
    """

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
    ) -> _SourceParseOutcome:
        """Query single source via cache first, then Raw SQLite + tier parser."""
        cache_ver = source.effective_cache_version()
        cached = await self.cache_repo.get(source.id, headword, cache_ver)
        if cached is not None:
            entry = _stamp_source_metadata(ParsedDictEntry.model_validate(cached), source)
            return _SourceParseOutcome(source=source, entry=entry, cache_hit=True)

        sqlite_path = Path(source.raw_sqlite_path)
        if not sqlite_path.exists():
            msg = f"词典 '{source.label}' ({source.id}) 的索引文件缺失，已自动跳过：{sqlite_path}"
            logger.warning(msg)
            return _SourceParseOutcome(source=source, entry=None, warning=msg)

        store = RawDictStore(sqlite_path, dict_id=source.id)
        lookup = await store.lookup(headword)
        if lookup.html is None or lookup.resolved_key is None:
            return _SourceParseOutcome(source=source, entry=None)

        if source.tier == "L1_JSON":
            parsed = self.l1_parser.parse(source.id, lookup.resolved_key, lookup.html)
        elif source.tier == "L2_CSS":
            parsed = self.l2_parser.parse(source, lookup.resolved_key, lookup.html)
        elif source.tier == "L3_LLM":
            if not allow_slow_l3 or self.l3_parser is None:
                return _SourceParseOutcome(source=source, entry=None, deferred_l3=True)
            parsed = await self.l3_parser.parse(
                source, lookup.resolved_key, lookup.html, context_hint=context_hint
            )
        else:
            return _SourceParseOutcome(source=source, entry=None)

        stamped = _stamp_source_metadata(parsed, source)

        # Avoid permanently caching degraded E-LLM-FMT fallback responses
        if not stamped.open_raw_html:
            await self.cache_repo.set(
                source.id,
                headword,
                cache_ver,
                source.tier,
                stamped.model_dump(mode="json"),
            )
        return _SourceParseOutcome(source=source, entry=stamped, cache_hit=False)

    def _ordered_source_ids(
        self,
        lang: str,
        field_name: str,
        active_sources: list[DictionarySourceConfig],
    ) -> list[str]:
        explicit = list(self.config.dictionaries.field_priority_for_lang(lang, field_name))
        active_ids = [s.id for s in active_sources]
        ordered: list[str] = []
        for sid in explicit:
            if sid not in ordered:
                ordered.append(sid)
        for sid in active_ids:
            if sid not in ordered:
                ordered.append(sid)
        return ordered

    def list_on_demand_options(
        self, lang: str, triggered_ids: set[str] | None = None
    ) -> list[OnDemandDictInfo]:
        triggered = triggered_ids or set()
        enabled_sources = self.config.dictionaries.sources_for_lang(lang, enabled_only=True)
        return [
            OnDemandDictInfo(
                id=s.id,
                label=s.label,
                tier=s.tier,
                triggered=(s.id in triggered),
            )
            for s in enabled_sources
            if s.on_demand_candidate_modules()
        ]

    def list_on_demand_available_fields(self, lang: str) -> dict[str, list[str]]:
        enabled_sources = self.config.dictionaries.sources_for_lang(lang, enabled_only=True)
        out: dict[str, list[str]] = {}
        for s in enabled_sources:
            mods = s.on_demand_candidate_modules()
            if mods:
                out[s.id] = mods
        return out

    def sync_on_demand_options(self, proposal: CardProposal) -> CardProposal:
        """Refresh available_on_demand_dicts & on_demand_available_fields from hot-reloaded config."""
        enabled_sources = self.config.dictionaries.sources_for_lang(
            proposal.lang, enabled_only=True
        )
        source_by_id = {s.id: s for s in enabled_sources}
        already_triggered: set[str] = {
            sid for sid, mods in proposal.parser_trace.on_demand_fields.items() if mods
        }
        # Preserve legacy compatibility for pure on_demand dicts without explicit on_demand_fields
        for sid in proposal.parser_trace.sources_used:
            src = source_by_id.get(sid)
            if src is not None and not src.modules_with_mode("always") and not src.modules_with_mode("fallback"):
                already_triggered.add(sid)
        for opt in proposal.available_on_demand_dicts:
            if opt.triggered:
                already_triggered.add(opt.id)

        proposal.available_on_demand_dicts = self.list_on_demand_options(
            proposal.lang, triggered_ids=already_triggered
        )
        proposal.parser_trace.on_demand_available_fields = self.list_on_demand_available_fields(
            proposal.lang
        )
        return proposal

    async def enrich_proposal(
        self,
        proposal: CardProposal,
        *,
        allow_slow_l3: bool = True,
    ) -> CardProposal:
        """Execute 4-step V1.1/V1.3 per-module multi-source scheduling and aggregate into CardProposal."""
        headword = proposal.selected_fields.headword
        lang = proposal.lang.strip().lower()

        # Step 1: Language routing (only enabled sources for this lang)
        enabled_sources = self.config.dictionaries.sources_for_lang(lang, enabled_only=True)
        always_sources = [s for s in enabled_sources if s.modules_with_mode("always")]
        fallback_sources = [s for s in enabled_sources if s.modules_with_mode("fallback")]

        parsed_by_id: dict[str, ParsedDictEntry] = {}
        active_modules_by_source: dict[str, set[str]] = {}
        any_cache_hit = False
        all_cache_hits = True
        tiers_used: list[str] = []
        warnings: list[str] = []
        open_raw_html = False
        raw_html_refs: list[RawHtmlRef] = []
        sources_used: list[str] = []
        pending_l3_dicts: list[str] = []

        def _record_outcome(
            outcome: _SourceParseOutcome, *, activate_modules: set[str] | None = None
        ) -> None:
            nonlocal any_cache_hit, all_cache_hits, open_raw_html
            if outcome.warning:
                warnings.append(outcome.warning)
            if outcome.deferred_l3:
                if outcome.source.id not in pending_l3_dicts:
                    pending_l3_dicts.append(outcome.source.id)
                return
            if outcome.entry is None:
                return
            entry = outcome.entry
            parsed_by_id[outcome.source.id] = entry
            if activate_modules:
                active_modules_by_source.setdefault(outcome.source.id, set()).update(
                    activate_modules
                )
            if outcome.source.id not in sources_used:
                sources_used.append(outcome.source.id)
            any_cache_hit = any_cache_hit or outcome.cache_hit
            all_cache_hits = all_cache_hits and outcome.cache_hit
            if entry.tier.value not in tiers_used:
                tiers_used.append(entry.tier.value)
            warnings.extend(entry.warnings)
            open_raw_html = open_raw_html or entry.open_raw_html
            if entry.raw_html_ref is not None and not any(
                r.dict_id == entry.raw_html_ref.dict_id
                and r.entry_key == entry.raw_html_ref.entry_key
                for r in raw_html_refs
            ):
                raw_html_refs.append(entry.raw_html_ref)

        # Step 2: `always` parallel pool (sources having >=1 module in `always`)
        if always_sources:
            always_outcomes = await asyncio.gather(
                *(
                    self._parse_source(
                        src,
                        headword,
                        context_hint=proposal.context_hint,
                        allow_slow_l3=allow_slow_l3,
                    )
                    for src in always_sources
                )
            )
            for outcome in always_outcomes:
                _record_outcome(
                    outcome,
                    activate_modules=set(outcome.source.modules_with_mode("always")),
                )

        # Step 3: `fallback` conditional pool (sources having >=1 module in `fallback`)
        for src in fallback_sources:
            empty_conditions = _compute_empty_conditions(parsed_by_id, active_modules_by_source)
            required_conditions = (
                set(src.fallback_when) if src.fallback_when else set(_ALL_FALLBACK_CONDITIONS)
            )
            if not (required_conditions & empty_conditions):
                continue
            fb_mods = set(src.modules_with_mode("fallback"))
            if src.id in parsed_by_id:
                active_modules_by_source.setdefault(src.id, set()).update(fb_mods)
                continue
            outcome = await self._parse_source(
                src,
                headword,
                context_hint=proposal.context_hint,
                allow_slow_l3=allow_slow_l3,
            )
            _record_outcome(outcome, activate_modules=fb_mods)

        # Aggregate candidate pool with field-level priority ordering, per-module gating & dedup
        ipa_order = self._ordered_source_ids(lang, "ipa", enabled_sources)
        word_audio_order = self._ordered_source_ids(lang, "word_audio", enabled_sources)
        def_order = self._ordered_source_ids(lang, "definition", enabled_sources)
        ex_order = self._ordered_source_ids(lang, "examples", enabled_sources)

        # Pronunciations: union ordered by ipa priority (and include audio-only sources)
        pron_source_order = list(ipa_order)
        for sid in word_audio_order:
            if sid not in pron_source_order:
                pron_source_order.append(sid)

        pronunciations: list[PronunciationCandidate] = []
        seen_prons: set[tuple[str, str | None]] = set()
        for sid in pron_source_order:
            entry = parsed_by_id.get(sid)
            if not entry:
                continue
            active_mods = active_modules_by_source.get(sid, set())
            allow_ipa = "ipa" in active_mods
            allow_audio = "word_audio" in active_mods
            if not allow_ipa and not allow_audio:
                continue
            for p in entry.pronunciations:
                val = p.value.strip() if allow_ipa else ""
                uri = p.audio_uri if allow_audio else None
                if not val and not uri:
                    continue
                dedup_key = (val, uri)
                if dedup_key not in seen_prons:
                    seen_prons.add(dedup_key)
                    pronunciations.append(
                        p if (allow_ipa and allow_audio) else p.model_copy(
                            update={"value": val, "audio_uri": uri}
                        )
                    )

        # Definitions: union ordered by definition priority (with structured POS & bilingual provenance)
        definitions: list[str] = []
        definition_items: list[DefinitionCandidate] = []
        seen_defs: set[str] = set()
        source_by_id = {s.id: s for s in enabled_sources}
        def_seq = 1
        for sid in def_order:
            entry = parsed_by_id.get(sid)
            if not entry or "definition" not in active_modules_by_source.get(sid, set()):
                continue
            src_cfg = source_by_id.get(sid)
            src_label = src_cfg.label if src_cfg else sid
            for item in _extract_entry_definition_items(entry, sid, src_label):
                cleaned = item.text.strip()
                if cleaned and cleaned not in seen_defs:
                    seen_defs.add(cleaned)
                    definitions.append(cleaned)
                    definition_items.append(
                        item.model_copy(update={"id": f"def_{def_seq}", "text": cleaned})
                    )
                    def_seq += 1

        # Examples: union + normalized dedup (prefer audio_uri, then higher priority) + priority/audio sort
        ex_rank = {sid: idx for idx, sid in enumerate(ex_order)}
        deduped_map: dict[str, tuple[int, int, ExampleCandidate]] = {}
        seq_counter = 0

        for sid in ex_order:
            entry = parsed_by_id.get(sid)
            if not entry or "examples" not in active_modules_by_source.get(sid, set()):
                continue
            rank = ex_rank.get(sid, len(ex_order))
            for ex in entry.examples:
                norm_key = normalize_example_text(ex.text)
                if not norm_key:
                    continue
                existing = deduped_map.get(norm_key)
                if existing is None:
                    deduped_map[norm_key] = (rank, seq_counter, ex)
                    seq_counter += 1
                else:
                    prev_rank, prev_seq, prev_ex = existing
                    prev_has_audio = bool(prev_ex.audio_uri)
                    curr_has_audio = bool(ex.audio_uri)
                    curr_wins = False
                    if curr_has_audio and not prev_has_audio:
                        curr_wins = True
                    elif curr_has_audio == prev_has_audio and rank < prev_rank:
                        curr_wins = True

                    if curr_wins:
                        # Preserve translation and sense_key if winner lacks them
                        winner_updates: dict[str, object] = {}
                        if not ex.translation and prev_ex.translation:
                            winner_updates["translation"] = prev_ex.translation
                        if not ex.sense_key and prev_ex.sense_key:
                            winner_updates["sense_key"] = prev_ex.sense_key
                        merged_ex = ex.model_copy(update=winner_updates) if winner_updates else ex
                        deduped_map[norm_key] = (rank, seq_counter, merged_ex)
                        seq_counter += 1
                    else:
                        prev_updates: dict[str, object] = {}
                        if not prev_ex.translation and ex.translation:
                            prev_updates["translation"] = ex.translation
                        if not prev_ex.sense_key and ex.sense_key:
                            prev_updates["sense_key"] = ex.sense_key
                        if prev_updates:
                            deduped_map[norm_key] = (
                                prev_rank,
                                prev_seq,
                                prev_ex.model_copy(update=prev_updates),
                            )

        # Sort: (field_priority.examples rank, native audio first, original insertion order)
        sorted_items = sorted(
            deduped_map.values(),
            key=lambda item: (item[0], 0 if item[2].audio_uri else 1, item[1]),
        )

        # Optional per-language round-robin interleaving across dictionaries
        lang_group = self.config.dictionaries.group_for_lang(lang)
        if lang_group.example_sort_mode == "interleave" and len(sorted_items) > 1:
            buckets: dict[int, list[tuple[int, int, ExampleCandidate]]] = {}
            for item in sorted_items:
                buckets.setdefault(item[0], []).append(item)
            ordered_buckets = [buckets[rank_k] for rank_k in sorted(buckets)]
            interleaved_items: list[tuple[int, int, ExampleCandidate]] = []
            round_idx = 0
            while True:
                added_any = False
                for bucket in ordered_buckets:
                    if round_idx < len(bucket):
                        interleaved_items.append(bucket[round_idx])
                        added_any = True
                if not added_any:
                    break
                round_idx += 1
            sorted_items = interleaved_items

        examples: list[ExampleCandidate] = []
        seen_norm_examples: set[str] = set()
        for ex_seq, (_, _, ex) in enumerate(sorted_items, start=1):
            seen_norm_examples.add(normalize_example_text(ex.text))
            examples.append(ex.model_copy(update={"id": f"ex_{ex_seq}"}))

        # Preserve any existing LLM-generated or previously triggered on_demand candidates
        on_demand_avail_map = self.list_on_demand_available_fields(lang)
        existing_on_demand_ids = set(on_demand_avail_map.keys())
        prior_on_demand_fields = proposal.parser_trace.on_demand_fields
        next_seq = len(examples) + 1
        for existing_ex in proposal.candidates.examples:
            is_od_ex = existing_ex.source_dict in existing_on_demand_ids and (
                "examples" in prior_on_demand_fields.get(existing_ex.source_dict, [])
                or (
                    existing_ex.source_dict not in prior_on_demand_fields
                    and "examples" in on_demand_avail_map.get(existing_ex.source_dict, [])
                )
            )
            if existing_ex.source_dict == "llm_generated" or is_od_ex:
                norm_key = normalize_example_text(existing_ex.text)
                if norm_key and norm_key not in seen_norm_examples:
                    seen_norm_examples.add(norm_key)
                    examples.append(existing_ex.model_copy(update={"id": f"ex_{next_seq}"}))
                    next_seq += 1

        for existing_p in proposal.candidates.pronunciations:
            is_od_pron = existing_p.source_dict in existing_on_demand_ids and (
                "pronunciations" in prior_on_demand_fields.get(existing_p.source_dict, [])
                or (
                    existing_p.source_dict not in prior_on_demand_fields
                    and "pronunciations" in on_demand_avail_map.get(existing_p.source_dict, [])
                )
            )
            if is_od_pron:
                dedup_key = (existing_p.value.strip(), existing_p.audio_uri)
                if dedup_key not in seen_prons:
                    seen_prons.add(dedup_key)
                    pronunciations.append(existing_p)

        for existing_d in proposal.candidates.definition_items:
            is_od_def = existing_d.source_dict in existing_on_demand_ids and (
                "definitions" in prior_on_demand_fields.get(existing_d.source_dict, [])
                or (
                    existing_d.source_dict not in prior_on_demand_fields
                    and "definitions" in on_demand_avail_map.get(existing_d.source_dict, [])
                )
            )
            if is_od_def:
                cleaned = existing_d.text.strip()
                if cleaned and cleaned not in seen_defs:
                    seen_defs.add(cleaned)
                    definitions.append(cleaned)
                    definition_items.append(
                        existing_d.model_copy(update={"id": f"def_{def_seq}", "text": cleaned})
                    )
                    def_seq += 1

        for existing_ref in proposal.raw_html_refs:
            if existing_ref.dict_id in existing_on_demand_ids and not any(
                r.dict_id == existing_ref.dict_id and r.entry_key == existing_ref.entry_key
                for r in raw_html_refs
            ):
                raw_html_refs.append(existing_ref)

        proposal.candidates = CandidatePool(
            pronunciations=pronunciations,
            examples=examples,
            definitions=definitions,
            definition_items=definition_items,
        )
        proposal.raw_html_refs = raw_html_refs

        # Field-level priority pre-fill for selected_fields (never overwrite existing non-empty user values)
        if not proposal.selected_fields.ipa:
            for sid in ipa_order:
                entry = parsed_by_id.get(sid)
                if not entry or "ipa" not in active_modules_by_source.get(sid, set()):
                    continue
                for p in entry.pronunciations:
                    if p.value.strip():
                        proposal.selected_fields.ipa = p.value.strip()
                        break
                if proposal.selected_fields.ipa:
                    break

        if not proposal.selected_fields.word_audio_uri:
            for sid in word_audio_order:
                entry = parsed_by_id.get(sid)
                if not entry or "word_audio" not in active_modules_by_source.get(sid, set()):
                    continue
                for p in entry.pronunciations:
                    if p.audio_uri:
                        proposal.selected_fields.word_audio_uri = p.audio_uri
                        break
                if proposal.selected_fields.word_audio_uri:
                    break

        def_prefill_source: str | None = None
        if not proposal.selected_fields.definition:
            for sid in def_order:
                entry = parsed_by_id.get(sid)
                if (
                    not entry
                    or not entry.definitions
                    or "definition" not in active_modules_by_source.get(sid, set())
                ):
                    continue
                top_defs = [d.strip() for d in entry.definitions if d.strip()][:3]
                if top_defs:
                    proposal.selected_fields.definition = "; ".join(top_defs)
                    def_prefill_source = sid
                    break

        if not proposal.selected_fields.pos:
            pos_candidate_sids = (
                [def_prefill_source, *[s for s in def_order if s != def_prefill_source]]
                if def_prefill_source
                else list(def_order)
            )
            for sid in pos_candidate_sids:
                entry = parsed_by_id.get(sid)
                if not entry or "definition" not in active_modules_by_source.get(sid, set()):
                    continue
                src_cfg = source_by_id.get(sid)
                src_label = src_cfg.label if src_cfg else sid
                top_items = _extract_entry_definition_items(entry, sid, src_label)[:3]
                unique_pos: list[str] = []
                seen_pos_lower: set[str] = set()
                for item in top_items:
                    if item.pos:
                        cleaned_pos = item.pos.strip()
                        if cleaned_pos and cleaned_pos.casefold() not in seen_pos_lower:
                            seen_pos_lower.add(cleaned_pos.casefold())
                            unique_pos.append(cleaned_pos)
                if unique_pos:
                    proposal.selected_fields.pos = " / ".join(unique_pos)
                    break

        if not proposal.selected_fields.example_text and examples:
            first_ex = examples[0]
            proposal.selected_fields.example_text = first_ex.text
            proposal.selected_fields.example_translation = first_ex.translation or ""
            proposal.selected_fields.example_audio_uri = first_ex.audio_uri

        # Step 4: Expose available on_demand dicts for frontend supplement buttons
        preserved_on_demand_fields: dict[str, list[str]] = {}
        for k, v in prior_on_demand_fields.items():
            allowed_od = set(on_demand_avail_map.get(k, []))
            kept = [m for m in v if m in allowed_od]
            if kept:
                preserved_on_demand_fields[k] = kept

        already_triggered = set(preserved_on_demand_fields.keys()) | {
            opt.id
            for opt in proposal.available_on_demand_dicts
            if opt.triggered and opt.id in existing_on_demand_ids
        }
        proposal.available_on_demand_dicts = self.list_on_demand_options(
            lang, triggered_ids=already_triggered
        )

        proposal.parser_trace = ParserTrace(
            tier_used=tiers_used[0] if tiers_used else None,
            cache_hit=any_cache_hit and all_cache_hits and bool(parsed_by_id) and not pending_l3_dicts,
            warnings=warnings,
            open_raw_html=open_raw_html,
            sources_used=sources_used,
            pending_l3_dicts=pending_l3_dicts,
            on_demand_fields=preserved_on_demand_fields,
            on_demand_available_fields=on_demand_avail_map,
        )

        if proposal.status == ProposalStatus.PENDING:
            proposal.status = ProposalStatus.ENRICHED
        return proposal

    async def enrich_on_demand(
        self,
        proposal: CardProposal,
        dict_id: str,
        *,
        fields: list[str] | None = None,
    ) -> OnDemandEnrichResult:
        """Manually trigger a single dictionary (typically on_demand) and incrementally merge.

        IRON RULE (Spec V1.1 §2 & §4): NEVER modify or overwrite proposal.selected_fields.
        Supports optional granular `fields` subset: pronunciations | definitions | examples.
        """
        valid_fields = {"pronunciations", "definitions", "examples"}
        lang = proposal.lang.strip().lower()
        source = self.config.dictionaries.get_source(dict_id, lang=lang)
        if source is None:
            raise KeyError(f"Dictionary '{dict_id}' is not configured for language '{lang}'")
        if not source.enabled:
            raise ValueError(f"Dictionary '{dict_id}' is currently disabled")

        if fields:
            selected_fields_set = {f.strip().lower() for f in fields if f.strip()}
            unknown = selected_fields_set - valid_fields
            if unknown:
                raise ValueError(f"Unsupported on-demand fields: {sorted(unknown)}")
        else:
            od_mods = source.on_demand_candidate_modules()
            selected_fields_set = set(od_mods) if od_mods else set(valid_fields)

        outcome = await self._parse_source(
            source,
            proposal.selected_fields.headword,
            context_hint=proposal.context_hint,
            allow_slow_l3=True,
        )
        if outcome.warning and outcome.warning not in proposal.parser_trace.warnings:
            proposal.parser_trace.warnings.append(outcome.warning)

        added_prons: list[PronunciationCandidate] = []
        added_defs: list[str] = []
        added_exs: list[ExampleCandidate] = []

        if outcome.entry is not None:
            entry = outcome.entry
            if entry.warnings:
                for w in entry.warnings:
                    if w not in proposal.parser_trace.warnings:
                        proposal.parser_trace.warnings.append(w)
            if entry.open_raw_html:
                proposal.parser_trace.open_raw_html = True

            # Merge pronunciations without clobbering existing ones (respecting off half if only one is enabled)
            if "pronunciations" in selected_fields_set:
                allow_ipa = source.effective_module_mode("ipa") != "off"
                allow_audio = source.effective_module_mode("word_audio") != "off"
                if not allow_ipa and not allow_audio:
                    allow_ipa = allow_audio = True
                seen_prons = {
                    (p.value.strip(), p.audio_uri) for p in proposal.candidates.pronunciations
                }
                for p in entry.pronunciations:
                    val = p.value.strip() if allow_ipa else ""
                    uri = p.audio_uri if allow_audio else None
                    if not val and not uri:
                        continue
                    key = (val, uri)
                    if key not in seen_prons:
                        seen_prons.add(key)
                        cand = (
                            p
                            if (allow_ipa and allow_audio)
                            else p.model_copy(update={"value": val, "audio_uri": uri})
                        )
                        proposal.candidates.pronunciations.append(cand)
                        added_prons.append(cand)

            # Merge definitions (with structured POS & bilingual provenance)
            if "definitions" in selected_fields_set:
                seen_defs = {d.strip() for d in proposal.candidates.definitions}
                existing_def_ids = {d.id for d in proposal.candidates.definition_items if d.id}
                next_def_seq = len(proposal.candidates.definition_items) + 1
                for item in _extract_entry_definition_items(entry, source.id, source.label):
                    cleaned = item.text.strip()
                    if cleaned and cleaned not in seen_defs:
                        seen_defs.add(cleaned)
                        while f"def_{next_def_seq}" in existing_def_ids:
                            next_def_seq += 1
                        new_def_id = f"def_{next_def_seq}"
                        existing_def_ids.add(new_def_id)
                        next_def_seq += 1
                        proposal.candidates.definitions.append(cleaned)
                        proposal.candidates.definition_items.append(
                            item.model_copy(update={"id": new_def_id, "text": cleaned})
                        )
                        added_defs.append(cleaned)

            # Merge examples with normalized dedup (upgrade existing audio-less duplicate if new has audio)
            if "examples" in selected_fields_set:
                existing_by_norm: dict[str, int] = {
                    normalize_example_text(ex.text): idx
                    for idx, ex in enumerate(proposal.candidates.examples)
                }
                existing_ids = {ex.id for ex in proposal.candidates.examples}
                next_seq = len(proposal.candidates.examples) + 1
                for ex in entry.examples:
                    norm_key = normalize_example_text(ex.text)
                    if not norm_key:
                        continue
                    if norm_key in existing_by_norm:
                        idx = existing_by_norm[norm_key]
                        prev = proposal.candidates.examples[idx]
                        if ex.audio_uri and not prev.audio_uri:
                            upgraded = ex.model_copy(
                                update={
                                    "id": prev.id,
                                    "translation": ex.translation or prev.translation,
                                    "sense_key": ex.sense_key or prev.sense_key,
                                }
                            )
                            proposal.candidates.examples[idx] = upgraded
                            added_exs.append(upgraded)
                        elif not prev.sense_key and ex.sense_key:
                            proposal.candidates.examples[idx] = prev.model_copy(
                                update={"sense_key": ex.sense_key}
                            )
                        continue
                    while f"ex_{next_seq}" in existing_ids:
                        next_seq += 1
                    new_id = f"ex_{next_seq}"
                    existing_ids.add(new_id)
                    next_seq += 1
                    new_ex = ex.model_copy(update={"id": new_id})
                    proposal.candidates.examples.append(new_ex)
                    existing_by_norm[norm_key] = len(proposal.candidates.examples) - 1
                    added_exs.append(new_ex)

            # Append raw_html_ref if not already present
            if entry.raw_html_ref is not None and not any(
                r.dict_id == entry.raw_html_ref.dict_id
                and r.entry_key == entry.raw_html_ref.entry_key
                for r in proposal.raw_html_refs
            ):
                proposal.raw_html_refs.append(entry.raw_html_ref)

        if source.id not in proposal.parser_trace.sources_used:
            proposal.parser_trace.sources_used.append(source.id)

        existing_active = set(proposal.parser_trace.on_demand_fields.get(source.id, []))
        proposal.parser_trace.on_demand_fields[source.id] = sorted(
            existing_active | selected_fields_set
        )

        self.sync_on_demand_options(proposal)
        if proposal.status == ProposalStatus.PENDING:
            proposal.status = ProposalStatus.ENRICHED

        return OnDemandEnrichResult(
            proposal=proposal,
            dict_id=source.id,
            dict_label=source.label,
            added_pronunciations=added_prons,
            added_definitions=added_defs,
            added_examples=added_exs,
            added_count=len(added_prons) + len(added_defs) + len(added_exs),
        )

    def remove_on_demand(
        self,
        proposal: CardProposal,
        dict_id: str,
        *,
        fields: list[str] | None = None,
    ) -> CardProposal:
        """Persistently remove candidates contributed by an on_demand dictionary (all or subset of fields)."""
        valid_fields = {"pronunciations", "definitions", "examples"}
        source = self.config.dictionaries.get_source(dict_id, lang=proposal.lang)
        has_auto_modules = bool(
            source is not None
            and (source.modules_with_mode("always") or source.modules_with_mode("fallback"))
        )
        if fields:
            remove_set = {f.strip().lower() for f in fields if f.strip()}
            unknown = remove_set - valid_fields
            if unknown:
                raise ValueError(f"Unsupported on-demand fields: {sorted(unknown)}")
        else:
            active_od = proposal.parser_trace.on_demand_fields.get(dict_id)
            if active_od:
                remove_set = set(active_od)
            elif source is not None and source.on_demand_candidate_modules():
                remove_set = set(source.on_demand_candidate_modules())
            else:
                remove_set = set(valid_fields)

        if "pronunciations" in remove_set:
            proposal.candidates.pronunciations = [
                p for p in proposal.candidates.pronunciations if p.source_dict != dict_id
            ]

        if "definitions" in remove_set:
            removed_texts = {
                d.text.strip()
                for d in proposal.candidates.definition_items
                if d.source_dict == dict_id
            }
            proposal.candidates.definition_items = [
                d for d in proposal.candidates.definition_items if d.source_dict != dict_id
            ]
            if removed_texts:
                still_present = {d.text.strip() for d in proposal.candidates.definition_items}
                proposal.candidates.definitions = [
                    d
                    for d in proposal.candidates.definitions
                    if d.strip() not in removed_texts or d.strip() in still_present
                ]

        if "examples" in remove_set:
            proposal.candidates.examples = [
                ex for ex in proposal.candidates.examples if ex.source_dict != dict_id
            ]

        prev_active = set(
            proposal.parser_trace.on_demand_fields.get(
                dict_id, list(valid_fields) if dict_id in proposal.parser_trace.sources_used else []
            )
        )
        remaining = sorted(prev_active - remove_set)
        if remaining:
            proposal.parser_trace.on_demand_fields[dict_id] = remaining
        else:
            proposal.parser_trace.on_demand_fields.pop(dict_id, None)
            if not has_auto_modules:
                proposal.parser_trace.sources_used = [
                    sid for sid in proposal.parser_trace.sources_used if sid != dict_id
                ]
                proposal.raw_html_refs = [
                    ref for ref in proposal.raw_html_refs if ref.dict_id != dict_id
                ]
            # Clear triggered flag before syncing
            for opt in proposal.available_on_demand_dicts:
                if opt.id == dict_id:
                    opt.triggered = False

        self.sync_on_demand_options(proposal)
        return proposal

    def _resolve_companion_assets(
        self, source: DictionarySourceConfig
    ) -> tuple[str, list[str], list[str]]:
        """Discover companion CSS/JS asset URLs for a dictionary's raw HTML escape hatch."""
        from urllib.parse import quote

        base_url = f"/api/dicts/{quote(source.id, safe='')}/assets/"
        css_files: list[str] = list(source.css_files)
        js_files: list[str] = list(source.js_files)

        if source.assets_dir:
            assets_path = Path(source.assets_dir)
            if assets_path.is_dir():
                if not css_files:
                    css_files = sorted(
                        p.name for p in assets_path.iterdir() if p.is_file() and p.suffix.lower() == ".css"
                    )
                if not js_files:
                    js_files = sorted(
                        p.name for p in assets_path.iterdir() if p.is_file() and p.suffix.lower() == ".js"
                    )

        css_urls = [f"{base_url}{quote(name.lstrip('/'), safe='/')}" for name in css_files if name.strip()]
        js_urls = [f"{base_url}{quote(name.lstrip('/'), safe='/')}" for name in js_files if name.strip()]
        return base_url, css_urls, js_urls

    async def fetch_raw_html_entries(self, proposal: CardProposal) -> list[dict[str, object]]:
        """Fetch unpolluted raw HTML from Raw Layer SQLite + companion CSS/JS URLs for escape hatch."""
        results: list[dict[str, object]] = []
        refs = proposal.raw_html_refs
        if not refs:
            for src in self.config.dictionaries.sources_for_lang(proposal.lang, enabled_only=True):
                sqlite_path = Path(src.raw_sqlite_path)
                if not sqlite_path.exists():
                    continue
                store = RawDictStore(sqlite_path, dict_id=src.id)
                res = await store.lookup(proposal.selected_fields.headword)
                if res.html and res.resolved_key:
                    base_url, css_urls, js_urls = self._resolve_companion_assets(src)
                    rendered_html = (
                        render_l1_json_to_html(res.html, dict_id=src.id)
                        if src.tier == "L1_JSON"
                        else res.html
                    )
                    results.append(
                        {
                            "dict_id": src.id,
                            "entry_key": res.resolved_key,
                            "html": rendered_html,
                            "asset_base_url": base_url,
                            "css_urls": css_urls,
                            "js_urls": js_urls,
                        }
                    )
            return results

        for ref in refs:
            src = self.config.dictionaries.get_source(
                ref.dict_id, lang=proposal.lang
            ) or self.config.dictionaries.get_source(ref.dict_id)
            if src is None or not Path(src.raw_sqlite_path).exists():
                continue
            store = RawDictStore(src.raw_sqlite_path, dict_id=src.id)
            res = await store.lookup(ref.entry_key)
            if res.html:
                base_url, css_urls, js_urls = self._resolve_companion_assets(src)
                rendered_html = (
                    render_l1_json_to_html(res.html, dict_id=src.id)
                    if src.tier == "L1_JSON"
                    else res.html
                )
                results.append(
                    {
                        "dict_id": src.id,
                        "entry_key": res.resolved_key or ref.entry_key,
                        "html": rendered_html,
                        "asset_base_url": base_url,
                        "css_urls": css_urls,
                        "js_urls": js_urls,
                    }
                )
        return results
