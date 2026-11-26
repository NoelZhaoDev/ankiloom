from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

ENV_VAR_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

DEFAULT_ANKI_FIELDS: dict[str, str] = {
    "Word": "{{ selected_fields.headword }}",
    "IPA": "{{ selected_fields.ipa }}",
    "WordAudio": "{{ selected_fields.word_audio_uri | to_anki_sound }}",
    "Meaning": "{{ selected_fields.definition }}",
    "Sentence": "{{ selected_fields.example_text }}",
    "SentenceTrans": "{{ selected_fields.example_translation }}",
    "SentenceAudio": "{{ selected_fields.example_audio_uri | to_anki_sound }}",
    "Notes": "{{ raw_row.notes | default('') }}",
}

DEFAULT_RELOOM_UPDATABLE_FIELDS: list[str] = [
    "IPA",
    "WordAudio",
    "Meaning",
    "Sentence",
    "SentenceTrans",
    "SentenceAudio",
]


def _interpolate_env(value: Any) -> Any:
    if isinstance(value, str):
        def _replace(match: re.Match[str]) -> str:
            var_name = match.group(1)
            fallback = match.group(2) if match.group(2) is not None else ""
            return os.environ.get(var_name, fallback)

        return ENV_VAR_PATTERN.sub(_replace, value)
    if isinstance(value, list):
        return [_interpolate_env(item) for item in value]
    if isinstance(value, dict):
        return {k: _interpolate_env(v) for k, v in value.items()}
    return value


class StorageConfig(BaseModel):
    default_intake_path: str | None = None
    intake_sheet_name: str | None = None
    snapshot_export_dir: str = "./data/snapshots"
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


class DictionarySourceConfig(BaseModel):
    id: str
    lang: str
    tier: Literal["L1_JSON", "L2_CSS", "L3_LLM"]
    raw_sqlite_path: str
    parser_version: str = "1.0.0"
    selectors: dict[str, str] = Field(default_factory=dict)
    regex_preserve_audio: str = r"sound://[^\"'\s]+"


class DictionariesConfig(BaseModel):
    sources: list[DictionarySourceConfig] = Field(default_factory=list)
    priority_by_lang: dict[str, dict[str, list[str]]] = Field(default_factory=dict)

    def get_source(self, dict_id: str) -> DictionarySourceConfig | None:
        for src in self.sources:
            if src.id == dict_id:
                return src
        return None

    def sources_for_lang(self, lang: str) -> list[DictionarySourceConfig]:
        norm = lang.strip().lower()
        return [s for s in self.sources if s.lang.strip().lower() == norm]


class AnkiMappingConfig(BaseModel):
    deck: str
    note_type: str = "AnkiLoom_Basic"
    dedup_field: str = "Word"
    tags: list[str] = Field(default_factory=lambda: ["ankiloom"])
    fields: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_ANKI_FIELDS))
    reloom_updatable_fields: list[str] = Field(
        default_factory=lambda: list(DEFAULT_RELOOM_UPDATABLE_FIELDS)
    )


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


class AnkiConfig(BaseModel):
    connect_url: str = "http://127.0.0.1:8765"
    api_version: int = 6
    timeout_sec: float = 3.0
    reloom_flag: int = 2
    auto_provision: bool = True
    mappings: dict[str, AnkiMappingConfig] = Field(default_factory=default_anki_mappings)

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
    version: str = "1.0"
    storage: StorageConfig = Field(default_factory=StorageConfig)
    runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    tts: TTSConfig = Field(default_factory=TTSConfig)
    dictionaries: DictionariesConfig = Field(default_factory=DictionariesConfig)
    anki: AnkiConfig = Field(default_factory=AnkiConfig)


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
        return AppConfig()

    raw_text = resolved.read_text(encoding="utf-8")
    parsed = yaml.safe_load(raw_text) or {}
    if not isinstance(parsed, dict):
        raise ValueError(f"Invalid YAML root object in {resolved}")

    interpolated = _interpolate_env(parsed)
    return AppConfig.model_validate(interpolated)
