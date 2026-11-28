from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError, AnkiRpcError
from ankiloom.anki.delivery import DeliveryStateService
from ankiloom.anki.provisioner import (
    ANKILOOM_BASIC_CSS,
    ANKILOOM_BASIC_FIELDS,
    ANKILOOM_BASIC_MODEL,
    ANKILOOM_BASIC_MODEL_ID,
    ANKILOOM_BASIC_TEMPLATES,
)
from ankiloom.config import AnkiMappingConfig, AppConfig

logger = logging.getLogger(__name__)

SchemaSource = Literal["preview", "schema_file", "anki_live", "anki_cache", "builtin", "fallback"]
SchemaPurpose = Literal["preview", "export"]

_SELECTED_ATTR_RE = re.compile(r"\bselected_fields\.([A-Za-z_][A-Za-z0-9_]*)\b")
_UNSAFE_SLUG_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


@dataclass
class ResolvedModelSchema:
    model_id: int
    name: str
    field_names: list[str]
    templates: list[dict[str, str]]  # [{Name, Front, Back}]
    css: str
    source: SchemaSource
    identity_exact: bool  # True when model_id & fields originate from real Anki / schema / builtin


def stable_anki_id(namespace: str) -> int:
    """Derive a deterministic positive 53-bit integer ID from a stable namespace string."""
    digest = hashlib.sha256(namespace.encode("utf-8")).digest()
    raw = int.from_bytes(digest[:7], "big") & ((1 << 53) - 1)
    return max(100000, raw)


def schema_slug(note_type: str) -> str:
    """Convert an Anki note type name into a safe single filename stem (e.g. 'eng' -> 'eng')."""
    cleaned = note_type.strip().replace("..", "_")
    cleaned = _UNSAFE_SLUG_RE.sub("_", cleaned)
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
    return cleaned or "model"


def _read_optional_file(raw_path: str | None, *, base_dir: Path | None) -> str | None:
    if not raw_path or not raw_path.strip():
        return None
    candidate = Path(raw_path.strip()).expanduser()
    paths = [candidate]
    if not candidate.is_absolute() and base_dir is not None:
        paths.insert(0, base_dir / candidate)
    for path in paths:
        if path.is_file():
            return path.read_text(encoding="utf-8")
    return None


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def load_exported_anki_schema(
    schema_file: str | None, *, base_dir: Path | None = None
) -> dict[str, Any] | None:
    """Load an optional JSON schema exported via `inspect-anki --export-schema` or cached live."""
    raw = _read_optional_file(schema_file, base_dir=base_dir)
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning("Failed to parse Anki schema file '%s': %s", schema_file, exc)
        return None
    return parsed if isinstance(parsed, dict) else None


def _build_field_aware_fallback_templates(mapping: AnkiMappingConfig) -> list[dict[str, str]]:
    """Generate clean Front/Back card templates referencing the custom mapping's actual field names.

    Prevents custom note types (e.g. fields `lemma`, `sense`, `example`) from inheriting
    AnkiLoom_Basic's hardcoded `{{Word}}` / `{{Meaning}}` placeholders when no preview/schema is set.
    """
    field_names = list(mapping.fields.keys())
    if not field_names:
        return list(ANKILOOM_BASIC_TEMPLATES)

    def _find_field(attr: str) -> str | None:
        for fname, tpl in mapping.fields.items():
            if attr in _SELECTED_ATTR_RE.findall(tpl):
                return fname
        return None

    hw_f = mapping.resolved_headword_field()
    if hw_f not in mapping.fields:
        hw_f = _find_field("headword") or field_names[0]
    ipa_f = _find_field("ipa")
    waud_f = _find_field("word_audio_uri")
    pos_f = _find_field("pos")
    def_f = _find_field("definition")
    ex_f = _find_field("example_text")
    extr_f = _find_field("example_translation")
    eaud_f = _find_field("example_audio_uri")

    used = {f for f in (hw_f, ipa_f, waud_f, pos_f, def_f, ex_f, extr_f, eaud_f) if f}
    extra_back_fields = [
        f
        for f in field_names
        if f not in used and "proposal.proposal_id" not in (mapping.fields.get(f) or "")
    ]

    front_parts = [f'<div class="al-word">{{{{{hw_f}}}}}</div>']
    meta_parts: list[str] = []
    if ipa_f and ipa_f != hw_f:
        meta_parts.append(f"{{{{#{ipa_f}}}}}<span>{{{{{ipa_f}}}}}</span>{{{{/{ipa_f}}}}}")
    if waud_f and waud_f not in {hw_f, ipa_f}:
        meta_parts.append(f"{{{{#{waud_f}}}}}<span>{{{{{waud_f}}}}}</span>{{{{/{waud_f}}}}}")
    if meta_parts:
        front_parts.append(f'<div class="al-meta">{"".join(meta_parts)}</div>')

    back_parts = ["{{FrontSide}}", '<hr class="al-divider" />']
    if pos_f:
        back_parts.append(f'{{{{#{pos_f}}}}}<div class="al-pos">{{{{{pos_f}}}}}</div>{{{{/{pos_f}}}}}')
    if def_f:
        back_parts.append(f'<div class="al-meaning">{{{{{def_f}}}}}</div>')
    if ex_f:
        sent_line = (
            f'  <div class="al-sentence">{{{{{ex_f}}}}} {{{{{eaud_f}}}}}</div>'
            if (eaud_f and eaud_f != ex_f)
            else f'  <div class="al-sentence">{{{{{ex_f}}}}}</div>'
        )
        ex_block = [f"{{{{#{ex_f}}}}}", '<div class="al-sentence-box">', sent_line]
        if extr_f and extr_f != ex_f:
            ex_block.append(
                f'  {{{{#{extr_f}}}}}<div class="al-trans">{{{{{extr_f}}}}}</div>{{{{/{extr_f}}}}}'
            )
        ex_block.extend(["</div>", f"{{{{/{ex_f}}}}}"])
        back_parts.append("\n".join(ex_block))
    for ef in extra_back_fields:
        back_parts.append(f'{{{{#{ef}}}}}<div class="al-notes">{{{{{ef}}}}}</div>{{{{/{ef}}}}}')

    return [
        {
            "Name": "Card 1",
            "Front": "\n".join(front_parts),
            "Back": "\n".join(back_parts),
        }
    ]


def normalize_templates_list(raw_tmpls: Any) -> list[dict[str, str]]:
    """Normalize AnkiConnect dict or exported list templates into `[{Name, Front, Back}]`."""
    out: list[dict[str, str]] = []
    if isinstance(raw_tmpls, list):
        for idx, item in enumerate(raw_tmpls):
            if isinstance(item, dict):
                out.append(
                    {
                        "Name": str(item.get("Name") or item.get("name") or f"Card {idx + 1}"),
                        "Front": str(item.get("Front") or item.get("qfmt") or ""),
                        "Back": str(item.get("Back") or item.get("afmt") or ""),
                    }
                )
    elif isinstance(raw_tmpls, dict):
        for t_name, item in raw_tmpls.items():
            if isinstance(item, dict):
                out.append(
                    {
                        "Name": str(t_name),
                        "Front": str(item.get("Front") or item.get("qfmt") or ""),
                        "Back": str(item.get("Back") or item.get("afmt") or ""),
                    }
                )
    return out


async def fetch_live_model_schema(
    client: AnkiConnectClient,
    note_type: str,
    *,
    timeout: float = 2.0,
) -> dict[str, Any] | None:
    """Fetch exact Note Type schema (model_id, ordered fields, templates, CSS) via AnkiConnect.

    Propagates AnkiOfflineError / AnkiRpcError / TimeoutError to caller (CLI uses strict errors;
    ModelSchemaResolver.fetch_live wraps and returns None on failure).
    """
    model_ids, fields, templates, css = await asyncio.wait_for(
        asyncio.gather(
            client.model_names_and_ids(),
            client.model_field_names(note_type),
            client.model_templates(note_type),
            client.model_styling(note_type),
        ),
        timeout=timeout,
    )
    norm_templates = normalize_templates_list(templates)
    model_id = model_ids.get(note_type)
    if model_id is None and not fields and not norm_templates:
        return None
    return {
        "model_name": note_type,
        "model_id": model_id,
        "fields": list(fields),
        "templates": norm_templates,
        "css": css,
    }


def _schema_dict_to_resolved(
    schema: dict[str, Any],
    mapping: AnkiMappingConfig,
    *,
    source: Literal["schema_file", "anki_live", "anki_cache"],
) -> ResolvedModelSchema:
    note_type = (mapping.note_type or ANKILOOM_BASIC_MODEL).strip() or ANKILOOM_BASIC_MODEL
    schema_fields = [str(f) for f in (schema.get("fields") or []) if str(f).strip()]
    schema_name = str(schema.get("model_name") or schema.get("name") or note_type).strip() or note_type
    raw_mid = schema.get("model_id")
    try:
        schema_mid = int(raw_mid) if raw_mid is not None else None
    except (TypeError, ValueError):
        schema_mid = None

    schema_templates = normalize_templates_list(schema.get("templates"))
    field_names = schema_fields or list(mapping.fields.keys()) or list(ANKILOOM_BASIC_FIELDS)
    identity_exact = bool(schema_mid is not None and len(schema_fields) > 0)
    model_id = (
        schema_mid
        if schema_mid is not None
        else stable_anki_id(f"ankiloom:model:{schema_name}:{','.join(field_names)}")
    )
    templates = schema_templates or _build_field_aware_fallback_templates(mapping)
    css = str(schema.get("css") if schema.get("css") is not None else ANKILOOM_BASIC_CSS)
    return ResolvedModelSchema(
        model_id=model_id,
        name=schema_name,
        field_names=field_names,
        templates=templates,
        css=css,
        source=source,
        identity_exact=identity_exact,
    )


class ModelSchemaResolver:
    """Unified Note Type schema resolver shared by Preview API, APKG Exporter, and CLI."""

    def __init__(
        self,
        config: AppConfig,
        client: AnkiConnectClient | None,
        delivery: DeliveryStateService | None,
        *,
        base_dir: Path | None = None,
        cache_dir: Path | None = None,
        mem_ttl_sec: float = 60.0,
        live_timeout_sec: float = 2.0,
    ) -> None:
        self.config = config
        self.client = client
        self.delivery = delivery
        self.base_dir = base_dir
        self.cache_dir = (
            Path(cache_dir)
            if cache_dir is not None
            else Path(config.storage.anki_schema_cache_dir)
        )
        self.mem_ttl_sec = mem_ttl_sec
        self.live_timeout_sec = live_timeout_sec
        self._mem_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def invalidate(self) -> None:
        """Clear in-memory schema cache (keeps disk cache and dict_cache.db untouched)."""
        self._mem_cache.clear()

    def update_config(
        self,
        config: AppConfig,
        *,
        base_dir: Path | None = None,
        cache_dir: Path | None = None,
    ) -> None:
        self.config = config
        if base_dir is not None:
            self.base_dir = base_dir
        self.cache_dir = (
            Path(cache_dir)
            if cache_dir is not None
            else Path(config.storage.anki_schema_cache_dir)
        )
        self.invalidate()

    def cache_file_path(self, note_type: str) -> Path:
        return self.cache_dir.expanduser() / f"{schema_slug(note_type)}.json"

    def _read_disk_cache(self, note_type: str) -> dict[str, Any] | None:
        path = self.cache_file_path(note_type)
        if not path.is_file():
            return None
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to read cached Anki schema '%s': %s", path, exc)
            return None
        if not isinstance(parsed, dict):
            return None
        cached_name = str(parsed.get("model_name") or parsed.get("name") or "").strip()
        if cached_name and cached_name != note_type:
            return None
        return parsed

    def _write_disk_cache(self, note_type: str, schema: dict[str, Any]) -> Path | None:
        try:
            target = self.cache_file_path(note_type)
            _atomic_write_json(target, schema)
            return target
        except OSError as exc:
            logger.warning("Failed to persist Anki schema cache for '%s': %s", note_type, exc)
            return None

    async def fetch_live(self, note_type: str) -> dict[str, Any] | None:
        """Fetch live schema from AnkiConnect (2s timeout) and atomically persist to disk cache."""
        if self.client is None:
            return None
        try:
            schema = await fetch_live_model_schema(
                self.client, note_type, timeout=self.live_timeout_sec
            )
        except (TimeoutError, AnkiOfflineError, AnkiRpcError) as exc:
            logger.debug("Live Anki schema fetch skipped/failed for '%s': %s", note_type, exc)
            return None
        if schema is None:
            return None

        self._mem_cache[note_type] = (time.monotonic(), schema)
        # Only persist when schema carries usable structure (templates or real model_id+fields)
        if schema.get("templates") or (schema.get("model_id") is not None and schema.get("fields")):
            self._write_disk_cache(note_type, schema)
        return schema

    async def _try_live_schema(self, note_type: str) -> dict[str, Any] | None:
        if self.client is None:
            return None
        if self.config.anki.delivery_mode == "apkg":
            return None
        if self.delivery is not None:
            state = await self.delivery.get()
            if not state.anki_online:
                return None

        cached = self._mem_cache.get(note_type)
        if cached is not None:
            ts, payload = cached
            if (time.monotonic() - ts) < self.mem_ttl_sec:
                return payload
            self._mem_cache.pop(note_type, None)

        return await self.fetch_live(note_type)

    def _resolve_preview_override(
        self,
        mapping: AnkiMappingConfig,
        *,
        note_type: str,
        field_names: list[str],
        model_id: int,
        identity_exact: bool,
        fallback_templates: list[dict[str, str]],
    ) -> ResolvedModelSchema | None:
        preview_cfg = mapping.preview
        if preview_cfg is None:
            return None
        cfg_front = preview_cfg.front or _read_optional_file(
            preview_cfg.front_file, base_dir=self.base_dir
        )
        cfg_back = preview_cfg.back or _read_optional_file(
            preview_cfg.back_file, base_dir=self.base_dir
        )
        cfg_css = preview_cfg.css or _read_optional_file(
            preview_cfg.css_file, base_dir=self.base_dir
        )
        if cfg_front is None and cfg_back is None and cfg_css is None:
            return None
        base_tmpl = fallback_templates[0]
        card_name = preview_cfg.card_name or "Custom"
        return ResolvedModelSchema(
            model_id=model_id,
            name=note_type,
            field_names=field_names,
            templates=[
                {
                    "Name": card_name,
                    "Front": cfg_front if cfg_front is not None else base_tmpl["Front"],
                    "Back": cfg_back if cfg_back is not None else base_tmpl["Back"],
                }
            ],
            css=cfg_css if cfg_css is not None else ANKILOOM_BASIC_CSS,
            source="preview",
            identity_exact=identity_exact,
        )

    def _resolve_builtin_basic(
        self, mapping: AnkiMappingConfig, *, purpose: SchemaPurpose
    ) -> ResolvedModelSchema:
        field_names = list(ANKILOOM_BASIC_FIELDS)
        for extra_k in mapping.fields:
            if extra_k not in field_names:
                field_names.append(extra_k)
        is_exact_basic = field_names == ANKILOOM_BASIC_FIELDS
        model_id = (
            ANKILOOM_BASIC_MODEL_ID
            if is_exact_basic
            else stable_anki_id(f"ankiloom:model:{ANKILOOM_BASIC_MODEL}:{','.join(field_names)}")
        )
        default_templates = [dict(t) for t in ANKILOOM_BASIC_TEMPLATES]
        if purpose == "preview":
            override = self._resolve_preview_override(
                mapping,
                note_type=ANKILOOM_BASIC_MODEL,
                field_names=field_names,
                model_id=model_id,
                identity_exact=is_exact_basic,
                fallback_templates=default_templates,
            )
            if override is not None:
                return override
        return ResolvedModelSchema(
            model_id=model_id,
            name=ANKILOOM_BASIC_MODEL,
            field_names=field_names,
            templates=default_templates,
            css=ANKILOOM_BASIC_CSS,
            source="builtin",
            identity_exact=is_exact_basic,
        )

    async def resolve(
        self, mapping: AnkiMappingConfig, *, purpose: SchemaPurpose
    ) -> ResolvedModelSchema:
        note_type = (mapping.note_type or ANKILOOM_BASIC_MODEL).strip() or ANKILOOM_BASIC_MODEL

        # Built-in AnkiLoom_Basic always uses its 11-field contract & fixed ID; never probes Anki.
        if note_type == ANKILOOM_BASIC_MODEL:
            return self._resolve_builtin_basic(mapping, purpose=purpose)

        custom_fields = list(mapping.fields.keys()) or list(ANKILOOM_BASIC_FIELDS)
        custom_hash_id = stable_anki_id(f"ankiloom:model:{note_type}:{','.join(custom_fields)}")
        fallback_templates = _build_field_aware_fallback_templates(mapping)

        if purpose == "preview":
            # Layer 1: mapping.preview (only when front/back/css is actually supplied)
            preview_resolved = self._resolve_preview_override(
                mapping,
                note_type=note_type,
                field_names=custom_fields,
                model_id=custom_hash_id,
                identity_exact=False,
                fallback_templates=fallback_templates,
            )
            if preview_resolved is not None:
                return preview_resolved

            # Layer 2: mapping.schema_file
            schema = load_exported_anki_schema(mapping.schema_file, base_dir=self.base_dir)
            if schema is not None:
                return _schema_dict_to_resolved(schema, mapping, source="schema_file")

            # Layer 3: Live AnkiConnect fetch (skipped when apkg-only or offline)
            live = await self._try_live_schema(note_type)
            if live is not None:
                return _schema_dict_to_resolved(live, mapping, source="anki_live")

            # Layer 4: Local disk cache (data/anki_schema/<slug>.json)
            cached = self._read_disk_cache(note_type)
            if cached is not None:
                return _schema_dict_to_resolved(cached, mapping, source="anki_cache")

            # Layer 5: Field-aware fallback
            return ResolvedModelSchema(
                model_id=custom_hash_id,
                name=note_type,
                field_names=custom_fields,
                templates=fallback_templates,
                css=ANKILOOM_BASIC_CSS,
                source="fallback",
                identity_exact=False,
            )

        # purpose == "export": NEVER mix mapping.preview with real model_id (prevents overwriting real Anki templates!)
        # Layer 1: mapping.schema_file
        schema = load_exported_anki_schema(mapping.schema_file, base_dir=self.base_dir)
        if schema is not None:
            return _schema_dict_to_resolved(schema, mapping, source="schema_file")

        # Layer 2: Live AnkiConnect fetch (skipped when apkg-only or offline)
        live = await self._try_live_schema(note_type)
        if live is not None:
            return _schema_dict_to_resolved(live, mapping, source="anki_live")

        # Layer 3: Local disk cache (data/anki_schema/<slug>.json)
        cached = self._read_disk_cache(note_type)
        if cached is not None:
            return _schema_dict_to_resolved(cached, mapping, source="anki_cache")

        # Layer 4: mapping.preview + deterministic hash ID (safe because model_id != real Anki ID)
        preview_resolved = self._resolve_preview_override(
            mapping,
            note_type=note_type,
            field_names=custom_fields,
            model_id=custom_hash_id,
            identity_exact=False,
            fallback_templates=fallback_templates,
        )
        if preview_resolved is not None:
            return preview_resolved

        # Layer 5: Field-aware fallback + deterministic hash ID
        return ResolvedModelSchema(
            model_id=custom_hash_id,
            name=note_type,
            field_names=custom_fields,
            templates=fallback_templates,
            css=ANKILOOM_BASIC_CSS,
            source="fallback",
            identity_exact=False,
        )
