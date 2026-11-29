from __future__ import annotations

import asyncio
import io
import os
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import MarkedYAMLError, YAMLError
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from ankiloom.config import (
    ENV_VAR_PATTERN,
    AppConfig,
    DictionarySourceConfig,
    validate_config_mapping,
)

_DEFAULT_REGEX_PRESERVE_AUDIO = DictionarySourceConfig.model_fields["regex_preserve_audio"].default


class ConfigValidationError(ValueError):
    """Structured 422 validation error for YAML syntax or Pydantic schema failures."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "E-CFG-SCHEMA",
        line: int | None = None,
        column: int | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.line = line
        self.column = column
        self.errors = errors or []

    def to_detail(self) -> dict[str, Any]:
        return {
            "error_code": self.error_code,
            "message": self.message,
            "line": self.line,
            "column": self.column,
            "errors": self.errors,
        }


def _make_yaml() -> YAML:
    y = YAML(typ="rt")
    y.preserve_quotes = True
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 120
    return y


def _to_plain_data(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _to_plain_data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_plain_data(item) for item in value]
    if isinstance(value, str):
        return str(value)
    return value


def to_double_quoted_rt(value: Any) -> Any:
    """Recursively wrap string values as DoubleQuotedScalarString for uniform YAML writes.

    Prevents YAML 1.1/1.2 boolean/float coercion (e.g. 'off', 'yes', 'no', '1.6') and keeps
    generated YAML visually consistent with config.template.yaml.
    """
    if isinstance(value, str):
        if isinstance(value, DoubleQuotedScalarString):
            return value
        return DoubleQuotedScalarString(value)
    if isinstance(value, Mapping):
        out = CommentedMap()
        for k, v in value.items():
            out[str(k)] = to_double_quoted_rt(v)
        return out
    if isinstance(value, list):
        seq = CommentedSeq()
        for item in value:
            seq.append(to_double_quoted_rt(item))
        return seq
    return value


def mask_api_key(raw_value: str | None) -> tuple[str, bool]:
    """Return (masked_or_env_display, is_env_placeholder)."""
    if not raw_value:
        return "", False
    cleaned = raw_value.strip()
    if ENV_VAR_PATTERN.search(cleaned):
        return cleaned, True
    if len(cleaned) >= 10:
        return f"{cleaned[:3]}***{cleaned[-4:]}", False
    return "***", False


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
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


def _parse_yaml_strict(raw_text: str) -> Any:
    y = _make_yaml()
    try:
        return y.load(raw_text)
    except MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        line = (mark.line + 1) if mark is not None else None
        column = (mark.column + 1) if mark is not None else None
        problem = str(exc.problem or exc).strip()
        loc = f"line {line}:{column}" if line is not None and column is not None else "yaml"
        msg = (
            f"YAML 语法错误（第 {line} 行，第 {column} 列）：{problem}"
            if line is not None
            else f"YAML 语法错误：{problem}"
        )
        raise ConfigValidationError(
            msg,
            error_code="E-CFG-YAML",
            line=line,
            column=column,
            errors=[{"loc": loc, "msg": problem, "type": "yaml_syntax"}],
        ) from exc
    except YAMLError as exc:
        problem = str(exc).strip()
        raise ConfigValidationError(
            f"YAML 解析失败：{problem}",
            error_code="E-CFG-YAML",
            errors=[{"loc": "yaml", "msg": problem, "type": "yaml_syntax"}],
        ) from exc


def _validate_plain_or_raise(parsed: Any, *, config_file: Path) -> AppConfig:
    if parsed is None:
        parsed = {}
    if not isinstance(parsed, Mapping):
        raise ConfigValidationError(
            "配置根节点必须为 YAML 映射对象（key: value）",
            error_code="E-CFG-SCHEMA",
            errors=[{"loc": "root", "msg": "Expected YAML mapping object", "type": "type_error"}],
        )
    plain = _to_plain_data(parsed)
    try:
        return validate_config_mapping(plain, config_file=config_file)
    except ValidationError as exc:
        formatted_errors: list[dict[str, Any]] = []
        for err in exc.errors():
            loc_str = ".".join(str(part) for part in err.get("loc", ())) or "root"
            formatted_errors.append(
                {
                    "loc": loc_str,
                    "msg": str(err.get("msg", "Invalid value")),
                    "type": str(err.get("type", "validation_error")),
                }
            )
        summary = "; ".join(f"{e['loc']}: {e['msg']}" for e in formatted_errors[:3])
        raise ConfigValidationError(
            f"配置 Schema 校验失败：{summary}",
            error_code="E-CFG-SCHEMA",
            errors=formatted_errors,
        ) from exc
    except ValueError as exc:
        raise ConfigValidationError(
            f"配置校验失败：{exc}",
            error_code="E-CFG-SCHEMA",
            errors=[{"loc": "root", "msg": str(exc), "type": "value_error"}],
        ) from exc


class ConfigManager:
    """Manages comment-preserving YAML persistence, sanitization, validation, and atomic writes."""

    def __init__(
        self,
        write_path: Path,
        *,
        read_path: Path | None = None,
    ) -> None:
        self.write_path = Path(write_path)
        self.read_path = Path(read_path) if read_path is not None else None
        self._lock = asyncio.Lock()

    def _source_file_for_read(self) -> Path | None:
        if self.write_path.is_file():
            return self.write_path
        if self.read_path is not None and self.read_path.is_file():
            return self.read_path
        return None

    def get_raw_yaml(self, fallback_config: AppConfig) -> str:
        src = self._source_file_for_read()
        if src is not None:
            return src.read_text(encoding="utf-8")
        y = _make_yaml()
        buf = io.StringIO()
        y.dump(to_double_quoted_rt(fallback_config.model_dump(mode="json")), buf)
        return buf.getvalue()

    def get_sanitized_config(self, current_config: AppConfig) -> dict[str, Any]:
        raw_providers: dict[str, Any] = {}
        src = self._source_file_for_read()
        if src is not None:
            try:
                parsed_raw = _parse_yaml_strict(src.read_text(encoding="utf-8"))
                if isinstance(parsed_raw, Mapping):
                    llm_raw = parsed_raw.get("llm")
                    if isinstance(llm_raw, Mapping):
                        provs_raw = llm_raw.get("providers")
                        if isinstance(provs_raw, Mapping):
                            raw_providers = {str(k): v for k, v in provs_raw.items()}
            except ConfigValidationError:
                raw_providers = {}

        data = current_config.model_dump(mode="json")
        providers_out: dict[str, Any] = {}
        for name, prov_data in data.get("llm", {}).get("providers", {}).items():
            resolved_key = str(prov_data.get("api_key") or "")
            raw_entry = raw_providers.get(name)
            raw_key = (
                str(raw_entry.get("api_key"))
                if isinstance(raw_entry, Mapping) and raw_entry.get("api_key") is not None
                else resolved_key
            )
            masked, is_env = mask_api_key(raw_key)
            prov_copy = dict(prov_data)
            prov_copy["api_key"] = masked
            prov_copy["api_key_is_env"] = is_env
            prov_copy["api_key_configured"] = bool(resolved_key.strip())
            providers_out[name] = prov_copy

        data["llm"]["providers"] = providers_out
        if "auth" in data and isinstance(data["auth"], dict):
            data["auth"] = {
                "enabled": current_config.auth.enabled,
                "api_token_configured": current_config.auth.enabled,
                "cookie_max_age_days": current_config.auth.cookie_max_age_days,
            }
        if "anki" in data and isinstance(data["anki"], dict):
            data["anki"]["delivery_mode_source"] = current_config.anki.delivery_mode_source
        data["config_path"] = str(self.write_path)
        return data

    async def save_raw_yaml(self, raw_text: str) -> AppConfig:
        async with self._lock:
            parsed = _parse_yaml_strict(raw_text)
            validated = _validate_plain_or_raise(parsed, config_file=self.write_path)
            normalized_text = raw_text if raw_text.endswith("\n") else f"{raw_text}\n"
            _atomic_write_text(self.write_path, normalized_text)
            self.read_path = self.write_path
            return validated

    def _merge_dictionaries_rt(
        self, doc: CommentedMap, new_dicts: Mapping[str, Any]
    ) -> None:
        existing_dicts = doc.get("dictionaries")
        if not isinstance(existing_dicts, CommentedMap):
            existing_dicts = CommentedMap()
            doc["dictionaries"] = existing_dicts

        # Remove languages no longer present
        incoming_langs = {str(k).strip().lower() for k in new_dicts}
        for old_lang in list(existing_dicts.keys()):
            if str(old_lang).strip().lower() not in incoming_langs:
                del existing_dicts[old_lang]

        for raw_lang, group_in in new_dicts.items():
            lang = str(raw_lang).strip().lower()
            if not isinstance(group_in, Mapping):
                continue

            existing_group = existing_dicts.get(lang)
            if not isinstance(existing_group, CommentedMap):
                existing_group = CommentedMap()
                existing_dicts[lang] = existing_group

            # Build lookup of existing source CommentedMaps to preserve inline comments & selectors
            existing_sources_by_id: dict[str, CommentedMap] = {}
            old_sources = existing_group.get("sources")
            if isinstance(old_sources, list):
                for item in old_sources:
                    if isinstance(item, CommentedMap) and item.get("id"):
                        existing_sources_by_id[str(item["id"])] = item

            new_sources_seq = CommentedSeq()
            for src_in in group_in.get("sources") or []:
                if not isinstance(src_in, Mapping):
                    continue
                sid = str(src_in.get("id", "")).strip()
                base_node = existing_sources_by_id.get(sid)
                node = base_node if base_node is not None else CommentedMap()

                for field_key in (
                    "id",
                    "label",
                    "enabled",
                    "tier",
                    "trigger_mode",
                    "fallback_when",
                    "raw_sqlite_path",
                    "parser_version",
                    "regex_preserve_audio",
                    "assets_dir",
                    "css_files",
                    "js_files",
                ):
                    if field_key not in src_in:
                        continue
                    val = src_in[field_key]
                    if field_key in ("assets_dir", "css_files", "js_files", "fallback_when"):
                        if not val and field_key not in node:
                            continue
                    if field_key == "regex_preserve_audio":
                        is_l3 = str(src_in.get("tier") or "") == "L3_LLM"
                        if (
                            not is_l3
                            and val == _DEFAULT_REGEX_PRESERVE_AUDIO
                            and field_key not in node
                        ):
                            continue
                    node[field_key] = to_double_quoted_rt(val)
                if "selectors" in src_in and isinstance(src_in["selectors"], Mapping):
                    if not isinstance(node.get("selectors"), CommentedMap):
                        node["selectors"] = CommentedMap()
                    sel_map: CommentedMap = node["selectors"]
                    for k in list(sel_map.keys()):
                        if k not in src_in["selectors"]:
                            del sel_map[k]
                    for k, v in src_in["selectors"].items():
                        sel_map[k] = to_double_quoted_rt(v)
                if "field_transforms" in src_in and isinstance(
                    src_in["field_transforms"], Mapping
                ):
                    # Preserve existing YAML field_transforms unless explicitly non-empty or already present
                    if src_in["field_transforms"] or "field_transforms" in node:
                        node["field_transforms"] = to_double_quoted_rt(src_in["field_transforms"])
                if "module_modes" in src_in and isinstance(src_in["module_modes"], Mapping):
                    if src_in["module_modes"]:
                        if not isinstance(node.get("module_modes"), CommentedMap):
                            node["module_modes"] = CommentedMap()
                        mm_map: CommentedMap = node["module_modes"]
                        for k in list(mm_map.keys()):
                            if k not in src_in["module_modes"]:
                                del mm_map[k]
                        for k, v in src_in["module_modes"].items():
                            mm_map[str(k)] = to_double_quoted_rt(str(v))
                    elif "module_modes" in node:
                        del node["module_modes"]

                new_sources_seq.append(node)
            existing_group["sources"] = new_sources_seq

            if "example_sort_mode" in group_in and group_in["example_sort_mode"]:
                existing_group["example_sort_mode"] = to_double_quoted_rt(
                    group_in["example_sort_mode"]
                )

            if "field_priority" in group_in and isinstance(group_in["field_priority"], Mapping):
                fp_map = existing_group.get("field_priority")
                if not isinstance(fp_map, CommentedMap):
                    fp_map = CommentedMap()
                    existing_group["field_priority"] = fp_map
                for field_name in ("ipa", "word_audio", "definition", "examples"):
                    if field_name in group_in["field_priority"]:
                        fp_map[field_name] = to_double_quoted_rt(
                            list(group_in["field_priority"][field_name])
                        )

    async def save_structured_update(
        self, update_payload: Mapping[str, Any], *, current_config: AppConfig
    ) -> AppConfig:
        """Update high-frequency Tab 1 fields while preserving YAML comments and secrets."""
        async with self._lock:
            base_text = self.get_raw_yaml(current_config)
            y = _make_yaml()
            doc = y.load(base_text)
            if not isinstance(doc, CommentedMap):
                doc = CommentedMap()

            if "dictionaries" in update_payload and isinstance(
                update_payload["dictionaries"], Mapping
            ):
                self._merge_dictionaries_rt(doc, update_payload["dictionaries"])

            if "llm" in update_payload and isinstance(update_payload["llm"], Mapping):
                llm_in = update_payload["llm"]
                llm_doc = doc.get("llm")
                if not isinstance(llm_doc, CommentedMap):
                    llm_doc = CommentedMap()
                    doc["llm"] = llm_doc
                if "default_provider" in llm_in and llm_in["default_provider"]:
                    llm_doc["default_provider"] = to_double_quoted_rt(
                        str(llm_in["default_provider"])
                    )
                if "task_routing" in llm_in and isinstance(llm_in["task_routing"], Mapping):
                    tr_doc = llm_doc.get("task_routing")
                    if not isinstance(tr_doc, CommentedMap):
                        tr_doc = CommentedMap()
                        llm_doc["task_routing"] = tr_doc
                    for task_k, prov_v in llm_in["task_routing"].items():
                        tr_doc[str(task_k)] = to_double_quoted_rt(str(prov_v))

            if "tts" in update_payload and isinstance(update_payload["tts"], Mapping):
                tts_in = update_payload["tts"]
                tts_doc = doc.get("tts")
                if not isinstance(tts_doc, CommentedMap):
                    tts_doc = CommentedMap()
                    doc["tts"] = tts_doc
                for k in ("enabled", "default_engine", "auto_generate_on_select"):
                    if k in tts_in:
                        tts_doc[k] = to_double_quoted_rt(tts_in[k])
                if "voices" in tts_in and isinstance(tts_in["voices"], Mapping):
                    voices_doc = tts_doc.get("voices")
                    if not isinstance(voices_doc, CommentedMap):
                        voices_doc = CommentedMap()
                        tts_doc["voices"] = voices_doc
                    for lang_k, voice_v in tts_in["voices"].items():
                        voices_doc[str(lang_k).strip().lower()] = to_double_quoted_rt(
                            str(voice_v).strip()
                        )

            if "runtime" in update_payload and isinstance(update_payload["runtime"], Mapping):
                rt_in = update_payload["runtime"]
                rt_doc = doc.get("runtime")
                if not isinstance(rt_doc, CommentedMap):
                    rt_doc = CommentedMap()
                    doc["runtime"] = rt_doc
                for k in ("default_lang", "prefetch_window", "background_concurrency"):
                    if k in rt_in:
                        rt_doc[k] = to_double_quoted_rt(rt_in[k])

            if "anki" in update_payload and isinstance(update_payload["anki"], Mapping):
                anki_in = update_payload["anki"]
                anki_doc = doc.get("anki")
                if not isinstance(anki_doc, CommentedMap):
                    anki_doc = CommentedMap()
                    doc["anki"] = anki_doc
                # V1.6: delivery_mode is read-only in structured updates (edit YAML or env var instead)
                if "apkg_history_limit" in anki_in and anki_in["apkg_history_limit"] is not None:
                    anki_doc["apkg_history_limit"] = int(anki_in["apkg_history_limit"])
                mappings_in = anki_in.get("mappings")
                if isinstance(mappings_in, Mapping):
                    mappings_doc = anki_doc.get("mappings")
                    if not isinstance(mappings_doc, CommentedMap):
                        mappings_doc = CommentedMap()
                        anki_doc["mappings"] = mappings_doc
                    for raw_lang, map_in in mappings_in.items():
                        if not isinstance(map_in, Mapping):
                            continue
                        lang_k = str(raw_lang).strip().lower()
                        existing_map = mappings_doc.get(lang_k)
                        if not isinstance(existing_map, CommentedMap):
                            base_mapping = current_config.anki.mapping_for_lang(lang_k)
                            existing_map = CommentedMap()
                            existing_map["deck"] = to_double_quoted_rt(base_mapping.deck)
                            existing_map["note_type"] = to_double_quoted_rt(base_mapping.note_type)
                            existing_map["dedup_field"] = to_double_quoted_rt(
                                base_mapping.dedup_field
                            )
                            mappings_doc[lang_k] = existing_map
                        for field_k in ("dedup_mode", "allow_duplicate", "headword_field"):
                            if field_k in map_in:
                                if map_in[field_k] is None:
                                    existing_map.pop(field_k, None)
                                else:
                                    existing_map[field_k] = to_double_quoted_rt(map_in[field_k])

            validated = _validate_plain_or_raise(doc, config_file=self.write_path)

            buf = io.StringIO()
            y.dump(doc, buf)
            rendered = buf.getvalue()
            _atomic_write_text(self.write_path, rendered)
            self.read_path = self.write_path
            return validated

    def mutate_yaml_sync(
        self,
        mutator: Callable[[CommentedMap], None],
        *,
        fallback_config: AppConfig | None = None,
    ) -> AppConfig:
        """Synchronously mutate YAML via ruamel round-trip, validate via Pydantic, and atomically persist.

        Used by CLI commands (`setup`, `anki-schema`) to preserve all user comments and secrets
        while enforcing strict schema validation and write-target isolation (`config.local.yaml`).
        """
        base_text = self.get_raw_yaml(fallback_config or AppConfig())
        y = _make_yaml()
        doc = y.load(base_text)
        if not isinstance(doc, CommentedMap):
            doc = CommentedMap()
        mutator(doc)
        validated = _validate_plain_or_raise(doc, config_file=self.write_path)
        buf = io.StringIO()
        y.dump(doc, buf)
        _atomic_write_text(self.write_path, buf.getvalue())
        self.read_path = self.write_path
        return validated
