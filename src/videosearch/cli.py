from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
import uvicorn
from rich.console import Console
from rich.table import Table
from sqlmodel import select

from videosearch.agents.analyst import commit_analysis_to_db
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
from videosearch.db.models import PromotedEntity, Video, ViralEvaluation
from videosearch.db.session import get_session, init_db
from videosearch.exporters.excel_exporter import export_videos_to_excel
from videosearch.exporters.remake_kit_exporter import export_remake_kit
from videosearch.grounding.entity_resolver import (
    ground_app_entity,
    ground_physical_product_by_query,
    ground_physical_product_from_url,
)
from videosearch.grounding.product_auditor import (
    EntityGalleryAuditPayload,
    apply_entity_audit_and_cutout,
    build_entity_audit_contact_sheet,
    try_audit_entity_via_external_vlm,
)
from videosearch.pipeline import run_funnel_ingestion
from videosearch.schemas.domain import CreativeAnalysisPayload

app = typer.Typer(
    name="videosearch",
    help="VideoSearch CLI: Viral short-video hunter, anti-guessing entity grounder, and original 3-view/App UI pack engine.",
    no_args_is_help=True,
)
console = Console()


@app.command("init-db")
def cmd_init_db() -> None:
    """Initialize SQLite WAL database (9 SQLModel tables + FTS5 full-text index)."""
    init_db()
    console.print("[bold green]Database initialized successfully (9 tables + FTS5 ready).[/bold green]")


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
    """Run 3-Stage Funnel: Hunter Adaptive Discovery -> Viral Gate -> Download, SenseVoice ASR, QR & Auto-Ground."""
    from videosearch.agents.hunter import discover_with_adaptive_replenish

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

    with get_session() as session:
        summary = run_funnel_ingestion(
            session,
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
    url: str = typer.Argument(..., help="Direct video URL (Bilibili / YouTube / TikTok / MP4)"),
    category: Optional[str] = typer.Option(None, "--category", "-c"),
    landing_url: Optional[str] = typer.Option(None, "--landing-url", help="Optional seller website or landing URL"),
) -> None:
    """Ingest a single public video URL through the full media & grounding pipeline."""
    init_db()
    cand = YtDlpUniversalConnector().fetch_single_url(url, seed_category=category)
    if not cand:
        console.print(f"[red]Failed to extract metadata from URL: {url}[/red]")
        raise typer.Exit(code=1)
    if landing_url:
        cand.landing_page_url = landing_url

    with get_session() as session:
        summary = run_funnel_ingestion(
            session,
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
    with get_session() as session:
        summary = run_funnel_ingestion(
            session,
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
    """Run 4-Tier anti-fragile product extractor & master original 3-View + Real-Shot packager."""
    init_db()
    with get_session() as session:
        video = session.get(Video, video_id)
        if not video:
            console.print(f"[red]Video {video_id} not found.[/red]")
            raise typer.Exit(code=1)
        ent = ground_physical_product_from_url(session, video, url, evidence_note=note)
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
    """Auto-search official brand product page from video model clues, then run 3-view & fallback grounding."""
    init_db()
    with get_session() as session:
        video = session.get(Video, video_id)
        if not video:
            console.print(f"[red]Video {video_id} not found.[/red]")
            raise typer.Exit(code=1)
        ent = ground_physical_product_by_query(session, video, product_query=query, brand_hint=brand)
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
    """Render 0..1000 coordinate-ruler audit contact sheet for VLM / Host-Agent product audit & pure cutout."""
    init_db()
    with get_session() as session:
        sheet = build_entity_audit_contact_sheet(session, entity_id)
        if not sheet:
            console.print(f"[red]No valid assets found for Entity #{entity_id}.[/red]")
            raise typer.Exit(code=1)
    console.print(f"[bold green]Audit ruler contact sheet saved to:[/bold green] {sheet}")


@app.command("commit-image-audit")
def cmd_commit_image_audit(
    audit_file: Path = typer.Option(..., "--file", "-f", exists=True, help="JSON matching EntityGalleryAuditPayload"),
) -> None:
    """Apply VLM / Host-Agent non-product rejection & generate pure product RGBA + white-bg 3-view cutouts."""
    init_db()
    payload = EntityGalleryAuditPayload.model_validate_json(audit_file.read_text(encoding="utf-8"))
    with get_session() as session:
        stats = apply_entity_audit_and_cutout(session, payload)
    console.print(
        f"[bold green]Entity #{payload.entity_id} Audit & Cutout Complete:[/bold green] "
        f"Approved={stats['approved']} | Rejected Non-Product={stats['rejected']} | Pure Cutouts={stats['cutouts_generated']}"
    )


@app.command("audit-entity-vlm")
def cmd_audit_entity_vlm(
    entity_id: int = typer.Option(..., "--entity-id", "-e"),
) -> None:
    """Run external VLM API (when configured in .env) to audit product gallery and generate pure cutouts."""
    init_db()
    with get_session() as session:
        payload = try_audit_entity_via_external_vlm(session, entity_id)
        if not payload:
            console.print("[yellow]External VLM API not configured or returned empty; use render-audit-sheet + commit-image-audit.[/yellow]")
            raise typer.Exit(code=1)
        stats = apply_entity_audit_and_cutout(session, payload)
    console.print(f"[bold green]VLM Audit Complete:[/bold green] {stats}")


@app.command("ground-app")
def cmd_ground_app(
    video_id: int = typer.Option(..., "--video-id", "-v"),
    term: str = typer.Option(..., "--term", "-t", help="App name or bundle term"),
    country: str = typer.Option("cn", "--country", help="cn | us"),
    drama_title: Optional[str] = typer.Option(None, "--drama-title", help="Set if grounding a short drama series"),
) -> None:
    """Resolve an App or Short Drama via official Apple App Store API (1024px Icon + Store UI Screenshots)."""
    init_db()
    with get_session() as session:
        video = session.get(Video, video_id)
        if not video:
            console.print(f"[red]Video {video_id} not found.[/red]")
            raise typer.Exit(code=1)
        ent = ground_app_entity(
            session,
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
    with get_session() as session:
        video = session.get(Video, video_id)
        if not video:
            console.print(f"[red]Video {video_id} not found.[/red]")
            raise typer.Exit(code=1)
        commit_analysis_to_db(session, video, payload, model_name=model_name)
    console.print(f"[bold green]Committed multimodal breakdown for Video #{video_id}.[/bold green]")


@app.command("export")
def cmd_export(
    output: Path = typer.Option(Path("exports/videosearch_viral_report.xlsx"), "--output", "-o"),
    category: Optional[str] = typer.Option(None, "--category", "-c"),
) -> None:
    """Export categorized multi-sheet Excel workbook with embedded master original thumbnails."""
    init_db()
    with get_session() as session:
        out_path = export_videos_to_excel(session, output_path=output, category_filter=category)
    console.print(f"[bold green]Excel report exported to:[/bold green] {out_path}")


@app.command("remake-kit")
def cmd_remake_kit(
    video_id: int = typer.Option(..., "--video-id", "-v"),
) -> None:
    """Export an actionable AI Remake / Shooting Kit folder for a viral video."""
    init_db()
    with get_session() as session:
        kit_dir = export_remake_kit(session, video_id)
    if not kit_dir:
        console.print(f"[red]Video {video_id} not found.[/red]")
        raise typer.Exit(code=1)
    console.print(f"[bold green]Remake Kit exported to:[/bold green] {kit_dir}")


@app.command("list")
def cmd_list() -> None:
    """Display ingested viral videos, scores, pacing DNA, and grounded entities in terminal."""
    init_db()
    with get_session() as session:
        videos = list(session.exec(select(Video)).all())
        table = Table(title=f"VideoSearch Local Library ({len(videos)} videos)")
        table.add_column("ID", justify="right", style="cyan")
        table.add_column("Tier(Score)", justify="center", style="bold magenta")
        table.add_column("Category", style="green")
        table.add_column("Title", max_width=34)
        table.add_column("Dur / ASL", justify="right")
        table.add_column("Grounded Entity (Kind)", style="yellow", max_width=32)

        for v in videos:
            ev = session.exec(select(ViralEvaluation).where(ViralEvaluation.video_id == v.id)).first()
            ent = session.get(PromotedEntity, v.promoted_entity_id) if v.promoted_entity_id else None
            tier_txt = f"{ev.viral_tier} ({ev.viral_score:.1f})" if ev else "-"
            dur_txt = f"{v.duration_sec or 0:.1f}s / {v.avg_shot_len_sec or '-'}s"
            ent_txt = f"{ent.canonical_name} [{ent.entity_kind}]" if ent else "-"
            table.add_row(str(v.id), tier_txt, v.vertical_category, v.title, dur_txt, ent_txt)
        console.print(table)


@app.command("verify-assets")
def cmd_verify_assets(
    fix: bool = typer.Option(True, "--fix/--no-fix", help="Auto-heal relative prefixes and prune corrupt rows"),
) -> None:
    """Run 4-layer closed-loop verification on all downloaded MP4s, keyframes, 3-views, and App Store originals."""
    from videosearch.media.validator import audit_and_heal_database_assets

    init_db()
    with get_session() as session:
        rep = audit_and_heal_database_assets(session, auto_fix=fix)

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
    """Run native subtitle + SenseVoiceSmall offline ONNX ASR & QR scan across local MP4 videos."""
    from videosearch.config import settings
    from videosearch.db.models import VideoAnalysis, VideoAsset, VideoSegment
    from videosearch.db.session import sync_video_fts
    from videosearch.media.asr import align_asr_to_segment_window, transcribe_video_best_effort
    from videosearch.media.qr_scanner import scan_frames_for_qr_and_sun_codes
    from videosearch.media.validator import normalize_data_rel_path
    from videosearch.scoring.classifier import extract_search_passcodes

    init_db()
    with get_session() as session:
        if video_id is not None:
            videos = [v for v in [session.get(Video, video_id)] if v is not None]
        else:
            videos = [v for v in session.exec(select(Video)).all() if v.local_video_rel_path]

        done_cnt = 0
        for v in videos:
            if not v.local_video_rel_path:
                continue
            _, v_abs, _ = normalize_data_rel_path(v.local_video_rel_path)
            if not v_abs or not v_abs.is_file():
                continue
            asr_res = transcribe_video_best_effort(v_abs, source_url=v.source_url, platform=v.platform)
            kf_assets = list(
                session.exec(
                    select(VideoAsset).where(VideoAsset.video_id == v.id, VideoAsset.asset_type == "video_keyframe")
                ).all()
            )
            kf_paths = []
            for ka in kf_assets:
                _, kp, _ = normalize_data_rel_path(ka.local_rel_path)
                if kp and kp.is_file():
                    kf_paths.append(kp)
            qr_res = scan_frames_for_qr_and_sun_codes(kf_paths) if kf_paths else None

            ana = session.exec(select(VideoAnalysis).where(VideoAnalysis.video_id == v.id)).first()
            if not ana:
                continue
            if asr_res and asr_res.full_text:
                ana.transcript_full_text = asr_res.full_text
                if asr_res.speech_wpm:
                    ana.speech_wpm = asr_res.speech_wpm
                if asr_res.hook_first_3s_text:
                    ana.hook_first_3s_desc = f"前3秒实测口播：「{asr_res.hook_first_3s_text[:64]}」"
                existing_codes = json.loads(ana.extracted_search_passcodes_json or "[]")
                for code in extract_search_passcodes(asr_res.full_text):
                    if code not in existing_codes:
                        existing_codes.append(code)
                if qr_res:
                    for note in [*qr_res.qr_raw_texts, *qr_res.sun_code_notes]:
                        if note not in existing_codes:
                            existing_codes.append(note)
                    ana.extracted_qr_urls_json = json.dumps(qr_res.qr_urls, ensure_ascii=False)
                ana.extracted_search_passcodes_json = json.dumps(existing_codes, ensure_ascii=False)
                if "sensevoice" not in (ana.model_name or ""):
                    ana.model_name = f"{ana.model_name}+{asr_res.source}"
                session.add(ana)

                segs = list(
                    session.exec(
                        select(VideoSegment).where(VideoSegment.video_id == v.id).order_by(VideoSegment.seq_order)
                    ).all()
                )
                for seg in segs:
                    aligned = align_asr_to_segment_window(asr_res, seg.start_sec, seg.end_sec)
                    if aligned:
                        seg.dialogue_or_caption = aligned
                        session.add(seg)

                session.commit()
                sync_video_fts(session, v.id)
                session.commit()
                done_cnt += 1
                console.print(
                    f"[green]✓ Video #{v.id}[/green] [{asr_res.source}] WPM={asr_res.speech_wpm or '-'} | "
                    f"Hook3s: {asr_res.hook_first_3s_text[:45]}"
                )
    console.print(f"[bold green]ASR & QR Enrichment Complete:[/bold green] {done_cnt} videos updated.")


@app.command("synthesize")
def cmd_synthesize(
    category: Optional[str] = typer.Option(None, "--category", "-c", help="Filter by vertical_category"),
    job_id: Optional[str] = typer.Option(None, "--job-id", help="Filter by specific CollectionJob ID"),
    min_tier: str = typer.Option("C", "--min-tier", help="S | A | B | C"),
) -> None:
    """Run Synthesizer Agent to produce quantitative pacing DNA & viral hook playbook Markdown report."""
    from videosearch.agents.synthesizer import synthesize_viral_insights

    init_db()
    with get_session() as session:
        rep = synthesize_viral_insights(session, category=category, job_id=job_id, min_tier=min_tier)
    console.print(f"[bold green]Synthesis Report Saved:[/bold green] {rep['saved_report_path']}")
    console.print(rep["report_markdown"])


@app.command("watch")
def cmd_watch() -> None:
    """Re-poll 72h dark-horse watch queue, append metric snapshots, and rank by hourly engagement slope."""
    from videosearch.scoring.watch_radar import refresh_watch_72h_queue

    init_db()
    with get_session() as session:
        rows = refresh_watch_72h_queue(session)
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
    """Launch the local FastAPI + Web Workbench UI (`http://127.0.0.1:8000`)."""
    init_db()
    console.print(f"[bold green]Starting VideoSearch Workbench at http://{host}:{port}[/bold green]")
    uvicorn.run("videosearch.api.app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    app()
