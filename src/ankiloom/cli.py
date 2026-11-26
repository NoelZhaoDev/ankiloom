from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from ankiloom.dict_engine.raw_index import RawDictStore, build_raw_sqlite

app = typer.Typer(
    name="ankiloom",
    help="AnkiLoom local card-making workbench CLI",
    no_args_is_help=True,
)


@app.command("index")
def index_dict(
    mdx_path: Annotated[Path, typer.Argument(help="Path to source .mdx dictionary file")],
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
    """Build a lossless Raw Layer SQLite index from .mdx / .mdd files."""
    stats = build_raw_sqlite(
        mdx_path,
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


@app.command("dump-raw")
def dump_raw(
    sqlite_path: Annotated[Path, typer.Argument(help="Path to Raw Layer SQLite index")],
    headword: Annotated[str, typer.Argument(help="Headword to export clean raw HTML for")],
    out: Annotated[
        Path | None,
        typer.Option("--out", "-o", help="Optional output HTML file path (prints to stdout if omitted)"),
    ] = None,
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

    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(result.html, encoding="utf-8")
        typer.echo(f"Exported raw HTML for '{result.resolved_key}' -> {out}")
    else:
        typer.echo(result.html)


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
    import asyncio

    from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError
    from ankiloom.anki.provisioner import AnkiProvisioner
    from ankiloom.config import load_config

    cfg = load_config(config)
    client = AnkiConnectClient(cfg.anki)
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
