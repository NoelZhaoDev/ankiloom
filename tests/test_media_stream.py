from __future__ import annotations

from pathlib import Path

import pytest

from ankiloom.config import (
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    LanguageDictionariesConfig,
    StorageConfig,
)
from ankiloom.dict_engine.raw_index import build_raw_sqlite
from ankiloom.media.resolver import (
    MediaNotFoundError,
    MediaResolver,
    anki_media_filename,
    detect_audio_format,
)
from ankiloom.media.tts import TTSService
from tests.conftest import FAKE_MP3_WORD, FAKE_SPX_AUDIO
from tests.helpers.mdict_fixture import write_synthetic_mdd, write_synthetic_mdx

FAKE_TTS_MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x44" + b"\x77" * 48
FAKE_TRANSCODED_MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x55" + b"\x88" * 48
FAKE_ADTS_AAC_MPEG2 = b"\xff\xf9\x5c\x60\x02\xe0\x00" + b"\x33" * 48
FAKE_ADTS_AAC_MPEG4 = b"\xff\xf1\x50\x80\x02\x1f\xfc" + b"\x44" * 48
FAKE_RAW_MP3_MPEG1 = b"\xff\xfb\x90\x00" + b"\x55" * 48
FAKE_RAW_MP3_MPEG2 = b"\xff\xf3\x40\xc4" + b"\x66" * 48


async def _mock_tts_synthesizer(text: str, voice: str, out_path: Path) -> None:
    out_path.write_bytes(FAKE_TTS_MP3)


def test_magic_byte_detection_and_deterministic_filenames() -> None:
    assert detect_audio_format(FAKE_MP3_WORD) == ("mp3", "audio/mpeg")
    assert detect_audio_format(FAKE_RAW_MP3_MPEG1) == ("mp3", "audio/mpeg")
    assert detect_audio_format(FAKE_RAW_MP3_MPEG2) == ("mp3", "audio/mpeg")
    assert detect_audio_format(FAKE_ADTS_AAC_MPEG2) == ("aac", "audio/aac")
    assert detect_audio_format(FAKE_ADTS_AAC_MPEG4) == ("aac", "audio/aac")
    assert detect_audio_format(FAKE_SPX_AUDIO) == ("spx", "audio/ogg")
    assert detect_audio_format(b"RIFF\x00\x00\x00\x00WAVEfmt ") == ("wav", "audio/wav")

    mdd_name = anki_media_filename("mdd://mini/record.mp3", FAKE_MP3_WORD)
    tts_name = anki_media_filename("tts://edge_tts/en/abc", FAKE_TTS_MP3)
    loc_name = anki_media_filename("local://clip.mp3", FAKE_MP3_WORD)

    assert mdd_name.startswith("ankiloom_mdd_") and mdd_name.endswith(".mp3")
    assert tts_name.startswith("ankiloom_tts_") and tts_name.endswith(".mp3")
    assert loc_name.startswith("ankiloom_loc_") and loc_name.endswith(".mp3")
    assert len(mdd_name) == len("ankiloom_mdd_") + 12 + len(".mp3")


@pytest.mark.asyncio
async def test_mdd_stream_spx_transcode_with_ffmpeg_and_caching(
    tmp_path: Path, synthetic_mdict_files: tuple[Path, Path]
) -> None:
    mdx_path, _ = synthetic_mdict_files
    sqlite_path = tmp_path / "mini.sqlite"
    build_raw_sqlite(mdx_path, sqlite_path)

    cfg = AppConfig(
        storage=StorageConfig(
            tts_cache_dir=str(tmp_path / "tts_cache"),
            local_media_dir=str(tmp_path / "local_media"),
        ),
        dictionaries=DictionariesConfig(
            {
                "en": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="mini", tier="L2_CSS", raw_sqlite_path=str(sqlite_path)
                        )
                    ]
                )
            }
        ),
    )
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir, synthesizer=_mock_tts_synthesizer)

    transcode_calls = 0

    async def fake_transcoder(raw_spx: bytes, ffmpeg_bin: str) -> bytes:
        nonlocal transcode_calls
        transcode_calls += 1
        assert ffmpeg_bin == "/usr/local/bin/ffmpeg"
        assert raw_spx == FAKE_SPX_AUDIO
        return FAKE_TRANSCODED_MP3

    resolver = MediaResolver(
        cfg,
        tts,
        ffmpeg_detector=lambda: "/usr/local/bin/ffmpeg",
        transcoder=fake_transcoder,
    )
    assert resolver.is_ffmpeg_available() is True

    # 1. Direct MP3 from MDD BLOB
    mp3_res = await resolver.resolve("mdd://mini/record_us.mp3")
    assert mp3_res.data == FAKE_MP3_WORD
    assert mp3_res.content_type == "audio/mpeg"
    assert mp3_res.transcoded is False

    # 2. Speex .spx triggers ffmpeg transcoding once and caches result
    spx_res1 = await resolver.resolve("mdd://mini/legacy_spx.spx")
    assert spx_res1.data == FAKE_TRANSCODED_MP3
    assert spx_res1.transcoded is True
    assert transcode_calls == 1

    spx_res2 = await resolver.resolve("mdd://mini/legacy_spx.spx")
    assert spx_res2.data == FAKE_TRANSCODED_MP3
    assert transcode_calls == 1  # served from cache!


@pytest.mark.asyncio
async def test_spx_and_missing_mdd_graceful_fallback_without_ffmpeg(
    tmp_path: Path, synthetic_mdict_files: tuple[Path, Path]
) -> None:
    mdx_path, _ = synthetic_mdict_files
    sqlite_path = tmp_path / "mini.sqlite"
    build_raw_sqlite(mdx_path, sqlite_path)

    local_dir = tmp_path / "local_media"
    local_dir.mkdir()
    (local_dir / "custom.mp3").write_bytes(FAKE_MP3_WORD)

    cfg = AppConfig(
        storage=StorageConfig(
            tts_cache_dir=str(tmp_path / "tts_cache"),
            local_media_dir=str(local_dir),
        ),
        dictionaries=DictionariesConfig(
            {
                "en": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="mini", tier="L2_CSS", raw_sqlite_path=str(sqlite_path)
                        )
                    ]
                )
            }
        ),
    )
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir, synthesizer=_mock_tts_synthesizer)
    resolver = MediaResolver(cfg, tts, ffmpeg_detector=lambda: None)
    assert resolver.is_ffmpeg_available() is False

    # Missing ffmpeg for .spx falls back to TTS cleanly when fallback_text provided
    res_spx = await resolver.resolve("mdd://mini/legacy_spx.spx", fallback_text="record", lang="en")
    assert res_spx.fallback_used is True
    assert res_spx.error_code == "E-MDD-MISS"
    assert res_spx.data == FAKE_TTS_MP3

    # Missing MDD resource without fallback text raises E-MDD-MISS cleanly
    with pytest.raises(MediaNotFoundError) as exc_info:
        await resolver.resolve("mdd://mini/does_not_exist.mp3")
    assert exc_info.value.error_code == "E-MDD-MISS"

    # Local media works & blocks path traversal
    loc_res = await resolver.resolve("local://custom.mp3")
    assert loc_res.data == FAKE_MP3_WORD
    with pytest.raises(MediaNotFoundError):
        await resolver.resolve("local://../../etc/passwd")


@pytest.mark.asyncio
async def test_adts_aac_transcode_with_ffmpeg_and_passthrough_without(tmp_path: Path) -> None:
    mdx_path = tmp_path / "ja_dict.mdx"
    mdd_path = tmp_path / "ja_dict.mdd"
    write_synthetic_mdx(mdx_path, [("食べる", '<a href="sound://s00029862.aac">play</a>')])
    write_synthetic_mdd(mdd_path, [("\\s00029862.aac", FAKE_ADTS_AAC_MPEG2)])
    sqlite_path = tmp_path / "ja_dict.sqlite"
    build_raw_sqlite(mdx_path, sqlite_path)

    cfg = AppConfig(
        storage=StorageConfig(
            tts_cache_dir=str(tmp_path / "tts_cache"),
            local_media_dir=str(tmp_path / "local_media"),
        ),
        dictionaries=DictionariesConfig(
            {
                "ja": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="djs", tier="L2_CSS", raw_sqlite_path=str(sqlite_path)
                        )
                    ]
                )
            }
        ),
    )
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir, synthesizer=_mock_tts_synthesizer)

    # 1. Without ffmpeg: pass through native raw ADTS AAC with audio/aac & .aac (no false .mp3 label)
    resolver_no_ffmpeg = MediaResolver(cfg, tts, ffmpeg_detector=lambda: None)
    aac_native = await resolver_no_ffmpeg.resolve(
        "mdd://djs/s00029862.aac", fallback_text="食べる", lang="ja"
    )
    assert aac_native.data == FAKE_ADTS_AAC_MPEG2
    assert aac_native.content_type == "audio/aac"
    assert aac_native.anki_filename.endswith(".aac")
    assert aac_native.transcoded is False
    assert aac_native.fallback_used is False

    # 2. When ffmpeg fails at runtime: also safely pass through native audio/aac
    async def failing_transcoder(raw_bytes: bytes, ffmpeg_bin: str) -> bytes:
        raise RuntimeError("boom")

    resolver_fail = MediaResolver(
        cfg,
        tts,
        ffmpeg_detector=lambda: "/usr/local/bin/ffmpeg",
        transcoder=failing_transcoder,
    )
    aac_fail_fallback = await resolver_fail.resolve(
        "mdd://djs/s00029862.aac", fallback_text="食べる", lang="ja"
    )
    assert aac_fail_fallback.data == FAKE_ADTS_AAC_MPEG2
    assert aac_fail_fallback.content_type == "audio/aac"
    assert aac_fail_fallback.anki_filename.endswith(".aac")
    assert aac_fail_fallback.transcoded is False

    # 3. With ffmpeg available: transcode once to universal .mp3 and serve subsequent hits from cache
    transcode_calls = 0

    async def fake_aac_transcoder(raw_aac: bytes, ffmpeg_bin: str) -> bytes:
        nonlocal transcode_calls
        transcode_calls += 1
        assert raw_aac == FAKE_ADTS_AAC_MPEG2
        assert ffmpeg_bin == "/usr/local/bin/ffmpeg"
        return FAKE_TRANSCODED_MP3

    resolver_ffmpeg = MediaResolver(
        cfg,
        tts,
        ffmpeg_detector=lambda: "/usr/local/bin/ffmpeg",
        transcoder=fake_aac_transcoder,
    )
    aac_mp3_1 = await resolver_ffmpeg.resolve("mdd://djs/s00029862.aac")
    assert aac_mp3_1.data == FAKE_TRANSCODED_MP3
    assert aac_mp3_1.content_type == "audio/mpeg"
    assert aac_mp3_1.anki_filename.endswith(".mp3")
    assert aac_mp3_1.transcoded is True
    assert transcode_calls == 1

    aac_mp3_2 = await resolver_ffmpeg.resolve("mdd://djs/s00029862.aac")
    assert aac_mp3_2.data == FAKE_TRANSCODED_MP3
    assert aac_mp3_2.transcoded is True
    assert transcode_calls == 1


@pytest.mark.asyncio
async def test_anki_uri_media_resolution_and_validation(tmp_path: Path) -> None:
    cfg = AppConfig(
        storage=StorageConfig(
            tts_cache_dir=str(tmp_path / "tts_cache"),
            local_media_dir=str(tmp_path / "local_media"),
        )
    )
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir, synthesizer=_mock_tts_synthesizer)
    stored = {"orig_audio.mp3": FAKE_MP3_WORD}

    async def fake_anki_fetcher(filename: str) -> bytes | None:
        return stored.get(filename)

    resolver = MediaResolver(cfg, tts, anki_media_fetcher=fake_anki_fetcher)

    res = await resolver.resolve("anki://orig_audio.mp3", fallback_text="record", lang="en")
    assert res.data == FAKE_MP3_WORD
    assert res.content_type == "audio/mpeg"
    assert res.anki_filename == "orig_audio.mp3"
    assert res.fallback_used is False

    with pytest.raises(MediaNotFoundError):
        await resolver.resolve("anki://missing.mp3", fallback_text="record", lang="en")

    with pytest.raises(MediaNotFoundError):
        await resolver.resolve("anki://../escape.mp3")
