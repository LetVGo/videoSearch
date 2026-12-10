from __future__ import annotations

from sqlalchemy.orm import Session

from videosearch.media.validator import (
    AssetAuditReport,
    validate_image_asset_file,
    validate_video_stream_file,
)
from videosearch.repositories.entity_repo import promoted_entity_repo, video_asset_repo
from videosearch.repositories.video_repo import video_repo


def audit_and_heal_database_assets(db: Session, auto_fix: bool = True) -> AssetAuditReport:
    """Service-layer 4-tier binary media & original 3-view integrity check with optional path self-healing."""
    report = AssetAuditReport()

    videos = video_repo.list_all(db)
    report.total_videos = len(videos)
    for v in videos:
        if not v.local_video_rel_path:
            continue
        vres = validate_video_stream_file(v.local_video_rel_path)
        if vres.ok:
            report.valid_video_files += 1
            if auto_fix and vres.healed_path and vres.normalized_rel_path:
                v.local_video_rel_path = vres.normalized_rel_path
        else:
            report.issues.append(f"Video #{v.id} 视频流异常: {vres.error}")

    assets = video_asset_repo.list_all(db)
    report.total_assets = len(assets)
    for a in assets:
        res = validate_image_asset_file(a.local_rel_path, deep_pixel_check=auto_fix)
        if res.ok and res.normalized_rel_path:
            report.valid_assets += 1
            if res.healed_path and a.local_rel_path != res.normalized_rel_path and auto_fix:
                report.healed_assets += 1
                a.local_rel_path = res.normalized_rel_path
            elif res.healed_path and a.local_rel_path != res.normalized_rel_path:
                report.healed_assets += 1
            if auto_fix and (a.width_px != res.width or a.height_px != res.height):
                a.width_px = res.width
                a.height_px = res.height
        else:
            report.broken_assets += 1
            report.issues.append(f"Asset #{a.id} (slot={a.asset_slot}, path={a.local_rel_path}): {res.error}")
            if auto_fix:
                video_asset_repo.delete(db, a)

    if auto_fix:
        db.commit()

    phys_entities = promoted_entity_repo.list_by_kind(db, "physical_product")
    report.total_physical_entities = len(phys_entities)
    for ent in phys_entities:
        if ent.id is None:
            continue
        ent_assets = video_asset_repo.list_by_entity_id(db, ent.id)
        valid_slots = {
            ea.asset_slot
            for ea in ent_assets
            if (ea.audit_status or "approved") == "approved"
            and validate_image_asset_file(ea.local_rel_path).ok
        }
        required = {"front", "side", "back_or_detail"}
        if required.issubset(valid_slots):
            report.complete_3view_entities += 1
        else:
            missing = sorted(required - valid_slots)
            report.issues.append(f"Entity #{ent.id} ({ent.canonical_name}) 缺少三视图槽位: {missing}")

    return report


def get_connectors_runtime_status() -> dict[str, object]:
    """Report live readiness of all platform connectors, split-tunnel proxy, and anti-crawl circuit state."""
    from videosearch.connectors.opencli_and_ads import find_opencli_executable, is_opencli_bridge_offline
    from videosearch.connectors.stream_resolvers import _detect_local_chromium_channel
    from videosearch.core.config import settings
    from videosearch.core.rate_limiter import DEFAULT_DOMAIN_POLICIES, anti_crawl_guard

    proxy = settings.get_outbound_proxy("https://www.youtube.com")
    ytdlp_bin = settings.get_ytdlp()
    ffmpeg_bin = settings.get_ffmpeg()
    browser_channel = _detect_local_chromium_channel()
    opencli_bin = find_opencli_executable()
    opencli_offline = is_opencli_bridge_offline()

    domain_cooldowns = {
        dom: anti_crawl_guard.is_blocked(dom) for dom in DEFAULT_DOMAIN_POLICIES
    }

    return {
        "split_tunnel_proxy": bool(proxy),
        "ytdlp_ready": bool(ytdlp_bin),
        "ffmpeg_ready": bool(ffmpeg_bin),
        "playwright_browser_channel": browser_channel,
        "opencli_installed": bool(opencli_bin),
        "opencli_bridge_online": bool(opencli_bin) and not opencli_offline,
        "youtube_data_api_configured": bool(settings.youtube_api_key),
        "douyin_api_configured": bool(settings.douyin_api_base_url or settings.tikhub_api_key),
        "domain_circuit_open": domain_cooldowns,
        "channels": {
            "bilibili": "免 Key 官方公开流直连（国内直连分流）",
            "youtube": "内置 yt-dlp + Node JS 运行时 + 智能国际代理分流"
            + (" + YouTube Data API v3" if settings.youtube_api_key else ""),
            "meta_ads": "自研无头浏览器 GraphQL/视频流拦截 + 智能代理分流",
            "tiktok_ads": "自研无头浏览器 Creative Center 拦截 + 智能代理分流",
            "xiaohongshu": (
                "OpenCLI 浏览器会话 + 自研 __INITIAL_STATE__ 无水印 xhscdn 视频流解析"
                if (opencli_bin and not opencli_offline)
                else "自研 __INITIAL_STATE__ 无水印流解析 + 公开索引回退（开启桌面 Chrome OpenCLI 可解锁全量站内搜索）"
            ),
            "douyin": (
                "开源 Douyin_TikTok_API + 自研 play_addr 去水印流解析"
                if (settings.douyin_api_base_url or settings.tikhub_api_key)
                else "自研无头 XHR / iesdouyin 去水印流解析 + OpenCLI 双轨"
            ),
        },
    }
