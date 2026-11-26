from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from ankiloom.cli import app as cli_app
from ankiloom.dict_engine.raw_index import RawDictStore, build_raw_sqlite
from ankiloom.models import ErrorCode
from tests.conftest import FAKE_MP3_EXAMPLE, FAKE_MP3_WORD, FAKE_SPX_AUDIO
from tests.helpers.mdict_fixture import write_synthetic_mdx


@pytest.mark.asyncio
async def test_synthetic_mdx_mdd_full_pipeline(
    tmp_path: Path, synthetic_mdict_files: tuple[Path, Path]
) -> None:
    """Spec §9.1: Dynamic .mdx/.mdd -> SQLite index -> lookup -> @@@LINK= guard -> MDD BLOB stream."""
    mdx_path, _mdd_path = synthetic_mdict_files
    out_sqlite = tmp_path / "mini_dict.sqlite"

    stats = build_raw_sqlite(mdx_path, out_sqlite)
    assert stats.entry_count == 4  # record, apple, run (x2)
    assert stats.link_count == 9
    assert stats.media_count == 3

    store = RawDictStore(out_sqlite, dict_id="mini_dict")

    # 1. Normal lookup (case-insensitive)
    res_record = await store.lookup("Record")
    assert res_record.error_code is None
    assert res_record.resolved_key == "record"
    assert res_record.html is not None
    assert "/ˈrek.ɔːd/" in res_record.html
    assert "sound://record_us.mp3" in res_record.html

    # 2. Lossless multi-entry join for homographs
    res_run = await store.lookup("run")
    assert res_run.html is not None
    assert "v. 跑；经营" in res_run.html
    assert "n. 跑步；连续演出" in res_run.html

    # 3. 1-hop & 2-hop @@@LINK= redirects succeed cleanly
    res_1hop = await store.lookup("records")
    assert res_1hop.error_code is None
    assert res_1hop.resolved_key == "record"
    assert res_1hop.hops == ["records", "record"]

    res_2hop = await store.lookup("recorded")
    assert res_2hop.error_code is None
    assert res_2hop.resolved_key == "record"
    assert res_2hop.hops == ["recorded", "records", "record"]

    # 4. >3-hop chain terminates with E-MDX-LINK
    res_deep = await store.lookup("hop1", max_hops=3)
    assert res_deep.html is None
    assert res_deep.error_code == ErrorCode.E_MDX_LINK

    # 5. Cycle detection terminates immediately with E-MDX-LINK
    res_cycle = await store.lookup("loop_a")
    assert res_cycle.html is None
    assert res_cycle.error_code == ErrorCode.E_MDX_LINK
    assert res_cycle.hops == ["loop_a", "loop_b", "loop_a"]

    # 6. Dead link returns E-MDX-LINK + stem fallback suggestions ("run")
    res_dead = await store.lookup("running")
    assert res_dead.html is None
    assert res_dead.error_code == ErrorCode.E_MDX_LINK
    assert "run" in res_dead.suggestions

    # 7. Binary MDD media retrieval (normalized slash & case-insensitive)
    assert await store.get_media("record_us.mp3") == FAKE_MP3_WORD
    assert await store.get_media("\\RECORD_US.MP3") == FAKE_MP3_WORD
    assert await store.get_media("/ex_record_1.mp3") == FAKE_MP3_EXAMPLE
    assert await store.get_media("legacy_spx.spx") == FAKE_SPX_AUDIO
    assert await store.get_media("missing.mp3") is None


def test_encrypted_v2_key_index_ripemd128(tmp_path: Path) -> None:
    """Ensure Ripemd128-encrypted commercial MDict v2.0 headers decrypt cleanly."""
    mdx_path = tmp_path / "encrypted.mdx"
    write_synthetic_mdx(
        mdx_path,
        [("hello", "<div>world</div>"), ("hi", "@@@LINK=hello")],
        title="Encrypted V2 Dict",
        encrypt_key_info=True,
    )
    out_sqlite = tmp_path / "encrypted.sqlite"
    stats = build_raw_sqlite(mdx_path, out_sqlite)
    assert stats.entry_count == 1
    assert stats.link_count == 1

    store = RawDictStore(out_sqlite, dict_id="enc")
    res = store.lookup_sync("hi")
    assert res.resolved_key == "hello"
    assert res.html == "<div>world</div>"


def test_cli_index_and_dump_raw(
    tmp_path: Path, synthetic_mdict_files: tuple[Path, Path]
) -> None:
    mdx_path, _ = synthetic_mdict_files
    out_sqlite = tmp_path / "cli_dict.sqlite"
    dump_file = tmp_path / "record_raw.html"

    runner = CliRunner()
    idx_res = runner.invoke(cli_app, ["index", str(mdx_path), "--out", str(out_sqlite)])
    assert idx_res.exit_code == 0, idx_res.output
    assert "entries=4" in idx_res.output

    dump_res = runner.invoke(
        cli_app, ["dump-raw", str(out_sqlite), "records", "--out", str(dump_file)]
    )
    assert dump_res.exit_code == 0, dump_res.output
    assert dump_file.exists()
    assert "/ˈrek.ɔːd/" in dump_file.read_text(encoding="utf-8")
