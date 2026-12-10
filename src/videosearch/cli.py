from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from videosearch.connectors.opencli_and_ads import (
    MetaAdLibraryConnector,
    OpenCLISocialConnector,
    TikTokTopAdsConnector,
)
from videosearch.connectors.sources import (
    BilibiliPublicConnector,
    YtDlpUniversalConnector,
    load_candidates_from_json_file,
)
from videosearch.connectors.stream_resolvers import resolve_any_single_video_url
from videosearch.core.database import init_db
from videosearch.core.deps import session_scope
from videosearch.repositories.entity_repo import promoted_entity_repo
from videosearch.repositories.video_repo import video_repo, viral_eval_repo
from videosearch.schemas.domain import CreativeAnalysisPayload
from videosearch.services.analysis.service import (
    commit_analysis_to_db,
    discover_with_adaptive_replenish,
    refresh_watch_72h_queue,
    synthesize_viral_insights,
)
from videosearch.services.collection.service import run_funnel_ingestion
from videosearch.services.export.service import export_remake_kit, export_videos_to_excel
from videosearch.services.grounding.service import (
    EntityGalleryAuditPayload,
    apply_entity_gallery_audit,
    build_entity_audit_contact_sheet,
    ground_app_entity,
    ground_physical_product_by_query,
    ground_physical_product_from_url,
    try_audit_entity_via_external_vlm,
)
from videosearch.services.media_health.service import audit_and_heal_database_assets
from videosearch.services.video.service import enrich_video_asr_ocr_qr

app = typer.Typer(
    name="videosearch",
    help="VideoSearch CLI: Viral short-video hunter, anti-guessing entity grounder, and original 3-view / App UI pack engine.",
    no_args_is_help=True,
)
console = Console()


@app.command("init-db")
def cmd_init_db() -> None:
    """Initialize SQLite WAL database (9 SQLAlchemy 2.0 ORM tables + FTS5 full-text index)."""
    init_db()
    console.print("[bold green]Database initialized successfully (9 ORM tables + FTS5 ready).[/bold green]")


@app.command("hunt")
def cmd_hunt(
    query: str = typer.Option(..., "--query", "-q", help="Search keyword or topic"),
    source: str = typer.Option(
        "bilibili",
        "--source",
        "-s",
        help="bilibili | youtube | douyin | xiaohongshu | tiktok | meta_ads | tiktok_ads",
    ),
    category: Optional[str] = typer.Option(None, "--category", "-c", help="finance_microloan | short_drama | ecommerce_product"),
    limit: int = typer.Option(6, "--limit", "-n", help="Number of candidates to discover"),
    max_harvest: int = typer.Option(3, "--max-harvest", help="Max top viral items to download & extract"),
    min_tier: str = typer.Option("B", "--min-tier", help="Minimum viral tier gate: S | A | B | C"),
    max_rounds: int = typer.Option(2, "--max-rounds", help="Hunter adaptive query expansion rounds (1..3)"),
    no_download: bool = typer.Option(False, "--no-download", help="Skip MP4 download (metadata only)"),
) -> None:
    """Run 3-Stage Funnel: Hunter Adaptive Discovery -> Viral Gate -> Download, SenseVoice ASR, OCR, QR & Auto-Ground."""
    init_db()
    console.print(
        f"[cyan]Stage 1 Hunter Discovery:[/cyan] source={source} query='{query}' limit={limit} max_rounds={max_rounds}"
    )
    src = source.lower()
    diag: Optional[str] = None

    def _discover_once(q_term: str):
        nonlocal diag
        if src == "bilibili":
            return BilibiliPublicConnector().discover(q_term, limit=limit, seed_category=category)
        if src in ("douyin", "xiaohongshu", "xhs", "tiktok"):
            plat = "xiaohongshu" if src == "xhs" else src
            conn = OpenCLISocialConnector(platform=plat)
            res_c = conn.discover(q_term, limit=limit, seed_category=category)
            diag = conn.last_diagnostic
            return res_c
        if src in ("meta_ads", "meta_ad_library", "fb_ads"):
            conn_m = MetaAdLibraryConnector()
            res_c = conn_m.discover(q_term, limit=limit, seed_category=category)
            diag = conn_m.last_diagnostic
            return res_c
        if src in ("tiktok_ads", "tiktok_top_ads"):
            conn_t = TikTokTopAdsConnector()
            res_c = conn_t.discover(q_term, limit=limit, seed_category=category)
            diag = conn_t.last_diagnostic
            return res_c
        return YtDlpUniversalConnector().discover(
            q_term, limit=limit, seed_category=category, search_engine="ytsearch"
        )

    hunt_res = discover_with_adaptive_replenish(
        seed_query=query,
        discover_fn=_discover_once,
        category=category,
        min_tier=min_tier,
        max_harvest=max_harvest,
        max_rounds=max(1, min(3, max_rounds)),
    )
    candidates = hunt_res.candidates
    if len(hunt_res.queries_tried) > 1:
        console.print(f"[cyan]Hunter Expanded Queries:[/cyan] {' -> '.join(hunt_res.queries_tried)}")

    if not candidates:
        if diag:
            console.print(f"[yellow]Connector Notice ({src}): {diag}[/yellow]")
        console.print("[yellow]No candidates returned from connector.[/yellow]")
        raise typer.Exit(code=0)

    with session_scope() as db:
        summary = run_funnel_ingestion(
            db,
            candidates,
            query_prompt=f"{source}:{query}",
            min_viral_tier=min_tier,
            download_media=not no_download,
            max_harvest=max_harvest,
        )

    console.print(
        f"[bold green]Funnel Complete (Job {summary.job_id}):[/bold green] "
        f"Discovered={summary.discovered_count} | Passed Gate(>={min_tier})={summary.viral_passed_count} | "
        f"Filtered Low-Tier={summary.skipped_low_tier_count} | Video IDs={summary.harvested_video_ids}"
    )


@app.command("ingest-url")
def cmd_ingest_url(
    url: str = typer.Argument(..., help="Direct video URL (Bilibili / YouTube / Xiaohongshu / Douyin / TikTok / Meta Ads)"),
    category: Optional[str] = typer.Option(None, "--category", "-c"),
    landing_url: Optional[str] = typer.Option(None, "--landing-url", help="Optional seller website or landing URL"),
) -> None:
    """Ingest a single public video URL through the full media & grounding pipeline."""
    init_db()
    cand = resolve_any_single_video_url(url, seed_category=category)
    if not cand:
        console.print(f"[red]Failed to extract metadata from URL: {url}[/red]")
        raise typer.Exit(code=1)
    if landing_url:
        cand.landing_page_url = landing_url

    with session_scope() as db:
        summary = run_funnel_ingestion(
            db,
            [cand],
            query_prompt=f"url:{url}",
            min_viral_tier="C",
            download_media=True,
            max_harvest=1,
        )
    console.print(f"[green]Ingested video IDs: {summary.harvested_video_ids}[/green]")


@app.command("ingest-json")
def cmd_ingest_json(
    json_path: Path = typer.Argument(..., exists=True, help="JSON/JSONL batch file of candidates"),
    min_tier: str = typer.Option("B", "--min-tier"),
    max_harvest: int = typer.Option(20, "--max-harvest"),
    no_download: bool = typer.Option(False, "--no-download"),
) -> None:
    """Ingest a batch of ad/viral video records from JSON/JSONL."""
    init_db()
    candidates = load_candidates_from_json_file(json_path)
    with session_scope() as db:
        summary = run_funnel_ingestion(
            db,
            candidates,
            query_prompt=f"json:{json_path.name}",
            min_viral_tier=min_tier,
            download_media=not no_download,
            max_harvest=max_harvest,
        )
    console.print(
        f"[green]Batch ingested:[/green] Discovered={summary.discovered_count}, "
        f"Harvested={summary.harvested_video_ids}"
    )


@app.command("ground-product")
def cmd_ground_product(
    video_id: int = typer.Option(..., "--video-id", "-v"),
    url: str = typer.Option(..., "--url", "-u", help="Seller official website, Shopify product URL, or Bio Linktree"),
    note: str = typer.Option("卖家主页/官网穿透核验", "--note"),
) -> None:
    """Run 4-Tier anti-fragile product extractor & authentic master original 3-View + Real-Shot packager."""
    init_db()
    with session_scope() as db:
        video = video_repo.get_by_id(db, video_id)
        if not video:
            console.print(f"[red]Video {video_id} not found.[/red]")
            raise typer.Exit(code=1)
        ent = ground_physical_product_from_url(db, video, url, evidence_note=note)
        if not ent:
            console.print("[yellow]Could not resolve structured product from URL.[/yellow]")
            raise typer.Exit(code=1)
        console.print(
            f"[bold green]Grounded SKU:[/bold green] {ent.canonical_name} "
            f"(Brand={ent.brand_or_developer}, Confidence={ent.grounding_confidence:.2f})"
        )


@app.command("ground-query")
def cmd_ground_query(
    video_id: int = typer.Option(..., "--video-id", "-v"),
    query: str = typer.Option(..., "--query", "-q", help="Product model/name extracted from video OCR or speech"),
    brand: Optional[str] = typer.Option(None, "--brand", "-b", help="Brand clue if known"),
) -> None:
    """Auto-search official brand product page from video model clues, then run original 3-view & fallback grounding."""
    init_db()
    with session_scope() as db:
        video = video_repo.get_by_id(db, video_id)
        if not video:
            console.print(f"[red]Video {video_id} not found.[/red]")
            raise typer.Exit(code=1)
        ent = ground_physical_product_by_query(db, video, product_query=query, brand_hint=brand)
        if not ent:
            console.print(f"[yellow]Could not auto-discover official product page for '{brand or ''} {query}'.[/yellow]")
            raise typer.Exit(code=1)
        console.print(
            f"[bold green]Auto-Discovered & Grounded SKU:[/bold green] {ent.canonical_name} -> {ent.official_site_url}"
        )


@app.command("render-audit-sheet")
def cmd_render_audit_sheet(
    entity_id: int = typer.Option(..., "--entity-id", "-e"),
) -> None:
    """Render candidate original-image contact sheet for VLM / human non-product clutter screening."""
    init_db()
    with session_scope() as db:
        sheet = build_entity_audit_contact_sheet(db, entity_id)
        if not sheet:
            console.print(f"[red]No valid assets found for Entity #{entity_id}.[/red]")
            raise typer.Exit(code=1)
    console.print(f"[bold green]Audit contact sheet saved to:[/bold green] {sheet}")


@app.command("commit-image-audit")
def cmd_commit_image_audit(
    audit_file: Path = typer.Option(..., "--file", "-f", exists=True, help="JSON matching EntityGalleryAuditPayload"),
) -> None:
    """Apply VLM / Host-Agent non-product clutter rejection while keeping 100% unmodified original images."""
    init_db()
    payload = EntityGalleryAuditPayload.model_validate_json(audit_file.read_text(encoding="utf-8"))
    with session_scope() as db:
        stats = apply_entity_gallery_audit(db, payload)
    console.print(
        f"[bold green]Entity #{payload.entity_id} Original Gallery Screening Complete:[/bold green] "
        f"Approved={stats['approved']} | Rejected Non-Product={stats['rejected']}"
    )


@app.command("audit-entity-vlm")
def cmd_audit_entity_vlm(
    entity_id: int = typer.Option(..., "--entity-id", "-e"),
) -> None:
    """Run external VLM API (when configured in .env) to screen product gallery for non-product clutter."""
    init_db()
    with session_scope() as db:
        payload = try_audit_entity_via_external_vlm(db, entity_id)
        if not payload:
            console.print("[yellow]External VLM API not configured or returned empty; use render-audit-sheet + commit-image-audit.[/yellow]")
            raise typer.Exit(code=1)
        stats = apply_entity_gallery_audit(db, payload)
    console.print(f"[bold green]VLM Gallery Screening Complete:[/bold green] {stats}")


@app.command("ground-app")
def cmd_ground_app(
    video_id: int = typer.Option(..., "--video-id", "-v"),
    term: str = typer.Option(..., "--term", "-t", help="App name or bundle term"),
    country: str = typer.Option("cn", "--country", help="cn | us"),
    drama_title: Optional[str] = typer.Option(None, "--drama-title", help="Set if grounding a short drama series"),
) -> None:
    """Resolve an App or Short Drama via official Apple App Store API (1024px Icon + Store UI Screenshots)."""
    init_db()
    with session_scope() as db:
        video = video_repo.get_by_id(db, video_id)
        if not video:
            console.print(f"[red]Video {video_id} not found.[/red]")
            raise typer.Exit(code=1)
        ent = ground_app_entity(
            db,
            video,
            term,
            country=country,
            is_short_drama_carrier=bool(drama_title),
            drama_title_override=drama_title,
        )
        if not ent:
            console.print(f"[yellow]No App Store match found for '{term}'.[/yellow]")
            raise typer.Exit(code=1)
        console.print(
            f"[bold green]Grounded App/Drama Entity:[/bold green] {ent.canonical_name} "
            f"({ent.brand_or_developer})"
        )


@app.command("commit-analysis")
def cmd_commit_analysis(
    video_id: int = typer.Option(..., "--video-id", "-v"),
    payload_file: Path = typer.Option(..., "--file", "-f", exists=True, help="JSON file matching CreativeAnalysisPayload"),
    model_name: str = typer.Option("host-agent-multimodal", "--model"),
) -> None:
    """Commit a Host Agent multimodal breakdown JSON (Zero-Key Codex/Antigravity Skill workflow)."""
    init_db()
    payload = CreativeAnalysisPayload.model_validate_json(payload_file.read_text(encoding="utf-8"))
    with session_scope() as db:
        video = video_repo.get_by_id(db, video_id)
        if not video:
            console.print(f"[red]Video {video_id} not found.[/red]")
            raise typer.Exit(code=1)
        commit_analysis_to_db(db, video, payload, model_name=model_name)
    console.print(f"[bold green]Committed multimodal breakdown for Video #{video_id}.[/bold green]")


@app.command("export")
def cmd_export(
    output: Path = typer.Option(Path("exports/videosearch_viral_report.xlsx"), "--output", "-o"),
    category: Optional[str] = typer.Option(None, "--category", "-c"),
) -> None:
    """Export categorized multi-sheet Excel workbook with embedded master original thumbnails."""
    init_db()
    with session_scope() as db:
        out_path = export_videos_to_excel(db, output_path=output, category_filter=category)
    console.print(f"[bold green]Excel report exported to:[/bold green] {out_path}")


@app.command("remake-kit")
def cmd_remake_kit(
    video_id: int = typer.Option(..., "--video-id", "-v"),
) -> None:
    """Export an actionable AI Remake / Shooting Kit folder for a viral video."""
    init_db()
    with session_scope() as db:
        kit_dir = export_remake_kit(db, video_id)
    if not kit_dir:
        console.print(f"[red]Video {video_id} not found.[/red]")
        raise typer.Exit(code=1)
    console.print(f"[bold green]Remake Kit exported to:[/bold green] {kit_dir}")


@app.command("list")
def cmd_list() -> None:
    """Display ingested viral videos, scores, pacing DNA, and grounded entities in terminal."""
    init_db()
    with session_scope() as db:
        videos = video_repo.list_all(db)
        eval_map = viral_eval_repo.map_by_video_id(db)
        ent_map = promoted_entity_repo.map_by_id(db)

        table = Table(title=f"VideoSearch Local Library ({len(videos)} videos)")
        table.add_column("ID", justify="right", style="cyan")
        table.add_column("Tier(Score)", justify="center", style="bold magenta")
        table.add_column("Category", style="green")
        table.add_column("Title", max_width=34)
        table.add_column("Dur / ASL", justify="right")
        table.add_column("Grounded Entity (Kind)", style="yellow", max_width=32)

        for v in videos:
            ev = eval_map.get(v.id) if v.id is not None else None
            ent = ent_map.get(v.promoted_entity_id) if v.promoted_entity_id else None
            tier_txt = f"{ev.viral_tier} ({ev.viral_score:.1f})" if ev else "-"
            dur_txt = f"{v.duration_sec or 0:.1f}s / {v.avg_shot_len_sec or '-'}s"
            ent_txt = f"{ent.canonical_name} [{ent.entity_kind}]" if ent else "-"
            table.add_row(str(v.id), tier_txt, v.vertical_category, v.title, dur_txt, ent_txt)
        console.print(table)


@app.command("verify-assets")
def cmd_verify_assets(
    fix: bool = typer.Option(True, "--fix/--no-fix", help="Auto-heal relative prefixes and prune corrupt rows"),
) -> None:
    """Run closed-loop verification on all downloaded MP4s, keyframes, original 3-views, and App Store originals."""
    init_db()
    with session_scope() as db:
        rep = audit_and_heal_database_assets(db, auto_fix=fix)

    status_color = "bold green" if rep.broken_assets == 0 else "bold yellow"
    console.print(
        f"[{status_color}]Asset Verification Complete:[/{status_color}] "
        f"Valid Images={rep.valid_assets}/{rep.total_assets} | "
        f"Auto-Healed Paths={rep.healed_assets} | "
        f"Broken={rep.broken_assets} | "
        f"3-View Complete SKUs={rep.complete_3view_entities}/{rep.total_physical_entities} | "
        f"Local MP4s={rep.valid_video_files}/{rep.total_videos}"
    )
    for issue in rep.issues:
        console.print(f"  [yellow]• {issue}[/yellow]")


@app.command("transcribe")
def cmd_transcribe(
    video_id: Optional[int] = typer.Option(None, "--video-id", "-v", help="Specific video ID (omit to run on all local MP4s)"),
) -> None:
    """Run native subtitle + SenseVoiceSmall offline ONNX ASR, RapidOCR & QR scan across local MP4 videos."""
    init_db()
    with session_scope() as db:
        if video_id is not None:
            ids = [video_id]
        else:
            ids = [v.id for v in video_repo.list_all(db) if v.id is not None and v.local_video_rel_path]

        done_cnt = 0
        for vid in ids:
            res = enrich_video_asr_ocr_qr(db, vid)
            if res and res.get("status") == "ok":
                done_cnt += 1
                hook_preview = (res.get("hook_first_3s_text") or "")[:45]
                console.print(
                    f"[green]✓ Video #{vid}[/green] [{res.get('asr_source') or 'ocr'}] "
                    f"WPM={res.get('speech_wpm') or '-'} | Hook3s: {hook_preview}"
                )
    console.print(f"[bold green]ASR / OCR / QR Enrichment Complete:[/bold green] {done_cnt} videos updated.")


@app.command("synthesize")
def cmd_synthesize(
    category: Optional[str] = typer.Option(None, "--category", "-c", help="Filter by vertical_category"),
    job_id: Optional[str] = typer.Option(None, "--job-id", help="Filter by specific CollectionJob ID"),
    min_tier: str = typer.Option("C", "--min-tier", help="S | A | B | C"),
) -> None:
    """Produce quantitative pacing DNA & viral hook playbook Markdown report."""
    init_db()
    with session_scope() as db:
        rep = synthesize_viral_insights(db, category=category, job_id=job_id, min_tier=min_tier)
    console.print(f"[bold green]Synthesis Report Saved:[/bold green] {rep['saved_report_path']}")
    console.print(rep["report_markdown"])


@app.command("watch")
def cmd_watch() -> None:
    """Re-poll 72h dark-horse watch queue, append metric snapshots, and rank by hourly engagement slope."""
    init_db()
    with session_scope() as db:
        rows = refresh_watch_72h_queue(db)
    table = Table(title=f"72h Dark-Horse Velocity Radar ({len(rows)} tracked)")
    table.add_column("ID", justify="right", style="cyan")
    table.add_column("Tier(Score)", justify="center", style="magenta")
    table.add_column("Platform")
    table.add_column("Title", max_width=36)
    table.add_column("Snapshots", justify="right")
    table.add_column("Views Now (Δ)", justify="right")
    table.add_column("dEw/hr Slope", justify="right", style="bold green")
    for r in rows:
        table.add_row(
            str(r["video_id"]),
            f"{r['viral_tier']} ({r['viral_score']:.1f})",
            r["platform"],
            r["title"],
            str(r["snapshots_count"]),
            f"{r['views_now']:,} ({r['delta_views']:+,})",
            f"{r['ew_per_hour_slope']:+.1f}/hr",
        )
    console.print(table)


@app.command("serve")
def cmd_serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port", "-p"),
) -> None:
    """Launch the local FastAPI + Xinying-style Vue 3 Workbench UI (`http://127.0.0.1:8000`)."""
    init_db()
    console.print(f"[bold green]Starting VideoSearch Workbench at http://{host}:{port}[/bold green]")
    uvicorn.run("videosearch.app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    app()
