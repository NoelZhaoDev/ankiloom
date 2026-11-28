from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ankiloom.db.connection import open_sqlite_sync
from ankiloom.dict_engine.raw_index import RAW_INDEX_SCHEMA
from ankiloom.models import (
    DefinitionCandidate,
    ExampleCandidate,
    ParserTier,
    PronunciationCandidate,
    RawHtmlRef,
    utc_now_iso,
)


class ParsedDictEntry(BaseModel):
    """Canonical normalized result produced by L1 / L2 / L3 parsers."""

    dict_id: str
    tier: ParserTier
    resolved_key: str
    pronunciations: list[PronunciationCandidate] = Field(default_factory=list)
    definitions: list[str] = Field(default_factory=list)
    definition_items: list[DefinitionCandidate] = Field(default_factory=list)
    examples: list[ExampleCandidate] = Field(default_factory=list)
    raw_html_ref: RawHtmlRef | None = None
    warnings: list[str] = Field(default_factory=list)
    open_raw_html: bool = False


def build_l1_json_sqlite(
    jsonl_path: str | Path,
    out_sqlite: str | Path,
    *,
    dict_title: str = "L1 JSON Dictionary",
    overwrite: bool = True,
) -> int:
    """Index a Kaikki/Wiktionary or structured JSONL file into the Raw Layer SQLite format."""
    src = Path(jsonl_path)
    out = Path(out_sqlite)
    if overwrite and out.exists():
        out.unlink()

    count = 0
    with open_sqlite_sync(out, read_only=False) as conn:
        conn.executescript(RAW_INDEX_SCHEMA)
        batch: list[tuple[str, str, str]] = []
        with src.open("r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if not stripped:
                    continue
                obj = json.loads(stripped)
                key = str(obj.get("word") or obj.get("headword") or obj.get("term") or "").strip()
                if not key:
                    continue
                batch.append((key, key.lower(), stripped))
                count += 1
                if len(batch) >= 2000:
                    conn.executemany(
                        "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
                        batch,
                    )
                    batch.clear()
        if batch:
            conn.executemany(
                "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
                batch,
            )
        conn.executemany(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            [
                ("dict_title", dict_title),
                ("format", "L1_JSON"),
                ("entry_count", str(count)),
                ("built_at", utc_now_iso()),
            ],
        )
        conn.commit()
    return count


def _parse_single_json_doc(
    dict_id: str,
    resolved_key: str,
    doc: dict[str, Any],
    *,
    chunk_idx: int = 1,
) -> tuple[
    list[PronunciationCandidate],
    list[str],
    list[DefinitionCandidate],
    list[ExampleCandidate],
]:
    pronunciations: list[PronunciationCandidate] = []
    definitions: list[str] = []
    definition_items: list[DefinitionCandidate] = []
    examples: list[ExampleCandidate] = []

    # 1. Kaikki / Wiktionary schema: sounds + senses
    for sound in doc.get("sounds") or []:
        if not isinstance(sound, dict):
            continue
        ipa = str(sound.get("ipa") or "").strip()
        audio = sound.get("audio_uri") or sound.get("mp3_url") or sound.get("ogg_url")
        tags = sound.get("tags") or []
        variant = str(tags[0]).lower() if tags else sound.get("variant")
        if ipa:
            pronunciations.append(
                PronunciationCandidate(
                    system="ipa",
                    variant=variant,
                    value=ipa,
                    audio_uri=str(audio) if audio else None,
                    source=dict_id,
                )
            )

    pos = str(doc.get("pos") or "").strip()
    ex_idx = 1
    for sense_idx, sense in enumerate(doc.get("senses") or [], start=1):
        if not isinstance(sense, dict):
            continue
        sense_key = f"{dict_id}:c{chunk_idx}:s{sense_idx}"
        sense_pos = str(sense.get("pos") or pos).strip() or None
        sense_trans = str(sense.get("translation") or "").strip() or None
        glosses = sense.get("glosses") or sense.get("raw_glosses") or []
        for g in glosses:
            g_text = str(g).strip()
            if g_text:
                combined = (
                    f"{sense_trans} — {g_text}"
                    if sense_trans
                    else (f"{sense_pos}. {g_text}" if sense_pos else g_text)
                )
                definitions.append(combined)
                definition_items.append(
                    DefinitionCandidate(
                        text=combined,
                        pos=sense_pos,
                        original_text=g_text,
                        translation=sense_trans,
                        sense_key=sense_key,
                        source=dict_id,
                    )
                )
        for ex in sense.get("examples") or []:
            if isinstance(ex, dict):
                text = str(ex.get("text") or "").strip()
                trans = str(ex.get("translation") or "").strip() or None
                audio_uri = ex.get("audio_uri")
            else:
                text = str(ex).strip()
                trans = None
                audio_uri = None
            if text:
                examples.append(
                    ExampleCandidate(
                        id=f"{dict_id}_ex_{ex_idx}",
                        text=text,
                        translation=trans,
                        audio_uri=str(audio_uri) if audio_uri else None,
                        sense_key=sense_key,
                        source=dict_id,
                    )
                )
                ex_idx += 1

    # 2. Yomitan / generic structured JSON fields
    if doc.get("reading"):
        pronunciations.append(
            PronunciationCandidate(
                system="kana",
                variant=None,
                value=str(doc["reading"]).strip(),
                audio_uri=doc.get("audio_uri"),
                source=dict_id,
            )
        )
    if doc.get("pitch_accent"):
        pronunciations.append(
            PronunciationCandidate(
                system="pitch_accent",
                variant=None,
                value=str(doc["pitch_accent"]).strip(),
                audio_uri=None,
                source=dict_id,
            )
        )
    if doc.get("ipa") and not pronunciations:
        pronunciations.append(
            PronunciationCandidate(
                system="ipa",
                variant=doc.get("variant"),
                value=str(doc["ipa"]).strip(),
                audio_uri=doc.get("word_audio_uri"),
                source=dict_id,
            )
        )
    for g in doc.get("glossary") or doc.get("definitions") or []:
        g_text = str(g).strip()
        if g_text and g_text not in definitions:
            definitions.append(g_text)
            definition_items.append(
                DefinitionCandidate(
                    text=g_text,
                    pos=pos or None,
                    original_text=g_text,
                    source=dict_id,
                )
            )
    for ex in doc.get("examples") or []:
        if isinstance(ex, dict):
            text = str(ex.get("text") or "").strip()
            if text:
                examples.append(
                    ExampleCandidate(
                        id=f"{dict_id}_ex_{ex_idx}",
                        text=text,
                        translation=str(ex.get("translation") or "").strip() or None,
                        audio_uri=ex.get("audio_uri"),
                        source=dict_id,
                    )
                )
                ex_idx += 1

    return pronunciations, definitions, definition_items, examples


class L1JsonParser:
    """L1 parser for native structured JSON dictionaries (Kaikki / Yomitan)."""

    def parse(self, dict_id: str, resolved_key: str, raw_payload: str) -> ParsedDictEntry:
        from ankiloom.dict_engine.raw_index import _ENTRY_SEP

        chunks = [c.strip() for c in raw_payload.split(_ENTRY_SEP) if c.strip()]
        all_prons: list[PronunciationCandidate] = []
        all_defs: list[str] = []
        all_def_items: list[DefinitionCandidate] = []
        all_exs: list[ExampleCandidate] = []
        warnings: list[str] = []

        for chunk_idx, chunk in enumerate(chunks, start=1):
            try:
                doc = json.loads(chunk)
            except json.JSONDecodeError as exc:
                warnings.append(f"L1 JSON decode error in {dict_id}: {exc}")
                continue
            if not isinstance(doc, dict):
                continue
            prons, defs, def_items, exs = _parse_single_json_doc(
                dict_id, resolved_key, doc, chunk_idx=chunk_idx
            )
            all_prons.extend(prons)
            for item in def_items:
                if item.text not in all_defs:
                    all_defs.append(item.text)
                    all_def_items.append(item)
            all_exs.extend(exs)

        return ParsedDictEntry(
            dict_id=dict_id,
            tier=ParserTier.L1_JSON,
            resolved_key=resolved_key,
            pronunciations=all_prons,
            definitions=all_defs,
            definition_items=all_def_items,
            examples=all_exs,
            raw_html_ref=RawHtmlRef(dict_id=dict_id, entry_key=resolved_key),
            warnings=warnings,
        )
