from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from ankiloom.anki.client import AnkiConnectClient
from ankiloom.api.app import create_app
from ankiloom.config import AppConfig, load_config
from ankiloom.db.connection import open_sqlite_sync
from ankiloom.dict_engine.raw_index import RAW_INDEX_SCHEMA
from ankiloom.llm.client import LLMClient
from ankiloom.models import utc_now_iso

INITIAL_YAML = """# 顶部关键注释（保存后必须保留）
version: "1.1"

storage:
  snapshot_export_dir: "{tmp_dir}/snapshots"
  sqlite_state_db: "{tmp_dir}/workbench.db"
  sqlite_dict_cache_db: "{tmp_dir}/dict_cache.db"
  tts_cache_dir: "{tmp_dir}/tts_cache"
  local_media_dir: "{tmp_dir}/media"

runtime:
  default_lang: "en"
  prefetch_window: 3
  background_concurrency: 2

# LLM 区块注释（必须保留）
llm:
  default_provider: "local_ollama"
  providers:
    local_ollama:
      base_url: "http://127.0.0.1:11434/v1"
      api_key: "sk-plaintext-secret-9999"
      model: "qwen2.5:7b"
    cloud_fast:
      base_url: "https://api.example.com/v1"
      api_key: "${{TEST_CLOUD_API_KEY}}"
      model: "gpt-4o-mini"
  task_routing:
    l3_mdx_extraction: "local_ollama"
    example_generation: "local_ollama"

tts:
  enabled: true
  default_engine: "edge_tts"
  voices:
    en: "en-GB-SoniaNeural"
    ja: "ja-JP-NanamiNeural"
  auto_generate_on_select: true

dictionaries:
  en:
    sources:
      - id: "oald9"
        label: "牛津高阶 9"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "{ok_dict_db}"
        parser_version: "1.0.0"
        selectors:
          ipa: ".ipa"
      - id: "missing_dict"
        label: "缺失测试词典"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "on_demand"
        raw_sqlite_path: "{missing_dict_db}"
        parser_version: "1.0.0"
    field_priority:
      ipa: ["oald9"]
      word_audio: ["oald9"]
      definition: ["oald9"]
      examples: ["oald9"]
"""


def _make_valid_sqlite(db_path: Path) -> None:
    with open_sqlite_sync(db_path, read_only=False) as conn:
        conn.executescript(RAW_INDEX_SCHEMA)
        conn.execute(
            "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
            ("hello", "hello", '<span class="ipa">/həˈloʊ/</span>'),
        )
        conn.executemany(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            [("dict_title", "OALD9"), ("entry_count", "1"), ("built_at", utc_now_iso())],
        )
        conn.commit()


def test_legacy_v1_flat_dictionaries_format_is_rejected() -> None:
    with pytest.raises(ValidationError) as exc_info:
        AppConfig.model_validate(
            {
                "dictionaries": {
                    "sources": [
                        {
                            "id": "old",
                            "tier": "L2_CSS",
                            "raw_sqlite_path": "./old.sqlite",
                        }
                    ],
                    "priority_by_lang": {"en": {"ipa": ["old"]}},
                }
            }
        )
    assert "no longer supported" in str(exc_info.value)


@pytest.mark.asyncio
async def test_config_raw_validation_atomic_write_hot_reload_and_comment_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spec V1.1 §5.4:
    - GET /api/config masks plaintext api_key and preserves ${ENV_VAR} display
    - PUT /api/config/raw with syntax error or missing required field returns 422
      and leaves config.local.yaml byte-for-byte unchanged
    - PUT /api/config/raw with valid YAML updates disk atomically and hot-reloads memory
    - PUT /api/config preserves YAML comments & ${ENV_VAR} and does NOT clear dict_cache.db
    """
    monkeypatch.setenv("TEST_CLOUD_API_KEY", "sk-real-cloud-secret")
    ok_db = tmp_path / "oald9.sqlite"
    missing_db = tmp_path / "missing.sqlite"
    _make_valid_sqlite(ok_db)

    config_file = tmp_path / "config.local.yaml"
    initial_text = INITIAL_YAML.format(
        tmp_dir=tmp_path.as_posix(),
        ok_dict_db=ok_db.as_posix(),
        missing_dict_db=missing_db.as_posix(),
    )
    config_file.write_text(initial_text, encoding="utf-8")
    cfg = load_config(config_file)

    app = create_app(cfg, config_path=config_file)
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()
    # Seed a dict_cache entry to verify hot reload NEVER clears per-dict cache
    await app.state.container.cache_repo.set(
        "oald9", "hello", "1.0.0", "L2_CSS", {"dict_id": "oald9", "cached": True}
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. GET /api/config returns sanitized keys
        get_cfg = await client.get("/api/config")
        assert get_cfg.status_code == 200
        cfg_json = get_cfg.json()
        local_prov = cfg_json["llm"]["providers"]["local_ollama"]
        cloud_prov = cfg_json["llm"]["providers"]["cloud_fast"]
        assert local_prov["api_key"] == "sk-***9999"
        assert local_prov["api_key_is_env"] is False
        assert cloud_prov["api_key"] == "${TEST_CLOUD_API_KEY}"
        assert cloud_prov["api_key_is_env"] is True
        assert cloud_prov["api_key_configured"] is True

        # 2. GET /api/config/raw returns exact text
        raw_res = await client.get("/api/config/raw")
        assert raw_res.status_code == 200
        assert "# 顶部关键注释（保存后必须保留）" in raw_res.text

        # 3. PUT /api/config/raw with YAML syntax error -> 422 + byte-identical disk file
        before_bytes = config_file.read_bytes()
        bad_syntax = "version: '1.1'\ndictionaries:\n  en: [unclosed_bracket\n"
        bad_syntax_res = await client.put(
            "/api/config/raw", json={"content": bad_syntax}
        )
        assert bad_syntax_res.status_code == 422
        detail = bad_syntax_res.json()["detail"]
        assert detail["error_code"] == "E-CFG-YAML"
        assert detail["line"] is not None
        assert config_file.read_bytes() == before_bytes

        # 4. PUT /api/config/raw with missing required field (raw_sqlite_path) -> 422 + byte-identical disk
        bad_schema = """version: "1.1"
dictionaries:
  en:
    sources:
      - id: "broken_dict"
        tier: "L2_CSS"
"""
        bad_schema_res = await client.put(
            "/api/config/raw", json={"content": bad_schema}
        )
        assert bad_schema_res.status_code == 422
        schema_detail = bad_schema_res.json()["detail"]
        assert schema_detail["error_code"] == "E-CFG-SCHEMA"
        assert any("raw_sqlite_path" in e["loc"] for e in schema_detail["errors"])
        assert config_file.read_bytes() == before_bytes
        # Memory still holds last valid config
        assert app.state.container.config.llm.default_provider == "local_ollama"

        # 5. PUT /api/config (Tab 1 structured update) preserves comments & ${ENV_VAR} & hot reloads
        updated_dicts = cfg_json["dictionaries"]
        updated_dicts["en"]["sources"][1]["enabled"] = False
        put_struct = await client.put(
            "/api/config",
            json={
                "dictionaries": updated_dicts,
                "llm": {
                    "default_provider": "cloud_fast",
                    "task_routing": {
                        "l3_mdx_extraction": "cloud_fast",
                        "example_generation": "cloud_fast",
                    },
                },
                "tts": {
                    "enabled": True,
                    "voices": {"en": "en-US-JennyNeural", "ja": "ja-JP-NanamiNeural"},
                },
            },
        )
        assert put_struct.status_code == 200
        saved_text = config_file.read_text(encoding="utf-8")
        assert "# 顶部关键注释（保存后必须保留）" in saved_text
        assert "# LLM 区块注释（必须保留）" in saved_text
        assert "${TEST_CLOUD_API_KEY}" in saved_text
        assert "sk-plaintext-secret-9999" in saved_text  # real key not clobbered by mask!
        assert app.state.container.config.llm.default_provider == "cloud_fast"
        assert app.state.container.llm_client.config.default_provider == "cloud_fast"
        assert app.state.container.tts_service.config.voices["en"] == "en-US-JennyNeural"
        assert app.state.container.config.dictionaries["en"].sources[1].enabled is False
        # Verify dict_cache.db was NOT cleared by hot reload
        cached_after = await app.state.container.cache_repo.get("oald9", "hello", "1.0.0")
        assert cached_after is not None and cached_after["cached"] is True

        # 6. PUT /api/config/raw with valid YAML updates disk atomically and hot-reloads memory
        valid_edited = saved_text.replace("prefetch_window: 3", "prefetch_window: 5")
        raw_ok = await client.put(
            "/api/config/raw",
            content=valid_edited.encode("utf-8"),
            headers={"Content-Type": "text/plain; charset=utf-8"},
        )
        assert raw_ok.status_code == 200
        assert app.state.container.config.runtime.prefetch_window == 5
        assert app.state.container.scheduler.config.runtime.prefetch_window == 5
        assert "prefetch_window: 5" in config_file.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_health_check_probes_anki_llm_tts_and_dicts_concurrently(
    tmp_path: Path,
) -> None:
    ok_db = tmp_path / "oald9.sqlite"
    missing_db = tmp_path / "missing.sqlite"
    _make_valid_sqlite(ok_db)

    config_file = tmp_path / "config.local.yaml"
    config_file.write_text(
        INITIAL_YAML.format(
            tmp_dir=tmp_path.as_posix(),
            ok_dict_db=ok_db.as_posix(),
            missing_dict_db=missing_db.as_posix(),
        ),
        encoding="utf-8",
    )
    cfg = load_config(config_file)

    def mock_anki(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": 6, "error": None})

    def mock_llm(req: httpx.Request) -> httpx.Response:
        if "11434" in str(req.url):
            return httpx.Response(200, json={"data": [{"id": "qwen2.5:7b"}]})
        return httpx.Response(401, json={"error": {"message": "Bad key"}})

    app = create_app(
        cfg,
        config_path=config_file,
        anki_client=AnkiConnectClient(
            cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(mock_anki))
        ),
        llm_client=LLMClient(
            cfg.llm, http_client=httpx.AsyncClient(transport=httpx.MockTransport(mock_llm))
        ),
    )
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.post("/api/health/check")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "degraded"  # missing_dict & cloud_fast 401 fail while others pass
        assert body["anki"]["status"] == "ok"
        assert "v6" in body["anki"]["detail"]
        assert body["tts"]["status"] == "ok"

        llms = {item["id"]: item for item in body["llm_providers"]}
        assert llms["local_ollama"]["status"] == "ok"
        assert llms["cloud_fast"]["status"] == "error"

        dicts = {item["id"]: item for item in body["dictionaries"]}
        assert dicts["oald9"]["status"] == "ok"
        assert dicts["missing_dict"]["status"] == "error"
