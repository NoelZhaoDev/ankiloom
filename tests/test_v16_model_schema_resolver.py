from __future__ import annotations

import json
from pathlib import Path

import pytest

from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError
from ankiloom.anki.delivery import DeliveryStateService
from ankiloom.anki.model_schema import ModelSchemaResolver
from ankiloom.anki.provisioner import ANKILOOM_BASIC_FIELDS, ANKILOOM_BASIC_MODEL_ID
from ankiloom.config import (
    AnkiConfig,
    AnkiMappingConfig,
    AnkiPreviewConfig,
    AppConfig,
    StorageConfig,
)


class _CountingSchemaAnkiClient(AnkiConnectClient):
    def __init__(
        self,
        config: AnkiConfig,
        *,
        online: bool = True,
        models: dict[str, dict] | None = None,
    ) -> None:
        super().__init__(config)
        self.online = online
        self.models = models or {}
        self.live_fetch_calls = 0

    async def version(self) -> int:
        if not self.online:
            raise AnkiOfflineError("offline")
        return 6

    async def model_names_and_ids(self) -> dict[str, int]:
        self.live_fetch_calls += 1
        if not self.online:
            raise AnkiOfflineError("offline")
        return {name: int(spec["model_id"]) for name, spec in self.models.items()}

    async def model_field_names(self, model_name: str) -> list[str]:
        if not self.online:
            raise AnkiOfflineError("offline")
        return list(self.models[model_name]["fields"])

    async def model_templates(self, model_name: str) -> dict[str, dict[str, str]]:
        if not self.online:
            raise AnkiOfflineError("offline")
        return dict(self.models[model_name]["templates"])

    async def model_styling(self, model_name: str) -> str:
        if not self.online:
            raise AnkiOfflineError("offline")
        return str(self.models[model_name]["css"])


def _custom_mapping(
    *,
    preview: AnkiPreviewConfig | None = None,
    schema_file: str | None = None,
) -> AnkiMappingConfig:
    return AnkiMappingConfig(
        deck="英语",
        note_type="eng",
        dedup_field="id",
        headword_field="lemma",
        fields={
            "id": "{{ proposal.proposal_id }}",
            "lemma": "{{ selected_fields.headword }}",
            "sense": "{{ selected_fields.definition }}",
        },
        preview=preview,
        schema_file=schema_file,
    )


@pytest.mark.asyncio
async def test_preview_and_export_priority_and_no_preview_mixed_with_real_id(
    tmp_path: Path,
) -> None:
    """Verify:
    - preview order: preview > schema_file > anki_live > anki_cache > fallback
    - export order:  schema_file > anki_live > anki_cache > preview > fallback
    - export NEVER mixes simplified `preview` templates with a real model_id!
    """
    schema_path = tmp_path / "eng_schema.json"
    schema_path.write_text(
        json.dumps(
            {
                "model_name": "eng",
                "model_id": 1900000000001,
                "fields": ["id", "lemma", "sense", "extra_real"],
                "templates": [
                    {
                        "Name": "SchemaCard",
                        "Front": "<div class='schema-front'>{{lemma}}</div>",
                        "Back": "{{FrontSide}}<div class='schema-back'>{{sense}}</div>",
                    }
                ],
                "css": ".schema-front { color: navy; }",
            }
        ),
        encoding="utf-8",
    )

    preview_cfg = AnkiPreviewConfig(
        card_name="SimplePreview",
        front="<div class='simple-preview'>{{lemma}}</div>",
        back="{{FrontSide}}<div class='simple-back'>{{sense}}</div>",
        css=".simple-preview { color: gray; }",
    )

    live_models = {
        "eng": {
            "model_id": 1900000000002,
            "fields": ["id", "lemma", "sense", "live_only"],
            "templates": {
                "LiveCard": {
                    "Front": "<div class='live-front'>{{lemma}}</div>",
                    "Back": "{{FrontSide}}<div class='live-back'>{{sense}}</div>",
                }
            },
            "css": ".live-front { color: green; }",
        }
    }

    cache_dir = tmp_path / "anki_schema"
    cfg = AppConfig(
        storage=StorageConfig(anki_schema_cache_dir=str(cache_dir)),
        anki=AnkiConfig(delivery_mode="hybrid"),
    )
    client = _CountingSchemaAnkiClient(cfg.anki, online=True, models=live_models)
    delivery = DeliveryStateService(cfg, client, ttl_sec=10.0)
    resolver = ModelSchemaResolver(cfg, client, delivery, base_dir=tmp_path, cache_dir=cache_dir)

    # 1. Both preview & schema_file present:
    #    preview -> uses preview; export -> uses schema_file (never mixes preview with real model_id)
    both = _custom_mapping(preview=preview_cfg, schema_file=str(schema_path))
    p_res = await resolver.resolve(both, purpose="preview")
    assert p_res.source == "preview"
    assert p_res.identity_exact is False
    assert "simple-preview" in p_res.templates[0]["Front"]

    e_res = await resolver.resolve(both, purpose="export")
    assert e_res.source == "schema_file"
    assert e_res.identity_exact is True
    assert e_res.model_id == 1900000000001
    assert "schema-front" in e_res.templates[0]["Front"]
    assert "simple-preview" not in e_res.templates[0]["Front"]

    # 2. Preview + Live Anki (no schema_file):
    #    export uses live real model_id + live templates (never mixes preview!), writes cache
    preview_only = _custom_mapping(preview=preview_cfg)
    e_live = await resolver.resolve(preview_only, purpose="export")
    assert e_live.source == "anki_live"
    assert e_live.identity_exact is True
    assert e_live.model_id == 1900000000002
    assert "live-front" in e_live.templates[0]["Front"]
    assert (cache_dir / "eng.json").is_file()
    assert client.live_fetch_calls == 1

    # 3. Preview without schema_file or preview config -> live (hits 60s mem cache, 0 extra RPCs)
    bare = _custom_mapping()
    p_live = await resolver.resolve(bare, purpose="preview")
    assert p_live.source == "anki_live"
    assert p_live.model_id == 1900000000002
    assert client.live_fetch_calls == 1

    # 4. Invalidate clears memory cache without deleting disk cache -> re-fetches live once
    resolver.invalidate()
    assert (cache_dir / "eng.json").is_file()
    p_live2 = await resolver.resolve(bare, purpose="preview")
    assert p_live2.source == "anki_live"
    assert client.live_fetch_calls == 2

    # 5. Anki goes offline -> hits disk cache (`anki_cache`) for BOTH preview and export!
    client.online = False
    delivery.invalidate()
    resolver.invalidate()

    p_cache = await resolver.resolve(bare, purpose="preview")
    assert p_cache.source == "anki_cache"
    assert p_cache.identity_exact is True
    assert p_cache.model_id == 1900000000002

    e_cache = await resolver.resolve(preview_only, purpose="export")
    assert e_cache.source == "anki_cache"
    assert e_cache.identity_exact is True
    assert e_cache.model_id == 1900000000002
    assert "live-front" in e_cache.templates[0]["Front"]  # Still NEVER mixes preview!

    # 6. Remove disk cache while offline -> preview_only export falls back to preview + hash ID;
    #    bare mapping falls back to field-aware fallback templates
    (cache_dir / "eng.json").unlink()
    e_prev = await resolver.resolve(preview_only, purpose="export")
    assert e_prev.source == "preview"
    assert e_prev.identity_exact is False
    assert e_prev.model_id != 1900000000002
    assert "simple-preview" in e_prev.templates[0]["Front"]

    e_fb = await resolver.resolve(bare, purpose="export")
    assert e_fb.source == "fallback"
    assert e_fb.identity_exact is False
    assert "{{lemma}}" in e_fb.templates[0]["Front"]
    assert "{{Word}}" not in e_fb.templates[0]["Front"]


@pytest.mark.asyncio
async def test_apkg_mode_never_probes_and_builtin_basic_never_probes(tmp_path: Path) -> None:
    cache_dir = tmp_path / "anki_schema"

    # Case A: delivery_mode="apkg" must NEVER call live RPC even for custom note type
    cfg_apkg = AppConfig(
        storage=StorageConfig(anki_schema_cache_dir=str(cache_dir)),
        anki=AnkiConfig(delivery_mode="apkg"),
    )
    client_apkg = _CountingSchemaAnkiClient(cfg_apkg.anki, online=True, models={})
    delivery_apkg = DeliveryStateService(cfg_apkg, client_apkg)
    resolver_apkg = ModelSchemaResolver(cfg_apkg, client_apkg, delivery_apkg, cache_dir=cache_dir)

    res_custom = await resolver_apkg.resolve(_custom_mapping(), purpose="export")
    assert res_custom.source == "fallback"
    assert client_apkg.live_fetch_calls == 0

    # Case B: Built-in AnkiLoom_Basic never probes Anki even in online hybrid mode
    cfg_hybrid = AppConfig(
        storage=StorageConfig(anki_schema_cache_dir=str(cache_dir)),
        anki=AnkiConfig(delivery_mode="hybrid"),
    )
    client_hybrid = _CountingSchemaAnkiClient(cfg_hybrid.anki, online=True, models={})
    delivery_hybrid = DeliveryStateService(cfg_hybrid, client_hybrid)
    resolver_hybrid = ModelSchemaResolver(
        cfg_hybrid, client_hybrid, delivery_hybrid, cache_dir=cache_dir
    )

    basic_map = cfg_hybrid.anki.mapping_for_lang("en")
    res_basic = await resolver_hybrid.resolve(basic_map, purpose="export")
    assert res_basic.source == "builtin"
    assert res_basic.identity_exact is True
    assert res_basic.model_id == ANKILOOM_BASIC_MODEL_ID
    assert res_basic.field_names == ANKILOOM_BASIC_FIELDS
    assert client_hybrid.live_fetch_calls == 0
