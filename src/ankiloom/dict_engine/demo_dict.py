from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ankiloom.dict_engine.tier_l1 import import_jsonl_to_sqlite


@dataclass(frozen=True)
class DemoDictSpec:
    id: str
    lang: str
    label: str
    sqlite_path: Path
    entry_count: int
    alias_count: int
    sample_words: tuple[str, ...]


_DEMO_CATALOG: tuple[tuple[str, str, str, str], ...] = (
    ("demo_en", "en", "AnkiLoom 示例词典 (EN)", "demo_en.jsonl"),
    ("demo_ja", "ja", "AnkiLoom 示例词典 (JA)", "demo_ja.jsonl"),
)


def resolve_demo_assets_dir() -> Path:
    """Locate the repository `assets/demo` directory across source, test, and Docker layouts."""
    candidates = [
        Path(__file__).resolve().parents[3] / "assets" / "demo",
        Path.cwd() / "assets" / "demo",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    searched = ", ".join(str(c) for c in candidates)
    raise FileNotFoundError(f"Built-in demo assets directory not found (searched: {searched})")


def _read_sample_headwords(jsonl_path: Path) -> tuple[str, ...]:
    words: list[str] = []
    with jsonl_path.open("r", encoding="utf-8-sig") as fh:
        for line in fh:
            stripped = line.strip()
            if not stripped:
                continue
            obj = json.loads(stripped)
            hw = str(obj.get("headword") or "").strip()
            if hw:
                words.append(hw)
    return tuple(words)


def build_demo_dictionaries(dicts_out_dir: Path) -> list[DemoDictSpec]:
    """Build built-in copyright-free EN & JA Standard JSONL demo dictionaries for onboarding."""
    assets_dir = resolve_demo_assets_dir()
    dicts_out_dir.mkdir(parents=True, exist_ok=True)

    specs: list[DemoDictSpec] = []
    for dict_id, lang, label, filename in _DEMO_CATALOG:
        jsonl_path = assets_dir / filename
        if not jsonl_path.is_file():
            raise FileNotFoundError(f"Missing built-in demo JSONL file: {jsonl_path}")

        out_sqlite = dicts_out_dir / f"{dict_id}.sqlite"
        report = import_jsonl_to_sqlite(jsonl_path, out_sqlite, dict_title=label, overwrite=True)
        if report.entry_count == 0:
            raise RuntimeError(f"Built-in demo dictionary '{jsonl_path}' produced zero entries")

        specs.append(
            DemoDictSpec(
                id=dict_id,
                lang=lang,
                label=label,
                sqlite_path=out_sqlite,
                entry_count=report.entry_count,
                alias_count=report.alias_count,
                sample_words=_read_sample_headwords(jsonl_path),
            )
        )
    return specs
