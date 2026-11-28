from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from ankiloom.config import AppConfig
from ankiloom.dict_engine.raw_index import RawDictStore
from ankiloom.media.tts import TTSService
from ankiloom.models import ErrorCode

logger = logging.getLogger(__name__)

FfmpegDetectorFn = Callable[[], str | None]
TranscoderFn = Callable[[bytes, str], Awaitable[bytes]]
AnkiMediaFetcherFn = Callable[[str], Awaitable[bytes | None]]


def detect_ffmpeg() -> str | None:
    """Detect whether ffmpeg is installed and executable in PATH."""
    return shutil.which("ffmpeg")


def detect_audio_format(data: bytes) -> tuple[str, str]:
    """Inspect binary magic bytes to detect audio format (ext, mime_type)."""
    if len(data) >= 4 and data[:4] == b"OggS":
        if b"Speex   " in data[:128]:
            return "spx", "audio/ogg"
        return "ogg", "audio/ogg"
    if len(data) >= 3 and data[:3] == b"ID3":
        return "mp3", "audio/mpeg"
    # Raw ADTS AAC frame sync: 12-bit 0xFFF syncword + layer bits == 00 (e.g. 0xFFF0/0xFFF1/0xFFF8/0xFFF9)
    if len(data) >= 7 and data[0] == 0xFF and (data[1] & 0xF6) == 0xF0:
        return "aac", "audio/aac"
    # Raw MPEG Layer I/II/III frame sync: 11-bit syncword + non-zero layer bits (01/10/11)
    if len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0 and (data[1] & 0x06) != 0x00:
        return "mp3", "audio/mpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav", "audio/wav"
    if len(data) >= 4 and data[:4] == b"fLaC":
        return "flac", "audio/flac"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return "m4a", "audio/mp4"
    return "mp3", "audio/mpeg"


def anki_media_filename(uri: str, data: bytes, *, ext: str = "mp3") -> str:
    """Deterministic MD5-hashed media filename per Spec §3.3."""
    digest12 = hashlib.md5(data).hexdigest()[:12]
    clean_ext = ext.lstrip(".").lower() or "mp3"
    if uri.startswith("mdd://"):
        prefix = "ankiloom_mdd"
    elif uri.startswith("tts://"):
        prefix = "ankiloom_tts"
    elif uri.startswith("local://"):
        prefix = "ankiloom_loc"
    else:
        prefix = "ankiloom_med"
    return f"{prefix}_{digest12}.{clean_ext}"


async def _default_ffmpeg_transcode_to_mp3(raw_bytes: bytes, ffmpeg_bin: str) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        "pipe:0",
        "-f",
        "mp3",
        "-acodec",
        "libmp3lame",
        "-q:a",
        "4",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate(input=raw_bytes)
    if proc.returncode != 0 or not stdout:
        err_msg = stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg transcoding failed (code={proc.returncode}): {err_msg}")
    return stdout


class MediaNotFoundError(RuntimeError):
    def __init__(self, message: str, *, error_code: str = ErrorCode.E_MDD_MISS) -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True)
class MediaResolutionResult:
    data: bytes
    content_type: str
    anki_filename: str
    resolved_uri: str
    transcoded: bool = False
    fallback_used: bool = False
    error_code: str | None = None


class MediaResolver:
    """Resolves virtual URIs (mdd://, tts://, local://, anki://) into audio bytes without unpacking .mdd."""

    def __init__(
        self,
        config: AppConfig,
        tts_service: TTSService,
        *,
        ffmpeg_detector: FfmpegDetectorFn | None = None,
        transcoder: TranscoderFn | None = None,
        anki_media_fetcher: AnkiMediaFetcherFn | None = None,
    ) -> None:
        self.config = config
        self.tts_service = tts_service
        self._detect_ffmpeg = ffmpeg_detector or detect_ffmpeg
        self._transcoder = transcoder or _default_ffmpeg_transcode_to_mp3
        self._anki_media_fetcher = anki_media_fetcher
        self.transcode_cache_dir = Path(config.storage.tts_cache_dir) / "transcoded"

    def is_ffmpeg_available(self) -> bool:
        return self._detect_ffmpeg() is not None

    async def resolve(
        self,
        uri: str,
        *,
        fallback_text: str | None = None,
        lang: str = "en",
    ) -> MediaResolutionResult:
        cleaned_uri = uri.strip()
        if cleaned_uri.startswith("mdd://"):
            return await self._resolve_mdd(cleaned_uri, fallback_text=fallback_text, lang=lang)
        if cleaned_uri.startswith("tts://"):
            return await self._resolve_tts(cleaned_uri, fallback_text=fallback_text)
        if cleaned_uri.startswith("local://"):
            return await self._resolve_local(cleaned_uri)
        if cleaned_uri.startswith("anki://"):
            return await self._resolve_anki(cleaned_uri)
        raise MediaNotFoundError(f"Unsupported media URI scheme: {cleaned_uri}")

    async def _fallback_to_tts(
        self,
        reason: str,
        *,
        fallback_text: str | None,
        lang: str,
    ) -> MediaResolutionResult:
        if fallback_text and fallback_text.strip() and self.config.tts.enabled:
            tts_uri, mp3_bytes = await self.tts_service.synthesize_for_text(
                fallback_text.strip(), lang=lang
            )
            return MediaResolutionResult(
                data=mp3_bytes,
                content_type="audio/mpeg",
                anki_filename=anki_media_filename(tts_uri, mp3_bytes, ext="mp3"),
                resolved_uri=tts_uri,
                transcoded=False,
                fallback_used=True,
                error_code=ErrorCode.E_MDD_MISS,
            )
        raise MediaNotFoundError(f"{ErrorCode.E_MDD_MISS}: {reason}", error_code=ErrorCode.E_MDD_MISS)

    async def _resolve_mdd(
        self,
        uri: str,
        *,
        fallback_text: str | None,
        lang: str,
    ) -> MediaResolutionResult:
        rest = uri[len("mdd://") :]
        if "/" not in rest:
            return await self._fallback_to_tts(
                f"Malformed mdd URI: {uri}", fallback_text=fallback_text, lang=lang
            )
        dict_id, resource_path = rest.split("/", 1)
        source = self.config.dictionaries.get_source(dict_id)
        if source is None or not Path(source.raw_sqlite_path).exists():
            return await self._fallback_to_tts(
                f"Dictionary source '{dict_id}' not found for {uri}",
                fallback_text=fallback_text,
                lang=lang,
            )

        store = RawDictStore(source.raw_sqlite_path, dict_id=dict_id)
        blob = await store.get_media(resource_path)
        if blob is None:
            return await self._fallback_to_tts(
                f"MDD resource missing: {uri}", fallback_text=fallback_text, lang=lang
            )

        ext, content_type = detect_audio_format(blob)
        if ext == "spx":
            return await self._transcode_to_mp3(
                uri,
                blob,
                source_ext="spx",
                source_content_type=content_type,
                fallback_on_failure="tts",
                fallback_text=fallback_text,
                lang=lang,
            )
        if ext == "aac":
            return await self._transcode_to_mp3(
                uri,
                blob,
                source_ext="aac",
                source_content_type=content_type,
                fallback_on_failure="passthrough",
                fallback_text=fallback_text,
                lang=lang,
            )

        return MediaResolutionResult(
            data=blob,
            content_type=content_type,
            anki_filename=anki_media_filename(uri, blob, ext=ext),
            resolved_uri=uri,
        )

    async def _transcode_to_mp3(
        self,
        uri: str,
        raw_bytes: bytes,
        *,
        source_ext: str,
        source_content_type: str,
        fallback_on_failure: str,
        fallback_text: str | None,
        lang: str,
    ) -> MediaResolutionResult:
        raw_hash = hashlib.md5(raw_bytes).hexdigest()[:16]
        cached_mp3 = self.transcode_cache_dir / f"{raw_hash}.mp3"
        if cached_mp3.exists():
            mp3_bytes = cached_mp3.read_bytes()
            return MediaResolutionResult(
                data=mp3_bytes,
                content_type="audio/mpeg",
                anki_filename=anki_media_filename(uri, mp3_bytes, ext="mp3"),
                resolved_uri=uri,
                transcoded=True,
            )

        ffmpeg_bin = self._detect_ffmpeg()
        if not ffmpeg_bin:
            if fallback_on_failure == "passthrough":
                logger.warning(
                    "Raw %s audio detected for %s but ffmpeg is not installed in PATH; returning native %s",
                    source_ext,
                    uri,
                    source_content_type,
                )
                return MediaResolutionResult(
                    data=raw_bytes,
                    content_type=source_content_type,
                    anki_filename=anki_media_filename(uri, raw_bytes, ext=source_ext),
                    resolved_uri=uri,
                    transcoded=False,
                )
            logger.warning(
                "%s: %s audio detected for %s but ffmpeg is not installed in PATH",
                ErrorCode.E_MDD_MISS,
                source_ext,
                uri,
            )
            return await self._fallback_to_tts(
                f"{source_ext} audio requires ffmpeg (not found in PATH) for {uri}",
                fallback_text=fallback_text,
                lang=lang,
            )

        try:
            mp3_bytes = await self._transcoder(raw_bytes, ffmpeg_bin)
            self.transcode_cache_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = cached_mp3.with_suffix(".mp3.tmp")
            tmp_path.write_bytes(mp3_bytes)
            tmp_path.replace(cached_mp3)
        except Exception as exc:
            if fallback_on_failure == "passthrough":
                logger.warning(
                    "ffmpeg transcode failed for %s (%s): %s; returning native %s",
                    uri,
                    source_ext,
                    exc,
                    source_content_type,
                )
                return MediaResolutionResult(
                    data=raw_bytes,
                    content_type=source_content_type,
                    anki_filename=anki_media_filename(uri, raw_bytes, ext=source_ext),
                    resolved_uri=uri,
                    transcoded=False,
                )
            logger.warning("%s: ffmpeg transcode failed for %s: %s", ErrorCode.E_MDD_MISS, uri, exc)
            return await self._fallback_to_tts(
                f"ffmpeg transcoding failed for {uri}: {exc}",
                fallback_text=fallback_text,
                lang=lang,
            )

        return MediaResolutionResult(
            data=mp3_bytes,
            content_type="audio/mpeg",
            anki_filename=anki_media_filename(uri, mp3_bytes, ext="mp3"),
            resolved_uri=uri,
            transcoded=True,
        )

    async def _resolve_tts(
        self, uri: str, *, fallback_text: str | None
    ) -> MediaResolutionResult:
        mp3_bytes = await self.tts_service.resolve_uri(uri, fallback_text=fallback_text)
        if mp3_bytes is None:
            raise MediaNotFoundError(f"TTS audio unavailable for {uri}")
        return MediaResolutionResult(
            data=mp3_bytes,
            content_type="audio/mpeg",
            anki_filename=anki_media_filename(uri, mp3_bytes, ext="mp3"),
            resolved_uri=uri,
        )

    async def _resolve_local(self, uri: str) -> MediaResolutionResult:
        rel_path = uri[len("local://") :].lstrip("/")
        base_dir = Path(self.config.storage.local_media_dir).resolve()
        target = (base_dir / rel_path).resolve()
        if not target.is_relative_to(base_dir) or not target.is_file():
            raise MediaNotFoundError(f"Local media file not found: {uri}")
        data = target.read_bytes()
        ext, content_type = detect_audio_format(data)
        return MediaResolutionResult(
            data=data,
            content_type=content_type,
            anki_filename=anki_media_filename(uri, data, ext=ext),
            resolved_uri=uri,
        )

    async def _resolve_anki(self, uri: str) -> MediaResolutionResult:
        filename = uri[len("anki://") :].strip()
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            raise MediaNotFoundError(f"Invalid Anki media filename: {uri}")
        if self._anki_media_fetcher is None:
            raise MediaNotFoundError(f"Anki media fetcher unavailable for {uri}")
        try:
            data = await self._anki_media_fetcher(filename)
        except Exception as exc:
            raise MediaNotFoundError(f"Failed to retrieve Anki media '{filename}': {exc}") from exc
        if not data:
            raise MediaNotFoundError(f"Anki media file not found: {filename}")
        _, content_type = detect_audio_format(data)
        return MediaResolutionResult(
            data=data,
            content_type=content_type,
            anki_filename=filename,
            resolved_uri=uri,
        )
