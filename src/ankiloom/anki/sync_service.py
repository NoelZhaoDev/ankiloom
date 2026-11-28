from __future__ import annotations

import logging
import re
from typing import Any

from pydantic import BaseModel, Field

from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError, AnkiRpcError
from ankiloom.anki.mapper import AnkiFieldMapper
from ankiloom.anki.provisioner import AnkiProvisioner, ProvisionResult
from ankiloom.config import AnkiMappingConfig, AppConfig
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.media.resolver import MediaNotFoundError, MediaResolver
from ankiloom.models import (
    CardProposal,
    ErrorCode,
    IntakeSummary,
    ProposalMode,
    ProposalStatus,
    SelectedFields,
    normalize_headword,
)

logger = logging.getLogger(__name__)


class PushConflictItem(BaseModel):
    proposal_id: str
    headword: str
    error_code: str
    message: str
    existing_note_id: int | None = None


class PushSummary(BaseModel):
    pushed_count: int = 0
    failed_count: int = 0
    conflicts: list[PushConflictItem] = Field(default_factory=list)
    error_code: str | None = None
    message: str = ""


_SELECTED_FIELD_REF_RE = re.compile(r"\bselected_fields\.([A-Za-z_][A-Za-z0-9_]*)\b")
_ANKI_SOUND_TAG_RE = re.compile(r"\[sound:([^\]]+)\]")
_JINJA_EXPR_RE = re.compile(r"\{\{.*?\}\}", re.DOTALL)
_JINJA_BLOCK_RE = re.compile(r"\{%.*?%\}", re.DOTALL)
_BR_TAG_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)


def _escape_anki_query(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _infer_anki_field_for_selected(
    mapping: AnkiMappingConfig, attr_name: str, fallback: str
) -> str:
    """Resolve the Anki field name mapped to `selected_fields.<attr_name>`, falling back to default."""
    for field_name, template_str in mapping.fields.items():
        if attr_name in _SELECTED_FIELD_REF_RE.findall(template_str):
            return field_name
    return fallback


def _extract_first_anki_sound_uri(raw_val: str) -> str | None:
    match = _ANKI_SOUND_TAG_RE.search(raw_val)
    if not match:
        return None
    filename = match.group(1).strip()
    return f"anki://{filename}" if filename else None


def _strip_anki_sound_tags(raw_val: str) -> str:
    return _ANKI_SOUND_TAG_RE.sub("", raw_val).strip()


def _split_combined_example_field(raw_val: str, template_str: str) -> tuple[str, str]:
    """Split a single Anki field that renders both example_text and example_translation.

    Prevents Re-loom pull from copying the entire combined field into BOTH attributes,
    which would otherwise duplicate the example and translation on re-render.
    """
    cleaned = raw_val.strip()
    if not cleaned:
        return "", ""

    text_span: tuple[int, int] | None = None
    trans_span: tuple[int, int] | None = None
    for expr_match in _JINJA_EXPR_RE.finditer(template_str):
        refs = _SELECTED_FIELD_REF_RE.findall(expr_match.group(0))
        if "example_text" in refs and text_span is None:
            text_span = expr_match.span()
        if "example_translation" in refs and trans_span is None:
            trans_span = expr_match.span()

    if text_span is None or trans_span is None:
        return cleaned, ""

    text_first = text_span[0] <= trans_span[0]
    first_span, second_span = (text_span, trans_span) if text_first else (trans_span, text_span)

    between_raw = template_str[first_span[1] : second_span[0]]
    after_raw = template_str[second_span[1] :]
    sep_prefix = _JINJA_BLOCK_RE.sub("", between_raw)
    sep_suffix = _JINJA_BLOCK_RE.sub("", after_raw).strip()

    def _strip_suffix(val: str) -> str:
        s = val.strip()
        if sep_suffix and s.endswith(sep_suffix):
            return s[: -len(sep_suffix)].strip()
        return s

    part_a: str | None = None
    part_b: str | None = None

    if sep_prefix:
        if _BR_TAG_RE.search(sep_prefix):
            sep_norm = sep_prefix.strip()
            pattern_parts = [re.escape(chunk) for chunk in _BR_TAG_RE.split(sep_norm)]
            sep_regex = re.compile(r"<br\s*/?>".join(pattern_parts), re.IGNORECASE)
            parts = sep_regex.split(cleaned, maxsplit=1)
            if len(parts) == 2:
                part_a = parts[0].strip()
                part_b = _strip_suffix(parts[1])
        else:
            sep_candidates = [sep_prefix]
            stripped_sep = sep_prefix.strip()
            if stripped_sep and stripped_sep != sep_prefix:
                sep_candidates.append(stripped_sep)
            for cand in sep_candidates:
                if cand in cleaned:
                    left, right = cleaned.split(cand, 1)
                    part_a = left.strip()
                    part_b = _strip_suffix(right)
                    break

    if part_a is None or part_b is None:
        return (cleaned, "") if text_first else ("", cleaned)

    return (part_a, part_b) if text_first else (part_b, part_a)


class AnkiSyncService:
    """Orchestrates Intake push, Re-loom flag pull/safe update/unflag, and dual-layer dedup."""

    def __init__(
        self,
        config: AppConfig,
        repo: WorkbenchRepo,
        media_resolver: MediaResolver,
        *,
        client: AnkiConnectClient | None = None,
        mapper: AnkiFieldMapper | None = None,
    ) -> None:
        self.config = config
        self.repo = repo
        self.media_resolver = media_resolver
        self.client = client or AnkiConnectClient(config.anki)
        self.provisioner = AnkiProvisioner(config.anki, self.client)
        self.mapper = mapper or AnkiFieldMapper()

    async def check_status(self) -> dict[str, Any]:
        delivery_mode = self.config.anki.delivery_mode
        if delivery_mode == "apkg":
            return {
                "online": False,
                "delivery_mode": delivery_mode,
                "apkg_ready": True,
                "api_version": None,
                "connect_url": self.config.anki.connect_url,
                "error_code": None,
                "message": "APKG 离线导出模式（移动端/云端）",
            }
        try:
            ver = await self.client.version()
            return {
                "online": True,
                "delivery_mode": delivery_mode,
                "apkg_ready": delivery_mode == "hybrid",
                "api_version": ver,
                "connect_url": self.config.anki.connect_url,
                "error_code": None,
                "message": f"AnkiConnect v{ver} 已连接",
            }
        except (AnkiOfflineError, AnkiRpcError) as exc:
            return {
                "online": False,
                "delivery_mode": delivery_mode,
                "apkg_ready": delivery_mode == "hybrid",
                "api_version": None,
                "connect_url": self.config.anki.connect_url,
                "error_code": ErrorCode.E_ANKI_OFF,
                "message": str(exc),
            }

    async def ensure_anki_ready(self, langs: list[str] | None = None) -> ProvisionResult:
        return await self.provisioner.ensure_ready(langs)

    async def count_existing_headwords(self, lang: str, headwords: list[str]) -> dict[str, int]:
        """Count existing notes per normalized headword in target Anki deck via findNotes.

        Uses decoupled `resolved_dedup_query_field()` so templates with UID first fields
        still match against the actual headword field. Propagates AnkiOfflineError / AnkiRpcError.
        """
        if not headwords:
            return {}
        mapping = self.config.anki.mapping_for_lang(lang)
        query_field = mapping.resolved_dedup_query_field()
        unique_clean: list[str] = []
        seen_norm: set[str] = set()
        for hw in headwords:
            cleaned = hw.strip()
            if not cleaned:
                continue
            norm = normalize_headword(cleaned)
            if norm not in seen_norm:
                seen_norm.add(norm)
                unique_clean.append(cleaned)

        counts: dict[str, int] = {}
        seen_note_ids: set[int] = set()
        for start in range(0, len(unique_clean), 50):
            batch = unique_clean[start : start + 50]
            terms = " OR ".join(
                f'{query_field}:"{_escape_anki_query(hw)}"' for hw in batch
            )
            if not terms:
                continue
            query = f'deck:"{_escape_anki_query(mapping.deck)}" ({terms})'
            note_ids = await self.client.find_notes(query)
            new_ids = [nid for nid in note_ids if nid not in seen_note_ids]
            if not new_ids:
                continue
            seen_note_ids.update(new_ids)
            infos = await self.client.notes_info(new_ids)
            for info in infos:
                fields = info.get("fields") or {}
                f_obj = fields.get(query_field)
                val = f_obj.get("value", "") if isinstance(f_obj, dict) else ""
                if val and str(val).strip():
                    norm_val = normalize_headword(str(val))
                    counts[norm_val] = counts.get(norm_val, 0) + 1
        return counts

    async def find_existing_headwords(self, lang: str, headwords: list[str]) -> set[str]:
        """Layer-2 SSOT dedup hook for IntakeService: query Anki target deck via findNotes.

        Propagates AnkiOfflineError / AnkiRpcError so callers can distinguish between
        'online with zero matches' (e.g. deleted card) and 'Anki offline'.
        """
        counts = await self.count_existing_headwords(lang, headwords)
        return {hw for hw, cnt in counts.items() if cnt > 0}

    def _infer_lang_from_note(self, note_info: dict[str, Any], deck_name: str | None) -> str:
        tags = [str(t).lower() for t in (note_info.get("tags") or [])]
        for lang_key in self.config.anki.mappings:
            if f"lang::{lang_key.lower()}" in tags:
                return lang_key.lower()
        if deck_name:
            for lang_key, mapping in self.config.anki.mappings.items():
                if mapping.deck == deck_name:
                    return lang_key.lower()
        return self.config.runtime.default_lang.lower()

    async def pull_flagged_for_reloom(self) -> IntakeSummary:
        """Spec §1.1 & §4: Pull cards with configured reloom_flag (default flag:2) into queue."""
        flag_num = self.config.anki.reloom_flag
        note_ids = await self.client.find_notes(f"flag:{flag_num}")
        if not note_ids:
            return IntakeSummary(
                imported_count=0,
                message=f"未在 Anki 中找到带旗标 flag:{flag_num} 的待返工卡片",
            )

        existing_reloom_ids = await self.repo.get_active_reloom_note_ids()
        infos = await self.client.notes_info(note_ids)

        # Fetch card deck info once for accurate language inference
        all_card_ids: list[int] = []
        for info in infos:
            all_card_ids.extend(int(c) for c in (info.get("cards") or []))
        card_deck_map: dict[int, str] = {}
        if all_card_ids:
            for cinfo in await self.client.cards_info(all_card_ids):
                if "cardId" in cinfo and "deckName" in cinfo:
                    card_deck_map[int(cinfo["cardId"])] = str(cinfo["deckName"])

        summary = IntakeSummary()
        to_create: list[CardProposal] = []

        for info in infos:
            note_id = int(info.get("noteId", 0))
            if not note_id:
                continue
            if note_id in existing_reloom_ids:
                summary.skipped_duplicate_count += 1
                continue

            card_ids = [int(c) for c in (info.get("cards") or [])]
            deck_name = card_deck_map.get(card_ids[0]) if card_ids else None
            lang = self._infer_lang_from_note(info, deck_name)
            mapping = self.config.anki.mapping_for_lang(lang)

            fields = info.get("fields") or {}

            def _field_val(fname: str, note_fields: dict[str, Any] = fields) -> str:
                obj = note_fields.get(fname)
                return str(obj.get("value", "")).strip() if isinstance(obj, dict) else ""

            hw_field = mapping.resolved_headword_field()
            headword = _field_val(hw_field) or _field_val(mapping.dedup_field)
            if not headword and fields:
                first_obj = next(iter(fields.values()))
                headword = (
                    str(first_obj.get("value", "")).strip() if isinstance(first_obj, dict) else ""
                )
            if not headword:
                summary.skipped_empty_count += 1
                continue

            ipa_field = _infer_anki_field_for_selected(mapping, "ipa", "IPA")
            word_audio_field = _infer_anki_field_for_selected(
                mapping, "word_audio_uri", "WordAudio"
            )
            pos_field = _infer_anki_field_for_selected(mapping, "pos", "")
            def_field = _infer_anki_field_for_selected(mapping, "definition", "Meaning")
            ex_field = _infer_anki_field_for_selected(mapping, "example_text", "Sentence")
            ex_trans_field = _infer_anki_field_for_selected(
                mapping, "example_translation", "SentenceTrans"
            )
            ex_audio_field = _infer_anki_field_for_selected(
                mapping, "example_audio_uri", "SentenceAudio"
            )

            raw_ipa = _field_val(ipa_field)
            raw_word_audio = _field_val(word_audio_field)
            raw_pos = _field_val(pos_field) if pos_field else ""
            raw_def = _field_val(def_field)
            raw_ex_audio = _field_val(ex_audio_field)

            word_audio_uri = _extract_first_anki_sound_uri(raw_word_audio)
            example_audio_uri = _extract_first_anki_sound_uri(raw_ex_audio)
            ipa_val = _strip_anki_sound_tags(raw_ipa) if ipa_field == word_audio_field else raw_ipa

            if ex_field == ex_trans_field:
                raw_ex_combined = _field_val(ex_field)
                if ex_field == ex_audio_field:
                    raw_ex_combined = _strip_anki_sound_tags(raw_ex_combined)
                ex_template = mapping.fields.get(ex_field, "")
                ex_text, ex_trans = _split_combined_example_field(raw_ex_combined, ex_template)
            else:
                raw_ex = _field_val(ex_field)
                ex_text = _strip_anki_sound_tags(raw_ex) if ex_field == ex_audio_field else raw_ex
                ex_trans = _field_val(ex_trans_field)

            pulled_extra: dict[str, str] = {}
            reloom_orig_extra: dict[str, str] = {}
            for extra_cfg in mapping.editable_extra_fields:
                target_anki_field = mapping.resolve_anki_field_for_extra(extra_cfg)
                if not target_anki_field:
                    continue
                raw_extra_val = _field_val(target_anki_field)
                pulled_extra[extra_cfg.key] = raw_extra_val
                reloom_orig_extra[extra_cfg.key] = raw_extra_val

            reloom_original: dict[str, Any] = {
                "ipa": ipa_val,
                "word_audio_uri": word_audio_uri,
                "pos": raw_pos,
                "definition": raw_def,
                "example_text": ex_text,
                "example_translation": ex_trans,
                "example_audio_uri": example_audio_uri,
                "extra": reloom_orig_extra,
            }

            proposal = CardProposal(
                mode=ProposalMode.RELOOM,
                lang=lang,
                status=ProposalStatus.PENDING,
                anki_note_id=note_id,
                anki_card_ids=card_ids,
                selected_fields=SelectedFields(
                    headword=headword,
                    ipa=ipa_val,
                    word_audio_uri=word_audio_uri,
                    pos=raw_pos,
                    definition=raw_def,
                    example_text=ex_text,
                    example_translation=ex_trans,
                    example_audio_uri=example_audio_uri,
                    extra={**pulled_extra, "reloom_original": reloom_original},
                ),
            )
            to_create.append(proposal)

        if to_create:
            await self.repo.bulk_create_proposals(to_create)
            summary.imported_count = len(to_create)
            summary.proposal_ids = [p.proposal_id for p in to_create]

        summary.message = f"已从 Anki 拉取 {summary.imported_count} 张返工旧卡"
        if summary.skipped_duplicate_count > 0:
            summary.message += f"（跳过 {summary.skipped_duplicate_count} 张已在队列中）"
        return summary

    async def _upload_proposal_media(self, proposal: CardProposal) -> dict[str, str]:
        """Resolve virtual URIs and idempotently upload via storeMediaFile."""
        filename_map: dict[str, str] = {}
        media_pairs = [
            (proposal.selected_fields.word_audio_uri, proposal.selected_fields.headword),
            (proposal.selected_fields.example_audio_uri, proposal.selected_fields.example_text),
        ]
        for uri, fallback_text in media_pairs:
            if not uri or uri in filename_map:
                continue
            cleaned_uri = uri.strip()
            if cleaned_uri.startswith("anki://"):
                existing_name = cleaned_uri[len("anki://") :].strip()
                if existing_name:
                    filename_map[uri] = existing_name
                continue
            try:
                resolved = await self.media_resolver.resolve(
                    uri, fallback_text=fallback_text, lang=proposal.lang
                )
            except MediaNotFoundError as exc:
                logger.warning("Skipping unavailable media %s during push: %s", uri, exc)
                continue
            await self.client.store_media_file(resolved.anki_filename, resolved.data)
            filename_map[uri] = resolved.anki_filename
        return filename_map

    async def push_approved(self) -> PushSummary:
        """Push all APPROVED proposals to Anki (Intake addNote + Re-loom safe updateNoteFields)."""
        approved = await self.repo.list_proposals(statuses=[ProposalStatus.APPROVED])
        if not approved:
            return PushSummary(message="当前没有已确认待推送的卡片")

        # Pre-flight AnkiConnect check (3s timeout -> E-ANKI-OFF keeps local APPROVED queue intact)
        try:
            await self.client.version()
        except (AnkiOfflineError, AnkiRpcError) as exc:
            return PushSummary(
                failed_count=len(approved),
                error_code=ErrorCode.E_ANKI_OFF,
                message=f"AnkiConnect 未启动（{ErrorCode.E_ANKI_OFF}），已审卡片安全保留在本地队列: {exc}",
            )

        if self.config.anki.auto_provision:
            langs = sorted({p.lang for p in approved})
            await self.provisioner.ensure_ready(langs)

        summary = PushSummary()

        for proposal in approved:
            mapping = self.config.anki.mapping_for_lang(proposal.lang)
            try:
                media_map = await self._upload_proposal_media(proposal)
                rendered = self.mapper.render_fields(
                    proposal, mapping, media_filename_map=media_map
                )

                if proposal.mode == ProposalMode.CREATE:
                    await self._push_create_one(proposal, mapping, rendered, summary)
                else:
                    await self._push_reloom_one(proposal, mapping, rendered, summary)
            except AnkiOfflineError as exc:
                # Anki dropped mid-batch: keep remaining proposals in APPROVED state
                summary.failed_count += 1
                summary.error_code = ErrorCode.E_ANKI_OFF
                summary.message = f"推送中断（{ErrorCode.E_ANKI_OFF}）：{exc}"
                return summary
            except Exception as exc:
                summary.failed_count += 1
                proposal.error_message = str(exc)
                await self.repo.update_proposal(proposal)

        if summary.conflicts:
            summary.error_code = summary.conflicts[0].error_code
            summary.message = (
                f"成功推送 {summary.pushed_count} 张，{len(summary.conflicts)} 张存在冲突待处理"
            )
        elif summary.failed_count > 0:
            summary.message = f"成功推送 {summary.pushed_count} 张，失败 {summary.failed_count} 张"
        else:
            summary.message = f"成功推送 {summary.pushed_count} 张卡片至 Anki"

        return summary

    async def _push_create_one(
        self,
        proposal: CardProposal,
        mapping,
        rendered_fields: dict[str, str],
        summary: PushSummary,
    ) -> None:
        headword = proposal.selected_fields.headword
        allow_dup = bool(mapping.effective_allow_duplicate() or proposal.allow_duplicate_push)
        try:
            note_id = await self.client.add_note(
                deck_name=mapping.deck,
                model_name=mapping.note_type,
                fields=rendered_fields,
                tags=mapping.tags,
                allow_duplicate=allow_dup,
            )
        except AnkiRpcError as exc:
            if "duplicate" in exc.error_text.lower():
                # Spec §8 E-ANKI-DUP: look up existing Note ID and hand choice to user
                query_field = mapping.resolved_dedup_query_field()
                existing_ids = await self.client.find_notes(
                    f'{query_field}:"{_escape_anki_query(headword)}"'
                )
                existing_nid = existing_ids[0] if existing_ids else None
                proposal.status = ProposalStatus.ERROR
                proposal.error_code = ErrorCode.E_ANKI_DUP
                proposal.anki_note_id = existing_nid
                proposal.error_message = (
                    f"Anki 已存在首字段 '{headword}'（Note ID: {existing_nid}），可选择跳过或仅更新白名单字段"
                )
                await self.repo.update_proposal(proposal)
                summary.failed_count += 1
                summary.conflicts.append(
                    PushConflictItem(
                        proposal_id=proposal.proposal_id,
                        headword=headword,
                        error_code=ErrorCode.E_ANKI_DUP,
                        message=proposal.error_message,
                        existing_note_id=existing_nid,
                    )
                )
                return
            raise

        proposal.status = ProposalStatus.SYNCED
        proposal.anki_note_id = note_id
        proposal.error_code = None
        proposal.error_message = None
        await self.repo.update_proposal(proposal)
        await self.repo.record_synced_headword(proposal.lang, headword, anki_note_id=note_id)
        summary.pushed_count += 1

    async def _push_reloom_one(
        self,
        proposal: CardProposal,
        mapping,
        rendered_fields: dict[str, str],
        summary: PushSummary,
    ) -> None:
        headword = proposal.selected_fields.headword
        note_id = proposal.anki_note_id
        if note_id is None:
            raise ValueError("Re-loom proposal missing anki_note_id")

        # Spec §8 E-ANKI-404: verify note still exists before updating
        existing = await self.client.notes_info([note_id])
        valid_note = next((n for n in existing if n.get("noteId") == note_id), None)
        if valid_note is None:
            proposal.status = ProposalStatus.ERROR
            proposal.error_code = ErrorCode.E_ANKI_404
            proposal.error_message = (
                f"旧卡 Note ID {note_id} 在 Anki 中已被删除，可选择转为新卡重建或跳过"
            )
            await self.repo.update_proposal(proposal)
            summary.failed_count += 1
            summary.conflicts.append(
                PushConflictItem(
                    proposal_id=proposal.proposal_id,
                    headword=headword,
                    error_code=ErrorCode.E_ANKI_404,
                    message=proposal.error_message,
                )
            )
            return

        # AGENTS.md §1 Anti-Overwrite Iron Rule: strict whitelist filtering!
        safe_fields = self.mapper.filter_reloom_fields(rendered_fields, mapping)

        # Defense-in-depth: never let an uninitialized editable_extra_field overwrite
        # an existing non-empty Anki field with an empty string (e.g. mid-session config edit).
        live_fields = valid_note.get("fields") or {}
        for extra_cfg in mapping.editable_extra_fields:
            target_anki_field = mapping.resolve_anki_field_for_extra(extra_cfg)
            if not target_anki_field or target_anki_field not in safe_fields:
                continue
            if extra_cfg.key in proposal.selected_fields.extra:
                continue
            if safe_fields[target_anki_field].strip():
                continue
            live_obj = live_fields.get(target_anki_field)
            live_val = str(live_obj.get("value", "")).strip() if isinstance(live_obj, dict) else ""
            if live_val:
                logger.warning(
                    "Skipped empty overwrite of reloom extra field '%s' on note %s "
                    "(key '%s' was not initialized)",
                    target_anki_field,
                    note_id,
                    extra_cfg.key,
                )
                safe_fields.pop(target_anki_field, None)

        await self.client.update_note_fields(note_id, safe_fields)

        card_ids = [int(c) for c in (valid_note.get("cards") or proposal.anki_card_ids)]
        if card_ids:
            await self.client.clear_card_flags(card_ids)

        proposal.status = ProposalStatus.SYNCED
        proposal.error_code = None
        proposal.error_message = None
        await self.repo.update_proposal(proposal)
        await self.repo.record_synced_headword(proposal.lang, headword, anki_note_id=note_id)
        summary.pushed_count += 1

    async def resolve_conflict(
        self,
        proposal_id: str,
        action: str,
        *,
        existing_note_id: int | None = None,
    ) -> CardProposal:
        proposal = await self.repo.get_proposal(proposal_id)
        if proposal is None:
            raise KeyError(f"Proposal not found: {proposal_id}")

        if action == "skip":
            proposal.status = ProposalStatus.SKIPPED
            proposal.error_code = None
            proposal.error_message = None
            return await self.repo.update_proposal(proposal)

        if action == "recreate":
            proposal.mode = ProposalMode.CREATE
            proposal.anki_note_id = None
            proposal.anki_card_ids = []
            proposal.status = ProposalStatus.APPROVED
            proposal.error_code = None
            proposal.error_message = None
            return await self.repo.update_proposal(proposal)

        if action == "update_whitelist":
            target_nid = existing_note_id or proposal.anki_note_id
            if target_nid is None:
                raise ValueError("Missing existing_note_id for update_whitelist resolution")
            proposal.mode = ProposalMode.RELOOM
            proposal.anki_note_id = target_nid
            proposal.status = ProposalStatus.APPROVED
            proposal.error_code = None
            proposal.error_message = None
            return await self.repo.update_proposal(proposal)

        raise ValueError(f"Unsupported conflict resolution action: {action}")
