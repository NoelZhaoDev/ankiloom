from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import os
import re
import sqlite3
import tempfile
import time
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ankiloom.anki.mapper import AnkiFieldMapper
from ankiloom.anki.model_schema import (
    ModelSchemaResolver,
    ResolvedModelSchema,
    _build_field_aware_fallback_templates,
    load_exported_anki_schema,
    stable_anki_id,
)
from ankiloom.anki.provisioner import ANKILOOM_BASIC_MODEL_ID
from ankiloom.config import AppConfig
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.media.resolver import MediaNotFoundError, MediaResolver
from ankiloom.models import (
    ApkgExportBatch,
    ApkgExportSummary,
    CardProposal,
    ProposalMode,
    ProposalStatus,
    normalize_headword,
)

logger = logging.getLogger(__name__)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_BASE91_ALPHABET = (
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    "!#$%&()*+,-./:;<=>?@[]^_`{|}~"
)

__all__ = [
    "ApkgExporter",
    "compute_field_checksum",
    "deterministic_guid",
    "load_exported_anki_schema",
    "stable_anki_id",
    "strip_html_for_sort_field",
    "_build_field_aware_fallback_templates",
]


def deterministic_guid(seed: str) -> str:
    """Encode a deterministic SHA-256 hash into a compact Anki-compatible GUID string."""
    num = int.from_bytes(hashlib.sha256(seed.encode("utf-8")).digest()[:8], "big")
    base = len(_BASE91_ALPHABET)
    chars: list[str] = []
    while num > 0:
        num, rem = divmod(num, base)
        chars.append(_BASE91_ALPHABET[rem])
    return "".join(chars) or "a"


def strip_html_for_sort_field(value: str) -> str:
    plain = _HTML_TAG_RE.sub("", value or "")
    return html.unescape(plain).strip()


def compute_field_checksum(sort_field_plain: str) -> int:
    """Anki's 32-bit unsigned SHA-1 prefix checksum on the stripped first field."""
    digest = hashlib.sha1(sort_field_plain.encode("utf-8")).hexdigest()
    return int(digest[:8], 16)


@dataclass
class _PreparedApkgNote:
    proposal: CardProposal
    deck_name: str
    deck_id: int
    model: ResolvedModelSchema
    guid: str
    ordered_values: list[str]
    tags: list[str]


def _format_schema_source_note(schema: ResolvedModelSchema) -> str:
    if schema.source == "anki_live":
        suffix = "model_id 精确对齐" if schema.identity_exact else "实时模板"
        return f"Anki 实时 `{schema.name}`（{suffix}）"
    if schema.source == "schema_file":
        suffix = "model_id 精确对齐" if schema.identity_exact else "schema 文件"
        return f"schema 文件 `{schema.name}`（{suffix}）"
    if schema.source == "anki_cache":
        suffix = "model_id 精确对齐" if schema.identity_exact else "本地缓存"
        return f"本地缓存 `{schema.name}`（{suffix}）"
    if schema.source == "builtin":
        return f"内置 `{schema.name}`"
    if schema.source == "preview":
        return f"自定义预览 `{schema.name}`（哈希 ID）"
    return f"字段回退 `{schema.name}`（哈希 ID）"


def _build_model_json_entry(
    spec: ResolvedModelSchema, *, now_sec: int, default_deck_id: int
) -> dict[str, Any]:
    fields_meta = [
        {
            "name": fname,
            "ord": idx,
            "sticky": False,
            "rtl": False,
            "font": "Arial",
            "size": 20,
            "media": [],
        }
        for idx, fname in enumerate(spec.field_names)
    ]
    tmpls_meta = [
        {
            "name": tmpl.get("Name") or f"Card {idx + 1}",
            "ord": idx,
            "qfmt": tmpl.get("Front", ""),
            "afmt": tmpl.get("Back", ""),
            "bqfmt": "",
            "bafmt": "",
            "did": None,
            "bfont": "",
            "bsize": 0,
        }
        for idx, tmpl in enumerate(spec.templates)
    ]
    return {
        "id": spec.model_id,
        "name": spec.name,
        "type": 0,
        "mod": now_sec,
        "usn": -1,
        "sortf": 0,
        "did": default_deck_id,
        "tmpls": tmpls_meta,
        "flds": fields_meta,
        "css": spec.css,
        "latexPre": "",
        "latexPost": "",
        "latexsvg": False,
        "req": [[0, "any", [0]]],
        "tags": [],
        "vers": [],
    }


def _build_deck_json_entry(deck_id: int, name: str, *, now_sec: int) -> dict[str, Any]:
    return {
        "id": deck_id,
        "name": name,
        "mod": now_sec,
        "usn": -1,
        "lrnToday": [0, 0],
        "revToday": [0, 0],
        "newToday": [0, 0],
        "timeToday": [0, 0],
        "collapsed": False,
        "browserCollapsed": False,
        "desc": "",
        "dyn": 0,
        "conf": 1,
        "extendNew": 0,
        "extendRev": 0,
    }


def _init_anki2_schema(conn: sqlite3.Connection) -> None:
    statements = [
        (
            "CREATE TABLE col ("
            "id integer primary key, crt integer not null, mod integer not null, "
            "scm integer not null, ver integer not null, dty integer not null, "
            "usn integer not null, ls integer not null, conf text not null, "
            "models text not null, decks text not null, dconf text not null, tags text not null)"
        ),
        (
            "CREATE TABLE notes ("
            "id integer primary key, guid text not null, mid integer not null, "
            "mod integer not null, usn integer not null, tags text not null, "
            "flds text not null, sfld text not null, csum integer not null, "
            "flags integer not null, data text not null)"
        ),
        (
            "CREATE TABLE cards ("
            "id integer primary key, nid integer not null, did integer not null, "
            "ord integer not null, mod integer not null, usn integer not null, "
            "type integer not null, queue integer not null, due integer not null, "
            "ivl integer not null, factor integer not null, reps integer not null, "
            "lapses integer not null, left integer not null, odue integer not null, "
            "odid integer not null, flags integer not null, data text not null)"
        ),
        (
            "CREATE TABLE revlog ("
            "id integer primary key, cid integer not null, usn integer not null, "
            "ease integer not null, ivl integer not null, lastIvl integer not null, "
            "factor integer not null, time integer not null, type integer not null)"
        ),
        (
            "CREATE TABLE graves ("
            "usn integer not null, oid integer not null, type integer not null)"
        ),
        "CREATE INDEX ix_notes_usn ON notes (usn)",
        "CREATE INDEX ix_cards_usn ON cards (usn)",
        "CREATE INDEX ix_revlog_usn ON revlog (usn)",
        "CREATE INDEX ix_cards_nid ON cards (nid)",
        "CREATE INDEX ix_cards_sched ON cards (did, queue, due)",
        "CREATE INDEX ix_revlog_cid ON revlog (cid)",
        "CREATE INDEX ix_notes_csum ON notes (csum)",
    ]
    for stmt in statements:
        conn.execute(stmt)


def _write_apkg_sync(
    output_path: Path,
    notes: list[_PreparedApkgNote],
    media_blobs: dict[str, bytes],
) -> None:
    """Build an Anki-compatible .apkg archive atomically using Python stdlib only."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    now_ms = int(time.time() * 1000)
    now_sec = now_ms // 1000

    decks_map: dict[str, dict[str, Any]] = {
        "1": _build_deck_json_entry(1, "Default", now_sec=now_sec)
    }
    models_map: dict[str, dict[str, Any]] = {}

    for item in notes:
        did_key = str(item.deck_id)
        if did_key not in decks_map:
            decks_map[did_key] = _build_deck_json_entry(item.deck_id, item.deck_name, now_sec=now_sec)
        mid_key = str(item.model.model_id)
        if mid_key not in models_map:
            models_map[mid_key] = _build_model_json_entry(
                item.model, now_sec=now_sec, default_deck_id=item.deck_id
            )

    default_conf = {
        "activeDecks": [1],
        "curDeck": 1,
        "newSpread": 0,
        "collapseTime": 1200,
        "timeLim": 0,
        "estTimes": True,
        "dueCounts": True,
        "curModel": str(notes[0].model.model_id) if notes else str(ANKILOOM_BASIC_MODEL_ID),
        "nextPos": len(notes) + 1,
        "sortType": "noteFld",
        "sortBackwards": False,
        "addToCur": True,
    }
    default_dconf = {
        "1": {
            "id": 1,
            "name": "Default",
            "mod": 0,
            "usn": 0,
            "maxTaken": 60,
            "autoplay": True,
            "timer": 0,
            "replayq": True,
            "new": {
                "bury": False,
                "delays": [1, 10],
                "initialFactor": 2500,
                "ints": [1, 4, 0],
                "order": 1,
                "perDay": 20,
            },
            "rev": {
                "bury": False,
                "ease4": 1.3,
                "ivlFct": 1,
                "maxIvl": 36500,
                "perDay": 200,
                "hardFactor": 1.2,
            },
            "lapse": {
                "delays": [10],
                "leechAction": 1,
                "leechFails": 8,
                "minInt": 1,
                "mult": 0,
            },
        }
    }

    with tempfile.TemporaryDirectory(prefix="ankiloom_apkg_") as tmp_dir:
        anki2_path = Path(tmp_dir) / "collection.anki2"
        conn = sqlite3.connect(str(anki2_path))
        try:
            _init_anki2_schema(conn)
            conn.execute(
                """
                INSERT INTO col (id, crt, mod, scm, ver, dty, usn, ls, conf, models, decks, dconf, tags)
                VALUES (1, ?, ?, ?, 11, 0, 0, 0, ?, ?, ?, ?, '{}')
                """,
                (
                    now_sec,
                    now_ms,
                    now_ms,
                    json.dumps(default_conf, ensure_ascii=False),
                    json.dumps(models_map, ensure_ascii=False),
                    json.dumps(decks_map, ensure_ascii=False),
                    json.dumps(default_dconf, ensure_ascii=False),
                ),
            )

            next_id = now_ms
            for idx, item in enumerate(notes, start=1):
                note_id = next_id
                next_id += 1
                flds_joined = "\x1f".join(item.ordered_values)
                sfld_plain = strip_html_for_sort_field(
                    item.ordered_values[0] if item.ordered_values else ""
                )
                csum = compute_field_checksum(sfld_plain)
                cleaned_tags = [t.strip().replace(" ", "_") for t in item.tags if t.strip()]
                tags_str = f" {' '.join(cleaned_tags)} " if cleaned_tags else ""

                conn.execute(
                    """
                    INSERT INTO notes (id, guid, mid, mod, usn, tags, flds, sfld, csum, flags, data)
                    VALUES (?, ?, ?, ?, -1, ?, ?, ?, ?, 0, '')
                    """,
                    (
                        note_id,
                        item.guid,
                        item.model.model_id,
                        now_sec,
                        tags_str,
                        flds_joined,
                        sfld_plain,
                        csum,
                    ),
                )

                for tmpl_ord in range(len(item.model.templates)):
                    card_id = next_id
                    next_id += 1
                    conn.execute(
                        """
                        INSERT INTO cards (
                            id, nid, did, ord, mod, usn, type, queue, due,
                            ivl, factor, reps, lapses, left, odue, odid, flags, data
                        ) VALUES (?, ?, ?, ?, ?, -1, 0, 0, ?, 0, 0, 0, 0, 0, 0, 0, 0, '')
                        """,
                        (card_id, note_id, item.deck_id, tmpl_ord, now_sec, idx),
                    )
            conn.commit()
        finally:
            conn.close()

        fd, tmp_zip_name = tempfile.mkstemp(
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            dir=str(output_path.parent),
        )
        os.close(fd)
        tmp_zip_path = Path(tmp_zip_name)
        try:
            with zipfile.ZipFile(tmp_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(anki2_path, arcname="collection.anki2")
                media_index: dict[str, str] = {}
                for media_idx, (fname, blob) in enumerate(sorted(media_blobs.items())):
                    key = str(media_idx)
                    media_index[key] = fname
                    zf.writestr(key, blob)
                zf.writestr("media", json.dumps(media_index, ensure_ascii=False))
            os.replace(tmp_zip_path, output_path)
        except Exception:
            tmp_zip_path.unlink(missing_ok=True)
            raise


class ApkgExporter:
    """Option-A APKG exporter: package APPROVED create proposals, mark SYNCED, keep recent history."""

    def __init__(
        self,
        config: AppConfig,
        repo: WorkbenchRepo,
        media_resolver: MediaResolver,
        *,
        mapper: AnkiFieldMapper | None = None,
        config_base_dir: Path | None = None,
        schema_resolver: ModelSchemaResolver | None = None,
    ) -> None:
        self.config = config
        self.repo = repo
        self.media_resolver = media_resolver
        self.mapper = mapper or AnkiFieldMapper()
        self.config_base_dir = config_base_dir
        self.schema_resolver = schema_resolver or ModelSchemaResolver(
            config,
            client=None,
            delivery=None,
            base_dir=config_base_dir,
        )

    async def export_approved(self) -> ApkgExportSummary:
        approved = await self.repo.list_proposals(statuses=[ProposalStatus.APPROVED])
        if not approved:
            return ApkgExportSummary(message="当前没有已确认待导出的卡片")

        exportable = [p for p in approved if p.mode == ProposalMode.CREATE]
        skipped_reloom = len(approved) - len(exportable)
        if not exportable:
            return ApkgExportSummary(
                skipped_reloom_count=skipped_reloom,
                message=(
                    f"已跳过 {skipped_reloom} 张旧卡返工条目（APKG 导出不支持覆盖旧卡，请在桌面 AnkiConnect 模式推送）"
                ),
            )

        prepared_notes: list[_PreparedApkgNote] = []
        media_blobs: dict[str, bytes] = {}
        decks_seen: list[str] = []
        model_memo: dict[tuple[str, str], ResolvedModelSchema] = {}
        used_schemas: list[ResolvedModelSchema] = []

        for proposal in exportable:
            mapping = self.config.anki.mapping_for_lang(proposal.lang)
            media_filename_map = await self._collect_proposal_media(proposal, media_blobs)
            rendered = self.mapper.render_fields(
                proposal, mapping, media_filename_map=media_filename_map
            )
            memo_key = (proposal.lang.strip().lower() or "en", mapping.note_type or "")
            model_spec = model_memo.get(memo_key)
            if model_spec is None:
                model_spec = await self.schema_resolver.resolve(mapping, purpose="export")
                model_memo[memo_key] = model_spec
                used_schemas.append(model_spec)
            ordered_values = [rendered.get(fname, "") for fname in model_spec.field_names]

            deck_name = mapping.deck.strip() or f"AnkiLoom::{proposal.lang.upper()}"
            deck_id = stable_anki_id(f"ankiloom:deck:{deck_name}")
            if deck_name not in decks_seen:
                decks_seen.append(deck_name)

            allow_dup = bool(mapping.effective_allow_duplicate() or proposal.allow_duplicate_push)
            if allow_dup:
                guid_seed = f"ankiloom:note:proposal:{proposal.proposal_id}"
            else:
                hw_norm = normalize_headword(proposal.selected_fields.headword)
                guid_seed = f"ankiloom:note:{deck_name}|{model_spec.name}|{hw_norm}"

            prepared_notes.append(
                _PreparedApkgNote(
                    proposal=proposal,
                    deck_name=deck_name,
                    deck_id=deck_id,
                    model=model_spec,
                    guid=deterministic_guid(guid_seed),
                    ordered_values=ordered_values,
                    tags=list(mapping.tags),
                )
            )

        batch_id = str(uuid.uuid4())
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        short_id = batch_id.split("-")[0]
        filename = f"ankiloom_{stamp}_{len(prepared_notes)}cards_{short_id}.apkg"
        export_dir = Path(self.config.storage.apkg_export_dir).expanduser()
        output_path = export_dir / filename

        await asyncio.to_thread(_write_apkg_sync, output_path, prepared_notes, media_blobs)

        batch = ApkgExportBatch(
            batch_id=batch_id,
            filename=filename,
            file_path=str(output_path),
            card_count=len(prepared_notes),
            media_count=len(media_blobs),
            decks=decks_seen,
            proposal_ids=[n.proposal.proposal_id for n in prepared_notes],
            headwords=[n.proposal.selected_fields.headword for n in prepared_notes],
        )
        saved_batch = await self.repo.create_export_batch(batch)

        # Option A: transition exported cards to SYNCED & record local dedup history
        for note in prepared_notes:
            prop = note.proposal
            prop.status = ProposalStatus.SYNCED
            prop.error_code = None
            prop.error_message = None
            await self.repo.update_proposal(prop)
            await self.repo.record_synced_headword(prop.lang, prop.selected_fields.headword)

        pruned = await self.repo.prune_old_export_batches(
            keep_limit=self.config.anki.apkg_history_limit
        )
        for old_batch in pruned:
            try:
                Path(old_batch.file_path).unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Failed to remove pruned APKG %s: %s", old_batch.file_path, exc)

        msg = f"已打包 {saved_batch.card_count} 张卡片（含 {saved_batch.media_count} 个音频）为 {filename}"
        if used_schemas:
            unique_notes = list(dict.fromkeys(_format_schema_source_note(s) for s in used_schemas))
            msg += f"；模板：{' / '.join(unique_notes)}"
        if skipped_reloom > 0:
            msg += f"；已跳过 {skipped_reloom} 张旧卡返工条目"

        return ApkgExportSummary(
            batch_id=saved_batch.batch_id,
            filename=saved_batch.filename,
            card_count=saved_batch.card_count,
            media_count=saved_batch.media_count,
            decks=saved_batch.decks,
            skipped_reloom_count=skipped_reloom,
            download_url=saved_batch.download_url,
            message=msg,
        )

    async def _collect_proposal_media(
        self, proposal: CardProposal, media_blobs: dict[str, bytes]
    ) -> dict[str, str]:
        filename_map: dict[str, str] = {}
        media_pairs = [
            (proposal.selected_fields.word_audio_uri, proposal.selected_fields.headword),
            (proposal.selected_fields.example_audio_uri, proposal.selected_fields.example_text),
        ]
        for uri, fallback_text in media_pairs:
            if not uri or uri in filename_map:
                continue
            cleaned_uri = uri.strip()
            if not cleaned_uri:
                continue
            if cleaned_uri.startswith("anki://"):
                existing_name = cleaned_uri[len("anki://") :].strip()
                if existing_name:
                    filename_map[uri] = existing_name
                continue
            try:
                resolved = await self.media_resolver.resolve(
                    cleaned_uri, fallback_text=fallback_text, lang=proposal.lang
                )
            except MediaNotFoundError as exc:
                logger.warning("Skipping unavailable media %s during APKG export: %s", uri, exc)
                continue
            filename_map[uri] = resolved.anki_filename
            if resolved.anki_filename not in media_blobs:
                media_blobs[resolved.anki_filename] = resolved.data
        return filename_map
