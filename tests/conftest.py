from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import Workbook

from tests.helpers.mdict_fixture import write_synthetic_mdd, write_synthetic_mdx

# Minimal synthetic binary headers for testing (no copyrighted audio assets)
FAKE_MP3_WORD = b"ID3\x03\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x00" + b"\x00" * 64
FAKE_MP3_EXAMPLE = b"ID3\x03\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x64" + b"\x11" * 64
FAKE_SPX_AUDIO = b"OggS\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x01\x08Speex   " + b"\x22" * 32

RECORD_HTML = """
<div class="entry">
  <span class="PronCodes"><span class="PRON">/ˈrek.ɔːd/</span></span>
  <a class="speaker" href="sound://record_us.mp3">US</a>
  <div class="Sense">
    <span class="DEF">n. 纪录；唱片</span>
    <div class="EXAMPLE">
      <span class="ex-text">She broke the world record in 2024.</span>
      <span class="ex-trans">她在 2024 年打破了世界纪录。</span>
      <a class="speaker exafile" href="sound://ex_record_1.mp3">Play</a>
    </div>
    <div class="EXAMPLE">
      <span class="ex-text">Keep a record of all expenses.</span>
      <span class="ex-trans">记录所有开支。</span>
    </div>
  </div>
</div>
""".strip()


@pytest.fixture
def synthetic_mdict_files(tmp_path: Path) -> tuple[Path, Path]:
    """Dynamically synthesize a copyright-free .mdx and .mdd pair in tmp_path."""
    mdx_path = tmp_path / "mini_dict.mdx"
    mdd_path = tmp_path / "mini_dict.mdd"

    entries = [
        ("record", RECORD_HTML),
        ("apple", '<div class="Sense"><span class="DEF">n. 苹果</span></div>'),
        ("run", '<div class="Sense"><span class="DEF">v. 跑；经营</span></div>'),
        ("run", '<div class="Sense"><span class="DEF">n. 跑步；连续演出</span></div>'),
        # 1-hop valid redirect
        ("records", "@@@LINK=record"),
        # 2-hop valid redirect (recorded -> records -> record)
        ("recorded", "@@@LINK=records"),
        # >3-hop chain (hop1 -> hop2 -> hop3 -> hop4 -> record) => triggers E-MDX-LINK
        ("hop1", "@@@LINK=hop2"),
        ("hop2", "@@@LINK=hop3"),
        ("hop3", "@@@LINK=hop4"),
        ("hop4", "@@@LINK=record"),
        # 2-node cycle => triggers E-MDX-LINK without infinite loop
        ("loop_a", "@@@LINK=loop_b"),
        ("loop_b", "@@@LINK=loop_a"),
        # Dead link with stem fallback suggestion ("run")
        ("running", "@@@LINK=missing_run_target"),
    ]
    resources = [
        ("\\record_us.mp3", FAKE_MP3_WORD),
        ("\\ex_record_1.mp3", FAKE_MP3_EXAMPLE),
        ("\\legacy_spx.spx", FAKE_SPX_AUDIO),
    ]

    write_synthetic_mdx(mdx_path, entries, title="Mini Synthetic Dict", max_block_entries=3)
    write_synthetic_mdd(mdd_path, resources, title="Mini Synthetic MDD", max_block_entries=2)
    return mdx_path, mdd_path


@pytest.fixture
def synthetic_xlsx_file(tmp_path: Path) -> Path:
    """Dynamically synthesize a minimal 3-column + custom-column .xlsx workbook."""
    xlsx_path = tmp_path / "inbox.xlsx"
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Inbox"
    ws.append(["headword", "lang", "context_hint", "pos", "level", "notes"])
    ws.append(["  record  ", "en", "noun: achievement", "noun", "B2", "my personal note"])
    ws.append(["apple", "", "fruit", "noun", "A1", ""])
    ws.append(["", "en", "empty row should be skipped", "", "", ""])
    ws.append(["食べる", "ja", "verb", "v", "N5", "JLPT core"])
    wb.save(xlsx_path)
    wb.close()
    return xlsx_path
