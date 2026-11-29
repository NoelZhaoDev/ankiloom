from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr, RootModel, model_validator
from pydantic_core import PydanticUndefined
from ruamel.yaml import YAML

ENV_VAR_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_INLINE_COMMENT_RE = re.compile(r"\s+#.*$")

TriggerMode = Literal["always", "fallback", "on_demand"]
ModuleMode = Literal["always", "fallback", "on_demand", "off"]
ModuleKey = Literal["ipa", "word_audio", "definition", "examples"]
MODULE_KEYS: tuple[ModuleKey, ...] = ("ipa", "word_audio", "definition", "examples")
DedupMode = Literal["strict", "warn", "off"]
DeliveryMode = Literal["ankiconnect", "apkg", "hybrid"]
ModeSource = Literal["env", "yaml", "default"]
FallbackCondition = Literal[
    "ipa_empty",
    "word_audio_empty",
    "definition_empty",
    "examples_empty",
]

_SELECTED_HEADWORD_REF_RE = re.compile(r"\bselected_fields\.headword\b")
_SELECTED_POS_REF_RE = re.compile(r"\bselected_fields\.pos\b")
_EXTRA_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RESERVED_EXTRA_KEYS = frozenset({"reloom_original"})

DEFAULT_ANKI_FIELDS: dict[str, str] = {
    "Word": "{{ selected_fields.headword }}",
    "IPA": "{{ selected_fields.ipa }}",
    "WordAudio": "{{ selected_fields.word_audio_uri | to_anki_sound }}",
    "POS": "{{ selected_fields.pos }}",
    "Meaning": "{{ selected_fields.definition }}",
    "Sentence": "{{ selected_fields.example_text }}",
    "SentenceTrans": "{{ selected_fields.example_translation }}",
    "SentenceAudio": "{{ selected_fields.example_audio_uri | to_anki_sound }}",
    "Notes": "{{ selected_fields.extra.notes or raw_row.notes or proposal.context_hint or '' }}",
    "Extra": "{{ selected_fields.extra.extra or raw_row.extra or '' }}",
    "ID": "{{ proposal.proposal_id }}",
}

DEFAULT_RELOOM_UPDATABLE_FIELDS: list[str] = [
    "IPA",
    "WordAudio",
    "POS",
    "Meaning",
    "Sentence",
    "SentenceTrans",
    "SentenceAudio",
]


def _parse_dotenv_file(path: Path) -> dict[str, str]:
    """Parse a standard .env file without mutating global os.environ."""
    if not path.is_file():
        return {}
    result: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("export ", "export\t")):
            line = line[6:].lstrip()
        if "=" not in line:
            continue
        key, raw_val = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        val = raw_val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            quote = val[0]
            val = val[1:-1]
            if quote == '"':
                val = (
                    val.replace("\\n", "\n")
                    .replace("\\r", "\r")
                    .replace("\\t", "\t")
                    .replace('\\"', '"')
                    .replace("\\\\", "\\")
                )
        else:
            val = _INLINE_COMMENT_RE.sub("", val).strip()
        result[key] = val
    return result


def _build_env_lookup(config_file: Path | None) -> dict[str, str]:
    """Build interpolation env map: .env files as fallback, real os.environ always wins."""
    merged: dict[str, str] = {}
    candidates: list[Path] = [Path.cwd() / ".env"]
    if config_file is not None:
        sibling_env = config_file.resolve().parent / ".env"
        if sibling_env != candidates[0].resolve():
            candidates.append(sibling_env)
    for env_path in candidates:
        merged.update(_parse_dotenv_file(env_path))
    merged.update(os.environ)
    return merged


def _interpolate_env(value: Any, env: Mapping[str, str] | None = None) -> Any:
    lookup = os.environ if env is None else env
    if isinstance(value, str):

        def _replace(match: re.Match[str]) -> str:
            var_name = match.group(1)
            fallback = match.group(2) if match.group(2) is not None else ""
            return lookup.get(var_name, fallback)

        return ENV_VAR_PATTERN.sub(_replace, value)
    if isinstance(value, list):
        return [_interpolate_env(item, lookup) for item in value]
    if isinstance(value, dict):
        return {k: _interpolate_env(v, lookup) for k, v in value.items()}
    return value


class StorageConfig(BaseModel):
    default_intake_path: str | None = None
    intake_sheet_name: str | None = None
    dict_dir: str | None = None
    snapshot_export_dir: str = "./data/snapshots"
    apkg_export_dir: str = "./data/exports"
    anki_schema_cache_dir: str = "./data/anki_schema"
    sqlite_state_db: str = "./data/workbench.db"
    sqlite_dict_cache_db: str = "./data/dict_cache.db"
    tts_cache_dir: str = "./data/tts_cache"
    local_media_dir: str = "./data/media"


class RuntimeConfig(BaseModel):
    default_lang: str = "en"
    prefetch_window: int = Field(default=3, ge=0, le=20)
    background_concurrency: int = Field(default=2, ge=1, le=16)
    host: str = "127.0.0.1"
    port: int = 8766


class LLMProviderConfig(BaseModel):
    base_url: str
    api_key: str = ""
    model: str
    timeout_sec: float = 30.0
    max_retries: int = 2
    supports_json_schema: bool = True
    warmup_on_startup: bool = False
    extra_body: dict[str, Any] = Field(default_factory=dict)


class LLMConfig(BaseModel):
    default_provider: str = "local_ollama"
    providers: dict[str, LLMProviderConfig] = Field(
        default_factory=lambda: {
            "local_ollama": LLMProviderConfig(
                base_url="http://127.0.0.1:11434/v1",
                api_key="ollama",
                model="qwen2.5:7b",
                timeout_sec=30.0,
                max_retries=2,
                supports_json_schema=True,
                warmup_on_startup=False,
                extra_body={"keep_alive": "20m"},
            )
        }
    )
    task_routing: dict[str, str] = Field(
        default_factory=lambda: {
            "l3_mdx_extraction": "local_ollama",
            "example_generation": "local_ollama",
        }
    )


class TTSConfig(BaseModel):
    enabled: bool = True
    default_engine: str = "edge_tts"
    voices: dict[str, str] = Field(
        default_factory=lambda: {
            "en": "en-GB-SoniaNeural",
            "ja": "ja-JP-NanamiNeural",
        }
    )
    auto_generate_on_select: bool = True


class RegexReplaceRule(BaseModel):
    pattern: str = Field(min_length=1)
    replace: str = ""

    @model_validator(mode="after")
    def _validate_regex(self) -> RegexReplaceRule:
        try:
            re.compile(self.pattern)
        except re.error as exc:
            raise ValueError(f"Invalid regex pattern '{self.pattern}': {exc}") from exc
        return self


class FieldTransformConfig(BaseModel):
    """Declarative YAML extraction & text-cleaning primitives (zero dict hardcoding)."""

    multi_match: Literal["split", "join"] = "split"
    join_with: str = " "
    inherit_previous: bool = False
    exclude_selectors: list[str] = Field(default_factory=list)
    regex_rules: list[RegexReplaceRule] = Field(default_factory=list)


class DictionarySourceConfig(BaseModel):
    id: str = Field(min_length=1)
    label: str = ""
    enabled: bool = True
    tier: Literal["L1_JSON", "L2_CSS", "L3_LLM"]
    trigger_mode: TriggerMode = "always"
    module_modes: dict[ModuleKey, ModuleMode] = Field(default_factory=dict)
    fallback_when: list[FallbackCondition] = Field(default_factory=list)
    raw_sqlite_path: str = Field(min_length=1)
    parser_version: str = "1.0.0"
    selectors: dict[str, str] = Field(default_factory=dict)
    field_transforms: dict[str, FieldTransformConfig] = Field(default_factory=dict)
    regex_preserve_audio: str = r"sound://[^\"'\s]+"
    assets_dir: str | None = None
    css_files: list[str] = Field(default_factory=list)
    js_files: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize_module_modes(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            return data
        raw_modes = data.get("module_modes")
        if not isinstance(raw_modes, Mapping):
            return data
        normalized: dict[str, Any] = {}
        # Expand optional shorthand aliases while letting explicit ipa/word_audio win
        pron_shorthand = raw_modes.get("pronunciations")
        if pron_shorthand is not None:
            normalized["ipa"] = pron_shorthand
            normalized["word_audio"] = pron_shorthand
        for raw_k, raw_v in raw_modes.items():
            key = str(raw_k).strip().lower()
            if key == "pronunciations":
                continue
            if key == "definitions":
                key = "definition"
            normalized[key] = raw_v
        copied = dict(data)
        copied["module_modes"] = normalized
        return copied

    @model_validator(mode="after")
    def _default_label(self) -> DictionarySourceConfig:
        self.id = self.id.strip()
        if not self.label.strip():
            self.label = self.id
        else:
            self.label = self.label.strip()
        return self

    def effective_module_mode(self, module: ModuleKey) -> ModuleMode:
        """Return effective scheduling mode for a single module (defaults to trigger_mode)."""
        return self.module_modes.get(module, self.trigger_mode)

    def modules_with_mode(self, mode: ModuleMode) -> set[ModuleKey]:
        return {m for m in MODULE_KEYS if self.effective_module_mode(m) == mode}

    def on_demand_candidate_modules(self) -> list[str]:
        """Map per-field on_demand modules to API/UI candidate buckets (pronunciations/definitions/examples)."""
        out: list[str] = []
        if (
            self.effective_module_mode("ipa") == "on_demand"
            or self.effective_module_mode("word_audio") == "on_demand"
        ):
            out.append("pronunciations")
        if self.effective_module_mode("definition") == "on_demand":
            out.append("definitions")
        if self.effective_module_mode("examples") == "on_demand":
            out.append("examples")
        return out

    def effective_cache_version(self) -> str:
        """Derive cache key version from parser_version + parse-affecting config fields.

        Allows editing selectors / field_transforms / regex_preserve_audio in YAML to
        invalidate ONLY the changed dictionary's cached entries without wiping dict_cache.db.
        """
        fingerprint_payload = {
            "tier": self.tier,
            "parser_epoch": 2 if self.tier in ("L1_JSON", "L2_CSS") else 1,
            "selectors": self.selectors,
            "field_transforms": {
                k: v.model_dump(mode="json")
                for k, v in sorted(self.field_transforms.items())
            },
            "regex_preserve_audio": self.regex_preserve_audio,
        }
        digest = hashlib.sha256(
            json.dumps(fingerprint_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:10]
        return f"{self.parser_version}#{digest}"


class FieldPriorityConfig(BaseModel):
    ipa: list[str] = Field(default_factory=list)
    word_audio: list[str] = Field(default_factory=list)
    definition: list[str] = Field(default_factory=list)
    examples: list[str] = Field(default_factory=list)

    def for_field(self, field_name: str) -> list[str]:
        val = getattr(self, field_name, None)
        return list(val) if isinstance(val, list) else []


class LanguageDictionariesConfig(BaseModel):
    sources: list[DictionarySourceConfig] = Field(default_factory=list)
    field_priority: FieldPriorityConfig = Field(default_factory=FieldPriorityConfig)
    example_sort_mode: Literal["by_priority", "interleave"] = "by_priority"

    @model_validator(mode="after")
    def _validate_unique_ids(self) -> LanguageDictionariesConfig:
        seen: set[str] = set()
        for src in self.sources:
            if src.id in seen:
                raise ValueError(f"Duplicate dictionary source id '{src.id}' in language group")
            seen.add(src.id)
        return self


class DictionariesConfig(RootModel[dict[str, LanguageDictionariesConfig]]):
    """V1.1 per-language dictionary configuration: dictionaries.<lang>.{sources, field_priority}."""

    root: dict[str, LanguageDictionariesConfig] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _normalize_lang_keys(cls, data: Any) -> Any:
        if data is None or data is PydanticUndefined:
            return {}
        if isinstance(data, DictionariesConfig):
            return data.root
        if not isinstance(data, Mapping):
            raise ValueError("dictionaries must be a mapping keyed by language code (e.g. en, ja)")
        normalized: dict[str, Any] = {}
        for raw_lang, group in data.items():
            lang = str(raw_lang).strip().lower()
            if not lang:
                raise ValueError("Language code under dictionaries cannot be empty")
            if lang in {"sources", "priority_by_lang"}:
                raise ValueError(
                    f"Legacy V1 key 'dictionaries.{lang}' is no longer supported; "
                    "group dictionaries by language code (e.g. dictionaries.en.sources)."
                )
            normalized[lang] = {} if group is None else group
        return normalized

    def languages(self) -> list[str]:
        return list(self.root.keys())

    def group_for_lang(self, lang: str) -> LanguageDictionariesConfig:
        norm = lang.strip().lower()
        return self.root.get(norm, LanguageDictionariesConfig())

    def sources_for_lang(
        self, lang: str, *, enabled_only: bool = True
    ) -> list[DictionarySourceConfig]:
        group = self.group_for_lang(lang)
        if not enabled_only:
            return list(group.sources)
        return [s for s in group.sources if s.enabled]

    def get_source(
        self, dict_id: str, *, lang: str | None = None
    ) -> DictionarySourceConfig | None:
        if lang is not None:
            for src in self.group_for_lang(lang).sources:
                if src.id == dict_id:
                    return src
            return None
        for group in self.root.values():
            for src in group.sources:
                if src.id == dict_id:
                    return src
        return None

    def field_priority_for_lang(self, lang: str, field_name: str) -> list[str]:
        return self.group_for_lang(lang).field_priority.for_field(field_name)

    def all_enabled_sources_with_lang(self) -> list[tuple[str, DictionarySourceConfig]]:
        out: list[tuple[str, DictionarySourceConfig]] = []
        for lang, group in self.root.items():
            for src in group.sources:
                if src.enabled:
                    out.append((lang, src))
        return out

    def items(self):
        return self.root.items()

    def __getitem__(self, lang: str) -> LanguageDictionariesConfig:
        return self.root[lang.strip().lower()]

    def __contains__(self, lang: object) -> bool:
        if not isinstance(lang, str):
            return False
        return lang.strip().lower() in self.root


class AnkiPreviewConfig(BaseModel):
    """Optional user-supplied Anki card template & CSS for WYSIWYG preview."""

    card_name: str | None = None
    front: str | None = None
    back: str | None = None
    css: str | None = None
    front_file: str | None = None
    back_file: str | None = None
    css_file: str | None = None


class EditableExtraFieldConfig(BaseModel):
    """Declarative optional user-maintained field stored in `selected_fields.extra`."""

    key: str = Field(min_length=1)
    label: str = ""
    multiline: bool = True
    placeholder: str = ""
    anki_field: str | None = None

    @model_validator(mode="after")
    def _validate_extra_field(self) -> EditableExtraFieldConfig:
        self.key = self.key.strip()
        if not _EXTRA_KEY_RE.match(self.key):
            raise ValueError(
                f"Invalid editable extra field key '{self.key}': must match ^[A-Za-z_][A-Za-z0-9_]*$"
            )
        if self.key in _RESERVED_EXTRA_KEYS:
            raise ValueError(f"Editable extra field key '{self.key}' is reserved for internal use")
        self.label = self.label.strip() or self.key
        self.placeholder = self.placeholder.strip()
        if self.anki_field is not None:
            self.anki_field = self.anki_field.strip() or None
        return self


class AnkiMappingConfig(BaseModel):
    deck: str
    note_type: str = "AnkiLoom_Basic"
    dedup_field: str = "Word"
    headword_field: str | None = None
    dedup_mode: DedupMode = "strict"
    allow_duplicate: bool | None = None
    tags: list[str] = Field(default_factory=lambda: ["ankiloom"])
    fields: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_ANKI_FIELDS))
    reloom_updatable_fields: list[str] = Field(
        default_factory=lambda: list(DEFAULT_RELOOM_UPDATABLE_FIELDS)
    )
    editable_extra_fields: list[EditableExtraFieldConfig] = Field(default_factory=list)
    preview: AnkiPreviewConfig | None = None
    schema_file: str | None = None

    @model_validator(mode="after")
    def _validate_unique_extra_keys(self) -> AnkiMappingConfig:
        seen: set[str] = set()
        for item in self.editable_extra_fields:
            if item.key in seen:
                raise ValueError(
                    f"Duplicate editable_extra_fields key '{item.key}' in Anki mapping"
                )
            seen.add(item.key)
        return self

    def resolved_headword_field(self) -> str:
        """Resolve the Anki field storing the headword (decoupled from UID first-field dedup_field)."""
        if self.headword_field and self.headword_field.strip():
            return self.headword_field.strip()
        for field_name, template_str in self.fields.items():
            if _SELECTED_HEADWORD_REF_RE.search(template_str):
                return field_name
        return self.dedup_field.strip() or "Word"

    def resolved_dedup_query_field(self) -> str:
        """Resolve the Anki field to query for existing headwords (handles UID first-field templates)."""
        if self.headword_field and self.headword_field.strip():
            return self.headword_field.strip()
        dedup = self.dedup_field.strip()
        if dedup and dedup in self.fields:
            if _SELECTED_HEADWORD_REF_RE.search(self.fields[dedup]):
                return dedup
            # dedup_field is mapped to a non-headword template (e.g. UUID/proposal_id): query headword field
            return self.resolved_headword_field()
        if dedup and dedup != "Word":
            return dedup
        return self.resolved_headword_field()

    def effective_allow_duplicate(self) -> bool:
        """Return whether AnkiConnect addNote should pass allowDuplicate=True."""
        if self.allow_duplicate is not None:
            return self.allow_duplicate
        return self.dedup_mode != "strict"

    def maps_pos_field(self) -> bool:
        """Return True when any mapped Anki field references `selected_fields.pos`."""
        return any(_SELECTED_POS_REF_RE.search(t) for t in self.fields.values())

    def resolve_anki_field_for_extra(self, field_cfg: EditableExtraFieldConfig) -> str | None:
        """Resolve the Anki field mapped to `selected_fields.extra.<key>`."""
        if field_cfg.anki_field:
            return field_cfg.anki_field
        pattern = re.compile(
            rf"\bselected_fields\.extra(?:\.{re.escape(field_cfg.key)}\b|\[['\"]{re.escape(field_cfg.key)}['\"]\])"
        )
        for field_name, template_str in self.fields.items():
            if pattern.search(template_str):
                return field_name
        return None

    def is_extra_field_reloom_updatable(self, field_cfg: EditableExtraFieldConfig) -> bool:
        target = self.resolve_anki_field_for_extra(field_cfg)
        return bool(target and target in self.reloom_updatable_fields)


def default_anki_mappings() -> dict[str, AnkiMappingConfig]:
    return {
        "en": AnkiMappingConfig(
            deck="AnkiLoom::EN",
            note_type="AnkiLoom_Basic",
            dedup_field="Word",
            tags=["ankiloom", "lang::en"],
        ),
        "ja": AnkiMappingConfig(
            deck="AnkiLoom::JA",
            note_type="AnkiLoom_Basic",
            dedup_field="Word",
            tags=["ankiloom", "lang::ja"],
        ),
    }


class AuthConfig(BaseModel):
    """Optional single-user access gate for cloud/public HTTPS deployments."""

    api_token: str = ""
    cookie_max_age_days: int = Field(default=30, ge=1, le=365)

    @property
    def enabled(self) -> bool:
        return bool(self.api_token.strip())


class AnkiConfig(BaseModel):
    delivery_mode: DeliveryMode = "hybrid"
    apkg_history_limit: int = Field(default=20, ge=1, le=200)
    connect_url: str = "http://127.0.0.1:8765"
    api_version: int = 6
    timeout_sec: float = 3.0
    reloom_flag: int = 2
    auto_provision: bool = True
    mappings: dict[str, AnkiMappingConfig] = Field(default_factory=default_anki_mappings)
    _delivery_mode_source: ModeSource = PrivateAttr(default="default")

    @property
    def delivery_mode_source(self) -> ModeSource:
        return self._delivery_mode_source

    def mapping_for_lang(self, lang: str) -> AnkiMappingConfig:
        norm = lang.strip().lower() or "en"
        if norm in self.mappings:
            return self.mappings[norm]
        return AnkiMappingConfig(
            deck=f"AnkiLoom::{norm.upper()}",
            note_type="AnkiLoom_Basic",
            dedup_field="Word",
            tags=["ankiloom", f"lang::{norm}"],
        )


class AppConfig(BaseModel):
    version: str = "1.6"
    storage: StorageConfig = Field(default_factory=StorageConfig)
    runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    tts: TTSConfig = Field(default_factory=TTSConfig)
    dictionaries: DictionariesConfig = Field(default_factory=DictionariesConfig)
    anki: AnkiConfig = Field(default_factory=AnkiConfig)


def _apply_env_overrides(
    data: dict[str, Any], env: Mapping[str, str]
) -> tuple[dict[str, Any], set[str]]:
    """Apply container-friendly ANKILOOM_* env overrides (os.environ > YAML > default)."""
    merged = dict(data)
    overridden_keys: set[str] = set()

    def _ensure_section(name: str) -> dict[str, Any]:
        sec = merged.get(name)
        sec_dict = dict(sec) if isinstance(sec, Mapping) else {}
        merged[name] = sec_dict
        return sec_dict

    if env.get("ANKILOOM_HOST", "").strip():
        _ensure_section("runtime")["host"] = env["ANKILOOM_HOST"].strip()
        overridden_keys.add("runtime.host")
    if env.get("ANKILOOM_PORT", "").strip():
        _ensure_section("runtime")["port"] = int(env["ANKILOOM_PORT"].strip())
        overridden_keys.add("runtime.port")
    if env.get("ANKILOOM_DELIVERY_MODE", "").strip():
        _ensure_section("anki")["delivery_mode"] = env["ANKILOOM_DELIVERY_MODE"].strip().lower()
        overridden_keys.add("anki.delivery_mode")
    if env.get("ANKILOOM_ANKI_CONNECT_URL", "").strip():
        _ensure_section("anki")["connect_url"] = env["ANKILOOM_ANKI_CONNECT_URL"].strip()
        overridden_keys.add("anki.connect_url")
    if env.get("ANKILOOM_API_TOKEN", "").strip():
        _ensure_section("auth")["api_token"] = env["ANKILOOM_API_TOKEN"].strip()
        overridden_keys.add("auth.api_token")
    return merged, overridden_keys


def resolve_config_paths(config_path: str | Path | None = None) -> tuple[Path | None, Path]:
    """Return (read_path_or_none, write_target_path).

    Never targets config.template.yaml for writes unless explicitly passed as config_path.
    """
    if config_path is not None:
        explicit = Path(config_path)
        return (explicit if explicit.exists() else None), explicit

    env_path = os.environ.get("ANKILOOM_CONFIG")
    if env_path:
        candidate = Path(env_path)
        return (candidate if candidate.exists() else None), candidate

    local_path = Path("config.local.yaml")
    if local_path.exists():
        return local_path, local_path

    template_path = Path("config.template.yaml")
    if template_path.exists():
        return template_path, local_path

    return None, local_path


def validate_config_mapping(
    parsed: Any, *, config_file: Path | None = None
) -> AppConfig:
    if parsed is None:
        parsed = {}
    if not isinstance(parsed, Mapping):
        raise ValueError("Invalid YAML root object: expected a mapping")

    raw_anki = parsed.get("anki")
    has_yaml_delivery_mode = (
        isinstance(raw_anki, Mapping)
        and raw_anki.get("delivery_mode") is not None
        and bool(str(raw_anki.get("delivery_mode")).strip())
    )

    env_lookup = _build_env_lookup(config_file)
    interpolated = _interpolate_env(dict(parsed), env=env_lookup)
    # Direct ANKILOOM_* overrides only read real os.environ (e.g. Docker container env),
    # so workspace .env never silently overrides explicit YAML edits or pollutes tests.
    overridden, overridden_keys = _apply_env_overrides(interpolated, env=os.environ)

    if "anki.delivery_mode" in overridden_keys:
        mode_source: ModeSource = "env"
    elif has_yaml_delivery_mode:
        mode_source = "yaml"
    else:
        mode_source = "default"

    cfg = AppConfig.model_validate(overridden)
    cfg.anki._delivery_mode_source = mode_source
    return cfg


def load_config(config_path: str | Path | None = None) -> AppConfig:
    """Load AnkiLoom configuration with zero-config defaults and ${ENV_VAR} interpolation.

    Resolution order when config_path is None:
    1. ANKILOOM_CONFIG env var
    2. ./config.local.yaml
    3. ./config.template.yaml
    4. Built-in zero-config defaults
    """
    resolved: Path | None = None
    if config_path is not None:
        resolved = Path(config_path)
        if not resolved.exists():
            raise FileNotFoundError(f"Configuration file not found: {resolved}")
    else:
        env_path = os.environ.get("ANKILOOM_CONFIG")
        if env_path:
            candidate = Path(env_path)
            if not candidate.exists():
                raise FileNotFoundError(f"ANKILOOM_CONFIG file not found: {candidate}")
            resolved = candidate
        else:
            for default_name in ("config.local.yaml", "config.template.yaml"):
                candidate = Path(default_name)
                if candidate.exists():
                    resolved = candidate
                    break

    if resolved is None:
        return validate_config_mapping({}, config_file=None)

    raw_text = resolved.read_text(encoding="utf-8")
    parsed = YAML(typ="safe").load(raw_text) or {}
    if not isinstance(parsed, dict):
        raise ValueError(f"Invalid YAML root object in {resolved}")

    return validate_config_mapping(parsed, config_file=resolved)
