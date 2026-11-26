from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

import edge_tts

from ankiloom.config import TTSConfig

TTSSynthesizerFn = Callable[[str, str, Path], Awaitable[None]]

_SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _safe_segment(val: str) -> str:
    return _SAFE_SEGMENT_RE.sub("_", val.strip()) or "default"


async def _default_edge_tts_synthesize(text: str, voice: str, out_path: Path) -> None:
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(str(out_path))


class TTSService:
    """Default edge-tts synthesis service with deterministic disk caching."""

    def __init__(
        self,
        config: TTSConfig,
        cache_dir: str | Path,
        *,
        synthesizer: TTSSynthesizerFn | None = None,
    ) -> None:
        self.config = config
        self.cache_dir = Path(cache_dir)
        self._synthesizer = synthesizer or _default_edge_tts_synthesize

    def resolve_voice(self, lang: str, voice: str | None = None) -> str:
        if voice and voice.strip():
            return voice.strip()
        norm = lang.strip().lower()
        return self.config.voices.get(norm, self.config.voices.get("en", "en-GB-SoniaNeural"))

    def compute_text_hash(self, text: str, voice: str) -> str:
        engine = self.config.default_engine
        digest = hashlib.md5(f"{engine}:{voice}:{text.strip()}".encode()).hexdigest()
        return digest[:16]

    def build_tts_uri(self, text: str, lang: str = "en", voice: str | None = None) -> str:
        resolved_voice = self.resolve_voice(lang, voice)
        text_hash = self.compute_text_hash(text, resolved_voice)
        self._save_text_sidecar(resolved_voice, text_hash, text.strip())
        return f"tts://{self.config.default_engine}/{resolved_voice}/{text_hash}"

    def _mp3_path(self, voice: str, text_hash: str) -> Path:
        return self.cache_dir / f"{_safe_segment(voice)}_{_safe_segment(text_hash)}.mp3"

    def _sidecar_path(self, voice: str, text_hash: str) -> Path:
        return self.cache_dir / f"{_safe_segment(voice)}_{_safe_segment(text_hash)}.txt"

    def _save_text_sidecar(self, voice: str, text_hash: str, text: str) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        sidecar = self._sidecar_path(voice, text_hash)
        if not sidecar.exists():
            sidecar.write_text(text, encoding="utf-8")

    async def synthesize_for_text(
        self, text: str, lang: str = "en", voice: str | None = None
    ) -> tuple[str, bytes]:
        if not self.config.enabled:
            raise RuntimeError("TTS synthesis is disabled in configuration")
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("Cannot synthesize TTS for empty text")

        resolved_voice = self.resolve_voice(lang, voice)
        text_hash = self.compute_text_hash(cleaned, resolved_voice)
        uri = f"tts://{self.config.default_engine}/{resolved_voice}/{text_hash}"

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._save_text_sidecar(resolved_voice, text_hash, cleaned)
        mp3_path = self._mp3_path(resolved_voice, text_hash)
        if not mp3_path.exists():
            tmp_path = mp3_path.with_suffix(".mp3.tmp")
            await self._synthesizer(cleaned, resolved_voice, tmp_path)
            tmp_path.replace(mp3_path)

        return uri, mp3_path.read_bytes()

    async def resolve_uri(self, uri: str, *, fallback_text: str | None = None) -> bytes | None:
        """Resolve tts://{engine}/{voice}/{text_hash} from cache or synthesize on-demand."""
        if not uri.startswith("tts://"):
            return None
        rest = uri[len("tts://") :]
        parts = rest.split("/", 2)
        if len(parts) != 3:
            return None
        _engine, voice, text_hash = parts
        mp3_path = self._mp3_path(voice, text_hash)
        if mp3_path.exists():
            return mp3_path.read_bytes()

        text_to_speak = (fallback_text or "").strip()
        if not text_to_speak:
            sidecar = self._sidecar_path(voice, text_hash)
            if sidecar.exists():
                text_to_speak = sidecar.read_text(encoding="utf-8").strip()

        if not text_to_speak or not self.config.enabled:
            return None

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = mp3_path.with_suffix(".mp3.tmp")
        await self._synthesizer(text_to_speak, voice, tmp_path)
        tmp_path.replace(mp3_path)
        return mp3_path.read_bytes()
