from __future__ import annotations

from pathlib import Path

import pytest

from ankiloom.config import AppConfig, load_config


def test_zero_config_defaults() -> None:
    cfg = AppConfig()
    assert cfg.runtime.default_lang == "en"
    assert cfg.anki.auto_provision is True
    assert cfg.anki.reloom_flag == 2

    en_map = cfg.anki.mapping_for_lang("en")
    assert en_map.deck == "AnkiLoom::EN"
    assert en_map.note_type == "AnkiLoom_Basic"
    assert "Notes" in en_map.fields
    # Anti-overwrite iron rule: Notes must NOT be in reloom_updatable_fields
    assert "Notes" not in en_map.reloom_updatable_fields

    ja_map = cfg.anki.mapping_for_lang("ja")
    assert ja_map.deck == "AnkiLoom::JA"
    assert ja_map.note_type == "AnkiLoom_Basic"
    assert "Notes" not in ja_map.reloom_updatable_fields

    # Unconfigured language falls back smoothly to convention-over-configuration
    fr_map = cfg.anki.mapping_for_lang("fr")
    assert fr_map.deck == "AnkiLoom::FR"
    assert fr_map.note_type == "AnkiLoom_Basic"


def test_load_template_with_env_interpolation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TEST_ANKILOOM_KEY", "sk-secret-12345")
    yaml_file = tmp_path / "custom.yaml"
    yaml_file.write_text(
        """
version: "1.0"
llm:
  default_provider: "cloud_fast"
  providers:
    cloud_fast:
      base_url: "https://api.example.com/v1"
      api_key: "${TEST_ANKILOOM_KEY}"
      model: "gpt-4o-mini"
    fallback_env:
      base_url: "https://api.example.com/v1"
      api_key: "${UNSET_ANKILOOM_VAR:-fallback-token}"
      model: "mini"
""",
        encoding="utf-8",
    )

    cfg = load_config(yaml_file)
    assert cfg.llm.providers["cloud_fast"].api_key == "sk-secret-12345"
    assert cfg.llm.providers["fallback_env"].api_key == "fallback-token"


def test_load_config_reads_sibling_dotenv_and_env_takes_precedence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import os

    monkeypatch.delenv("DOTENV_ONLY_KEY", raising=False)
    monkeypatch.setenv("OVERRIDDEN_KEY", "from-real-env")

    (tmp_path / ".env").write_text(
        """
# comment line
DOTENV_ONLY_KEY="sk-from-dotenv"
export OVERRIDDEN_KEY='sk-from-dotenv-should-lose'
INLINE_COMMENT_KEY=token-abc # trailing comment
""",
        encoding="utf-8",
    )
    yaml_file = tmp_path / "local.yaml"
    yaml_file.write_text(
        """
version: "1.0"
llm:
  default_provider: "cloud_fast"
  providers:
    cloud_fast:
      base_url: "https://api.example.com/v1"
      api_key: "${DOTENV_ONLY_KEY}"
      model: "qwen"
    override_test:
      base_url: "https://api.example.com/v1"
      api_key: "${OVERRIDDEN_KEY}"
      model: "${INLINE_COMMENT_KEY}"
""",
        encoding="utf-8",
    )

    cfg = load_config(yaml_file)
    assert cfg.llm.providers["cloud_fast"].api_key == "sk-from-dotenv"
    assert cfg.llm.providers["override_test"].api_key == "from-real-env"
    assert cfg.llm.providers["override_test"].model == "token-abc"
    # .env loading must not mutate global os.environ
    assert "DOTENV_ONLY_KEY" not in os.environ


def test_repo_config_template_loads_cleanly() -> None:
    template_path = Path(__file__).resolve().parents[1] / "config.template.yaml"
    cfg = load_config(template_path)
    assert cfg.version == "1.6"
    assert cfg.anki.delivery_mode == "hybrid"
    assert cfg.anki.delivery_mode_source == "yaml"
    assert "en" in cfg.dictionaries
    assert "ja" in cfg.dictionaries
    assert cfg.anki.mappings["en"].deck == "AnkiLoom::EN"
    assert cfg.anki.mappings["ja"].deck == "AnkiLoom::JA"
    assert "Notes" not in cfg.anki.mappings["en"].reloom_updatable_fields
    assert "Extra" not in cfg.anki.mappings["en"].reloom_updatable_fields
    assert "ID" not in cfg.anki.mappings["en"].reloom_updatable_fields
    assert "POS" in cfg.anki.mappings["en"].fields
    assert "Extra" in cfg.anki.mappings["en"].fields
    assert "ID" in cfg.anki.mappings["en"].fields
    assert "proposal.context_hint" in cfg.anki.mappings["en"].fields["Notes"]
    assert "proposal.context_hint" in cfg.anki.mappings["ja"].fields["Notes"]
