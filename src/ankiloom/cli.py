from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

import typer
from bs4 import BeautifulSoup

from ankiloom.db.connection import open_sqlite_sync
from ankiloom.dict_engine.html_compact import (
    build_ai_brief_prompt,
    collect_compact_samples,
    compact_raw_html,
)
from ankiloom.dict_engine.mdict_reader import MDDReader, MDXReader
from ankiloom.dict_engine.raw_index import (
    RawDictStore,
    build_raw_sqlite,
    discover_sibling_mdds,
)
from ankiloom.dict_engine.tier_l1 import L1JsonParser, build_l1_json_sqlite
from ankiloom.dict_engine.tier_l2 import L2CssParser
from ankiloom.dict_engine.tier_l3 import extract_audio_whitelist, strip_html_to_clean_text
from ankiloom.media.resolver import detect_ffmpeg

app = typer.Typer(
    name="ankiloom",
    help="AnkiLoom local card-making workbench CLI",
    no_args_is_help=True,
)

_AUDIO_EXTS = frozenset({".mp3", ".spx", ".aac", ".ogg", ".wav", ".m4a", ".flac"})
_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp"})


def _create_anki_client(anki_cfg: Any):
    from ankiloom.anki.client import AnkiConnectClient

    return AnkiConnectClient(anki_cfg)


def _format_size_mb(size_bytes: int) -> str:
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def _compute_l2_selector_hits(raw_html: str, selectors: dict[str, str]) -> dict[str, int]:
    """Count selector matches within the same hierarchical scopes used by L2CssParser."""
    soup = BeautifulSoup(raw_html, "lxml")
    hits: dict[str, int] = {}

    entry_head_sel = selectors.get("entry_head")
    if entry_head_sel:
        head_scopes = soup.select(entry_head_sel)
        hits["entry_head"] = len(head_scopes)
    else:
        head_scopes = [soup]

    for key in ("ipa", "word_audio"):
        sel = selectors.get(key)
        if sel:
            hits[key] = sum(len(scope.select(sel)) for scope in head_scopes)

    sense_sel = selectors.get("sense_block")
    if sense_sel:
        sense_scopes = soup.select(sense_sel)
        hits["sense_block"] = len(sense_scopes)
    else:
        sense_scopes = [soup]

    for key in ("definition", "definition_translation"):
        sel = selectors.get(key)
        if sel:
            hits[key] = sum(len(scope.select(sel)) for scope in sense_scopes)

    pos_sel = selectors.get("pos")
    if pos_sel:
        scoped_pos_hits = sum(len(scope.select(pos_sel)) for scope in sense_scopes)
        hits["pos"] = scoped_pos_hits if scoped_pos_hits > 0 else len(soup.select(pos_sel))

    ex_block_sel = selectors.get("example_block")
    ex_scopes: list[Any] = []
    if ex_block_sel:
        for scope in sense_scopes:
            ex_scopes.extend(scope.select(ex_block_sel))
        hits["example_block"] = len(ex_scopes)

    for key in ("example_text", "example_translation", "example_audio"):
        sel = selectors.get(key)
        if sel:
            target_scopes = ex_scopes if ex_block_sel else sense_scopes
            hits[key] = sum(len(scope.select(sel)) for scope in target_scopes)

    return hits


def _check_mdd_exists(store: RawDictStore, dict_id: str, uri: str | None) -> bool | None:
    if not uri or not uri.startswith("mdd://"):
        return None
    rest = uri[len("mdd://") :]
    if "/" not in rest:
        return False
    uri_dict_id, rel_path = rest.split("/", 1)
    if uri_dict_id != dict_id:
        return None
    return store.get_media_sync(rel_path) is not None


@app.command("index")
def index_dict(
    source_path: Annotated[
        Path,
        typer.Argument(help="Path to source .mdx dictionary or L1 .jsonl/.ndjson file"),
    ],
    out: Annotated[Path, typer.Option("--out", "-o", help="Output SQLite Raw index path")],
    mdd: Annotated[
        list[Path] | None,
        typer.Option("--mdd", help="Optional explicit .mdd files (auto-discovered if omitted)"),
    ] = None,
    no_mdd: Annotated[
        bool,
        typer.Option("--no-mdd", help="Skip indexing sibling .mdd media files (fast text-only index)"),
    ] = False,
) -> None:
    """Build a lossless Raw Layer SQLite index from .mdx/.mdd or L1 .jsonl files."""
    if source_path.suffix.lower() in {".jsonl", ".ndjson"}:
        count = build_l1_json_sqlite(source_path, out, dict_title=source_path.stem)
        typer.echo(f"Indexed L1 JSONL '{source_path.name}' -> {out} (entries={count})")
        return

    stats = build_raw_sqlite(
        source_path,
        out,
        mdd_paths=mdd,
        include_mdd=not no_mdd,
        on_progress=typer.echo,
    )
    typer.echo(
        f"Indexed '{stats.dict_title}' -> {stats.sqlite_path} "
        f"(entries={stats.entry_count}, links={stats.link_count}, "
        f"media={stats.media_count}, elapsed={stats.elapsed_sec:.2f}s)"
    )


@app.command("inspect-dict")
def inspect_dict(
    path: Annotated[
        Path,
        typer.Argument(help="Path to .mdx, .mdd, .jsonl, or Raw Layer .sqlite dictionary file"),
    ],
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON output (recommended for AI agents)"),
    ] = False,
) -> None:
    """Pre-check dictionary compatibility, compression, MDD volume contents, and ffmpeg needs."""
    if not path.is_file():
        typer.secho(f"File not found: {path}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    suffix = path.suffix.lower()
    ffmpeg_ok = detect_ffmpeg() is not None
    recommendations: list[str] = []

    if suffix in {".sqlite", ".sqlite3", ".db"}:
        with open_sqlite_sync(path, read_only=True) as conn:
            meta_rows = conn.execute("SELECT key, value FROM meta").fetchall()
            meta = {str(r["key"]): str(r["value"]) for r in meta_rows}
            entry_count = int(conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
            link_count = int(conn.execute("SELECT COUNT(*) FROM links").fetchone()[0])
            media_count = int(conn.execute("SELECT COUNT(*) FROM media").fetchone()[0])
            sample_keys = [
                str(r["key"])
                for r in conn.execute("SELECT key FROM entries ORDER BY id ASC LIMIT 8").fetchall()
            ]
            ext_counts: dict[str, int] = {}
            for row in conn.execute("SELECT path_lower FROM media"):
                ext = Path(str(row["path_lower"])).suffix or "(none)"
                ext_counts[ext] = ext_counts.get(ext, 0) + 1
            sorted_exts = dict(sorted(ext_counts.items(), key=lambda kv: (-kv[1], kv[0])))

        if (".spx" in sorted_exts or ".aac" in sorted_exts) and not ffmpeg_ok:
            recommendations.append(
                "Detected .spx/.aac audio in media table while ffmpeg is not in PATH; "
                "install ffmpeg for MP3 transcoding (.spx falls back to TTS without ffmpeg)."
            )
        payload: dict[str, Any] = {
            "kind": "raw_sqlite",
            "path": str(path),
            "size_bytes": path.stat().st_size,
            "supported": True,
            "ffmpeg_available": ffmpeg_ok,
            "meta": meta,
            "entry_count": entry_count,
            "link_count": link_count,
            "media_count": media_count,
            "media_extensions": sorted_exts,
            "sample_headwords": sample_keys,
            "recommendations": recommendations,
        }
        if json_output:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
            return

        typer.echo(f"Raw SQLite: {path} ({_format_size_mb(payload['size_bytes'])})")
        typer.echo(
            f"  Title: {meta.get('dict_title', path.stem)} | Format: {meta.get('format', 'MDict')}"
        )
        typer.echo(f"  Entries: {entry_count} | Links: {link_count} | Media: {media_count}")
        if sorted_exts:
            top_exts = ", ".join(f"{k}:{v}" for k, v in list(sorted_exts.items())[:8])
            typer.echo(f"  Media extensions: {top_exts}")
        if sample_keys:
            typer.echo(f"  Sample headwords: {', '.join(sample_keys)}")
        for rec in recommendations:
            typer.secho(f"  Tip: {rec}", fg=typer.colors.YELLOW)
        return

    if suffix in {".jsonl", ".ndjson"}:
        total_lines = 0
        valid_samples = 0
        sample_keys_json: list[str] = []
        detected_keys: set[str] = set()
        error_note = ""
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if not stripped:
                    continue
                total_lines += 1
                if valid_samples < 20:
                    try:
                        obj = json.loads(stripped)
                    except json.JSONDecodeError as exc:
                        error_note = f"Line {total_lines} invalid JSON: {exc}"
                        break
                    if isinstance(obj, dict):
                        valid_samples += 1
                        detected_keys.update(obj.keys())
                        hw = str(
                            obj.get("word") or obj.get("headword") or obj.get("term") or ""
                        ).strip()
                        if hw and len(sample_keys_json) < 8:
                            sample_keys_json.append(hw)
        has_headword = bool({"word", "headword", "term"} & detected_keys)
        supported = (not error_note) and valid_samples > 0 and has_headword
        note = error_note or (
            "Compatible with L1_JSON"
            if supported
            else "Missing recognized headword key (word/headword/term)"
        )
        payload = {
            "kind": "l1_jsonl",
            "path": str(path),
            "size_bytes": path.stat().st_size,
            "supported": supported,
            "recommended_tier": "L1_JSON" if supported else None,
            "line_count": total_lines,
            "detected_keys": sorted(detected_keys),
            "sample_headwords": sample_keys_json,
            "note": note,
        }
        if json_output:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
            return
        typer.echo(f"L1 JSONL: {path} ({_format_size_mb(payload['size_bytes'])})")
        typer.echo(f"  Supported: {'YES' if supported else 'NO'} ({note})")
        typer.echo(f"  Records: {total_lines} | Keys: {', '.join(sorted(detected_keys)[:12])}")
        if sample_keys_json:
            typer.echo(f"  Sample headwords: {', '.join(sample_keys_json)}")
        return

    if suffix == ".mdd":
        probe = MDDReader(path).probe()
        payload = {
            "kind": "mdd",
            "ffmpeg_available": ffmpeg_ok,
            "mdd": asdict(probe),
        }
        if json_output:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
            return
        typer.echo(f"MDD Volume: {path} ({_format_size_mb(probe.size_bytes)})")
        typer.echo(
            f"  Version: {probe.version} | Compression: {probe.compression} | "
            f"Supported: {'YES' if probe.supported else 'NO'} ({probe.note})"
        )
        typer.echo(f"  Resources: {probe.num_entries}")
        if probe.extension_counts:
            top = ", ".join(f"{k}:{v}" for k, v in list(probe.extension_counts.items())[:8])
            typer.echo(f"  Extensions: {top}")
        return

    # Default: .mdx + auto-discovered sibling .mdd volumes
    mdx_probe = MDXReader(path).probe()
    sibling_mdds = discover_sibling_mdds(path)
    mdd_probes = [MDDReader(m).probe() for m in sibling_mdds]

    audio_vols: list[str] = []
    non_audio_large_vols: list[str] = []
    needs_ffmpeg_exts: set[str] = set()

    for mp in mdd_probes:
        has_audio = any(ext in _AUDIO_EXTS for ext in mp.extension_counts)
        image_count = sum(cnt for ext, cnt in mp.extension_counts.items() if ext in _IMAGE_EXTS)
        if ".spx" in mp.extension_counts:
            needs_ffmpeg_exts.add(".spx")
        if ".aac" in mp.extension_counts:
            needs_ffmpeg_exts.add(".aac")
        if has_audio:
            audio_vols.append(mp.path)
        elif image_count >= 50 or mp.size_bytes >= 20 * 1024 * 1024:
            non_audio_large_vols.append(mp.path)

    if audio_vols and non_audio_large_vols:
        mdd_flags = " ".join(f'--mdd "{v}"' for v in audio_vols)
        recommendations.append(
            f"Non-audio/image-heavy MDD volumes detected ({len(non_audio_large_vols)}). "
            f"Index only audio volumes to keep SQLite small: "
            f'uv run ankiloom index "{path}" --out ./data/dicts/{path.stem.lower()}.sqlite {mdd_flags}'
        )
    if needs_ffmpeg_exts and not ffmpeg_ok:
        recommendations.append(
            f"Audio format(s) {sorted(needs_ffmpeg_exts)} detected while ffmpeg is not in PATH; "
            "install ffmpeg for MP3 transcoding (.spx falls back to TTS without ffmpeg)."
        )

    payload = {
        "kind": "mdx",
        "supported": mdx_probe.supported and all(mp.supported for mp in mdd_probes),
        "ffmpeg_available": ffmpeg_ok,
        "mdx": asdict(mdx_probe),
        "sibling_mdds": [asdict(mp) for mp in mdd_probes],
        "recommendations": recommendations,
    }
    if json_output:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    typer.echo(f"MDX: {path} ({_format_size_mb(mdx_probe.size_bytes)})")
    typer.echo(
        f"  Title: {mdx_probe.title} | Version: {mdx_probe.version} | Encoding: {mdx_probe.encoding}"
    )
    typer.echo(
        f"  Compression: {mdx_probe.compression} | Encrypted: {mdx_probe.encrypted} | "
        f"Entries: {mdx_probe.num_entries}"
    )
    typer.echo(
        f"  Supported: {'YES' if mdx_probe.supported else 'NO'} ({mdx_probe.note})"
    )
    if mdx_probe.sample_keys:
        typer.echo(f"  Sample headwords: {', '.join(mdx_probe.sample_keys)}")

    if mdd_probes:
        typer.echo(f"Sibling MDD volumes ({len(mdd_probes)}):")
        for mp in mdd_probes:
            top = ", ".join(f"{k}:{v}" for k, v in list(mp.extension_counts.items())[:6]) or "(empty)"
            typer.echo(
                f"  - {Path(mp.path).name} ({_format_size_mb(mp.size_bytes)}, "
                f"resources={mp.num_entries}, compression={mp.compression}): {top}"
            )
    else:
        typer.echo("Sibling MDD volumes: none")

    for rec in recommendations:
        typer.secho(f"Tip: {rec}", fg=typer.colors.YELLOW)


@app.command("dump-raw")
def dump_raw(
    sqlite_path: Annotated[Path, typer.Argument(help="Path to Raw Layer SQLite index")],
    headword: Annotated[str, typer.Argument(help="Headword to export clean raw HTML for")],
    out: Annotated[
        Path | None,
        typer.Option("--out", "-o", help="Optional output HTML file path (prints to stdout if omitted)"),
    ] = None,
    compact: Annotated[
        bool,
        typer.Option(
            "--compact",
            help="Fold repetitive sibling nodes and strip scripts/styles while preserving exact DOM/classes/sound://",
        ),
    ] = False,
    max_chars: Annotated[
        int,
        typer.Option("--max-chars", help="Character budget when --compact is enabled"),
    ] = 4500,
) -> None:
    """Export unpolluted raw HTML directly from Raw Layer SQLite for L2_CSS selector authoring."""
    store = RawDictStore(sqlite_path, dict_id=sqlite_path.stem)
    result = store.lookup_sync(headword)
    if result.html is None:
        typer.secho(
            f"Headword '{headword}' not found (error={result.error_code}, suggestions={result.suggestions})",
            fg=typer.colors.YELLOW,
            err=True,
        )
        raise typer.Exit(code=1)

    output_html = result.html
    note_suffix = ""
    if compact:
        output_html, truncated = compact_raw_html(result.html, max_chars=max_chars)
        note_suffix = (
            f" (compacted {len(result.html)} -> {len(output_html)} chars"
            + (", truncated" if truncated else "")
            + ")"
        )

    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(output_html, encoding="utf-8")
        typer.echo(f"Exported raw HTML for '{result.resolved_key}' -> {out}{note_suffix}")
    else:
        typer.echo(output_html)


@app.command("ai-brief")
def ai_brief(
    sqlite_path: Annotated[Path, typer.Argument(help="Path to Raw Layer SQLite index")],
    dict_id: Annotated[
        str | None,
        typer.Option("--id", help="ASCII dictionary id for YAML (defaults to SQLite filename stem)"),
    ] = None,
    label: Annotated[
        str | None,
        typer.Option("--label", help="Friendly display name shown in UI (defaults to dict title or id)"),
    ] = None,
    lang: Annotated[
        str,
        typer.Option("--lang", "-l", help="Target language code (e.g. en, ja)"),
    ] = "en",
    role: Annotated[
        str,
        typer.Option("--role", help="Trigger mode: always | on_demand | fallback"),
    ] = "always",
    words: Annotated[
        list[str] | None,
        typer.Option(
            "--word",
            "-w",
            help="Optional explicit headwords to sample (auto-picks 2 compact representative words if omitted)",
        ),
    ] = None,
    max_chars: Annotated[
        int,
        typer.Option("--max-chars", help="Max compacted HTML characters per sample"),
    ] = 4500,
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            "-o",
            help="Output prompt text file path (defaults to ./data/ai_brief_<id>.txt)",
        ),
    ] = None,
) -> None:
    """Generate a compact, ready-to-paste AI prompt file with auto-picked & DOM-pruned HTML samples."""
    if not sqlite_path.is_file():
        typer.secho(f"Raw SQLite file not found: {sqlite_path}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    if role not in {"always", "on_demand", "fallback"}:
        typer.secho(
            f"Invalid --role '{role}'; expected always, on_demand, or fallback",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    resolved_id = (dict_id or sqlite_path.stem).strip()
    with open_sqlite_sync(sqlite_path, read_only=True) as conn:
        meta_rows = conn.execute("SELECT key, value FROM meta").fetchall()
        meta = {str(r["key"]): str(r["value"]) for r in meta_rows}
        entry_count = int(conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
        link_count = int(conn.execute("SELECT COUNT(*) FROM links").fetchone()[0])
        media_count = int(conn.execute("SELECT COUNT(*) FROM media").fetchone()[0])
        ext_counts: dict[str, int] = {}
        for row in conn.execute("SELECT path_lower FROM media"):
            ext = Path(str(row["path_lower"])).suffix or "(none)"
            ext_counts[ext] = ext_counts.get(ext, 0) + 1
        sorted_exts = dict(sorted(ext_counts.items(), key=lambda kv: (-kv[1], kv[0])))

    resolved_label = (label or meta.get("dict_title") or resolved_id).strip()
    norm_lang = lang.strip().lower() or "en"
    samples = collect_compact_samples(
        sqlite_path,
        dict_id=resolved_id,
        words=words,
        lang=norm_lang,
        count=2,
        max_chars_per_sample=max_chars,
    )
    if not samples:
        typer.secho(
            f"Unable to extract any valid sample entries from {sqlite_path}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    prompt_text = build_ai_brief_prompt(
        dict_id=resolved_id,
        label=resolved_label,
        lang=lang.strip().lower() or "en",
        role=role,
        raw_sqlite_path=sqlite_path.as_posix(),
        entry_count=entry_count,
        link_count=link_count,
        media_count=media_count,
        media_extensions=sorted_exts,
        samples=samples,
    )

    out_path = out if out is not None else Path("./data") / f"ai_brief_{resolved_id}.txt"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(prompt_text, encoding="utf-8")

    sampled_summary = ", ".join(
        f"{s.headword} ({s.original_chars}->{len(s.compacted_html)} chars)" for s in samples
    )
    typer.echo(
        f"Generated AI brief -> {out_path} ({len(prompt_text)} chars, ~{len(prompt_text.encode('utf-8')) / 1024:.1f} KB)"
    )
    typer.echo(f"  Sampled headwords: {sampled_summary}")
    typer.echo("  Next step: Copy or upload this file to ChatGPT / DeepSeek / Claude, then paste the YAML into config.local.yaml.")
    sample_words_cli = " ".join(f'"{s.headword}"' for s in samples)
    typer.echo(f'  Verify after pasting: uv run ankiloom test-parse "{resolved_id}" {sample_words_cli} --json')


@app.command("test-parse")
def test_parse(
    dict_id: Annotated[str, typer.Argument(help="Dictionary source id configured in YAML")],
    headwords: Annotated[
        list[str],
        typer.Argument(help="One or more headwords to test parsing against"),
    ],
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Optional path to config.local.yaml"),
    ] = None,
    lang: Annotated[
        str | None,
        typer.Option("--lang", "-l", help="Optional language group code (e.g. en, ja)"),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON output for AI verification loops"),
    ] = False,
) -> None:
    """Test configured selectors & field_transforms on sample headwords and verify MDD audio hits."""
    from ankiloom.config import load_config

    cfg = load_config(config)
    source = cfg.dictionaries.get_source(dict_id, lang=lang)
    if source is None:
        typer.secho(
            f"Dictionary id '{dict_id}' not found in configuration"
            + (f" for lang '{lang}'" if lang else ""),
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    sqlite_path = Path(source.raw_sqlite_path)
    if not sqlite_path.is_file():
        typer.secho(
            f"Raw SQLite index not found for '{dict_id}': {sqlite_path}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    store = RawDictStore(sqlite_path, dict_id=source.id)
    l1_parser = L1JsonParser()
    l2_parser = L2CssParser()

    results_out: list[dict[str, Any]] = []
    any_missing_word = False

    for hw in headwords:
        lookup = store.lookup_sync(hw)
        if lookup.html is None or lookup.resolved_key is None:
            any_missing_word = True
            results_out.append(
                {
                    "query": hw,
                    "found": False,
                    "error_code": lookup.error_code,
                    "hops": lookup.hops,
                    "suggestions": lookup.suggestions,
                }
            )
            continue

        diagnostics: list[str] = []
        selector_hits: dict[str, int] = {}

        if source.tier == "L1_JSON":
            parsed = l1_parser.parse(source.id, lookup.resolved_key, lookup.html)
        elif source.tier == "L2_CSS":
            parsed = l2_parser.parse(source, lookup.resolved_key, lookup.html)
            selector_hits = _compute_l2_selector_hits(lookup.html, source.selectors)
            for sel_key, cnt in selector_hits.items():
                if cnt == 0:
                    diagnostics.append(
                        f"Selector '{sel_key}' ({source.selectors.get(sel_key)}) matched 0 nodes"
                    )
        else:
            # L3_LLM runs against an LLM at runtime; provide deterministic offline pre-check
            allowed_uris = sorted(
                extract_audio_whitelist(source.id, lookup.html, source.regex_preserve_audio)
            )
            clean_text = strip_html_to_clean_text(lookup.html)
            mdd_checks = [
                {
                    "audio_uri": uri,
                    "mdd_exists": _check_mdd_exists(store, source.id, uri),
                }
                for uri in allowed_uris
            ]
            results_out.append(
                {
                    "query": hw,
                    "found": True,
                    "tier": "L3_LLM",
                    "resolved_key": lookup.resolved_key,
                    "hops": lookup.hops,
                    "clean_text_chars": len(clean_text),
                    "clean_text_preview": clean_text[:240],
                    "whitelisted_audio": mdd_checks,
                    "diagnostics": [
                        "L3_LLM uses your configured LLM at runtime; above shows deterministic "
                        "HTML text cleanup and regex_preserve_audio whitelist results."
                    ],
                }
            )
            continue

        prons_out = []
        for p in parsed.pronunciations:
            mdd_ok = _check_mdd_exists(store, source.id, p.audio_uri)
            if mdd_ok is False:
                diagnostics.append(f"Word audio missing in MDD media table: {p.audio_uri}")
            prons_out.append(
                {
                    "value": p.value,
                    "variant": p.variant,
                    "audio_uri": p.audio_uri,
                    "mdd_exists": mdd_ok,
                }
            )

        exs_out = []
        for ex in parsed.examples:
            mdd_ok = _check_mdd_exists(store, source.id, ex.audio_uri)
            if mdd_ok is False:
                diagnostics.append(f"Example audio missing in MDD media table: {ex.audio_uri}")
            exs_out.append(
                {
                    "text": ex.text,
                    "translation": ex.translation,
                    "audio_uri": ex.audio_uri,
                    "mdd_exists": mdd_ok,
                }
            )

        if not prons_out and (source.selectors.get("ipa") or source.selectors.get("word_audio")):
            diagnostics.append("No pronunciations extracted despite configured ipa/word_audio selectors")
        if not parsed.definitions and (
            source.selectors.get("definition") or source.selectors.get("definition_translation")
        ):
            diagnostics.append("No definitions extracted despite configured definition selector")
        long_pos = [
            item.pos for item in parsed.definition_items if item.pos and len(item.pos) > 24
        ]
        if long_pos:
            diagnostics.append(
                f"POS label looks unusually long ({len(long_pos[0])} chars): "
                f"'{long_pos[0][:30]}...' — consider narrowing selectors.pos"
            )
        if not exs_out and source.selectors.get("example_block"):
            diagnostics.append("No examples extracted despite configured example_block selector")

        def_items_out = [
            {
                "text": item.text,
                "pos": item.pos,
                "original_text": item.original_text,
                "translation": item.translation,
            }
            for item in parsed.definition_items
        ]

        results_out.append(
            {
                "query": hw,
                "found": True,
                "tier": source.tier,
                "resolved_key": parsed.resolved_key,
                "hops": lookup.hops,
                "selector_hits": selector_hits,
                "pronunciations": prons_out,
                "definitions": parsed.definitions,
                "definition_items": def_items_out,
                "examples": exs_out,
                "warnings": parsed.warnings,
                "diagnostics": diagnostics,
            }
        )

    payload = {
        "dict_id": source.id,
        "label": source.label,
        "tier": source.tier,
        "cache_version": source.effective_cache_version(),
        "raw_sqlite_path": str(sqlite_path),
        "results": results_out,
    }

    if json_output:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        if any_missing_word:
            raise typer.Exit(code=1)
        return

    typer.echo(
        f"Dictionary '{source.label}' ({source.id}) | tier={source.tier} | "
        f"cache_version={payload['cache_version']}"
    )
    for item in results_out:
        typer.echo(f"\n=== {item['query']} ===")
        if not item["found"]:
            typer.secho(
                f"  NOT FOUND (error={item.get('error_code')}, suggestions={item.get('suggestions')})",
                fg=typer.colors.YELLOW,
            )
            continue
        typer.echo(f"  resolved_key: {item['resolved_key']} | hops: {' -> '.join(item['hops'])}")
        if item["tier"] == "L3_LLM":
            typer.echo(
                f"  clean_text_chars: {item['clean_text_chars']} | "
                f"whitelisted_audio: {len(item['whitelisted_audio'])}"
            )
            for a in item["whitelisted_audio"][:5]:
                typer.echo(f"    - {a['audio_uri']} (mdd_exists={a['mdd_exists']})")
        else:
            if item.get("selector_hits"):
                hit_str = ", ".join(f"{k}={v}" for k, v in item["selector_hits"].items())
                typer.echo(f"  selector_hits: {hit_str}")
            typer.echo(f"  pronunciations ({len(item['pronunciations'])}):")
            for p in item["pronunciations"][:6]:
                audio_tag = ""
                if p["audio_uri"]:
                    ok_label = "OK" if p["mdd_exists"] else "MISSING"
                    audio_tag = f" | audio={p['audio_uri']} [{ok_label}]"
                variant_tag = f" [{p['variant']}]" if p["variant"] else ""
                typer.echo(f"    - {p['value'] or '(audio only)'}{variant_tag}{audio_tag}")
            typer.echo(f"  definitions ({len(item['definitions'])}):")
            def_items_cli = item.get("definition_items") or []
            if def_items_cli:
                for d_item in def_items_cli[:5]:
                    pos_prefix = f"[{d_item['pos']}] " if d_item.get("pos") else ""
                    typer.echo(f"    - {pos_prefix}{d_item['text']}")
            else:
                for d in item["definitions"][:5]:
                    typer.echo(f"    - {d}")
            typer.echo(f"  examples ({len(item['examples'])}):")
            for ex in item["examples"][:5]:
                trans = f" | trans={ex['translation']}" if ex["translation"] else ""
                audio = ""
                if ex["audio_uri"]:
                    ok_label = "OK" if ex["mdd_exists"] else "MISSING"
                    audio = f" | audio={ex['audio_uri']} [{ok_label}]"
                typer.echo(f"    - {ex['text']}{trans}{audio}")
        for diag in item.get("diagnostics") or []:
            typer.secho(f"  [!] {diag}", fg=typer.colors.YELLOW)

    if any_missing_word:
        raise typer.Exit(code=1)


@app.command("inspect-anki")
def inspect_anki(
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Optional path to config.local.yaml"),
    ] = None,
    model: Annotated[
        str | None,
        typer.Option("--model", "-m", help="Exact Anki Note Type name to inspect fields & card templates"),
    ] = None,
    export_schema: Annotated[
        Path | None,
        typer.Option(
            "--export-schema",
            help="Export exact Note Type schema (model_id, ordered fields, templates, CSS) to JSON for cloud APKG export",
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON output (recommended for AI agents)"),
    ] = False,
) -> None:
    """Read-only inspection of local Anki decks, note types, and field names via AnkiConnect."""
    from ankiloom.anki.client import AnkiOfflineError, AnkiRpcError
    from ankiloom.config import load_config

    if export_schema is not None and not model:
        typer.secho("--export-schema requires --model <NoteType>", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    cfg = load_config(config)
    client = _create_anki_client(cfg.anki)

    async def _fetch() -> dict[str, Any]:
        ver = await client.version()
        decks = await client.deck_names()
        models = await client.model_names()
        out: dict[str, Any] = {
            "connect_url": cfg.anki.connect_url,
            "api_version": ver,
            "decks": decks,
            "models": models,
        }
        if model:
            if model not in models:
                raise KeyError(f"Note Type '{model}' not found in Anki (available: {models})")
            fields = await client.model_field_names(model)
            templates = await client.model_templates(model)
            out["selected_model"] = {
                "name": model,
                "fields": fields,
                "default_dedup_field": fields[0] if fields else None,
                "card_templates": list(templates.keys()),
            }
            if export_schema is not None:
                model_ids = await client.model_names_and_ids()
                css = await client.model_styling(model)
                out["exported_schema"] = {
                    "model_name": model,
                    "model_id": model_ids.get(model),
                    "fields": fields,
                    "templates": [
                        {
                            "Name": t_name,
                            "Front": t_obj.get("Front") or t_obj.get("qfmt") or "",
                            "Back": t_obj.get("Back") or t_obj.get("afmt") or "",
                        }
                        for t_name, t_obj in templates.items()
                    ],
                    "css": css,
                }
        return out

    try:
        data = asyncio.run(_fetch())
    except (AnkiOfflineError, AnkiRpcError, KeyError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    if export_schema is not None and "exported_schema" in data:
        export_schema.parent.mkdir(parents=True, exist_ok=True)
        export_schema.write_text(
            json.dumps(data["exported_schema"], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        data["exported_schema_path"] = str(export_schema)

    if json_output:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2))
        return

    typer.echo(f"AnkiConnect v{data['api_version']} ({data['connect_url']})")
    typer.echo(f"Decks ({len(data['decks'])}): {', '.join(data['decks'])}")
    typer.echo(f"Note Types ({len(data['models'])}): {', '.join(data['models'])}")
    selected = data.get("selected_model")
    if selected:
        typer.echo(f"\nNote Type: {selected['name']}")
        typer.echo(f"  Card Templates: {', '.join(selected['card_templates'])}")
        typer.echo(f"  Fields ({len(selected['fields'])}):")
        for idx, fname in enumerate(selected["fields"], start=1):
            suffix = "  <-- first field (recommended dedup_field)" if idx == 1 else ""
            typer.echo(f"    {idx}. {fname}{suffix}")
        if export_schema is not None:
            typer.echo(
                f"\nExported exact Anki Note Type schema -> {export_schema}\n"
                f'  Mount this file in Docker/cloud and set `schema_file: "{export_schema.as_posix()}"` '
                f"under `anki.mappings.<lang>` so APKG imports merge cleanly into '{selected['name']}'."
            )
    else:
        typer.echo('\nTip: Run `uv run ankiloom inspect-anki --model "<NoteType>"` to inspect exact fields.')


@app.command("serve")
def serve(
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Optional path to config.local.yaml"),
    ] = None,
    host: Annotated[str | None, typer.Option("--host", help="Bind host")] = None,
    port: Annotated[int | None, typer.Option("--port", "-p", help="Bind port")] = None,
) -> None:
    """Run AnkiLoom single-process FastAPI server hosting both /api and static frontend."""
    import uvicorn

    from ankiloom.api.app import create_app
    from ankiloom.config import load_config

    cfg = load_config(config)
    bind_host = host or cfg.runtime.host
    bind_port = port or cfg.runtime.port
    fastapi_app = create_app(cfg, config_path=config)
    typer.echo(f"Starting AnkiLoom workbench at http://{bind_host}:{bind_port}")
    uvicorn.run(fastapi_app, host=bind_host, port=bind_port)


@app.command("init-anki")
def init_anki(
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Optional path to config.local.yaml"),
    ] = None,
) -> None:
    """Idempotently initialize default Anki decks and AnkiLoom_Basic note type via AnkiConnect."""
    from ankiloom.anki.client import AnkiOfflineError
    from ankiloom.anki.provisioner import AnkiProvisioner
    from ankiloom.config import load_config

    cfg = load_config(config)
    client = _create_anki_client(cfg.anki)
    provisioner = AnkiProvisioner(cfg.anki, client)
    try:
        res = asyncio.run(provisioner.ensure_ready())
    except AnkiOfflineError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(
        f"Anki ready: created_decks={res.created_decks}, skipped_decks={res.skipped_decks}, "
        f"created_models={res.created_models}, skipped_models={res.skipped_models}"
    )


def main() -> None:
    app()
