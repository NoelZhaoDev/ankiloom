from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from pydantic import BaseModel

from ankiloom.anki.client import AnkiConnectClient
from ankiloom.config import AppConfig


class SnapshotResult(BaseModel):
    file_path: str
    filename: str
    note_count: int
    decks: list[str]
    message: str


class SnapshotExporter:
    """One-way read-only asset snapshot exporter (AnkiConnect -> timestamped .xlsx)."""

    def __init__(self, config: AppConfig, client: AnkiConnectClient) -> None:
        self.config = config
        self.client = client

    async def export_xlsx(
        self,
        *,
        decks: list[str] | None = None,
        export_dir: str | Path | None = None,
    ) -> SnapshotResult:
        target_decks = list(decks) if decks else sorted(
            {m.deck for m in self.config.anki.mappings.values()}
        )
        out_dir = Path(export_dir or self.config.storage.snapshot_export_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        rows_data: list[tuple[str, dict]] = []
        field_names: list[str] = []
        seen_fields: set[str] = set()
        seen_note_ids: set[int] = set()

        for deck in target_decks:
            escaped = deck.replace("\\", "\\\\").replace('"', '\\"')
            note_ids = await self.client.find_notes(f'deck:"{escaped}"')
            if not note_ids:
                continue
            infos = await self.client.notes_info(note_ids)
            for info in infos:
                nid = int(info.get("noteId", 0))
                if not nid or nid in seen_note_ids:
                    continue
                seen_note_ids.add(nid)
                rows_data.append((deck, info))
                for fname in (info.get("fields") or {}):
                    if fname not in seen_fields:
                        seen_fields.add(fname)
                        field_names.append(fname)

        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        filename = f"anki_snapshot_{stamp}.xlsx"
        file_path = out_dir / filename
        if file_path.exists():
            stamp_sec = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"anki_snapshot_{stamp_sec}.xlsx"
            file_path = out_dir / filename

        wb = Workbook()
        ws = wb.active
        assert ws is not None
        ws.title = "AnkiSnapshot"

        headers = ["note_id", "deck", "model_name", "tags", *field_names]
        ws.append(headers)

        for deck, info in rows_data:
            fields = info.get("fields") or {}
            tags_str = " ".join(str(t) for t in (info.get("tags") or []))
            row = [
                info.get("noteId", ""),
                deck,
                info.get("modelName", ""),
                tags_str,
            ]
            for fname in field_names:
                f_obj = fields.get(fname)
                row.append(str(f_obj.get("value", "")) if isinstance(f_obj, dict) else "")
            ws.append(row)

        wb.save(file_path)
        wb.close()

        return SnapshotResult(
            file_path=str(file_path),
            filename=filename,
            note_count=len(rows_data),
            decks=target_decks,
            message=f"已导出 {len(rows_data)} 条 Anki 笔记快照至 {filename}",
        )
