from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI

from ankiloom.api.routes import router as api_router
from ankiloom.config import AppConfig, load_config
from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.dict_engine.aggregator import DictionaryAggregator
from ankiloom.intake.importer import IntakeService
from ankiloom.llm.client import LLMClient
from ankiloom.media.resolver import MediaResolver
from ankiloom.media.tts import TTSService


@dataclass
class AppContainer:
    config: AppConfig
    workbench_repo: WorkbenchRepo
    cache_repo: DictCacheRepo
    llm_client: LLMClient
    aggregator: DictionaryAggregator
    tts_service: TTSService
    media_resolver: MediaResolver
    intake_service: IntakeService


def build_container(
    config: AppConfig,
    *,
    llm_client: LLMClient | None = None,
    tts_service: TTSService | None = None,
    media_resolver: MediaResolver | None = None,
) -> AppContainer:
    workbench_repo = WorkbenchRepo(config.storage.sqlite_state_db)
    cache_repo = DictCacheRepo(config.storage.sqlite_dict_cache_db)
    resolved_llm = llm_client or LLMClient(config.llm)
    aggregator = DictionaryAggregator(config, cache_repo, llm_client=resolved_llm)
    resolved_tts = tts_service or TTSService(config.tts, config.storage.tts_cache_dir)
    resolved_media = media_resolver or MediaResolver(config, resolved_tts)
    intake_service = IntakeService(
        workbench_repo, default_lang=config.runtime.default_lang
    )
    return AppContainer(
        config=config,
        workbench_repo=workbench_repo,
        cache_repo=cache_repo,
        llm_client=resolved_llm,
        aggregator=aggregator,
        tts_service=resolved_tts,
        media_resolver=resolved_media,
        intake_service=intake_service,
    )


def create_app(
    config: AppConfig | None = None,
    *,
    llm_client: LLMClient | None = None,
    tts_service: TTSService | None = None,
    media_resolver: MediaResolver | None = None,
) -> FastAPI:
    resolved_config = config or load_config()
    container = build_container(
        resolved_config,
        llm_client=llm_client,
        tts_service=tts_service,
        media_resolver=media_resolver,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await container.workbench_repo.init_db()
        await container.cache_repo.init_db()
        warmup_task = asyncio.create_task(container.llm_client.warmup_startup_providers())
        app.state.warmup_task = warmup_task
        try:
            yield
        finally:
            if not warmup_task.done():
                warmup_task.cancel()

    app = FastAPI(title="AnkiLoom", version="0.1.0", lifespan=lifespan)
    app.state.container = container
    app.include_router(api_router)
    return app
