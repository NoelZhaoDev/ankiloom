from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Literal

from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError, AnkiRpcError
from ankiloom.config import AppConfig, DeliveryMode, ModeSource
from ankiloom.models import ErrorCode

Channel = Literal["ankiconnect", "apkg"]


@dataclass(frozen=True)
class DeliveryState:
    configured_mode: DeliveryMode  # ankiconnect | apkg | hybrid
    mode_source: ModeSource  # env | yaml | default
    effective_channel: Channel  # ankiconnect | apkg
    anki_online: bool
    api_version: int | None
    can_push: bool  # direct push / Re-loom / snapshot / init
    can_export_apkg: bool
    reason: str
    connect_url: str = "http://127.0.0.1:8765"
    error_code: str | None = None

    def to_status_dict(self) -> dict[str, Any]:
        """Serialize with V1.6 fields while preserving V1.5 backward-compatible keys."""
        return {
            # Legacy V1.5 keys
            "online": self.anki_online,
            "delivery_mode": self.configured_mode,
            "apkg_ready": self.can_export_apkg,
            "api_version": self.api_version,
            "connect_url": self.connect_url,
            "error_code": self.error_code,
            "message": self.reason,
            # V1.6 structured keys
            "configured_mode": self.configured_mode,
            "mode_source": self.mode_source,
            "effective_channel": self.effective_channel,
            "anki_online": self.anki_online,
            "can_push": self.can_push,
            "can_export_apkg": self.can_export_apkg,
            "reason": self.reason,
        }


class DeliveryStateService:
    """asyncio-only output channel detector with TTL cache and Lock anti-stampede."""

    def __init__(
        self,
        config: AppConfig,
        client: AnkiConnectClient,
        *,
        mode_source: ModeSource | None = None,
        ttl_sec: float = 10.0,
        probe_timeout: float = 1.5,
    ) -> None:
        self.config = config
        self.client = client
        self._explicit_mode_source = mode_source
        self.ttl_sec = ttl_sec
        self.probe_timeout = probe_timeout
        self._lock = asyncio.Lock()
        self._cached: DeliveryState | None = None
        self._cached_at: float = 0.0

    @property
    def mode_source(self) -> ModeSource:
        if self._explicit_mode_source is not None:
            return self._explicit_mode_source
        return self.config.anki.delivery_mode_source

    def invalidate(self) -> None:
        """Clear TTL cache so the next get() re-probes immediately."""
        self._cached = None
        self._cached_at = 0.0

    def update_config(
        self, config: AppConfig, *, mode_source: ModeSource | None = None
    ) -> None:
        self.config = config
        self._explicit_mode_source = mode_source
        self.invalidate()

    async def get_effective_channel(self, *, force: bool = False) -> Channel:
        return (await self.get(force=force)).effective_channel

    async def get(self, *, force: bool = False) -> DeliveryState:
        now = time.monotonic()
        if (
            not force
            and self._cached is not None
            and self.ttl_sec > 0
            and (now - self._cached_at) < self.ttl_sec
        ):
            return self._cached

        async with self._lock:
            now = time.monotonic()
            if (
                not force
                and self._cached is not None
                and self.ttl_sec > 0
                and (now - self._cached_at) < self.ttl_sec
            ):
                return self._cached

            state = await self._compute_state()
            self._cached = state
            self._cached_at = time.monotonic()
            return state

    async def _compute_state(self) -> DeliveryState:
        configured_mode: DeliveryMode = self.config.anki.delivery_mode
        source: ModeSource = self.mode_source
        connect_url = self.config.anki.connect_url

        if configured_mode == "apkg":
            return DeliveryState(
                configured_mode=configured_mode,
                mode_source=source,
                effective_channel="apkg",
                anki_online=False,
                api_version=None,
                can_push=False,
                can_export_apkg=True,
                reason="APKG 离线导出模式（移动端/云端）",
                connect_url=connect_url,
                error_code=None,
            )

        # Probe AnkiConnect for both `ankiconnect` and `hybrid`
        api_version: int | None = None
        probe_error: str | None = None
        try:
            api_version = await asyncio.wait_for(
                self.client.version(), timeout=self.probe_timeout
            )
            anki_online = True
        except TimeoutError:
            anki_online = False
            probe_error = f"连接超时 (>{self.probe_timeout:.1f}s) · {connect_url}"
        except (AnkiOfflineError, AnkiRpcError) as exc:
            anki_online = False
            probe_error = str(exc)

        if configured_mode == "ankiconnect":
            if anki_online:
                return DeliveryState(
                    configured_mode=configured_mode,
                    mode_source=source,
                    effective_channel="ankiconnect",
                    anki_online=True,
                    api_version=api_version,
                    can_push=True,
                    can_export_apkg=False,
                    reason=f"AnkiConnect v{api_version} 已连接（桌面直推模式）",
                    connect_url=connect_url,
                    error_code=None,
                )
            return DeliveryState(
                configured_mode=configured_mode,
                mode_source=source,
                effective_channel="ankiconnect",
                anki_online=False,
                api_version=None,
                can_push=True,  # Keep legacy behavior: push/reloom attempt reports E-ANKI-OFF
                can_export_apkg=False,
                reason=probe_error or f"AnkiConnect 不可达 · {connect_url}",
                connect_url=connect_url,
                error_code=ErrorCode.E_ANKI_OFF,
            )

        # configured_mode == "hybrid"
        if anki_online:
            return DeliveryState(
                configured_mode=configured_mode,
                mode_source=source,
                effective_channel="ankiconnect",
                anki_online=True,
                api_version=api_version,
                can_push=True,
                can_export_apkg=True,
                reason=f"已连接桌面 AnkiConnect v{api_version}，当前走直推通道（仍可导出 APKG）",
                connect_url=connect_url,
                error_code=None,
            )
        return DeliveryState(
            configured_mode=configured_mode,
            mode_source=source,
            effective_channel="apkg",
            anki_online=False,
            api_version=None,
            can_push=False,
            can_export_apkg=True,
            reason="未检测到桌面 Anki，已自动切换为 APKG 导出通道",
            connect_url=connect_url,
            error_code=None,
        )
