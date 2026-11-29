from __future__ import annotations

import html
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ankiloom.db.connection import open_sqlite_sync
from ankiloom.dict_engine.raw_index import (
    _ENTRY_SEP,
    RAW_INDEX_INDEXES_SQL,
    RAW_INDEX_TABLES_SQL,
)
from ankiloom.models import (
    DefinitionCandidate,
    ExampleCandidate,
    ParserTier,
    PronunciationCandidate,
    RawHtmlRef,
    utc_now_iso,
)

STANDARD_JSONL_SCHEMA_VERSION = "ankiloom_jsonl_v1"

_LANG_CODE_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})*$")
_URI_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_SAFE_VIRTUAL_SCHEMES = ("local://", "mdd://", "tts://", "anki://")
_HTTP_SCHEMES = ("http://", "https://")


def _clean_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("must be a string")
    cleaned = value.strip()
    return cleaned or None


def _clean_required_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty")
    return cleaned


def _validate_audio_path(value: Any) -> str | None:
    cleaned = _clean_optional_str(value)
    if cleaned is None:
        return None
    normalized = cleaned.replace("\\", "/")
    lowered = normalized.lower()

    if lowered.startswith(_SAFE_VIRTUAL_SCHEMES):
        rest = normalized.split("://", 1)[1]
        if any(part == ".." for part in rest.split("/")):
            raise ValueError("audio_path must not contain '..' path traversal")
        return normalized

    if lowered.startswith(_HTTP_SCHEMES):
        return normalized

    if _URI_SCHEME_RE.match(normalized):
        raise ValueError(
            "audio_path uses an unsupported URI scheme (use a relative path, local://, or https://)"
        )

    if normalized.startswith("/"):
        raise ValueError("audio_path must be a relative path (absolute paths are not allowed)")

    parts = [p for p in normalized.split("/") if p]
    if any(part == ".." for part in parts):
        raise ValueError("audio_path must not contain '..' path traversal")

    return "/".join(parts) or None


def normalize_l1_audio_uri(audio_path: str | None) -> str | None:
    """Convert an L1 audio_path into a MediaResolver-compatible virtual URI.

    Relative local paths map to `local://<path>` (resolved under `storage.local_media_dir`).
    External `http(s)://` URLs return None here so backend MediaResolver never makes
    unbounded outbound HTTP fetches (they remain playable in the escape hatch HTML).
    """
    if not audio_path:
        return None
    cleaned = audio_path.strip().replace("\\", "/")
    if not cleaned:
        return None
    lowered = cleaned.lower()
    if lowered.startswith(_SAFE_VIRTUAL_SCHEMES):
        return cleaned
    if lowered.startswith(_HTTP_SCHEMES):
        return None
    rel = cleaned.lstrip("/")
    return f"local://{rel}" if rel else None


class JsonlPronunciation(BaseModel):
    """Standard AnkiLoom JSONL pronunciation item."""

    model_config = ConfigDict(extra="forbid")

    text: str
    region: str | None = None
    audio_path: str | None = None

    @field_validator("text", mode="before")
    @classmethod
    def _validate_text(cls, v: Any) -> str:
        return _clean_required_str(v, "pronunciations[].text")

    @field_validator("region", mode="before")
    @classmethod
    def _validate_region(cls, v: Any) -> str | None:
        return _clean_optional_str(v)

    @field_validator("audio_path", mode="before")
    @classmethod
    def _validate_audio(cls, v: Any) -> str | None:
        return _validate_audio_path(v)


class JsonlExample(BaseModel):
    """Standard AnkiLoom JSONL example item."""

    model_config = ConfigDict(extra="forbid")

    text: str
    translation: str | None = None
    audio_path: str | None = None

    @field_validator("text", mode="before")
    @classmethod
    def _validate_text(cls, v: Any) -> str:
        return _clean_required_str(v, "examples[].text")

    @field_validator("translation", mode="before")
    @classmethod
    def _validate_translation(cls, v: Any) -> str | None:
        return _clean_optional_str(v)

    @field_validator("audio_path", mode="before")
    @classmethod
    def _validate_audio(cls, v: Any) -> str | None:
        return _validate_audio_path(v)


class JsonlSense(BaseModel):
    """Standard AnkiLoom JSONL sense item."""

    model_config = ConfigDict(extra="forbid")

    pos: str | None = None
    definition: str
    translation: str | None = None
    examples: list[JsonlExample] = Field(default_factory=list)

    @field_validator("pos", mode="before")
    @classmethod
    def _validate_pos(cls, v: Any) -> str | None:
        return _clean_optional_str(v)

    @field_validator("definition", mode="before")
    @classmethod
    def _validate_definition(cls, v: Any) -> str:
        return _clean_required_str(v, "senses[].definition")

    @field_validator("translation", mode="before")
    @classmethod
    def _validate_translation(cls, v: Any) -> str | None:
        return _clean_optional_str(v)


class StandardJsonlEntry(BaseModel):
    """Strict AnkiLoom Standard JSONL v1 dictionary entry contract."""

    model_config = ConfigDict(extra="forbid")

    headword: str
    lang: str
    aliases: list[str] = Field(default_factory=list)
    pronunciations: list[JsonlPronunciation] = Field(default_factory=list)
    senses: list[JsonlSense] = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    notes: str = ""

    @field_validator("headword", mode="before")
    @classmethod
    def _validate_headword(cls, v: Any) -> str:
        return _clean_required_str(v, "headword")

    @field_validator("lang", mode="before")
    @classmethod
    def _validate_lang(cls, v: Any) -> str:
        cleaned = _clean_required_str(v, "lang").lower()
        if not _LANG_CODE_RE.match(cleaned):
            raise ValueError(
                f"lang must be an ISO 639-1 language code (e.g. 'en', 'ja'), got '{cleaned}'"
            )
        return cleaned

    @field_validator("aliases", mode="before")
    @classmethod
    def _validate_aliases(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("aliases must be a list of strings")
        out: list[str] = []
        seen: set[str] = set()
        for item in v:
            if not isinstance(item, str):
                raise ValueError("each alias must be a string")
            cleaned = item.strip()
            low = cleaned.lower()
            if cleaned and low not in seen:
                seen.add(low)
                out.append(cleaned)
        return out

    @field_validator("tags", mode="before")
    @classmethod
    def _validate_tags(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("tags must be a list of strings")
        out: list[str] = []
        seen: set[str] = set()
        for item in v:
            if not isinstance(item, str):
                raise ValueError("each tag must be a string")
            cleaned = item.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned)
        return out

    @field_validator("notes", mode="before")
    @classmethod
    def _validate_notes(cls, v: Any) -> str:
        if v is None:
            return ""
        if not isinstance(v, str):
            raise ValueError("notes must be a string")
        return v.strip()


class JsonlLineError(BaseModel):
    """Per-line validation failure recorded during JSONL import."""

    line_no: int
    reason: str


class JsonlImportReport(BaseModel):
    """Structured summary produced by importing a Standard JSONL dictionary."""

    sqlite_path: Path
    entry_count: int
    alias_count: int
    skipped_count: int
    errors: list[JsonlLineError] = Field(default_factory=list)
    detected_langs: list[str] = Field(default_factory=list)
    elapsed_sec: float = 0.0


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


def _format_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors()[:3]:
        loc = ".".join(str(x) for x in err.get("loc", ()))
        msg = str(err.get("msg") or "invalid value")
        parts.append(f"{loc}: {msg}" if loc else msg)
    extra = len(exc.errors()) - 3
    summary = "; ".join(parts)
    if extra > 0:
        summary += f" (+{extra} more)"
    return summary


def import_jsonl_to_sqlite(
    jsonl_path: str | Path,
    out_sqlite: str | Path,
    *,
    dict_title: str | None = None,
    overwrite: bool = True,
) -> JsonlImportReport:
    """Validate and import an AnkiLoom Standard JSONL v1 file into Raw Layer SQLite.

    - Validates every non-empty line strictly against `StandardJsonlEntry`.
    - Records line number + concise reason for invalid lines and skips them without
      aborting the batch.
    - Indexes `headword` into `entries` and non-self `aliases` into `links`.
    - Writes atomically via a temporary SQLite file and never overwrites an existing
      healthy SQLite file if zero valid entries were imported.
    """
    t0 = time.perf_counter()
    src = Path(jsonl_path)
    out = Path(out_sqlite)
    if not src.is_file():
        raise FileNotFoundError(f"JSONL dictionary file not found: {src}")
    if out.exists() and not overwrite:
        raise FileExistsError(f"Output SQLite already exists: {out}")

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_sqlite = out.with_name(f".{out.name}.tmp.{os.getpid()}.{time.time_ns()}")

    entry_count = 0
    alias_count = 0
    errors: list[JsonlLineError] = []
    detected_langs: list[str] = []
    seen_langs: set[str] = set()
    resolved_title = (dict_title or src.stem).strip() or src.stem

    try:
        with open_sqlite_sync(tmp_sqlite, read_only=False) as conn:
            conn.execute("PRAGMA journal_mode = OFF;")
            conn.execute("PRAGMA synchronous = OFF;")
            conn.executescript(RAW_INDEX_TABLES_SQL)

            entry_batch: list[tuple[str, str, str]] = []
            link_batch: list[tuple[str, str, str]] = []

            with src.open("r", encoding="utf-8-sig") as fh:
                for line_no, raw_line in enumerate(fh, start=1):
                    stripped = raw_line.strip()
                    if not stripped:
                        continue
                    try:
                        obj = json.loads(stripped)
                    except json.JSONDecodeError as exc:
                        errors.append(
                            JsonlLineError(line_no=line_no, reason=f"Invalid JSON: {exc.msg}")
                        )
                        continue
                    if not isinstance(obj, dict):
                        errors.append(
                            JsonlLineError(
                                line_no=line_no, reason="Expected a JSON object on each line"
                            )
                        )
                        continue
                    try:
                        entry = StandardJsonlEntry.model_validate(obj)
                    except ValidationError as exc:
                        errors.append(
                            JsonlLineError(
                                line_no=line_no, reason=_format_validation_error(exc)
                            )
                        )
                        continue

                    if entry.lang not in seen_langs:
                        seen_langs.add(entry.lang)
                        detected_langs.append(entry.lang)

                    canonical_json = entry.model_dump_json(exclude_none=True)
                    hw_lower = entry.headword.lower()
                    entry_batch.append((entry.headword, hw_lower, canonical_json))
                    entry_count += 1

                    for alias in entry.aliases:
                        alias_lower = alias.lower()
                        if alias_lower == hw_lower:
                            continue
                        link_batch.append((alias, alias_lower, entry.headword))
                        alias_count += 1

                    if len(entry_batch) >= 2000:
                        conn.executemany(
                            "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
                            entry_batch,
                        )
                        entry_batch.clear()
                    if len(link_batch) >= 4000:
                        conn.executemany(
                            "INSERT INTO links (source_key, source_lower, target_key) VALUES (?, ?, ?)",
                            link_batch,
                        )
                        link_batch.clear()

            if entry_batch:
                conn.executemany(
                    "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
                    entry_batch,
                )
            if link_batch:
                conn.executemany(
                    "INSERT INTO links (source_key, source_lower, target_key) VALUES (?, ?, ?)",
                    link_batch,
                )

            if entry_count > 0:
                conn.executescript(RAW_INDEX_INDEXES_SQL)
                conn.executemany(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    [
                        ("dict_title", resolved_title),
                        ("format", "L1_JSON"),
                        ("schema_version", STANDARD_JSONL_SCHEMA_VERSION),
                        ("entry_count", str(entry_count)),
                        ("link_count", str(alias_count)),
                        ("skipped_count", str(len(errors))),
                        ("langs", ",".join(detected_langs)),
                        ("built_at", utc_now_iso()),
                    ],
                )
                conn.commit()
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA synchronous = NORMAL;")

        if entry_count > 0:
            os.replace(tmp_sqlite, out)
        else:
            tmp_sqlite.unlink(missing_ok=True)
    finally:
        for suffix in ("", "-wal", "-shm"):
            leftover = Path(f"{tmp_sqlite}{suffix}")
            if leftover.exists():
                leftover.unlink(missing_ok=True)

    return JsonlImportReport(
        sqlite_path=out,
        entry_count=entry_count,
        alias_count=alias_count,
        skipped_count=len(errors),
        errors=errors,
        detected_langs=detected_langs,
        elapsed_sec=time.perf_counter() - t0,
    )


def build_l1_json_sqlite(
    jsonl_path: str | Path,
    out_sqlite: str | Path,
    *,
    dict_title: str = "L1 JSON Dictionary",
    overwrite: bool = True,
) -> int:
    """Convenience wrapper returning the number of imported entries."""
    report = import_jsonl_to_sqlite(
        jsonl_path, out_sqlite, dict_title=dict_title, overwrite=overwrite
    )
    return report.entry_count


def _map_pronunciation_region(region: str | None) -> tuple[str, str | None]:
    reg = (region or "").strip().lower()
    if reg in {"pitch", "pitch_accent"}:
        return "pitch_accent", None
    if reg in {"kana", "reading"}:
        return "kana", None
    if reg == "pinyin":
        return "pinyin", None
    return "ipa", (reg or None)


def _parse_standard_entry(
    dict_id: str,
    entry: StandardJsonlEntry,
    *,
    chunk_idx: int,
    example_start_idx: int,
) -> tuple[
    list[PronunciationCandidate],
    list[str],
    list[DefinitionCandidate],
    list[ExampleCandidate],
    int,
]:
    pronunciations: list[PronunciationCandidate] = []
    definitions: list[str] = []
    definition_items: list[DefinitionCandidate] = []
    examples: list[ExampleCandidate] = []

    for pron in entry.pronunciations:
        system, variant = _map_pronunciation_region(pron.region)
        pronunciations.append(
            PronunciationCandidate(
                system=system,  # type: ignore[arg-type]
                variant=variant,
                value=pron.text,
                audio_uri=normalize_l1_audio_uri(pron.audio_path),
                source=dict_id,
            )
        )

    ex_idx = example_start_idx
    for sense_idx, sense in enumerate(entry.senses, start=1):
        sense_key = f"{dict_id}:c{chunk_idx}:s{sense_idx}"
        if sense.translation:
            combined = f"{sense.translation} — {sense.definition}"
        elif sense.pos:
            combined = f"{sense.pos} {sense.definition}"
        else:
            combined = sense.definition

        definitions.append(combined)
        definition_items.append(
            DefinitionCandidate(
                text=combined,
                pos=sense.pos,
                original_text=sense.definition,
                translation=sense.translation,
                sense_key=sense_key,
                source=dict_id,
            )
        )

        for ex in sense.examples:
            examples.append(
                ExampleCandidate(
                    id=f"{dict_id}_ex_{ex_idx}",
                    text=ex.text,
                    translation=ex.translation,
                    audio_uri=normalize_l1_audio_uri(ex.audio_path),
                    sense_key=sense_key,
                    source=dict_id,
                )
            )
            ex_idx += 1

    return pronunciations, definitions, definition_items, examples, ex_idx


class L1JsonParser:
    """Deterministic L1 parser for AnkiLoom Standard JSONL v1 dictionaries."""

    def parse(self, dict_id: str, resolved_key: str, raw_payload: str) -> ParsedDictEntry:
        chunks = [c.strip() for c in raw_payload.split(_ENTRY_SEP) if c.strip()]
        all_prons: list[PronunciationCandidate] = []
        all_defs: list[str] = []
        all_def_items: list[DefinitionCandidate] = []
        all_exs: list[ExampleCandidate] = []
        warnings: list[str] = []
        next_ex_idx = 1

        for chunk_idx, chunk in enumerate(chunks, start=1):
            try:
                entry = StandardJsonlEntry.model_validate_json(chunk)
            except (ValidationError, ValueError) as exc:
                warnings.append(f"L1 JSON contract error in {dict_id}: {exc}")
                continue

            prons, _defs, def_items, exs, next_ex_idx = _parse_standard_entry(
                dict_id,
                entry,
                chunk_idx=chunk_idx,
                example_start_idx=next_ex_idx,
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


_L1_PREVIEW_STYLE = """<style>
  .al-l1-entry {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .al-l1-header {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--al-border, rgba(128, 128, 128, 0.25));
  }
  .al-l1-title-row {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 6px;
  }
  .al-l1-headword {
    margin: 0;
    font-size: 18px;
    font-weight: 700;
    letter-spacing: -0.01em;
    color: var(--al-text, inherit);
  }
  .al-l1-badge {
    display: inline-flex;
    align-items: center;
    padding: 1px 6px;
    border-radius: 999px;
    font-size: 10px;
    font-weight: 600;
    line-height: 1.5;
    border: 1px solid var(--al-border, rgba(128, 128, 128, 0.3));
    background: var(--al-subtle-bg, rgba(128, 128, 128, 0.1));
    color: var(--al-muted, #6b7280);
  }
  .al-l1-badge-lang {
    text-transform: uppercase;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  }
  .al-l1-aliases {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    color: var(--al-muted, #6b7280);
  }
  .al-l1-alias-chip {
    padding: 0 5px;
    border-radius: 4px;
    background: var(--al-subtle-bg, rgba(128, 128, 128, 0.1));
    border: 1px solid var(--al-border, rgba(128, 128, 128, 0.22));
    color: var(--al-text, inherit);
    font-size: 11px;
  }
  .al-l1-prons {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .al-l1-pron {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 2px 8px;
    border-radius: 6px;
    border: 1px solid var(--al-border, rgba(128, 128, 128, 0.25));
    background: var(--al-subtle-bg, rgba(128, 128, 128, 0.08));
    font-size: 12px;
  }
  .al-l1-region {
    font-size: 10px;
    font-weight: 600;
    text-transform: uppercase;
    color: var(--al-muted, #6b7280);
  }
  .al-l1-phonetic {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  .al-l1-audio {
    display: inline-flex;
    align-items: center;
    font-size: 12px;
    text-decoration: none;
    color: var(--al-link, #0369a1);
  }
  .al-l1-senses {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .al-l1-pos-group {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .al-l1-pos {
    display: inline-block;
    align-self: flex-start;
    padding: 1px 7px;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 700;
    font-style: italic;
    color: var(--al-link, #0369a1);
    background: var(--al-subtle-bg, rgba(128, 128, 128, 0.1));
  }
  .al-l1-sense-list {
    margin: 2px 0 0;
    padding-left: 1.4em;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .al-l1-def {
    line-height: 1.55;
  }
  .al-l1-def-trans {
    font-weight: 600;
    margin-right: 6px;
  }
  .al-l1-def-orig {
    color: var(--al-muted, #57534e);
  }
  .al-l1-examples {
    list-style: none;
    margin: 5px 0 0;
    padding: 0 0 0 10px;
    border-left: 2px solid var(--al-border, rgba(128, 128, 128, 0.3));
    display: flex;
    flex-direction: column;
    gap: 5px;
  }
  .al-l1-ex-text {
    font-size: 12.5px;
    line-height: 1.5;
  }
  .al-l1-ex-trans {
    font-size: 12px;
    color: var(--al-muted, #6b7280);
    line-height: 1.45;
  }
  .al-l1-notes {
    margin: 2px 0 0;
    padding: 7px 10px;
    border-left: 3px solid var(--al-link, #0369a1);
    border-radius: 0 6px 6px 0;
    background: var(--al-subtle-bg, rgba(128, 128, 128, 0.08));
    font-size: 12px;
    color: var(--al-muted, #57534e);
  }
  .al-l1-notes-label {
    display: block;
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    margin-bottom: 2px;
    color: var(--al-text, inherit);
    opacity: 0.8;
  }
  .al-l1-raw-json {
    margin-top: 4px;
    border-top: 1px dashed var(--al-border, rgba(128, 128, 128, 0.25));
    padding-top: 6px;
    font-size: 11px;
    color: var(--al-muted, #6b7280);
  }
  .al-l1-raw-json summary {
    cursor: pointer;
    user-select: none;
    font-weight: 500;
  }
  .al-l1-raw-json pre {
    margin: 6px 0 0;
    padding: 8px 10px;
    border-radius: 6px;
    background: var(--al-subtle-bg, rgba(128, 128, 128, 0.08));
    border: 1px solid var(--al-border, rgba(128, 128, 128, 0.22));
    overflow-x: auto;
    font-size: 11px;
    line-height: 1.45;
    color: var(--al-text, inherit);
    white-space: pre-wrap;
    word-break: break-word;
  }
  .al-l1-fallback-note {
    font-size: 11px;
    color: var(--al-muted, #6b7280);
    margin-bottom: 6px;
  }
</style>"""


def _render_audio_anchor(audio_path: str | None) -> str:
    if not audio_path:
        return ""
    lowered = audio_path.lower()
    if lowered.startswith(_HTTP_SCHEMES):
        safe_url = html.escape(audio_path, quote=True)
        return (
            f' <a class="al-l1-audio" href="{safe_url}" '
            'target="_blank" rel="noopener noreferrer" title="打开音频链接">🔊</a>'
        )
    uri = normalize_l1_audio_uri(audio_path)
    if not uri:
        return ""
    safe_uri = html.escape(uri, quote=True)
    return f' <a class="al-l1-audio" href="{safe_uri}" title="试听发音">🔊</a>'


def _render_single_entry_html(entry: StandardJsonlEntry) -> str:
    parts: list[str] = ['<article class="al-l1-entry">']

    # Header: headword + lang + tags + aliases + pronunciations
    parts.append('<header class="al-l1-header">')
    title_items = [
        f'<h2 class="al-l1-headword">{html.escape(entry.headword)}</h2>',
        f'<span class="al-l1-badge al-l1-badge-lang">{html.escape(entry.lang)}</span>',
    ]
    for tag in entry.tags:
        title_items.append(f'<span class="al-l1-badge">{html.escape(tag)}</span>')
    parts.append(f'<div class="al-l1-title-row">{"".join(title_items)}</div>')

    if entry.aliases:
        alias_chips = "".join(
            f'<span class="al-l1-alias-chip">{html.escape(a)}</span>' for a in entry.aliases
        )
        parts.append(f'<div class="al-l1-aliases"><span>检索别名：</span>{alias_chips}</div>')

    if entry.pronunciations:
        pron_html: list[str] = []
        for pron in entry.pronunciations:
            region_span = (
                f'<span class="al-l1-region">{html.escape(pron.region)}</span>'
                if pron.region
                else ""
            )
            audio_anchor = _render_audio_anchor(pron.audio_path)
            pron_html.append(
                f'<span class="al-l1-pron">{region_span}'
                f'<span class="al-l1-phonetic">{html.escape(pron.text)}</span>'
                f"{audio_anchor}</span>"
            )
        parts.append(f'<div class="al-l1-prons">{"".join(pron_html)}</div>')
    parts.append("</header>")

    # Senses grouped by POS while preserving original appearance order
    grouped: dict[str, list[JsonlSense]] = {}
    for sense in entry.senses:
        pos_key = sense.pos or ""
        grouped.setdefault(pos_key, []).append(sense)

    parts.append('<section class="al-l1-senses">')
    for pos_key, sense_list in grouped.items():
        parts.append('<div class="al-l1-pos-group">')
        if pos_key:
            parts.append(f'<div class="al-l1-pos">{html.escape(pos_key)}</div>')
        parts.append('<ol class="al-l1-sense-list">')
        for sense in sense_list:
            parts.append("<li>")
            if sense.translation:
                parts.append(
                    '<div class="al-l1-def">'
                    f'<span class="al-l1-def-trans">{html.escape(sense.translation)}</span>'
                    f'<span class="al-l1-def-orig">{html.escape(sense.definition)}</span>'
                    "</div>"
                )
            else:
                parts.append(f'<div class="al-l1-def">{html.escape(sense.definition)}</div>')

            if sense.examples:
                parts.append('<ul class="al-l1-examples">')
                for ex in sense.examples:
                    ex_audio = _render_audio_anchor(ex.audio_path)
                    trans_div = (
                        f'<div class="al-l1-ex-trans">{html.escape(ex.translation)}</div>'
                        if ex.translation
                        else ""
                    )
                    parts.append(
                        "<li>"
                        f'<div class="al-l1-ex-text">{html.escape(ex.text)}{ex_audio}</div>'
                        f"{trans_div}"
                        "</li>"
                    )
                parts.append("</ul>")
            parts.append("</li>")
        parts.append("</ol>")
        parts.append("</div>")
    parts.append("</section>")

    if entry.notes:
        parts.append(
            '<blockquote class="al-l1-notes">'
            '<span class="al-l1-notes-label">补充说明</span>'
            f"{html.escape(entry.notes)}"
            "</blockquote>"
        )

    pretty_json = json.dumps(entry.model_dump(exclude_none=True), ensure_ascii=False, indent=2)
    parts.append(
        '<details class="al-l1-raw-json">'
        "<summary>原始 JSON</summary>"
        f"<pre><code>{html.escape(pretty_json)}</code></pre>"
        "</details>"
    )
    parts.append("</article>")
    return "\n".join(parts)


def render_l1_json_to_html(raw_payload: str, *, dict_id: str = "") -> str:
    """Render one or more `_ENTRY_SEP`-delimited Standard JSONL entries into semantic HTML."""
    _ = dict_id
    chunks = [c.strip() for c in raw_payload.split(_ENTRY_SEP) if c.strip()]
    if not chunks:
        return ""

    rendered_blocks: list[str] = []
    for chunk in chunks:
        try:
            entry = StandardJsonlEntry.model_validate_json(chunk)
        except (ValidationError, ValueError):
            try:
                pretty = json.dumps(json.loads(chunk), ensure_ascii=False, indent=2)
            except json.JSONDecodeError:
                pretty = chunk
            rendered_blocks.append(
                '<article class="al-l1-entry">'
                '<div class="al-l1-fallback-note">原始 JSON（非标准契约格式）</div>'
                f'<details class="al-l1-raw-json" open><summary>原始数据</summary>'
                f"<pre><code>{html.escape(pretty)}</code></pre></details>"
                "</article>"
            )
            continue
        rendered_blocks.append(_render_single_entry_html(entry))

    return _L1_PREVIEW_STYLE + "\n" + _ENTRY_SEP.join(rendered_blocks)
