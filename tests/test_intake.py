from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from ankiloom.anki.client import AnkiOfflineError
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.intake.importer import IntakeService
from ankiloom.models import CardProposal, ErrorCode, ProposalMode, ProposalStatus, SelectedFields


@pytest.mark.asyncio
async def test_xlsx_readonly_preserves_mtime_and_passthrough_raw_row(
    tmp_path: Path, synthetic_xlsx_file: Path
) -> None:
    """Spec §9.2: Verify .xlsx is never modified (mtime + sha256) and custom columns pass to raw_row."""
    stat_before = synthetic_xlsx_file.stat()
    hash_before = hashlib.sha256(synthetic_xlsx_file.read_bytes()).hexdigest()

    repo = WorkbenchRepo(tmp_path / "workbench.db")
    await repo.init_db()
    service = IntakeService(repo, default_lang="en")

    summary = await service.import_file(synthetic_xlsx_file)

    stat_after = synthetic_xlsx_file.stat()
    hash_after = hashlib.sha256(synthetic_xlsx_file.read_bytes()).hexdigest()

    assert stat_after.st_mtime_ns == stat_before.st_mtime_ns
    assert hash_after == hash_before
    assert summary.imported_count == 3
    assert summary.skipped_empty_count == 1
    assert summary.skipped_duplicate_count == 0
    assert summary.error_code is None

    proposals = await repo.list_proposals()
    by_hw = {p.selected_fields.headword: p for p in proposals}
    assert set(by_hw.keys()) == {"record", "apple", "食べる"}

    record_p = by_hw["record"]
    assert record_p.lang == "en"
    assert record_p.context_hint == "noun: achievement"
    assert record_p.raw_row == {"pos": "noun", "level": "B2", "notes": "my personal note"}
    assert record_p.status == ProposalStatus.PENDING

    apple_p = by_hw["apple"]
    assert apple_p.lang == "en"  # defaulted from config
    assert apple_p.raw_row == {"pos": "noun", "level": "A1", "notes": ""}

    ja_p = by_hw["食べる"]
    assert ja_p.lang == "ja"
    assert ja_p.raw_row["notes"] == "JLPT core"


@pytest.mark.asyncio
async def test_dual_layer_deduplication_local_and_anki(
    tmp_path: Path, synthetic_xlsx_file: Path
) -> None:
    repo = WorkbenchRepo(tmp_path / "workbench.db")
    await repo.init_db()
    # Layer 1: already active in local workbench queue (PENDING/ENRICHED/APPROVED)
    await repo.create_proposal(
        CardProposal(
            mode=ProposalMode.CREATE,
            lang="en",
            status=ProposalStatus.APPROVED,
            selected_fields=SelectedFields(headword="record"),
        )
    )

    # Layer 2: mock online AnkiConnect findNotes reporting "apple" exists in Anki
    async def mock_anki_dedup(lang: str, headwords: list[str]) -> set[str]:
        if lang == "en":
            return {"Apple"}  # case-insensitive match
        return set()

    service = IntakeService(repo, default_lang="en", anki_dedup_checker=mock_anki_dedup)
    summary = await service.import_file(synthetic_xlsx_file)

    assert summary.imported_count == 1
    assert summary.skipped_duplicate_count == 2
    assert set(summary.skipped_duplicates) == {"record", "apple"}
    assert summary.error_code == ErrorCode.E_INTAKE_DUP
    assert "自动跳过 2 个重复词" in summary.message


@pytest.mark.asyncio
async def test_ssot_reimport_deleted_card_online_and_offline_fallback_guard(
    tmp_path: Path,
) -> None:
    repo = WorkbenchRepo(tmp_path / "workbench.db")
    await repo.init_db()
    # Simulate previously synced card recorded in both proposals(SYNCED) and synced_headwords
    await repo.create_proposal(
        CardProposal(
            mode=ProposalMode.CREATE,
            lang="en",
            status=ProposalStatus.SYNCED,
            anki_note_id=1001,
            selected_fields=SelectedFields(headword="record"),
        )
    )
    await repo.record_synced_headword("en", "record", anki_note_id=1001)

    # 1. Anki online & "record" deleted from Anki -> SSOT allows re-import and keeps history intact
    async def online_anki_deleted(_lang: str, _headwords: list[str]) -> set[str]:
        return set()

    online_service = IntakeService(repo, default_lang="en", anki_dedup_checker=online_anki_deleted)
    reimport = await online_service.import_paste("record", default_lang="en")
    assert reimport.imported_count == 1
    assert reimport.skipped_duplicate_count == 0
    # History table is preserved (never wiped) for future offline fallback
    assert "record" in await repo.get_known_headwords("en")

    # Skip the newly imported proposal so active queue no longer blocks "record"
    reimported = await repo.get_proposal(reimport.proposal_ids[0])
    assert reimported is not None
    reimported.status = ProposalStatus.SKIPPED
    await repo.update_proposal(reimported)

    # 2. Anki offline -> default blocks with AnkiOfflineError
    async def offline_anki(_lang: str, _headwords: list[str]) -> set[str]:
        raise AnkiOfflineError("Anki offline")

    offline_service = IntakeService(repo, default_lang="en", anki_dedup_checker=offline_anki)
    with pytest.raises(AnkiOfflineError):
        await offline_service.import_paste("record\napple", default_lang="en")

    # 3. Anki offline + explicit allow_offline_fallback=True -> uses preserved history to block "record"
    fallback_res = await offline_service.import_paste(
        "record\napple", default_lang="en", allow_offline_fallback=True
    )
    assert fallback_res.imported_count == 1
    assert fallback_res.skipped_duplicate_count == 1
    assert fallback_res.skipped_duplicates == ["record"]
    assert "Anki 离线" in fallback_res.message


@pytest.mark.asyncio
async def test_quick_paste_and_csv_intake(tmp_path: Path) -> None:
    repo = WorkbenchRepo(tmp_path / "workbench.db")
    await repo.init_db()
    service = IntakeService(repo, default_lang="en")

    paste_text = "\n  serendipity \t happy accident \n\nephemeral\nSERENDIPITY\n"
    paste_summary = await service.import_paste(paste_text, default_lang="en")
    assert paste_summary.imported_count == 2
    assert paste_summary.skipped_duplicate_count == 1
    assert paste_summary.error_code == ErrorCode.E_INTAKE_DUP

    csv_bytes = (
        "\ufeffheadword,lang,context_hint,source_tag\n"
        "ephemeral,en,dup,book1\n"
        "ubiquitous,en,everywhere,article\n"
    ).encode("utf-8")
    csv_summary = await service.import_file_bytes(csv_bytes, filename="words.csv")
    assert csv_summary.imported_count == 1
    assert csv_summary.skipped_duplicate_count == 1

    proposals = await repo.list_proposals()
    by_hw = {p.selected_fields.headword: p for p in proposals}
    assert by_hw["serendipity"].context_hint == "happy accident"
    assert by_hw["ubiquitous"].raw_row == {"source_tag": "article"}


@pytest.mark.asyncio
async def test_quick_paste_recognizes_tabs_soft_spaces_fullwidth_and_keeps_phrases(
    tmp_path: Path,
) -> None:
    repo = WorkbenchRepo(tmp_path / "workbench.db")
    await repo.init_db()
    service = IntakeService(repo, default_lang="en")

    paste_text = "\n".join(
        [
            "record\tnoun: achievement",
            "apple    fruit in basket",
            "serendipity  happy accident",
            "ubiquitous\u3000everywhere",
            "break down",
            "take off  phrasal verb: depart",
        ]
    )
    summary = await service.import_paste(paste_text, default_lang="en")
    assert summary.imported_count == 6
    assert summary.skipped_duplicate_count == 0

    proposals = await repo.list_proposals()
    by_hw = {p.selected_fields.headword: p for p in proposals}
    assert set(by_hw.keys()) == {
        "record",
        "apple",
        "serendipity",
        "ubiquitous",
        "break down",
        "take off",
    }
    assert by_hw["record"].context_hint == "noun: achievement"
    assert by_hw["apple"].context_hint == "fruit in basket"
    assert by_hw["serendipity"].context_hint == "happy accident"
    assert by_hw["ubiquitous"].context_hint == "everywhere"
    assert by_hw["break down"].context_hint is None
    assert by_hw["take off"].context_hint == "phrasal verb: depart"
