from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from openpyxl import load_workbook

from ankiloom.anki.client import AnkiConnectClient
from ankiloom.config import AppConfig, StorageConfig
from ankiloom.snapshot.exporter import SnapshotExporter
from tests.test_anki_sync import FakeAnkiServer


@pytest.mark.asyncio
async def test_snapshot_exporter_produces_valid_readonly_xlsx(tmp_path: Path) -> None:
    """Spec §9.6: Verify one-way snapshot export writes a valid timestamped .xlsx."""
    cfg = AppConfig(
        storage=StorageConfig(snapshot_export_dir=str(tmp_path / "snapshots"))
    )
    server = FakeAnkiServer(decks=["AnkiLoom::EN", "AnkiLoom::JA"])
    client = AnkiConnectClient(
        cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(server.handler))
    )

    await client.add_note(
        deck_name="AnkiLoom::EN",
        model_name="AnkiLoom_Basic",
        fields={"Word": "record", "IPA": "/ˈrek.ɔːd/", "Meaning": "n. 纪录", "Notes": "user note"},
        tags=["ankiloom", "lang::en"],
    )
    await client.add_note(
        deck_name="AnkiLoom::JA",
        model_name="AnkiLoom_Basic",
        fields={"Word": "食べる", "IPA": "たべる", "Meaning": "吃", "Notes": ""},
        tags=["ankiloom", "lang::ja"],
    )

    exporter = SnapshotExporter(cfg, client)
    result = await exporter.export_xlsx()

    assert result.note_count == 2
    assert result.filename.startswith("anki_snapshot_") and result.filename.endswith(".xlsx")
    out_file = Path(result.file_path)
    assert out_file.is_file()

    wb = load_workbook(out_file, read_only=True, data_only=True)
    ws = wb.active
    assert ws is not None
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    headers = list(rows[0])
    assert headers[:4] == ["note_id", "deck", "model_name", "tags"]
    assert "Word" in headers and "Notes" in headers
    assert len(rows) == 3  # header + 2 notes
    word_idx = headers.index("Word")
    words = {rows[1][word_idx], rows[2][word_idx]}
    assert words == {"record", "食べる"}
