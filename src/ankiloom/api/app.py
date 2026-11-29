from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from ankiloom.anki.apkg_exporter import ApkgExporter
from ankiloom.anki.client import AnkiConnectClient
from ankiloom.anki.delivery import DeliveryStateService
from ankiloom.anki.model_schema import ModelSchemaResolver
from ankiloom.anki.sync_service import AnkiSyncService
from ankiloom.api.auth import ApiTokenAuthMiddleware
from ankiloom.api.routes import router as api_router
from ankiloom.config import AppConfig, load_config, resolve_config_paths
from ankiloom.config_manager import ConfigManager
from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.dict_engine.aggregator import DictionaryAggregator
from ankiloom.intake.importer import IntakeService
from ankiloom.llm.client import LLMClient
from ankiloom.media.resolver import MediaResolver
from ankiloom.media.tts import TTSService
from ankiloom.scheduler.queue import PrefetchScheduler
from ankiloom.scheduler.sse import ProposalEventBus
from ankiloom.snapshot.exporter import SnapshotExporter


@dataclass
class AppContainer:
    config: AppConfig
    config_manager: ConfigManager
    workbench_repo: WorkbenchRepo
    cache_repo: DictCacheRepo
    llm_client: LLMClient
    aggregator: DictionaryAggregator
    tts_service: TTSService
    media_resolver: MediaResolver
    anki_client: AnkiConnectClient
    delivery: DeliveryStateService
    schema_resolver: ModelSchemaResolver
    anki_sync: AnkiSyncService
    apkg_exporter: ApkgExporter
    snapshot_exporter: SnapshotExporter
    event_bus: ProposalEventBus
    scheduler: PrefetchScheduler
    intake_service: IntakeService

    def reload_config(self, new_config: AppConfig) -> None:
        """Hot-reload in-memory configuration across all services without clearing dict_cache.db."""
        self.config = new_config
        self.llm_client.config = new_config.llm
        self.aggregator.config = new_config
        self.tts_service.config = new_config.tts
        self.tts_service.cache_dir = Path(new_config.storage.tts_cache_dir)
        self.media_resolver.config = new_config
        self.media_resolver.transcode_cache_dir = Path(new_config.storage.tts_cache_dir) / "transcoded"
        self.anki_client.config = new_config.anki
        self.delivery.update_config(new_config)
        self.schema_resolver.update_config(
            new_config,
            base_dir=self.config_manager.write_path.parent,
            cache_dir=Path(new_config.storage.anki_schema_cache_dir),
        )
        self.anki_sync.config = new_config
        self.anki_sync.client.config = new_config.anki
        self.anki_sync.provisioner.config = new_config.anki
        self.apkg_exporter.config = new_config
        self.snapshot_exporter.config = new_config
        self.snapshot_exporter.client.config = new_config.anki
        self.scheduler.config = new_config
        self.intake_service.default_lang = new_config.runtime.default_lang.strip().lower() or "en"


def build_container(
    config: AppConfig,
    *,
    config_path: str | Path | None = None,
    read_config_path: Path | None = None,
    llm_client: LLMClient | None = None,
    tts_service: TTSService | None = None,
    media_resolver: MediaResolver | None = None,
    anki_client: AnkiConnectClient | None = None,
) -> AppContainer:
    if config_path is not None:
        resolved_read, resolved_write = resolve_config_paths(config_path)
        config_manager = ConfigManager(
            resolved_write,
            read_path=read_config_path or resolved_read,
        )
    else:
        resolved_read, resolved_write = resolve_config_paths(None)
        config_manager = ConfigManager(
            resolved_write,
            read_path=read_config_path or resolved_read,
        )

    workbench_repo = WorkbenchRepo(config.storage.sqlite_state_db)
    cache_repo = DictCacheRepo(config.storage.sqlite_dict_cache_db)
    resolved_llm = llm_client or LLMClient(config.llm)
    aggregator = DictionaryAggregator(config, cache_repo, llm_client=resolved_llm)
    resolved_tts = tts_service or TTSService(config.tts, config.storage.tts_cache_dir)
    resolved_anki_client = anki_client or AnkiConnectClient(config.anki)
    delivery = DeliveryStateService(config, resolved_anki_client)
    schema_resolver = ModelSchemaResolver(
        config,
        resolved_anki_client,
        delivery,
        base_dir=config_manager.write_path.parent,
        cache_dir=Path(config.storage.anki_schema_cache_dir),
    )
    resolved_media = media_resolver or MediaResolver(
        config,
        resolved_tts,
        anki_media_fetcher=resolved_anki_client.retrieve_media_file,
    )
    anki_sync = AnkiSyncService(
        config,
        workbench_repo,
        resolved_media,
        client=resolved_anki_client,
    )
    apkg_exporter = ApkgExporter(
        config,
        workbench_repo,
        resolved_media,
        mapper=anki_sync.mapper,
        config_base_dir=config_manager.write_path.parent,
        schema_resolver=schema_resolver,
    )
    snapshot_exporter = SnapshotExporter(config, resolved_anki_client)
    event_bus = ProposalEventBus()
    scheduler = PrefetchScheduler(
        config,
        workbench_repo,
        aggregator,
        resolved_tts,
        event_bus,
    )
    intake_service = IntakeService(
        workbench_repo,
        default_lang=config.runtime.default_lang,
        anki_dedup_checker=anki_sync.find_existing_headwords,
        anki_count_checker=anki_sync.count_existing_headwords,
        dedup_mode_resolver=lambda lang: anki_sync.config.anki.mapping_for_lang(lang).dedup_mode,
        delivery_mode_resolver=lambda: anki_sync.config.anki.delivery_mode,
        effective_channel_resolver=delivery.get_effective_channel,
        on_anki_offline=delivery.invalidate,
    )
    return AppContainer(
        config=config,
        config_manager=config_manager,
        workbench_repo=workbench_repo,
        cache_repo=cache_repo,
        llm_client=resolved_llm,
        aggregator=aggregator,
        tts_service=resolved_tts,
        media_resolver=resolved_media,
        anki_client=resolved_anki_client,
        delivery=delivery,
        schema_resolver=schema_resolver,
        anki_sync=anki_sync,
        apkg_exporter=apkg_exporter,
        snapshot_exporter=snapshot_exporter,
        event_bus=event_bus,
        scheduler=scheduler,
        intake_service=intake_service,
    )


def resolve_frontend_dist_dir(explicit_dir: str | Path | None = None) -> Path:
    if explicit_dir is not None:
        return Path(explicit_dir)
    repo_candidate = Path(__file__).resolve().parents[3] / "frontend" / "dist"
    if repo_candidate.exists():
        return repo_candidate
    return Path("frontend/dist")


def create_app(
    config: AppConfig | None = None,
    *,
    config_path: str | Path | None = None,
    llm_client: LLMClient | None = None,
    tts_service: TTSService | None = None,
    media_resolver: MediaResolver | None = None,
    anki_client: AnkiConnectClient | None = None,
    frontend_dist_dir: str | Path | None = None,
) -> FastAPI:
    resolved_config = config or load_config(config_path)
    container = build_container(
        resolved_config,
        config_path=config_path,
        llm_client=llm_client,
        tts_service=tts_service,
        media_resolver=media_resolver,
        anki_client=anki_client,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await container.workbench_repo.init_db()
        await container.cache_repo.init_db()
        container.scheduler.start()
        warmup_task = asyncio.create_task(container.llm_client.warmup_startup_providers())
        app.state.warmup_task = warmup_task
        try:
            yield
        finally:
            await container.scheduler.stop()
            if not warmup_task.done():
                warmup_task.cancel()

    app = FastAPI(title="AnkiLoom", version="0.1.0", lifespan=lifespan)
    app.state.container = container
    app.add_middleware(ApiTokenAuthMiddleware)
    app.include_router(api_router)

    dist_dir = resolve_frontend_dist_dir(frontend_dist_dir)
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def serve_pwa_manifest():
        manifest_path = dist_dir / "manifest.webmanifest"
        if manifest_path.is_file():
            return FileResponse(manifest_path, media_type="application/manifest+json")
        return HTMLResponse("Not Found", status_code=404)

    @app.get("/icon.svg", include_in_schema=False)
    async def serve_pwa_icon():
        icon_path = dist_dir / "icon.svg"
        if icon_path.is_file():
            return FileResponse(icon_path, media_type="image/svg+xml")
        return HTMLResponse("Not Found", status_code=404)

    @app.get("/", include_in_schema=False)
    async def serve_workbench_index():
        index_html = dist_dir / "index.html"
        if index_html.is_file():
            return FileResponse(index_html)
        return HTMLResponse(
            "<h1>AnkiLoom frontend not built yet</h1>"
            "<p>Run <code>cd frontend && npm install && npm run build</code>.</p>",
            status_code=503,
        )

    return app
