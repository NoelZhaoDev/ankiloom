from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import socket
import subprocess
import time
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

import typer
from bs4 import BeautifulSoup
from pydantic import ValidationError

from ankiloom.db.connection import open_sqlite_sync
from ankiloom.dict_engine.html_compact import (
    build_ai_brief_prompt,
    collect_compact_samples,
    compact_raw_html,
    pick_representative_headwords,
)
from ankiloom.dict_engine.mdict_reader import MDDReader, MDXReader
from ankiloom.dict_engine.raw_index import (
    RawDictStore,
    build_raw_sqlite,
    discover_sibling_mdds,
)
from ankiloom.dict_engine.tier_l1 import (
    STANDARD_JSONL_SCHEMA_VERSION,
    JsonlImportReport,
    L1JsonParser,
    StandardJsonlEntry,
    import_jsonl_to_sqlite,
)
from ankiloom.dict_engine.tier_l2 import L2CssParser
from ankiloom.dict_engine.tier_l3 import extract_audio_whitelist, strip_html_to_clean_text
from ankiloom.media.resolver import detect_ffmpeg

app = typer.Typer(
    name="ankiloom",
    help="AnkiLoom local card-making workbench CLI",
    no_args_is_help=True,
)
dict_app = typer.Typer(
    name="dict",
    help="Standard JSONL dictionary import and management",
    no_args_is_help=True,
)
app.add_typer(dict_app, name="dict")

_AUDIO_EXTS = frozenset({".mp3", ".spx", ".aac", ".ogg", ".wav", ".m4a", ".flac"})
_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp"})
_KNOWN_LANG_CODES = frozenset(
    {
        "en",
        "ja",
        "zh",
        "ko",
        "fr",
        "de",
        "es",
        "ru",
        "it",
        "pt",
        "ar",
        "la",
        "el",
        "nl",
        "pl",
        "sv",
        "th",
        "vi",
    }
)
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _create_anki_client(anki_cfg: Any):
    from ankiloom.anki.client import AnkiConnectClient

    return AnkiConnectClient(anki_cfg)


def _create_llm_client(llm_cfg: Any):
    from ankiloom.llm.client import LLMClient

    return LLMClient(llm_cfg)


def _run_subprocess(cmd: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[Any]:
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, check=True)


def _run_uvicorn(fastapi_app: Any, *, host: str, port: int) -> None:
    import uvicorn

    uvicorn.run(fastapi_app, host=host, port=port)


def _resolve_frontend_dir() -> Path:
    repo_candidate = Path(__file__).resolve().parents[2] / "frontend"
    if repo_candidate.is_dir():
        return repo_candidate
    return Path("frontend")


def _needs_frontend_build(frontend_dir: Path, *, rebuild: bool = False) -> bool:
    if rebuild:
        return True
    dist_index = frontend_dir / "dist" / "index.html"
    if not dist_index.is_file():
        return True
    src_dir = frontend_dir / "src"
    if not src_dir.is_dir():
        return False
    dist_mtime = dist_index.stat().st_mtime
    for item in src_dir.rglob("*"):
        if item.is_file() and item.stat().st_mtime > dist_mtime:
            return True
    return False


def _detect_lan_ip() -> str | None:
    sock: socket.socket | None = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.2)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return str(ip)
    except OSError:
        return None
    finally:
        if sock is not None:
            sock.close()
    return None


def _slugify_dict_id(primary: str, *, secondary: str = "", lang: str = "dict") -> str:
    numeric_fallback: str | None = None
    for candidate in (primary, secondary):
        ascii_only = candidate.encode("ascii", "ignore").decode("ascii").lower()
        slug = _SLUG_NON_ALNUM_RE.sub("_", ascii_only).strip("_")
        if not slug:
            continue
        if slug.isdigit():
            if numeric_fallback is None:
                numeric_fallback = slug
            continue
        return slug
    if numeric_fallback is not None:
        return f"{lang}_{numeric_fallback}"
    digest = hashlib.sha1(f"{primary}:{secondary}".encode("utf-8")).hexdigest()[:6]
    return f"{lang}_{digest}"


def _detect_lang_from_path(
    file_path: Path, root_dir: Path, *, fallback_lang: str, known_langs: set[str]
) -> str:
    try:
        rel_parts = file_path.relative_to(root_dir).parts[:-1]
    except ValueError:
        rel_parts = ()
    for part in rel_parts:
        low = part.strip().lower()
        if low in known_langs:
            return low
    return fallback_lang


def _find_source_with_lang(
    cfg: Any, dict_id: str, *, lang: str | None = None
) -> tuple[str, Any] | None:
    if lang is not None:
        norm = lang.strip().lower()
        src = cfg.dictionaries.get_source(dict_id, lang=norm)
        return (norm, src) if src is not None else None
    for lang_key, group in cfg.dictionaries.items():
        for src in group.sources:
            if src.id == dict_id:
                return lang_key, src
    return None


def _select_mdds_for_setup(mdx_path: Path) -> list[Path]:
    sibling_mdds = discover_sibling_mdds(mdx_path)
    if not sibling_mdds:
        return []
    supported_probes = []
    for mdd_p in sibling_mdds:
        probe = MDDReader(mdd_p).probe()
        if probe.supported:
            supported_probes.append((mdd_p, probe))
    audio_vols: list[Path] = []
    non_audio_large: list[Path] = []
    for mdd_p, probe in supported_probes:
        has_audio = any(ext in _AUDIO_EXTS for ext in probe.extension_counts)
        image_count = sum(cnt for ext, cnt in probe.extension_counts.items() if ext in _IMAGE_EXTS)
        if has_audio:
            audio_vols.append(mdd_p)
        elif image_count >= 50 or probe.size_bytes >= 20 * 1024 * 1024:
            non_audio_large.append(mdd_p)
    if audio_vols and non_audio_large:
        return audio_vols
    return [mdd_p for mdd_p, _ in supported_probes]


def _ensure_local_config_initialized(
    config: Path | None,
) -> tuple[Path | None, Path, bool, bool]:
    """Ensure config.local.yaml (and optional .env) exist without ever overwriting config.template.yaml."""
    from ankiloom.config import resolve_config_paths

    read_path, write_path = resolve_config_paths(config)
    created_config = False
    created_env = False

    if not write_path.exists():
        template_candidates: list[Path] = []
        if read_path is not None and read_path.is_file():
            template_candidates.append(read_path)
        template_candidates.extend(
            [
                write_path.parent / "config.template.yaml",
                Path("config.template.yaml"),
                Path(__file__).resolve().parents[2] / "config.template.yaml",
            ]
        )
        template_src = next((p for p in template_candidates if p.is_file()), None)
        write_path.parent.mkdir(parents=True, exist_ok=True)
        if template_src is not None:
            shutil.copyfile(template_src, write_path)
        else:
            write_path.write_text('version: "1.6"\n', encoding="utf-8")
        created_config = True

    env_target = write_path.parent / ".env"
    if not env_target.exists():
        env_example_candidates = [
            write_path.parent / ".env.example",
            Path(".env.example"),
            Path(__file__).resolve().parents[2] / ".env.example",
        ]
        env_src = next((p for p in env_example_candidates if p.is_file()), None)
        if env_src is not None:
            shutil.copyfile(env_src, env_target)
            created_env = True

    return read_path, write_path, created_config, created_env


def _format_size_mb(size_bytes: int) -> str:
    return f"{size_bytes / (1024 * 1024):.1f} MB"


_L2_SELECTOR_PARENT: dict[str, str] = {
    "ipa": "entry_head",
    "word_audio": "entry_head",
    "definition": "sense_block",
    "definition_translation": "sense_block",
    "example_block": "sense_block",
    "example_text": "example_block",
    "example_translation": "example_block",
    "example_audio": "example_block",
}
_IPA_STRIP_CHARS_RE = re.compile(r"[\s/\[\]()ˈˌ'·•.\-]+")
_ASCII_WORD_ONLY_RE = re.compile(r"^[a-z]+$")
_NON_IPA_LATIN_HINT_CHARS = frozenset({"c", "q", "x", "y"})


def _looks_like_headword_not_ipa(ipa_value: str, headword: str) -> bool:
    """Detect common selector mistake (e.g. matching headword/hyphenation instead of IPA)."""
    raw_ipa = ipa_value.strip()
    if not raw_ipa:
        return False
    norm_ipa = _IPA_STRIP_CHARS_RE.sub("", raw_ipa).lower()
    norm_hw = _IPA_STRIP_CHARS_RE.sub("", headword.strip()).lower()
    if len(norm_hw) < 3 or norm_ipa != norm_hw:
        return False
    if not _ASCII_WORD_ONLY_RE.match(norm_ipa):
        return False
    return len(norm_hw) >= 5 or any(ch in _NON_IPA_LATIN_HINT_CHARS for ch in norm_ipa)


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


def _probe_corpus_selector_hits(
    sqlite_path: Path,
    selectors: dict[str, str],
    *,
    exclude_keys_lower: set[str],
    sample_limit: int = 25,
) -> tuple[int, dict[str, int], dict[str, int]]:
    """Probe strided entries across Raw SQLite to tell 'absent in entry' from 'broken selector'."""
    configured_keys = [k for k, v in selectors.items() if v]
    matched_entries = {k: 0 for k in configured_keys}
    total_hits = {k: 0 for k in configured_keys}
    if not configured_keys or sample_limit <= 0:
        return 0, matched_entries, total_hits

    with open_sqlite_sync(sqlite_path, read_only=True) as conn:
        total_entries = int(conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
        if total_entries == 0:
            return 0, matched_entries, total_hits

        stride = max(1, total_entries // max(sample_limit * 4, 1))
        rows = conn.execute(
            """
            SELECT key, html
            FROM entries
            WHERE (id % ?) = 0 AND LENGTH(html) >= 120
            ORDER BY id ASC
            LIMIT ?
            """,
            (stride, sample_limit * 3),
        ).fetchall()
        if len(rows) < sample_limit:
            rows = conn.execute(
                """
                SELECT key, html
                FROM entries
                WHERE LENGTH(html) > 0
                ORDER BY id ASC
                LIMIT ?
                """,
                (sample_limit * 3,),
            ).fetchall()

    probed = 0
    for row in rows:
        key_low = str(row["key"] or "").strip().lower()
        if key_low in exclude_keys_lower:
            continue
        html = str(row["html"] or "")
        if not html.strip():
            continue
        hits = _compute_l2_selector_hits(html, selectors)
        probed += 1
        for k in configured_keys:
            cnt = hits.get(k, 0)
            if cnt > 0:
                matched_entries[k] += 1
                total_hits[k] += cnt
        if probed >= sample_limit:
            break

    return probed, matched_entries, total_hits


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


def _echo_jsonl_import_errors(report: JsonlImportReport, *, max_show: int = 20) -> None:
    if not report.errors:
        return
    typer.secho(
        f"  Skipped {report.skipped_count} invalid line(s) during Standard JSONL validation:",
        fg=typer.colors.YELLOW,
    )
    for err in report.errors[:max_show]:
        typer.secho(f"    Line {err.line_no}: {err.reason}", fg=typer.colors.YELLOW)
    remaining = len(report.errors) - max_show
    if remaining > 0:
        typer.secho(f"    ... and {remaining} more invalid line(s)", fg=typer.colors.YELLOW)


@dict_app.command("import-jsonl")
def dict_import_jsonl(
    source_path: Annotated[
        Path,
        typer.Argument(help="Path to an AnkiLoom Standard JSONL v1 (.jsonl/.ndjson) dictionary file"),
    ],
    dict_id: Annotated[
        str,
        typer.Option("--dict-id", "-i", help="Unique ASCII dictionary ID (e.g. 'en_core', 'ja_basic')"),
    ],
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            "-o",
            help="Optional output SQLite path (defaults to ./data/dicts/<dict_id>.sqlite)",
        ),
    ] = None,
    label: Annotated[
        str | None,
        typer.Option("--label", help="Friendly display label stored in SQLite/config"),
    ] = None,
    lang: Annotated[
        str | None,
        typer.Option("--lang", "-l", help="Target language group when using --mount (defaults to JSONL lang)"),
    ] = None,
    mount: Annotated[
        bool,
        typer.Option(
            "--mount/--no-mount",
            help="Also mount this dictionary into config.local.yaml (preserves comments; never modifies template)",
        ),
    ] = False,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Optional target config path when using --mount"),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON import report"),
    ] = False,
) -> None:
    """Validate and import an AnkiLoom Standard JSONL v1 dictionary into SQLite (headword + aliases)."""
    cleaned_id = dict_id.strip()
    if not cleaned_id or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]*$", cleaned_id):
        typer.secho(
            "Invalid --dict-id: must be a non-empty ASCII identifier (letters, digits, '_' or '-').",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    if not source_path.is_file():
        typer.secho(f"JSONL file not found: {source_path}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    data_root = Path("./data") if config is None else (config.expanduser().resolve().parent / "data")
    target_sqlite = out if out is not None else (data_root / "dicts" / f"{cleaned_id}.sqlite")
    dict_title = (label or source_path.stem or cleaned_id).strip() or cleaned_id

    report = import_jsonl_to_sqlite(source_path, target_sqlite, dict_title=dict_title, overwrite=True)
    mounted_lang: str | None = None
    mounted_status = "not_requested"

    if report.entry_count == 0:
        if json_output:
            typer.echo(
                json.dumps(
                    {
                        "dict_id": cleaned_id,
                        "sqlite_path": str(report.sqlite_path),
                        "entry_count": 0,
                        "alias_count": 0,
                        "skipped_count": report.skipped_count,
                        "errors": [e.model_dump() for e in report.errors],
                        "mounted": False,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            typer.secho(
                f"Import failed: 0 valid Standard JSONL entries in '{source_path}'. "
                "See docs/JSONL_SCHEMA.md for the required schema.",
                fg=typer.colors.RED,
                err=True,
            )
            _echo_jsonl_import_errors(report)
        raise typer.Exit(code=1)

    if mount:
        from ruamel.yaml.comments import CommentedMap, CommentedSeq

        from ankiloom.config import load_config
        from ankiloom.config_manager import ConfigManager, to_double_quoted_rt

        read_path, write_path, _created_cfg, _created_env = _ensure_local_config_initialized(config)
        cfg = load_config(write_path)
        mounted_lang = (
            (lang or "").strip().lower()
            or (report.detected_langs[0] if report.detected_langs else "")
            or (cfg.runtime.default_lang or "en").strip().lower()
            or "en"
        )

        def _mutate_mount(doc: CommentedMap) -> None:
            nonlocal mounted_status
            dicts_node = doc.get("dictionaries")
            if not isinstance(dicts_node, CommentedMap):
                dicts_node = CommentedMap()
                doc["dictionaries"] = dicts_node
            group_node = dicts_node.get(mounted_lang)
            if not isinstance(group_node, CommentedMap):
                group_node = CommentedMap()
                dicts_node[mounted_lang] = group_node
            sources_seq = group_node.get("sources")
            if not isinstance(sources_seq, list):
                sources_seq = CommentedSeq()
                group_node["sources"] = sources_seq

            existing_node: CommentedMap | None = None
            for item in sources_seq:
                if isinstance(item, CommentedMap) and str(item.get("id") or "") == cleaned_id:
                    existing_node = item
                    break

            if existing_node is not None:
                existing_node["label"] = to_double_quoted_rt(dict_title)
                existing_node["tier"] = to_double_quoted_rt("L1_JSON")
                existing_node["raw_sqlite_path"] = to_double_quoted_rt(target_sqlite.as_posix())
                mounted_status = "updated"
            else:
                node = CommentedMap()
                node["id"] = to_double_quoted_rt(cleaned_id)
                node["label"] = to_double_quoted_rt(dict_title)
                node["enabled"] = True
                node["tier"] = to_double_quoted_rt("L1_JSON")
                node["trigger_mode"] = to_double_quoted_rt("always")
                node["raw_sqlite_path"] = to_double_quoted_rt(target_sqlite.as_posix())
                node["parser_version"] = to_double_quoted_rt("1.0.0")
                sources_seq.append(node)
                mounted_status = "mounted"

            fp = group_node.get("field_priority")
            if not isinstance(fp, CommentedMap):
                fp = CommentedMap()
                group_node["field_priority"] = fp
            for fkey in ("ipa", "word_audio", "definition", "examples"):
                seq = fp.get(fkey)
                if not isinstance(seq, list):
                    seq = CommentedSeq()
                    fp[fkey] = seq
                if not seq:
                    seq.append(to_double_quoted_rt(cleaned_id))

        mgr = ConfigManager(write_path, read_path=read_path or write_path)
        mgr.mutate_yaml_sync(_mutate_mount, fallback_config=cfg)

    if json_output:
        typer.echo(
            json.dumps(
                {
                    "dict_id": cleaned_id,
                    "label": dict_title,
                    "sqlite_path": str(report.sqlite_path),
                    "schema_version": STANDARD_JSONL_SCHEMA_VERSION,
                    "entry_count": report.entry_count,
                    "alias_count": report.alias_count,
                    "skipped_count": report.skipped_count,
                    "detected_langs": report.detected_langs,
                    "elapsed_sec": round(report.elapsed_sec, 4),
                    "errors": [e.model_dump() for e in report.errors],
                    "mounted": mount,
                    "mounted_lang": mounted_lang,
                    "mounted_status": mounted_status,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    typer.echo(
        f"Imported Standard JSONL '{source_path.name}' -> {report.sqlite_path} "
        f"(dict_id={cleaned_id}, entries={report.entry_count}, aliases={report.alias_count}, "
        f"skipped={report.skipped_count}, langs={','.join(report.detected_langs) or '-'}, "
        f"elapsed={report.elapsed_sec:.2f}s)"
    )
    _echo_jsonl_import_errors(report)
    if mount:
        typer.echo(f"  Config mount ({mounted_status}): dictionaries.{mounted_lang}.sources -> {cleaned_id}")
    else:
        typer.echo(
            f"  Tip: add `--mount` to register '{cleaned_id}' into config.local.yaml automatically."
        )


@app.command("index")
def index_dict(
    source_path: Annotated[
        Path,
        typer.Argument(help="Path to source .mdx dictionary or Standard L1 .jsonl/.ndjson file"),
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
    """Build a lossless Raw Layer SQLite index from .mdx/.mdd or Standard L1 .jsonl files."""
    if source_path.suffix.lower() in {".jsonl", ".ndjson"}:
        report = import_jsonl_to_sqlite(source_path, out, dict_title=source_path.stem)
        if report.entry_count == 0:
            typer.secho(
                f"Failed to index L1 JSONL '{source_path.name}': 0 valid entries "
                "(expected AnkiLoom Standard JSONL v1; see docs/JSONL_SCHEMA.md).",
                fg=typer.colors.RED,
                err=True,
            )
            _echo_jsonl_import_errors(report)
            raise typer.Exit(code=1)
        typer.echo(
            f"Indexed L1 JSONL '{source_path.name}' -> {out} "
            f"(entries={report.entry_count}, aliases={report.alias_count}, skipped={report.skipped_count})"
        )
        _echo_jsonl_import_errors(report)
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
        valid_count = 0
        alias_count = 0
        sample_keys_json: list[str] = []
        detected_langs: list[str] = []
        seen_langs: set[str] = set()
        sample_errors: list[dict[str, Any]] = []
        invalid_count = 0
        with path.open("r", encoding="utf-8-sig") as fh:
            for line_no, line in enumerate(fh, start=1):
                stripped = line.strip()
                if not stripped:
                    continue
                total_lines += 1
                try:
                    obj = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    invalid_count += 1
                    if len(sample_errors) < 10:
                        sample_errors.append(
                            {"line_no": line_no, "reason": f"Invalid JSON: {exc.msg}"}
                        )
                    continue
                if not isinstance(obj, dict):
                    invalid_count += 1
                    if len(sample_errors) < 10:
                        sample_errors.append(
                            {"line_no": line_no, "reason": "Expected a JSON object on each line"}
                        )
                    continue
                try:
                    entry = StandardJsonlEntry.model_validate(obj)
                except ValidationError as exc:
                    invalid_count += 1
                    if len(sample_errors) < 10:
                        first_err = exc.errors()[0]
                        loc = ".".join(str(x) for x in first_err.get("loc", ()))
                        msg = str(first_err.get("msg") or "invalid value")
                        sample_errors.append(
                            {"line_no": line_no, "reason": f"{loc}: {msg}" if loc else msg}
                        )
                    continue
                valid_count += 1
                alias_count += sum(
                    1 for a in entry.aliases if a.lower() != entry.headword.lower()
                )
                if entry.lang not in seen_langs:
                    seen_langs.add(entry.lang)
                    detected_langs.append(entry.lang)
                if len(sample_keys_json) < 8:
                    sample_keys_json.append(entry.headword)

        supported = valid_count > 0
        if valid_count > 0 and invalid_count == 0:
            note = f"Valid AnkiLoom Standard JSONL ({STANDARD_JSONL_SCHEMA_VERSION})"
        elif valid_count > 0:
            note = (
                f"Partially valid ({valid_count} valid, {invalid_count} invalid lines will be skipped on import)"
            )
        else:
            note = (
                f"Not compliant with AnkiLoom Standard JSONL ({STANDARD_JSONL_SCHEMA_VERSION}); "
                "see docs/JSONL_SCHEMA.md"
            )
        payload = {
            "kind": "l1_jsonl",
            "schema_version": STANDARD_JSONL_SCHEMA_VERSION,
            "path": str(path),
            "size_bytes": path.stat().st_size,
            "supported": supported,
            "recommended_tier": "L1_JSON" if supported else None,
            "line_count": total_lines,
            "valid_count": valid_count,
            "invalid_count": invalid_count,
            "alias_count": alias_count,
            "detected_langs": detected_langs,
            "sample_headwords": sample_keys_json,
            "sample_errors": sample_errors,
            "note": note,
        }
        if json_output:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
            return
        typer.echo(f"L1 JSONL: {path} ({_format_size_mb(payload['size_bytes'])})")
        typer.echo(f"  Supported: {'YES' if supported else 'NO'} ({note})")
        typer.echo(
            f"  Records: {total_lines} | Valid: {valid_count} | Invalid: {invalid_count} | "
            f"Aliases: {alias_count} | Langs: {', '.join(detected_langs) or '-'}"
        )
        if sample_keys_json:
            typer.echo(f"  Sample headwords: {', '.join(sample_keys_json)}")
        for err in sample_errors[:5]:
            typer.secho(f"  Line {err['line_no']}: {err['reason']}", fg=typer.colors.YELLOW)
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


def _generate_ai_brief_file(
    sqlite_path: Path,
    *,
    dict_id: str | None = None,
    label: str | None = None,
    lang: str = "en",
    role: str = "always",
    words: list[str] | None = None,
    max_chars: int = 4500,
    out: Path | None = None,
    default_out_dir: Path | None = None,
) -> tuple[Path, list[Any], str, str]:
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
        raise ValueError(f"Unable to extract any valid sample entries from {sqlite_path}")

    prompt_text = build_ai_brief_prompt(
        dict_id=resolved_id,
        label=resolved_label,
        lang=norm_lang,
        role=role,
        raw_sqlite_path=sqlite_path.as_posix(),
        entry_count=entry_count,
        link_count=link_count,
        media_count=media_count,
        media_extensions=sorted_exts,
        samples=samples,
    )

    out_base = default_out_dir if default_out_dir is not None else Path("./data")
    out_path = out if out is not None else out_base / f"ai_brief_{resolved_id}.txt"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(prompt_text, encoding="utf-8")
    return out_path, samples, prompt_text, resolved_id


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

    try:
        out_path, samples, prompt_text, resolved_id = _generate_ai_brief_file(
            sqlite_path,
            dict_id=dict_id,
            label=label,
            lang=lang,
            role=role,
            words=words,
            max_chars=max_chars,
            out=out,
        )
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    sampled_summary = ", ".join(
        f"{s.headword} ({s.original_chars}->{len(s.compacted_html)} chars)" for s in samples
    )
    typer.echo(
        f"Generated AI brief -> {out_path} ({len(prompt_text)} chars, ~{len(prompt_text.encode('utf-8')) / 1024:.1f} KB)"
    )
    typer.echo(f"  Sampled headwords: {sampled_summary}")
    typer.echo("  Next step: Copy or upload this file to ChatGPT / DeepSeek / Claude, then paste the YAML into config.local.yaml.")
    sample_words_cli = " ".join(f'"{s.headword}"' for s in samples)
    typer.echo(f'  Verify after pasting: uv run ankiloom check "{resolved_id}" {sample_words_cli} --json')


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
    config_warnings: list[str] = []
    selector_summary: dict[str, dict[str, Any]] = {}

    if source.tier == "L2_CSS":
        if not any(v for v in source.selectors.values()):
            config_warnings.append(
                f"No selectors configured for L2_CSS dictionary '{source.id}' — "
                f'run `uv run ankiloom adapt "{source.id}"` to generate selectors'
            )
        elif (
            source.selectors.get("definition") or source.selectors.get("definition_translation")
        ) and not source.selectors.get("pos"):
            config_warnings.append(
                "Missing 'pos' selector: definition is configured without selectors.pos "
                "(pos is required for structured senses and independent POS Anki field mapping)"
            )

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
        suspicious_ipa_values: list[str] = []
        for p in parsed.pronunciations:
            mdd_ok = _check_mdd_exists(store, source.id, p.audio_uri)
            if mdd_ok is False:
                diagnostics.append(f"Word audio missing in MDD media table: {p.audio_uri}")
            if (
                source.tier == "L2_CSS"
                and p.value
                and _looks_like_headword_not_ipa(p.value, parsed.resolved_key)
                and p.value not in suspicious_ipa_values
            ):
                suspicious_ipa_values.append(p.value)
            prons_out.append(
                {
                    "value": p.value,
                    "variant": p.variant,
                    "audio_uri": p.audio_uri,
                    "mdd_exists": mdd_ok,
                }
            )
        for bad_ipa in suspicious_ipa_values:
            diagnostics.append(
                f"Extracted IPA '{bad_ipa}' looks identical to headword '{parsed.resolved_key}' "
                "— check selectors.ipa (may be matching headword/hyphenation instead of phonetics)"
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

        long_pos = [
            item.pos for item in parsed.definition_items if item.pos and len(item.pos) > 24
        ]
        if long_pos:
            diagnostics.append(
                f"POS label looks unusually long ({len(long_pos[0])} chars): "
                f"'{long_pos[0][:30]}...' — consider narrowing selectors.pos"
            )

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
                "absent_in_entry": [],
                "pronunciations": prons_out,
                "definitions": parsed.definitions,
                "definition_items": def_items_out,
                "examples": exs_out,
                "warnings": parsed.warnings,
                "diagnostics": diagnostics,
            }
        )

    # Cross-word & strided corpus verification for L2_CSS selectors:
    # distinguishes "entry genuinely has no data for this selector" vs "selector never matches / broken".
    found_l2_items = [
        item for item in results_out if item.get("found") and item.get("tier") == "L2_CSS"
    ]
    if source.tier == "L2_CSS" and found_l2_items:
        configured_keys = [k for k, v in source.selectors.items() if v]
        tested_matched_words = {
            k: sum(1 for item in found_l2_items if item["selector_hits"].get(k, 0) > 0)
            for k in configured_keys
        }
        tested_total_hits = {
            k: sum(int(item["selector_hits"].get(k, 0)) for item in found_l2_items)
            for k in configured_keys
        }
        zero_on_tested = [k for k in configured_keys if tested_total_hits.get(k, 0) == 0]

        probed_count = 0
        corpus_matched: dict[str, int] = {}
        corpus_total: dict[str, int] = {}
        if zero_on_tested:
            exclude_lower = {
                str(item.get("resolved_key") or item.get("query") or "").strip().lower()
                for item in found_l2_items
            }
            probed_count, corpus_matched, corpus_total = _probe_corpus_selector_hits(
                sqlite_path,
                source.selectors,
                exclude_keys_lower=exclude_lower,
                sample_limit=25,
            )

        found_count = len(found_l2_items)
        for k in configured_keys:
            m_tested = tested_matched_words[k]
            t_tested = tested_total_hits[k]
            m_corpus = corpus_matched.get(k, 0) if zero_on_tested else None
            if m_tested == found_count:
                status = "ok"
                note = f"matched {m_tested}/{found_count} tested word(s)"
            elif m_tested > 0:
                status = "entry_absent_some"
                note = (
                    f"valid selector ({m_tested}/{found_count} tested words matched; "
                    "0-hit words likely lack this data in the dictionary)"
                )
            elif probed_count > 0 and (m_corpus or 0) > 0:
                status = "entry_absent_all_tested"
                note = (
                    f"valid selector (0/{found_count} tested words, but matched {m_corpus}/{probed_count} "
                    "sampled corpus entries; tested words likely lack this data)"
                )
            else:
                status = "never_matched"
                parent_k = _L2_SELECTOR_PARENT.get(k)
                parent_matched_somewhere = (
                    parent_k is not None
                    and (
                        tested_matched_words.get(parent_k, 0) > 0
                        or corpus_matched.get(parent_k, 0) > 0
                    )
                )
                if parent_matched_somewhere:
                    note = (
                        f"parent '{parent_k}' matched, but '{k}' matched 0 across tested words"
                        + (f" and {probed_count} corpus entries" if probed_count > 0 else "")
                        + " — likely misconfigured"
                    )
                elif probed_count > 0:
                    note = (
                        f"matched 0 across {found_count} tested word(s) and {probed_count} corpus entries "
                        "— likely misconfigured (or field absent in entire dictionary)"
                    )
                else:
                    note = (
                        f"matched 0 across {found_count} tested word(s) "
                        "— likely misconfigured"
                    )
            selector_summary[k] = {
                "selector": source.selectors[k],
                "status": status,
                "tested_matched_words": m_tested,
                "tested_words": found_count,
                "tested_total_hits": t_tested,
                "corpus_probed": probed_count if zero_on_tested else 0,
                "corpus_matched_entries": m_corpus,
                "corpus_total_hits": corpus_total.get(k, 0) if zero_on_tested else None,
                "note": note,
            }

        def _is_valid_elsewhere(sel_key: str) -> bool:
            info = selector_summary.get(sel_key)
            return info is not None and info["status"] in {
                "entry_absent_some",
                "entry_absent_all_tested",
            }

        for item in found_l2_items:
            hits = item["selector_hits"]
            item_diags: list[str] = item["diagnostics"]
            absent_notes: list[str] = item["absent_in_entry"]

            # Group absent children under an absent parent container to avoid noisy cascade errors
            absent_parents_on_entry: set[str] = set()
            for k in configured_keys:
                if hits.get(k, 0) != 0:
                    continue
                st = selector_summary[k]["status"]
                parent_k = _L2_SELECTOR_PARENT.get(k)
                if st in {"entry_absent_some", "entry_absent_all_tested"}:
                    if parent_k and parent_k in absent_parents_on_entry:
                        continue
                    children = [
                        ck
                        for ck in configured_keys
                        if _L2_SELECTOR_PARENT.get(ck) == k and hits.get(ck, 0) == 0
                    ]
                    if children:
                        absent_parents_on_entry.add(k)
                        absent_notes.append(
                            f"{k} (原词典该词条无此数据；同步跳过子选择器 {', '.join(children)})"
                        )
                    else:
                        absent_notes.append(f"{k} (原词典该词条无此数据)")
                elif st == "never_matched":
                    if (
                        parent_k
                        and parent_k in selector_summary
                        and selector_summary[parent_k]["status"] == "never_matched"
                    ):
                        continue
                    item_diags.append(
                        f"Selector '{k}' ({source.selectors[k]}) never matched: {selector_summary[k]['note']}"
                    )

            # Content-level extraction checks (only warn if selector is NOT simply entry_absent)
            pron_keys = [k for k in ("ipa", "word_audio") if k in selector_summary]
            if not item["pronunciations"] and pron_keys:
                all_pron_absent = all(
                    hits.get(k, 0) == 0 and _is_valid_elsewhere(k) for k in pron_keys
                )
                if not all_pron_absent:
                    item_diags.append(
                        "No pronunciations extracted despite configured ipa/word_audio selectors"
                    )

            def_keys = [k for k in ("definition", "definition_translation") if k in selector_summary]
            if not item["definitions"] and def_keys:
                all_def_absent = all(
                    hits.get(k, 0) == 0 and _is_valid_elsewhere(k) for k in def_keys
                )
                if not all_def_absent:
                    item_diags.append(
                        "No definitions extracted despite configured definition selector"
                    )

            if not item["examples"] and "example_block" in selector_summary:
                ex_absent = hits.get("example_block", 0) == 0 and _is_valid_elsewhere("example_block")
                if not ex_absent:
                    item_diags.append(
                        "No examples extracted despite configured example_block selector"
                    )

    payload = {
        "dict_id": source.id,
        "label": source.label,
        "tier": source.tier,
        "cache_version": source.effective_cache_version(),
        "raw_sqlite_path": str(sqlite_path),
        "config_warnings": config_warnings,
        "selector_summary": selector_summary,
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
    for warn in config_warnings:
        typer.secho(f"  [!] Config: {warn}", fg=typer.colors.YELLOW)
    if selector_summary:
        typer.echo("  Selector Summary:")
        for sel_key, info in selector_summary.items():
            st = info["status"]
            if st == "ok":
                tag, color = "OK", typer.colors.GREEN
            elif st in {"entry_absent_some", "entry_absent_all_tested"}:
                tag, color = "VALID (some entries lack data)", typer.colors.CYAN
            else:
                tag, color = "NEVER MATCHED", typer.colors.RED
            typer.secho(f"    - {sel_key}: [{tag}] {info['note']}", fg=color)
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
        for absent in item.get("absent_in_entry") or []:
            typer.secho(f"  [~] {absent}", fg=typer.colors.CYAN)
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
    from ankiloom.anki.model_schema import _atomic_write_json, fetch_live_model_schema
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
            if export_schema is not None:
                exported = await fetch_live_model_schema(client, model, timeout=cfg.anki.timeout_sec)
                if exported is None:
                    raise KeyError(f"Unable to fetch schema for Note Type '{model}'")
                fields = list(exported.get("fields") or [])
                card_templates = [str(t.get("Name") or "") for t in (exported.get("templates") or [])]
                out["selected_model"] = {
                    "name": model,
                    "fields": fields,
                    "default_dedup_field": fields[0] if fields else None,
                    "card_templates": card_templates,
                }
                out["exported_schema"] = exported
            else:
                fields = await client.model_field_names(model)
                templates = await client.model_templates(model)
                out["selected_model"] = {
                    "name": model,
                    "fields": fields,
                    "default_dedup_field": fields[0] if fields else None,
                    "card_templates": list(templates.keys()),
                }
        return out

    try:
        data = asyncio.run(_fetch())
    except (AnkiOfflineError, AnkiRpcError, KeyError, TimeoutError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    if export_schema is not None and "exported_schema" in data:
        _atomic_write_json(export_schema, data["exported_schema"])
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


# ---------------------------------------------------------------------------
# V1.6 User-Friendly Shortcut Commands (setup / start / doctor / adapt / check / anki-schema)
# ---------------------------------------------------------------------------


@app.command("setup")
def setup_workbench(
    dict_dir: Annotated[
        Path | None,
        typer.Argument(
            help="Directory containing .mdx/.mdd or .jsonl dictionaries (supports en/, ja/ subdirs); omit when using --demo"
        ),
    ] = None,
    lang: Annotated[
        str | None,
        typer.Option("--lang", "-l", help="Fallback language code when no language subdir is present"),
    ] = None,
    demo: Annotated[
        bool,
        typer.Option(
            "--demo",
            help="Install built-in copyright-free EN & JA demo dictionaries so you can try AnkiLoom without local MDX files",
        ),
    ] = False,
    reindex: Annotated[
        bool,
        typer.Option("--reindex", help="Force rebuilding Raw Layer SQLite indexes even if up to date"),
    ] = False,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Optional target config path (defaults to config.local.yaml)"),
    ] = None,
) -> None:
    """One-command setup: initialize config, scan & index dictionaries (or --demo), mount sources, and emit AI briefs."""
    from ruamel.yaml.comments import CommentedMap, CommentedSeq

    from ankiloom.config import load_config
    from ankiloom.config_manager import ConfigManager, to_double_quoted_rt
    from ankiloom.dict_engine.demo_dict import build_demo_dictionaries

    if not demo and dict_dir is None:
        typer.secho(
            'Missing dictionary directory. Pass a path (e.g. `uv run ankiloom setup "./MyDicts"`) '
            "or run `uv run ankiloom setup --demo` to try built-in sample dictionaries.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    if dict_dir is not None and not dict_dir.is_dir():
        typer.secho(f"Dictionary directory not found: {dict_dir}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    read_path, write_path, created_cfg, created_env = _ensure_local_config_initialized(config)
    cfg = load_config(write_path)
    data_root = Path("./data") if config is None else (write_path.parent / "data")
    dicts_out_dir = data_root / "dicts"
    dicts_out_dir.mkdir(parents=True, exist_ok=True)

    if demo:
        demo_specs = build_demo_dictionaries(dicts_out_dir)
        newly_mounted_demo: list[str] = []
        already_mounted_demo: list[str] = []

        def _mutate_demo_doc(doc: CommentedMap) -> None:
            dicts_node = doc.get("dictionaries")
            if not isinstance(dicts_node, CommentedMap):
                dicts_node = CommentedMap()
                doc["dictionaries"] = dicts_node

            for spec in demo_specs:
                group_node = dicts_node.get(spec.lang)
                if not isinstance(group_node, CommentedMap):
                    group_node = CommentedMap()
                    dicts_node[spec.lang] = group_node
                sources_seq = group_node.get("sources")
                if not isinstance(sources_seq, list):
                    sources_seq = CommentedSeq()
                    group_node["sources"] = sources_seq
                existing_in_doc = {
                    str(item.get("id"))
                    for item in sources_seq
                    if isinstance(item, dict) and item.get("id")
                }
                if spec.id in existing_in_doc:
                    already_mounted_demo.append(spec.id)
                else:
                    node = CommentedMap()
                    node["id"] = to_double_quoted_rt(spec.id)
                    node["label"] = to_double_quoted_rt(spec.label)
                    node["enabled"] = True
                    node["tier"] = to_double_quoted_rt("L1_JSON")
                    node["trigger_mode"] = to_double_quoted_rt("always")
                    node["raw_sqlite_path"] = to_double_quoted_rt(spec.sqlite_path.as_posix())
                    node["parser_version"] = to_double_quoted_rt("1.0.0")
                    sources_seq.append(node)
                    newly_mounted_demo.append(spec.id)

                fp = group_node.get("field_priority")
                if not isinstance(fp, CommentedMap):
                    fp = CommentedMap()
                    group_node["field_priority"] = fp
                for fkey in ("ipa", "word_audio", "definition", "examples"):
                    seq = fp.get(fkey)
                    if not isinstance(seq, list):
                        seq = CommentedSeq()
                        fp[fkey] = seq
                    if not seq:
                        seq.append(to_double_quoted_rt(spec.id))

        mgr = ConfigManager(write_path, read_path=read_path or write_path)
        mgr.mutate_yaml_sync(_mutate_demo_doc, fallback_config=cfg)

        typer.echo(f"\nDemo setup complete -> {write_path}")
        if created_cfg:
            typer.echo(f"  Created config: {write_path}")
        if created_env:
            typer.echo(f"  Created env template: {write_path.parent / '.env'}")
        for spec in demo_specs:
            typer.echo(
                f"  [demo] {spec.id} ({spec.lang}) -> {spec.sqlite_path} "
                f"({spec.entry_count} entries, {spec.alias_count} aliases; "
                f"sample words: {', '.join(spec.sample_words)})"
            )
        typer.echo(
            f"  Mounted: newly_mounted={len(newly_mounted_demo)}, "
            f"already_mounted={len(already_mounted_demo)}"
        )
        typer.echo("\nNext steps:")
        typer.echo("  1. Start workbench: uv run ankiloom start")
        typer.echo("  2. Open http://127.0.0.1:8766 and try importing: ephemeral, serendipity (or 刹那 for JA)")
        typer.echo('  3. Later, add your own dictionaries via: uv run ankiloom setup "./MyDicts"')
        return

    assert dict_dir is not None
    fallback_lang = (lang or cfg.runtime.default_lang or "en").strip().lower() or "en"
    known_langs = (
        set(_KNOWN_LANG_CODES)
        | set(cfg.dictionaries.languages())
        | {k.strip().lower() for k in cfg.anki.mappings}
    )

    # Recursively discover .mdx / .jsonl / .ndjson files (skip hidden paths)
    discovered: list[Path] = []
    for path in sorted(dict_dir.rglob("*")):
        if not path.is_file():
            continue
        if any(part.startswith(".") for part in path.relative_to(dict_dir).parts):
            continue
        if path.suffix.lower() in {".mdx", ".jsonl", ".ndjson"}:
            discovered.append(path)

    if not discovered:
        typer.secho(
            f"No .mdx or .jsonl dictionaries found under: {dict_dir}",
            fg=typer.colors.YELLOW,
        )

    # Track already-mounted sources by resolved sqlite path and by id for idempotency
    existing_ids: set[str] = set()
    existing_by_sqlite: dict[Path, tuple[str, str]] = {}
    for l_code, group in cfg.dictionaries.items():
        for src in group.sources:
            existing_ids.add(src.id)
            try:
                existing_by_sqlite[Path(src.raw_sqlite_path).expanduser().resolve()] = (
                    l_code,
                    src.id,
                )
            except OSError:
                pass

    new_sources_by_lang: dict[str, list[dict[str, Any]]] = {}
    indexed_count = 0
    skipped_index_count = 0
    mounted_count = 0
    already_mounted_count = 0
    generated_briefs: list[tuple[str, Path]] = []

    for src_file in discovered:
        detected_lang = _detect_lang_from_path(
            src_file, dict_dir, fallback_lang=fallback_lang, known_langs=known_langs
        )
        parent_name = (
            src_file.parent.name
            if src_file.parent != dict_dir and src_file.parent.name.lower() not in known_langs
            else ""
        )
        base_slug = _slugify_dict_id(src_file.stem, secondary=parent_name, lang=detected_lang)

        # Check whether this exact dictionary's default SQLite target is already mounted
        candidate_sqlite = (dicts_out_dir / f"{base_slug}.sqlite").resolve()
        existing_match = existing_by_sqlite.get(candidate_sqlite)
        if existing_match is not None:
            dict_id = existing_match[1]
            sqlite_path = dicts_out_dir / f"{dict_id}.sqlite"
            already_mounted = True
        else:
            dict_id = base_slug
            suffix_num = 2
            while dict_id in existing_ids:
                dict_id = f"{base_slug}_{suffix_num}"
                suffix_num += 1
            sqlite_path = dicts_out_dir / f"{dict_id}.sqlite"
            already_mounted = False

        is_jsonl = src_file.suffix.lower() in {".jsonl", ".ndjson"}
        dict_title = src_file.stem

        if is_jsonl:
            src_mtime = src_file.stat().st_mtime
            if sqlite_path.is_file() and not reindex and sqlite_path.stat().st_mtime >= src_mtime:
                skipped_index_count += 1
                typer.echo(f"  [skip] {dict_id} ({detected_lang}) SQLite index is up to date")
            else:
                report = import_jsonl_to_sqlite(src_file, sqlite_path, dict_title=dict_title)
                if report.entry_count == 0:
                    typer.secho(
                        f"  [warn] Skipping invalid JSONL '{src_file.name}': "
                        "0 valid Standard JSONL entries (see docs/JSONL_SCHEMA.md)",
                        fg=typer.colors.YELLOW,
                    )
                    _echo_jsonl_import_errors(report, max_show=5)
                    continue
                if lang is None and src_file.parent == dict_dir and report.detected_langs:
                    detected_lang = report.detected_langs[0]
                indexed_count += 1
                typer.echo(
                    f"  [index] {dict_id} ({detected_lang}) L1 JSONL -> {sqlite_path} "
                    f"(entries={report.entry_count}, aliases={report.alias_count}, skipped={report.skipped_count})"
                )
                _echo_jsonl_import_errors(report, max_show=5)
        else:
            mdx_probe = MDXReader(src_file).probe()
            if not mdx_probe.supported:
                typer.secho(
                    f"  [warn] Skipping unsupported MDX '{src_file.name}': {mdx_probe.note}",
                    fg=typer.colors.YELLOW,
                )
                continue
            dict_title = (mdx_probe.title or src_file.stem).strip() or src_file.stem
            selected_mdds = _select_mdds_for_setup(src_file)
            latest_src_mtime = max(
                [src_file.stat().st_mtime, *(m.stat().st_mtime for m in selected_mdds)]
            )
            if (
                sqlite_path.is_file()
                and not reindex
                and sqlite_path.stat().st_mtime >= latest_src_mtime
            ):
                skipped_index_count += 1
                typer.echo(f"  [skip] {dict_id} ({detected_lang}) SQLite index is up to date")
            else:
                stats = build_raw_sqlite(
                    src_file,
                    sqlite_path,
                    mdd_paths=selected_mdds if selected_mdds else None,
                    include_mdd=bool(selected_mdds),
                )
                indexed_count += 1
                typer.echo(
                    f"  [index] {dict_id} ({detected_lang}) -> {sqlite_path} "
                    f"(entries={stats.entry_count}, media={stats.media_count}, {stats.elapsed_sec:.2f}s)"
                )

        if already_mounted:
            already_mounted_count += 1
            continue

        # Detect companion CSS/JS assets folder for Raw HTML Escape Hatch
        has_companion_assets = any(
            p.is_file() and p.suffix.lower() in {".css", ".js"}
            for p in src_file.parent.iterdir()
        )
        assets_dir_val = src_file.parent.as_posix() if has_companion_assets else None

        existing_ids.add(dict_id)
        existing_by_sqlite[sqlite_path.resolve()] = (detected_lang, dict_id)
        mounted_count += 1

        entry_spec: dict[str, Any] = {
            "id": dict_id,
            "label": dict_title,
            "enabled": True,
            "tier": "L1_JSON" if is_jsonl else "L2_CSS",
            "trigger_mode": "always" if is_jsonl else "on_demand",
            "raw_sqlite_path": sqlite_path.as_posix(),
            "parser_version": "1.0.0",
        }
        if not is_jsonl:
            entry_spec["selectors"] = {}
        if assets_dir_val:
            entry_spec["assets_dir"] = assets_dir_val

        new_sources_by_lang.setdefault(detected_lang, []).append(entry_spec)

        # Auto-generate AI adaptation brief for newly mounted MDX dictionaries
        if not is_jsonl:
            try:
                brief_path, _samples, _prompt, _rid = _generate_ai_brief_file(
                    sqlite_path,
                    dict_id=dict_id,
                    label=dict_title,
                    lang=detected_lang,
                    role="always",
                    default_out_dir=data_root,
                )
                generated_briefs.append((dict_id, brief_path))
            except Exception as exc:
                typer.secho(
                    f"  [warn] Could not generate AI brief for '{dict_id}': {exc}",
                    fg=typer.colors.YELLOW,
                )

    def _mutate_doc(doc: CommentedMap) -> None:
        storage_node = doc.get("storage")
        if not isinstance(storage_node, CommentedMap):
            storage_node = CommentedMap()
            doc["storage"] = storage_node
        storage_node["dict_dir"] = to_double_quoted_rt(dict_dir.as_posix())

        if not new_sources_by_lang:
            return
        dicts_node = doc.get("dictionaries")
        if not isinstance(dicts_node, CommentedMap):
            dicts_node = CommentedMap()
            doc["dictionaries"] = dicts_node

        for l_code, entries in new_sources_by_lang.items():
            group_node = dicts_node.get(l_code)
            if not isinstance(group_node, CommentedMap):
                group_node = CommentedMap()
                dicts_node[l_code] = group_node
            sources_seq = group_node.get("sources")
            if not isinstance(sources_seq, list):
                sources_seq = CommentedSeq()
                group_node["sources"] = sources_seq
            existing_in_doc = {
                str(item.get("id"))
                for item in sources_seq
                if isinstance(item, dict) and item.get("id")
            }
            for spec in entries:
                if spec["id"] in existing_in_doc:
                    continue
                node = CommentedMap()
                for k, v in spec.items():
                    node[k] = (
                        CommentedMap()
                        if (k == "selectors" and v == {})
                        else to_double_quoted_rt(v)
                    )
                sources_seq.append(node)

            if not isinstance(group_node.get("field_priority"), CommentedMap):
                fp = CommentedMap()
                for fkey in ("ipa", "word_audio", "definition", "examples"):
                    fp[fkey] = CommentedSeq()
                group_node["field_priority"] = fp

    mgr = ConfigManager(write_path, read_path=read_path or write_path)
    mgr.mutate_yaml_sync(_mutate_doc, fallback_config=cfg)

    typer.echo(f"\nSetup complete -> {write_path}")
    if created_cfg:
        typer.echo(f"  Created config: {write_path}")
    if created_env:
        typer.echo(f"  Created env template: {write_path.parent / '.env'}")
    typer.echo(
        f"  Dictionaries: indexed={indexed_count}, skipped_up_to_date={skipped_index_count}, "
        f"newly_mounted={mounted_count}, already_mounted={already_mounted_count}"
    )
    if generated_briefs:
        typer.echo("  AI adaptation briefs auto-generated (no need to re-run `adapt`):")
        for _did, bp in generated_briefs:
            typer.echo(f"    - {bp}")
    typer.echo("\nNext steps:")
    typer.echo("  1. Start workbench: uv run ankiloom start")
    if generated_briefs:
        first_id = generated_briefs[0][0]
        typer.echo(
            "  2. Send the generated ./data/ai_brief_<id>.txt file(s) to any AI, paste `selectors`/`field_transforms` "
            "under the matching source and `field_priority` under `dictionaries.<lang>` in config.local.yaml."
        )
        typer.echo(f'  3. Verify selectors: uv run ankiloom check "{first_id}" --json')
    else:
        typer.echo('  2. Re-generate an AI brief when needed: uv run ankiloom adapt "<dict_id>"')


@app.command("start")
def start_workbench(
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Optional path to config.local.yaml"),
    ] = None,
    host: Annotated[str | None, typer.Option("--host", help="Bind host")] = None,
    port: Annotated[int | None, typer.Option("--port", "-p", help="Bind port")] = None,
    rebuild: Annotated[
        bool,
        typer.Option("--rebuild", help="Force rebuilding frontend/dist before starting"),
    ] = False,
    no_build: Annotated[
        bool,
        typer.Option("--no-build", help="Skip checking or building frontend/dist"),
    ] = False,
) -> None:
    """Start the AnkiLoom workbench (auto-builds frontend if needed, auto-provisions Anki when online)."""
    from ankiloom.anki.client import AnkiOfflineError, AnkiRpcError
    from ankiloom.anki.provisioner import AnkiProvisioner
    from ankiloom.api.app import create_app
    from ankiloom.config import load_config

    cfg = load_config(config)
    frontend_dir = _resolve_frontend_dir()

    if not no_build and _needs_frontend_build(frontend_dir, rebuild=rebuild):
        npm_bin = shutil.which("npm")
        pkg_json = frontend_dir / "package.json"
        if npm_bin and pkg_json.is_file():
            typer.echo("Building frontend static bundle...")
            if not (frontend_dir / "node_modules").is_dir():
                _run_subprocess([npm_bin, "ci"], cwd=frontend_dir)
            _run_subprocess([npm_bin, "run", "build"], cwd=frontend_dir)
        else:
            typer.secho(
                "Frontend build skipped (npm not found or frontend/package.json missing). "
                "Run `cd frontend && npm ci && npm run build` manually if needed.",
                fg=typer.colors.YELLOW,
            )

    if cfg.anki.auto_provision and cfg.anki.delivery_mode != "apkg":
        client = _create_anki_client(cfg.anki)

        async def _try_provision() -> str:
            try:
                await asyncio.wait_for(client.version(), timeout=1.5)
            except (TimeoutError, AnkiOfflineError, AnkiRpcError):
                return "offline"
            prov = AnkiProvisioner(cfg.anki, client)
            res = await prov.ensure_ready()
            if res.created_decks or res.created_models:
                return f"created decks={res.created_decks}, models={res.created_models}"
            return "ready"

        prov_status = asyncio.run(_try_provision())
        if prov_status == "offline":
            note = (
                "Hybrid mode will use APKG export until Anki is opened."
                if cfg.anki.delivery_mode == "hybrid"
                else "Start Anki Desktop to enable direct push."
            )
            typer.echo(f"AnkiConnect offline ({cfg.anki.connect_url}). {note}")
        elif prov_status != "ready":
            typer.echo(f"Anki initialized: {prov_status}")

    bind_host = host or cfg.runtime.host
    bind_port = port or cfg.runtime.port
    fastapi_app = create_app(cfg, config_path=config)

    local_host = "127.0.0.1" if bind_host in {"0.0.0.0", "::"} else bind_host
    typer.echo(f"AnkiLoom workbench -> http://{local_host}:{bind_port}")
    lan_ip = _detect_lan_ip()
    if lan_ip:
        if bind_host in {"0.0.0.0", "::"}:
            typer.echo(f"LAN / Mobile URL   -> http://{lan_ip}:{bind_port}")
        else:
            typer.echo(
                f"LAN / Mobile tip   -> pass --host 0.0.0.0 to open http://{lan_ip}:{bind_port} on phone"
            )
    _run_uvicorn(fastapi_app, host=bind_host, port=bind_port)


@app.command("doctor")
def doctor_check(
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Optional path to config.local.yaml"),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON diagnostics"),
    ] = False,
) -> None:
    """One-click environment & connectivity diagnostics (uv, node, ffmpeg, config, dicts, Anki, LLM, TTS)."""
    from ankiloom.anki.delivery import DeliveryStateService
    from ankiloom.api.routes import _probe_dict_sqlite_sync
    from ankiloom.config import load_config, resolve_config_paths

    started = time.perf_counter()
    uv_bin = shutil.which("uv")
    node_bin = shutil.which("node")
    npm_bin = shutil.which("npm")
    ffmpeg_bin = detect_ffmpeg()

    env_checks = {
        "uv": {"status": "ok" if uv_bin else "error", "path": uv_bin},
        "node": {"status": "ok" if node_bin else "warn", "path": node_bin},
        "npm": {"status": "ok" if npm_bin else "warn", "path": npm_bin},
        "ffmpeg": {"status": "ok" if ffmpeg_bin else "warn", "path": ffmpeg_bin},
    }

    read_path, write_path = resolve_config_paths(config)
    config_error: str | None = None
    cfg = None
    try:
        cfg = load_config(config)
    except Exception as exc:
        config_error = str(exc)

    if cfg is None:
        report: dict[str, Any] = {
            "status": "error",
            "environment": env_checks,
            "config": {
                "status": "error",
                "path": str(read_path or write_path),
                "detail": config_error,
            },
        }
        if json_output:
            typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            typer.secho(f"Config validation error: {config_error}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    anki_client = _create_anki_client(cfg.anki)
    delivery = DeliveryStateService(cfg, anki_client)
    llm_client = _create_llm_client(cfg.llm)

    async def _run_probes() -> dict[str, Any]:
        async def _probe_anki() -> dict[str, Any]:
            t0 = time.perf_counter()
            state = await delivery.get(force=True)
            ms = int((time.perf_counter() - t0) * 1000)
            if state.configured_mode == "apkg":
                return {
                    "status": "ok",
                    "configured_mode": state.configured_mode,
                    "mode_source": state.mode_source,
                    "effective_channel": state.effective_channel,
                    "latency_ms": 0,
                    "detail": state.reason,
                }
            if state.anki_online:
                return {
                    "status": "ok",
                    "configured_mode": state.configured_mode,
                    "mode_source": state.mode_source,
                    "effective_channel": state.effective_channel,
                    "api_version": state.api_version,
                    "latency_ms": ms,
                    "detail": state.reason,
                }
            return {
                "status": "warn" if state.configured_mode == "hybrid" else "error",
                "configured_mode": state.configured_mode,
                "mode_source": state.mode_source,
                "effective_channel": state.effective_channel,
                "latency_ms": ms,
                "detail": state.reason,
            }

        async def _probe_tts() -> dict[str, Any]:
            if not cfg.tts.enabled:
                return {"status": "warn", "detail": "TTS disabled in config"}
            try:
                Path(cfg.storage.tts_cache_dir).mkdir(parents=True, exist_ok=True)
                return {
                    "status": "ok",
                    "engine": cfg.tts.default_engine,
                    "detail": f"Writable cache: {cfg.storage.tts_cache_dir}",
                }
            except OSError as exc:
                return {"status": "error", "detail": str(exc)}

        async def _probe_dict(lang_code: str, src: Any) -> dict[str, Any]:
            status, detail = await asyncio.to_thread(_probe_dict_sqlite_sync, src.raw_sqlite_path)
            return {
                "id": src.id,
                "lang": lang_code,
                "label": src.label,
                "tier": src.tier,
                "status": status,
                "detail": detail,
            }

        async def _probe_llm(name: str) -> dict[str, Any]:
            try:
                return await asyncio.wait_for(
                    llm_client.probe_provider(name, timeout_sec=2.5), timeout=2.8
                )
            except TimeoutError:
                return {"id": name, "name": name, "status": "error", "detail": "Timed out (>2.5s)"}

        provider_names = list(cfg.llm.providers.keys())
        enabled_dicts = cfg.dictionaries.all_enabled_sources_with_lang()
        results = await asyncio.gather(
            _probe_anki(),
            _probe_tts(),
            *[_probe_llm(n) for n in provider_names],
            *[_probe_dict(l_code, s) for l_code, s in enabled_dicts],
        )
        anki_res = results[0]
        tts_res = results[1]
        llm_res = list(results[2 : 2 + len(provider_names)])
        dict_res = list(results[2 + len(provider_names) :])
        return {
            "anki": anki_res,
            "tts": tts_res,
            "llm_providers": llm_res,
            "dictionaries": dict_res,
        }

    probed = asyncio.run(_run_probes())
    mapping_warnings: list[str] = []
    for map_lang, mapping in cfg.anki.mappings.items():
        reloom_set = set(mapping.reloom_updatable_fields)
        empty_fields = [k for k, v in mapping.fields.items() if not str(v).strip()]
        if empty_fields:
            in_reloom = [k for k in empty_fields if k in reloom_set]
            if in_reloom:
                mapping_warnings.append(
                    f"anki.mappings.{map_lang}: empty field template(s) {in_reloom} are also in "
                    "reloom_updatable_fields (skipped safely during Re-loom, please remove them from both)"
                )
            non_reloom = [k for k in empty_fields if k not in reloom_set]
            if non_reloom:
                mapping_warnings.append(
                    f"anki.mappings.{map_lang}: empty field template(s) {non_reloom} in `fields` — "
                    "private/unmanaged Anki fields should simply be omitted from `fields`"
                )

    all_statuses = [
        env_checks["uv"]["status"],
        probed["anki"]["status"],
        probed["tts"]["status"],
        *(item["status"] for item in probed["dictionaries"]),
    ]
    if all(s == "ok" for s in all_statuses):
        overall = "warn" if mapping_warnings else "ok"
    elif any(s == "error" for s in all_statuses):
        overall = "degraded"
    else:
        overall = "warn"

    payload = {
        "status": overall,
        "total_latency_ms": int((time.perf_counter() - started) * 1000),
        "environment": env_checks,
        "config": {
            "status": "ok",
            "path": str(read_path or write_path),
            "delivery_mode": cfg.anki.delivery_mode,
            "delivery_mode_source": cfg.anki.delivery_mode_source,
        },
        "mapping_warnings": mapping_warnings,
        **probed,
    }

    if json_output:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    typer.echo(f"AnkiLoom Doctor [{overall.upper()}] ({payload['total_latency_ms']}ms)")
    typer.echo(
        f"  Config : OK ({payload['config']['path']} | delivery_mode={cfg.anki.delivery_mode} [{cfg.anki.delivery_mode_source}])"
    )
    for warn in mapping_warnings:
        typer.secho(f"  [!] Mapping: {warn}", fg=typer.colors.YELLOW)
    for tool_name, info in env_checks.items():
        tag = info["status"].upper()
        typer.echo(f"  {tool_name:6s} : {tag} ({info['path'] or 'not found'})")
    typer.echo(f"  Anki   : {probed['anki']['status'].upper()} - {probed['anki']['detail']}")
    typer.echo(f"  TTS    : {probed['tts']['status'].upper()} - {probed['tts']['detail']}")
    if probed["dictionaries"]:
        typer.echo(f"  Dicts  ({len(probed['dictionaries'])}):")
        for d in probed["dictionaries"]:
            typer.echo(f"    - [{d['status'].upper()}] {d['id']} ({d['lang']}/{d['tier']}): {d['detail']}")
    else:
        typer.echo(
            '  Dicts  : none configured (run `uv run ankiloom setup "<dict_dir>"` '
            "or `uv run ankiloom setup --demo`)"
        )
    if probed["llm_providers"]:
        typer.echo(f"  LLMs   ({len(probed['llm_providers'])}):")
        for p in probed["llm_providers"]:
            typer.echo(f"    - [{p['status'].upper()}] {p.get('name', p.get('id'))}: {p.get('detail', '')}")


@app.command("adapt")
def adapt_dict(
    dict_id: Annotated[str, typer.Argument(help="Dictionary source id configured in YAML")],
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Optional path to config.local.yaml"),
    ] = None,
    lang: Annotated[
        str | None,
        typer.Option("--lang", "-l", help="Optional language group code"),
    ] = None,
    role: Annotated[
        str | None,
        typer.Option("--role", help="Override target trigger mode (always | on_demand | fallback)"),
    ] = None,
    words: Annotated[
        list[str] | None,
        typer.Option("--word", "-w", help="Optional explicit headwords to sample"),
    ] = None,
    max_chars: Annotated[
        int,
        typer.Option("--max-chars", help="Max compacted HTML characters per sample"),
    ] = 4500,
    out: Annotated[
        Path | None,
        typer.Option("--out", "-o", help="Output prompt file path"),
    ] = None,
) -> None:
    """Shortcut for `ai-brief`: look up sqlite/lang/label by dict_id and generate an AI selector prompt."""
    from ankiloom.config import load_config

    cfg = load_config(config)
    found = _find_source_with_lang(cfg, dict_id, lang=lang)
    if found is None:
        typer.secho(
            f"Dictionary id '{dict_id}' not found in configuration"
            + (f" for lang '{lang}'" if lang else ""),
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)
    resolved_lang, source = found
    sqlite_path = Path(source.raw_sqlite_path)
    if not sqlite_path.is_file():
        typer.secho(
            f"Raw SQLite file not found for '{dict_id}': {sqlite_path}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    target_role = role or source.trigger_mode or "always"
    if target_role not in {"always", "on_demand", "fallback"}:
        target_role = "always"

    try:
        out_path, samples, prompt_text, resolved_id = _generate_ai_brief_file(
            sqlite_path,
            dict_id=source.id,
            label=source.label,
            lang=resolved_lang,
            role=target_role,
            words=words,
            max_chars=max_chars,
            out=out,
        )
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    sampled_summary = ", ".join(
        f"{s.headword} ({s.original_chars}->{len(s.compacted_html)} chars)" for s in samples
    )
    typer.echo(
        f"Generated AI brief for '{source.id}' ({resolved_lang}) -> {out_path} "
        f"({len(prompt_text)} chars)"
    )
    typer.echo(f"  Sampled headwords: {sampled_summary}")
    typer.echo(f'  Verify after editing YAML: uv run ankiloom check "{resolved_id}"')


@app.command("check")
def check_dict(
    dict_id: Annotated[str, typer.Argument(help="Dictionary source id configured in YAML")],
    headwords: Annotated[
        list[str] | None,
        typer.Argument(help="Optional headwords to test (auto-picks representative words if omitted)"),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Optional path to config.local.yaml"),
    ] = None,
    lang: Annotated[
        str | None,
        typer.Option("--lang", "-l", help="Optional language group code"),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON output"),
    ] = False,
) -> None:
    """Shortcut for `test-parse`: verify selectors on given words or auto-sampled representative words."""
    from ankiloom.config import load_config

    cfg = load_config(config)
    found = _find_source_with_lang(cfg, dict_id, lang=lang)
    if found is None:
        typer.secho(
            f"Dictionary id '{dict_id}' not found in configuration"
            + (f" for lang '{lang}'" if lang else ""),
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    resolved_lang, source = found
    sqlite_path = Path(source.raw_sqlite_path)
    if not sqlite_path.is_file():
        typer.secho(
            f"Raw SQLite index not found for '{dict_id}': {sqlite_path}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    target_words = list(headwords) if headwords else []
    if not target_words:
        target_words = pick_representative_headwords(sqlite_path, count=3, lang=resolved_lang)
    if not target_words:
        typer.secho(
            f"No sample headwords found in '{sqlite_path}'",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    test_parse(
        dict_id=dict_id,
        headwords=target_words,
        config=config,
        lang=resolved_lang,
        json_output=json_output,
    )


@app.command("anki-schema")
def export_anki_schema_cmd(
    lang: Annotated[
        str | None,
        typer.Option(
            "--lang",
            "-l",
            help="Target language mapping in config (reads anki.mappings.<lang>.note_type & writes back schema_file; defaults to runtime.default_lang)",
        ),
    ] = None,
    model: Annotated[
        str | None,
        typer.Option(
            "--model",
            "-m",
            help="Explicit Anki Note Type name (from Anki 'Manage Note Types') to export instead of mapping.note_type",
        ),
    ] = None,
    no_save: Annotated[
        bool,
        typer.Option(
            "--no-save",
            help="Export the schema JSON file only without updating schema_file in config.local.yaml",
        ),
    ] = False,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Optional path to config.local.yaml"),
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option("--out", "-o", help="Optional schema JSON output path (defaults to data/anki_schema/<slug>.json)"),
    ] = None,
) -> None:
    """Export exact Anki Note Type schema (model_id, ordered fields, card templates & CSS) for cloud/offline APKG export."""
    from ruamel.yaml.comments import CommentedMap

    from ankiloom.anki.client import AnkiOfflineError, AnkiRpcError
    from ankiloom.anki.model_schema import (
        _atomic_write_json,
        fetch_live_model_schema,
        schema_slug,
    )
    from ankiloom.config import load_config
    from ankiloom.config_manager import ConfigManager, to_double_quoted_rt

    read_path, write_path, _created_cfg, _created_env = _ensure_local_config_initialized(config)
    cfg = load_config(write_path)
    target_lang = (lang or cfg.runtime.default_lang or "en").strip().lower() or "en"
    mapping = cfg.anki.mapping_for_lang(target_lang)
    explicit_model = (model or "").strip()
    note_type = (explicit_model or mapping.note_type or "").strip()
    if not note_type:
        typer.secho(f"No note_type configured for lang '{target_lang}'", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    source_note = (
        f"--model override (anki.mappings.{target_lang}.note_type='{mapping.note_type}')"
        if explicit_model
        else f"anki.mappings.{target_lang}.note_type in {write_path}"
    )
    typer.echo(f"Resolved Note Type: '{note_type}' (lang='{target_lang}', source={source_note})")

    if note_type == "AnkiLoom_Basic":
        typer.secho(
            "Note: Built-in 'AnkiLoom_Basic' already has a fixed built-in schema; "
            "`anki-schema` is normally only needed for your own custom Anki Note Types.",
            fg=typer.colors.YELLOW,
        )

    client = _create_anki_client(cfg.anki)

    async def _fetch() -> dict[str, Any]:
        models = await client.model_names()
        if models and note_type not in models:
            raise KeyError(f"Note Type '{note_type}' not found in Anki (available: {models})")
        exported = await fetch_live_model_schema(client, note_type, timeout=cfg.anki.timeout_sec)
        if exported is None:
            raise KeyError(f"Unable to fetch schema for Note Type '{note_type}'")
        return exported

    try:
        exported_schema = asyncio.run(_fetch())
    except (AnkiOfflineError, AnkiRpcError, KeyError, TimeoutError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    if out is not None:
        schema_path = out
    else:
        schema_dir = Path(cfg.storage.anki_schema_cache_dir).expanduser()
        schema_path = schema_dir / f"{schema_slug(note_type)}.json"

    _atomic_write_json(schema_path, exported_schema)

    typer.echo(
        f"Exported Note Type schema '{note_type}' (model_id={exported_schema.get('model_id')}, "
        f"fields={len(exported_schema.get('fields') or [])}, "
        f"card_templates={len(exported_schema.get('templates') or [])}) -> {schema_path}"
    )

    if no_save:
        typer.echo("Skipped updating config.local.yaml (--no-save).")
        return

    if explicit_model and mapping.note_type and explicit_model != mapping.note_type:
        typer.secho(
            f"Warning: --model '{explicit_model}' differs from configured "
            f"anki.mappings.{target_lang}.note_type ('{mapping.note_type}'). "
            f"Update `note_type: \"{explicit_model}\"` in {write_path} (or pass --no-save to export without writing config).",
            fg=typer.colors.YELLOW,
        )

    def _mutate_schema_file(doc: CommentedMap) -> None:
        anki_node = doc.get("anki")
        if not isinstance(anki_node, CommentedMap):
            anki_node = CommentedMap()
            doc["anki"] = anki_node
        mappings_node = anki_node.get("mappings")
        if not isinstance(mappings_node, CommentedMap):
            mappings_node = CommentedMap()
            anki_node["mappings"] = mappings_node
        lang_node = mappings_node.get(target_lang)
        if not isinstance(lang_node, CommentedMap):
            lang_node = CommentedMap()
            lang_node["deck"] = to_double_quoted_rt(mapping.deck)
            lang_node["note_type"] = to_double_quoted_rt(note_type)
            lang_node["dedup_field"] = to_double_quoted_rt(mapping.dedup_field)
            mappings_node[target_lang] = lang_node
        lang_node["schema_file"] = to_double_quoted_rt(schema_path.as_posix())

    mgr = ConfigManager(write_path, read_path=read_path or write_path)
    mgr.mutate_yaml_sync(_mutate_schema_file, fallback_config=cfg)

    typer.echo(f"Updated anki.mappings.{target_lang}.schema_file in {write_path}")


def main() -> None:
    app()
