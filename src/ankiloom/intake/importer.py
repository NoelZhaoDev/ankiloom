from __future__ import annotations

import csv
import io
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from ankiloom.anki.client import AnkiOfflineError
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.models import (
    CardProposal,
    ErrorCode,
    IntakeItem,
    IntakeSummary,
    ProposalMode,
    ProposalStatus,
    SelectedFields,
    normalize_headword,
)

CORE_COLUMNS = {"headword", "lang", "context_hint"}
_PASTE_SOFT_SEP_RE = re.compile(r"[ \u00a0]{2,}|\u3000+")

AnkiDedupChecker = Callable[[str, list[str]], Awaitable[set[str]]]
AnkiCountChecker = Callable[[str, list[str]], Awaitable[dict[str, int]]]
DedupModeResolver = Callable[[str], str]
DeliveryModeResolver = Callable[[], str]
EffectiveChannelResolver = Callable[[], Awaitable[str]]


def _clean_cell(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _build_intake_items_from_rows(
    headers: list[str], rows: list[list[Any]]
) -> list[IntakeItem]:
    normalized_headers: list[tuple[int, str, str]] = []
    for idx, raw_header in enumerate(headers):
        trimmed = _clean_cell(raw_header)
        if not trimmed:
            continue
        normalized_headers.append((idx, trimmed, trimmed.lower()))

    header_lower_map = {lower: idx for idx, _, lower in normalized_headers}
    if "headword" not in header_lower_map:
        raise ValueError("Input file must contain a 'headword' column")

    items: list[IntakeItem] = []
    for row in rows:
        hw_idx = header_lower_map["headword"]
        headword = _clean_cell(row[hw_idx]) if hw_idx < len(row) else ""

        lang_idx = header_lower_map.get("lang")
        lang = _clean_cell(row[lang_idx]) if (lang_idx is not None and lang_idx < len(row)) else ""

        hint_idx = header_lower_map.get("context_hint")
        context_hint = (
            _clean_cell(row[hint_idx]) if (hint_idx is not None and hint_idx < len(row)) else ""
        )

        raw_row: dict[str, Any] = {}
        for idx, orig_name, lower_name in normalized_headers:
            if lower_name in CORE_COLUMNS:
                continue
            cell_val = row[idx] if idx < len(row) else None
            if cell_val is not None:
                raw_row[orig_name] = (
                    cell_val.strip() if isinstance(cell_val, str) else cell_val
                )
            else:
                raw_row[orig_name] = ""

        items.append(
            IntakeItem(
                headword=headword,
                lang=lang.lower() or None,
                context_hint=context_hint or None,
                raw_row=raw_row,
            )
        )
    return items


def parse_xlsx_bytes(data: bytes, *, sheet_name: str | None = None) -> list[IntakeItem]:
    """Parse an .xlsx file strictly from an in-memory buffer (read-only, zero write handles)."""
    bio = io.BytesIO(data)
    wb = load_workbook(filename=bio, read_only=True, data_only=True)
    try:
        if sheet_name and sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
        else:
            ws = wb.active
        if ws is None:
            return []

        row_iter = ws.iter_rows(values_only=True)
        try:
            header_row = next(row_iter)
        except StopIteration:
            return []

        headers = [_clean_cell(h) for h in header_row]
        rows = [list(r) for r in row_iter]
        return _build_intake_items_from_rows(headers, rows)
    finally:
        wb.close()


def parse_csv_bytes(data: bytes) -> list[IntakeItem]:
    """Parse a UTF-8/UTF-8-BOM CSV strictly from memory."""
    text = data.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    try:
        headers = next(reader)
    except StopIteration:
        return []
    rows = [list(r) for r in reader]
    return _build_intake_items_from_rows(headers, rows)


def parse_quick_paste(text: str, *, default_lang: str = "en") -> list[IntakeItem]:
    """Parse multiline quick paste (`headword`, `headword<TAB>context_hint`, or `headword  context_hint`)."""
    items: list[IntakeItem] = []
    norm_lang = default_lang.strip().lower() or "en"
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if "\t" in stripped:
            headword_part, hint_part = stripped.split("\t", 1)
            headword = headword_part.strip()
            context_hint = hint_part.strip() or None
        else:
            parts = _PASTE_SOFT_SEP_RE.split(stripped, maxsplit=1)
            if len(parts) == 2:
                headword = parts[0].strip()
                context_hint = parts[1].strip() or None
            else:
                headword = stripped
                context_hint = None
        items.append(
            IntakeItem(
                headword=headword,
                lang=norm_lang,
                context_hint=context_hint,
                raw_row={},
            )
        )
    return items


class IntakeService:
    """Read-only intake pipeline with dual-layer deduplication (local DB + optional Anki hook)."""

    def __init__(
        self,
        repo: WorkbenchRepo,
        *,
        default_lang: str = "en",
        anki_dedup_checker: AnkiDedupChecker | None = None,
        anki_count_checker: AnkiCountChecker | None = None,
        dedup_mode_resolver: DedupModeResolver | None = None,
        delivery_mode_resolver: DeliveryModeResolver | None = None,
        effective_channel_resolver: EffectiveChannelResolver | None = None,
        on_anki_offline: Callable[[], None] | None = None,
    ) -> None:
        self.repo = repo
        self.default_lang = default_lang.strip().lower() or "en"
        self.anki_dedup_checker = anki_dedup_checker
        self.anki_count_checker = anki_count_checker
        self.dedup_mode_resolver = dedup_mode_resolver
        self.delivery_mode_resolver = delivery_mode_resolver
        self.effective_channel_resolver = effective_channel_resolver
        self.on_anki_offline = on_anki_offline

    async def import_file(
        self,
        file_path: str | Path,
        *,
        sheet_name: str | None = None,
        default_lang: str | None = None,
        allow_offline_fallback: bool = False,
    ) -> IntakeSummary:
        """Read-only file intake: reads raw bytes into memory without ever modifying source file."""
        path = Path(file_path)
        raw_bytes = path.read_bytes()
        return await self.import_file_bytes(
            raw_bytes,
            filename=path.name,
            sheet_name=sheet_name,
            default_lang=default_lang,
            allow_offline_fallback=allow_offline_fallback,
        )

    async def import_file_bytes(
        self,
        data: bytes,
        *,
        filename: str,
        sheet_name: str | None = None,
        default_lang: str | None = None,
        allow_offline_fallback: bool = False,
    ) -> IntakeSummary:
        suffix = Path(filename).suffix.lower()
        if suffix in {".xlsx", ".xlsm"}:
            items = parse_xlsx_bytes(data, sheet_name=sheet_name)
        elif suffix == ".csv":
            items = parse_csv_bytes(data)
        else:
            raise ValueError(f"Unsupported intake file format: {suffix} (expected .xlsx or .csv)")
        return await self.import_items(
            items,
            default_lang=default_lang,
            allow_offline_fallback=allow_offline_fallback,
        )

    async def import_paste(
        self,
        text: str,
        *,
        default_lang: str | None = None,
        allow_offline_fallback: bool = False,
    ) -> IntakeSummary:
        lang = (default_lang or self.default_lang).strip().lower() or "en"
        items = parse_quick_paste(text, default_lang=lang)
        return await self.import_items(
            items,
            default_lang=lang,
            allow_offline_fallback=allow_offline_fallback,
        )

    async def import_items(
        self,
        items: list[IntakeItem],
        *,
        default_lang: str | None = None,
        allow_offline_fallback: bool = False,
    ) -> IntakeSummary:
        fallback_lang = (default_lang or self.default_lang).strip().lower() or "en"
        summary = IntakeSummary()

        # Group non-empty items by language for batched dedup
        valid_items: list[tuple[str, IntakeItem, str]] = []
        by_lang_headwords: dict[str, list[str]] = {}
        for item in items:
            hw = item.headword.strip()
            if not hw:
                summary.skipped_empty_count += 1
                continue
            lang = (item.lang or fallback_lang).strip().lower() or fallback_lang
            hw_norm = normalize_headword(hw)
            valid_items.append((lang, item, hw_norm))
            by_lang_headwords.setdefault(lang, []).append(hw)

        if not valid_items:
            summary.message = "未检测到有效词条"
            return summary

        mode_by_lang: dict[str, str] = {}
        known_by_lang: dict[str, set[str]] = {}
        anki_counts_by_lang: dict[str, dict[str, int]] = {}
        used_offline_fallback = False
        used_hybrid_offline_local = False
        warn_offline = False

        delivery_mode = (
            self.delivery_mode_resolver().strip().lower()
            if self.delivery_mode_resolver is not None
            else "ankiconnect"
        )
        if self.effective_channel_resolver is not None:
            effective_channel = (await self.effective_channel_resolver()).strip().lower()
        else:
            effective_channel = "apkg" if delivery_mode == "apkg" else "ankiconnect"

        use_local_channel = effective_channel == "apkg"
        if use_local_channel and delivery_mode == "hybrid":
            used_hybrid_offline_local = True

        for lang, hw_list in by_lang_headwords.items():
            mode = (
                self.dedup_mode_resolver(lang).strip().lower()
                if self.dedup_mode_resolver is not None
                else "strict"
            )
            if mode not in {"strict", "warn", "off"}:
                mode = "strict"
            mode_by_lang[lang] = mode

            if mode == "off":
                known_by_lang[lang] = set()
                anki_counts_by_lang[lang] = {}
                continue

            if mode == "warn":
                known_by_lang[lang] = set()
                if use_local_channel:
                    local_known = await self.repo.get_known_headwords(lang)
                    anki_counts_by_lang[lang] = {
                        hw_norm: 1 for hw_norm in local_known
                    }
                    continue
                if self.anki_count_checker is not None:
                    try:
                        raw_counts = await self.anki_count_checker(lang, hw_list)
                        anki_counts_by_lang[lang] = {
                            normalize_headword(k): int(v)
                            for k, v in raw_counts.items()
                            if int(v) > 0
                        }
                    except AnkiOfflineError:
                        if self.on_anki_offline is not None:
                            self.on_anki_offline()
                        if delivery_mode == "hybrid":
                            used_hybrid_offline_local = True
                            local_known = await self.repo.get_known_headwords(lang)
                            anki_counts_by_lang[lang] = {hw_norm: 1 for hw_norm in local_known}
                        else:
                            warn_offline = True
                            anki_counts_by_lang[lang] = {}
                elif self.anki_dedup_checker is not None:
                    try:
                        remote_known = await self.anki_dedup_checker(lang, hw_list)
                        anki_counts_by_lang[lang] = {
                            normalize_headword(w): 1 for w in remote_known
                        }
                    except AnkiOfflineError:
                        if self.on_anki_offline is not None:
                            self.on_anki_offline()
                        if delivery_mode == "hybrid":
                            used_hybrid_offline_local = True
                            local_known = await self.repo.get_known_headwords(lang)
                            anki_counts_by_lang[lang] = {hw_norm: 1 for hw_norm in local_known}
                        else:
                            warn_offline = True
                            anki_counts_by_lang[lang] = {}
                else:
                    anki_counts_by_lang[lang] = {}
                continue

            # mode == "strict" (APKG & hybrid-offline channel use local history without 503;
            # ankiconnect mode enforces live SSOT and raises AnkiOfflineError unless allowed)
            anki_counts_by_lang[lang] = {}
            if use_local_channel or self.anki_dedup_checker is None:
                known_by_lang[lang] = await self.repo.get_known_headwords(lang)
                continue

            try:
                remote_known = await self.anki_dedup_checker(lang, hw_list)
            except AnkiOfflineError:
                if self.on_anki_offline is not None:
                    self.on_anki_offline()
                if delivery_mode == "hybrid":
                    used_hybrid_offline_local = True
                    known_by_lang[lang] = await self.repo.get_known_headwords(lang)
                elif not allow_offline_fallback:
                    raise
                else:
                    used_offline_fallback = True
                    # Offline fallback: preserve and enforce full local history (active + synced)
                    known_by_lang[lang] = await self.repo.get_known_headwords(lang)
            else:
                # Online SSOT: active local queue + live Anki deck state (allows re-importing deleted cards)
                active_known = await self.repo.get_active_headwords(lang)
                known_by_lang[lang] = active_known | {
                    normalize_headword(w) for w in remote_known
                }

        to_create: list[CardProposal] = []
        seen_in_batch: set[tuple[str, str]] = set()

        for lang, item, hw_norm in valid_items:
            hw_clean = item.headword.strip()
            mode = mode_by_lang[lang]
            if mode == "strict":
                if hw_norm in known_by_lang[lang] or (lang, hw_norm) in seen_in_batch:
                    summary.skipped_duplicate_count += 1
                    summary.skipped_duplicates.append(hw_clean)
                    continue
                seen_in_batch.add((lang, hw_norm))

            existing_cnt = anki_counts_by_lang.get(lang, {}).get(hw_norm, 0)
            if mode == "warn" and existing_cnt > 0:
                summary.duplicate_warning_count += 1
                summary.duplicate_warnings.append(hw_clean)

            proposal = CardProposal(
                mode=ProposalMode.CREATE,
                lang=lang,
                context_hint=item.context_hint,
                status=ProposalStatus.PENDING,
                raw_row=dict(item.raw_row),
                selected_fields=SelectedFields(headword=hw_clean),
                existing_anki_count=existing_cnt,
            )
            to_create.append(proposal)

        if to_create:
            await self.repo.bulk_create_proposals(to_create)
            summary.imported_count = len(to_create)
            summary.proposal_ids = [p.proposal_id for p in to_create]

        if summary.skipped_duplicate_count > 0:
            summary.error_code = ErrorCode.E_INTAKE_DUP
            summary.message = (
                f"导入 {summary.imported_count} 词，自动跳过 {summary.skipped_duplicate_count} 个重复词"
            )
        elif summary.duplicate_warning_count > 0:
            summary.message = (
                f"成功导入 {summary.imported_count} 词（其中 {summary.duplicate_warning_count} 词在 Anki 已有同词头卡片，审卡时将提示）"
            )
        else:
            summary.message = f"成功导入 {summary.imported_count} 词"

        if used_hybrid_offline_local:
            summary.message += "（Anki 不可达，已按本地历史去重）"
        elif used_offline_fallback:
            summary.message += "（Anki 离线，已按本地历史记录去重）"
        elif warn_offline:
            summary.message += "（Anki 离线，暂未统计已有同词头卡片数）"

        return summary
