from __future__ import annotations

import base64
import ipaddress
from typing import Any
from urllib.parse import urlsplit

import httpx

from ankiloom.config import AnkiConfig
from ankiloom.models import ErrorCode


def _should_bypass_proxy(url: str) -> bool:
    """Return True for loopback, Docker host aliases, and private LAN targets."""
    host = (urlsplit(url).hostname or "").strip().lower().rstrip(".")
    if not host:
        return True
    if host in {"localhost", "host.docker.internal", "gateway.docker.internal"}:
        return True
    if host.endswith((".local", ".internal", ".localhost")):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified
    except ValueError:
        return False


class AnkiOfflineError(RuntimeError):
    """Raised when Anki Desktop / AnkiConnect is unreachable within timeout (E-ANKI-OFF)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.error_code = ErrorCode.E_ANKI_OFF


class AnkiRpcError(RuntimeError):
    """Raised when AnkiConnect responds with a non-null RPC error."""

    def __init__(self, action: str, error_text: str) -> None:
        super().__init__(f"AnkiConnect '{action}' error: {error_text}")
        self.action = action
        self.error_text = error_text


class AnkiConnectClient:
    """Async JSON-RPC client for AnkiConnect v6 with 3s default timeout."""

    def __init__(
        self,
        config: AnkiConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config
        self._injected_client = http_client

    async def invoke(self, action: str, **params: Any) -> Any:
        payload: dict[str, Any] = {
            "action": action,
            "version": self.config.api_version,
        }
        if params:
            payload["params"] = params

        try:
            if self._injected_client is not None:
                resp = await self._injected_client.post(
                    self.config.connect_url,
                    json=payload,
                    timeout=self.config.timeout_sec,
                )
            else:
                trust_env = not _should_bypass_proxy(self.config.connect_url)
                async with httpx.AsyncClient(
                    timeout=self.config.timeout_sec,
                    trust_env=trust_env,
                ) as client:
                    resp = await client.post(self.config.connect_url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPStatusError as exc:
            raise AnkiOfflineError(
                f"{ErrorCode.E_ANKI_OFF}: AnkiConnect returned HTTP {exc.response.status_code} "
                f"at {self.config.connect_url}: {exc}"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise AnkiOfflineError(
                f"{ErrorCode.E_ANKI_OFF}: Unable to reach AnkiConnect at {self.config.connect_url}: {exc}"
            ) from exc

        if not isinstance(data, dict) or "error" not in data or "result" not in data:
            raise AnkiRpcError(action, f"Unexpected response shape: {data!r}")
        if data["error"] is not None:
            raise AnkiRpcError(action, str(data["error"]))
        return data["result"]

    async def version(self) -> int:
        res = await self.invoke("version")
        if isinstance(res, int):
            return res
        try:
            return int(res)
        except (TypeError, ValueError):
            return self.config.api_version

    async def deck_names(self) -> list[str]:
        return list(await self.invoke("deckNames") or [])

    async def create_deck(self, deck: str) -> int:
        return int(await self.invoke("createDeck", deck=deck))

    async def model_names(self) -> list[str]:
        return list(await self.invoke("modelNames") or [])

    async def model_names_and_ids(self) -> dict[str, int]:
        res = await self.invoke("modelNamesAndIds")
        if not isinstance(res, dict):
            return {}
        return {str(k): int(v) for k, v in res.items()}

    async def model_field_names(self, model_name: str) -> list[str]:
        return list(await self.invoke("modelFieldNames", modelName=model_name) or [])

    async def model_templates(self, model_name: str) -> dict[str, dict[str, str]]:
        res = await self.invoke("modelTemplates", modelName=model_name)
        if not isinstance(res, dict):
            return {}
        return {
            str(name): {str(k): str(v) for k, v in tmpl.items()}
            for name, tmpl in res.items()
            if isinstance(tmpl, dict)
        }

    async def model_styling(self, model_name: str) -> str:
        res = await self.invoke("modelStyling", modelName=model_name)
        if isinstance(res, dict):
            return str(res.get("css") or "")
        return ""

    async def create_model(
        self,
        *,
        model_name: str,
        in_order_fields: list[str],
        css: str,
        card_templates: list[dict[str, str]],
    ) -> dict[str, Any]:
        res = await self.invoke(
            "createModel",
            modelName=model_name,
            inOrderFields=in_order_fields,
            css=css,
            cardTemplates=card_templates,
        )
        return dict(res or {})

    async def find_notes(self, query: str) -> list[int]:
        res = await self.invoke("findNotes", query=query)
        return [int(nid) for nid in (res or [])]

    async def notes_info(self, note_ids: list[int]) -> list[dict[str, Any]]:
        if not note_ids:
            return []
        res = await self.invoke("notesInfo", notes=note_ids)
        return [dict(item) for item in (res or []) if isinstance(item, dict)]

    async def cards_info(self, card_ids: list[int]) -> list[dict[str, Any]]:
        if not card_ids:
            return []
        res = await self.invoke("cardsInfo", cards=card_ids)
        return [dict(item) for item in (res or []) if isinstance(item, dict)]

    async def store_media_file(self, filename: str, data: bytes) -> str:
        encoded = base64.b64encode(data).decode("ascii")
        res = await self.invoke("storeMediaFile", filename=filename, data=encoded)
        return str(res or filename)

    async def retrieve_media_file(self, filename: str) -> bytes | None:
        """Fetch raw bytes of an existing file from Anki's collection.media via AnkiConnect."""
        res = await self.invoke("retrieveMediaFile", filename=filename)
        if not res or not isinstance(res, str):
            return None
        try:
            return base64.b64decode(res)
        except Exception as exc:
            raise AnkiRpcError("retrieveMediaFile", f"Invalid base64 payload: {exc}") from exc

    async def add_note(
        self,
        *,
        deck_name: str,
        model_name: str,
        fields: dict[str, str],
        tags: list[str],
        allow_duplicate: bool = False,
    ) -> int:
        note_id = await self.invoke(
            "addNote",
            note={
                "deckName": deck_name,
                "modelName": model_name,
                "fields": fields,
                "options": {"allowDuplicate": bool(allow_duplicate)},
                "tags": tags,
            },
        )
        return int(note_id)

    async def update_note_fields(self, note_id: int, fields: dict[str, str]) -> None:
        await self.invoke("updateNoteFields", note={"id": note_id, "fields": fields})

    async def clear_card_flags(self, card_ids: list[int]) -> None:
        """Clear user color flags (lowest 3 bits of card `flags`) via setSpecificValueOfCard."""
        if not card_ids:
            return
        cards = await self.cards_info(card_ids)
        flag_map = {int(c["cardId"]): int(c.get("flags", 0)) for c in cards if "cardId" in c}
        for cid in card_ids:
            current_flags = flag_map.get(cid, 0)
            cleared_flags = current_flags & ~0x7
            await self.invoke(
                "setSpecificValueOfCard",
                card=cid,
                keys=["flags"],
                newValues=[cleared_flags],
                warning_check=True,
            )
