from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from sqlmodel import SQLModel, Session, create_engine

from videosearch.agents.hunter import discover_with_adaptive_replenish, expand_hunt_queries
from videosearch.agents.synthesizer import synthesize_viral_insights
from videosearch.db.models import PromotedEntity, Video, VideoAnalysis, ViralEvaluation
from videosearch.grounding.deep_channels import is_eligible_for_fcc_lookup
from videosearch.media.asr import AsrChunk, _finalize_asr_chunks, _strip_sensevoice_tags, align_asr_to_segment_window
from videosearch.media.qr_scanner import scan_frames_for_qr_and_sun_codes
from videosearch.schemas.domain import RawVideoCandidate


def test_sensevoice_tag_stripping_and_wpm_alignment() -> None:
    raw = "<|zh|><|NEUTRAL|><|BGM|>家人们看这款折叠充电宝三秒吸上手机直接快充"
    cleaned, tags = _strip_sensevoice_tags(raw)
    assert cleaned == "家人们看这款折叠充电宝三秒吸上手机直接快充"
    assert "BGM" in tags

    chunks = [
        AsrChunk(start_sec=0.0, end_sec=3.0, text="家人们看这款折叠充电宝，三秒直接吸上快充", tags=["zh", "BGM"]),
        AsrChunk(start_sec=3.0, end_sec=11.0, text="自带TypeC编织线出门再也不用带一堆充电头了", tags=["zh"]),
    ]
    res = _finalize_asr_chunks(chunks, source="sensevoice_onnx", extra_events=["BGM"])
    assert "折叠充电宝" in res.hook_first_3s_text
    assert res.speech_wpm is not None and res.speech_wpm > 120
    assert align_asr_to_segment_window(res, 0.0, 2.8) == "家人们看这款折叠充电宝，三秒直接吸上快充"


def test_qr_scanner_decodes_small_corner_qrcode(tmp_path: Path) -> None:
    # Synthesize a 1080x1920 vertical video frame with a small 150px QR code in bottom-right CTA zone
    canvas = np.full((1920, 1080, 3), 32, dtype=np.uint8)
    target_url = "https://sharge.com/products/shargeek-140"
    enc = cv2.QRCodeEncoder_create()
    qr_mat = enc.encode(target_url)
    qr_resized = cv2.resize(qr_mat, (150, 150), interpolation=cv2.INTER_NEAREST)
    qr_bgr = cv2.cvtColor(qr_resized, cv2.COLOR_GRAY2BGR)

    # Add white quiet border around QR in bottom-right corner
    canvas[1690:1870, 860:1040] = 255
    canvas[1705:1855, 875:1025] = qr_bgr

    frame_file = tmp_path / "cta_frame.jpg"
    cv2.imwrite(str(frame_file), canvas)

    scan = scan_frames_for_qr_and_sun_codes([frame_file], out_dir=tmp_path)
    assert target_url in scan.qr_urls


def test_fcc_eligibility_scope_filter() -> None:
    assert is_eligible_for_fcc_lookup("Lofree Flow84 Wireless Bluetooth Mechanical Keyboard") is True
    assert is_eligible_for_fcc_lookup("Model X1 · FCC ID: 2A9XY-FLOW84") is True
    assert is_eligible_for_fcc_lookup("纯棉复古宽松卫衣秋冬女装") is False
    assert is_eligible_for_fcc_lookup("玻尿酸保湿洁面乳洗面奶") is False


def test_hunter_adaptive_replenish_short_circuits() -> None:
    queries = expand_hunt_queries("充电宝", category="ecommerce_product", max_rounds=3)
    assert len(queries) == 3
    assert queries[0] == "充电宝"

    calls: list[str] = []

    def _fake_discover(q: str) -> list[RawVideoCandidate]:
        calls.append(q)
        if len(calls) == 1:
            # Round 1 returns only a weak low-tier candidate
            return [
                RawVideoCandidate(
                    platform="bilibili",
                    platform_video_id="BV_WEAK_1",
                    source_url="https://www.bilibili.com/video/BV_WEAK_1",
                    title="普通充电宝随手拍",
                    views=120,
                    likes=2,
                    follower_count=50000,
                )
            ]
        # Round 2 returns two S/A viral candidates -> should hit max_harvest=2 and short-circuit before Round 3!
        return [
            RawVideoCandidate(
                platform="bilibili",
                platform_video_id="BV_VIRAL_1",
                source_url="https://www.bilibili.com/video/BV_VIRAL_1",
                title="硬核拆解磁吸充电宝",
                views=650000,
                likes=42000,
                favorites=21000,
                comments=1800,
                shares=4500,
                follower_count=8000,
            ),
            RawVideoCandidate(
                platform="bilibili",
                platform_video_id="BV_VIRAL_2",
                source_url="https://www.bilibili.com/video/BV_VIRAL_2",
                title="自带线移动电源横评",
                views=520000,
                likes=35000,
                favorites=19000,
                comments=1200,
                shares=3100,
                follower_count=6000,
            ),
        ]

    hunt = discover_with_adaptive_replenish(
        seed_query="充电宝",
        discover_fn=_fake_discover,
        category="ecommerce_product",
        min_tier="B",
        max_harvest=2,
        max_rounds=3,
    )
    assert len(calls) == 2  # Short-circuited after Round 2!
    assert hunt.qualifying_count >= 2
    assert len(hunt.candidates) == 3


def test_synthesizer_generates_quantitative_insights() -> None:
    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        ent = PromotedEntity(
            entity_key="sku:lofree:flow84",
            entity_kind="physical_product",
            canonical_name="Lofree Flow84",
            brand_or_developer="LOFREE",
            official_site_url="https://www.lofree.co/products/flow84",
        )
        session.add(ent)
        session.flush()

        for idx, score in enumerate((96.5, 88.0), start=1):
            v = Video(
                dedup_key=f"meta:{idx}",
                platform="meta_ads",
                platform_video_id=str(idx),
                promoted_entity_id=ent.id,
                source_url=f"https://example.com/v/{idx}",
                title=f"Lofree Flow84 Viral Hook #{idx}",
                traffic_type="paid_ad",
                vertical_category="ecommerce_product",
                duration_sec=24.0 + idx * 4,
                cuts_first_3s=2,
                avg_shot_len_sec=2.1,
                opening_audio_peak_db=-1.4,
            )
            session.add(v)
            session.flush()
            session.add(
                ViralEvaluation(
                    video_id=v.id,
                    scoring_track="ad_longevity_track",
                    viral_tier="S" if score >= 90 else "A",
                    viral_score=score,
                )
            )
            session.add(
                VideoAnalysis(
                    video_id=v.id,
                    summary_overview="ASMR keyboard breakdown",
                    hook_type="ASMR声音钩子",
                    hook_first_3s_desc=f"前3秒实测口播 #{idx}",
                    speech_wpm=215,
                    viral_formula="声音钩子(0-3s) -> 结构拆解(3-20s) -> 官网直购(20-28s)",
                )
            )
        session.commit()

        rep = synthesize_viral_insights(session, category="ecommerce_product")
        assert rep["total_videos"] == 2
        assert rep["pacing_benchmarks"]["median_speech_wpm"] == 215
        assert rep["entity_clusters"][0]["video_count"] == 2
        assert "赛道爆款钩子规律与二创复刻简报" in rep["report_markdown"]


def test_rgba_transparent_webp_cutout_preserves_enclosed_cable_loop(tmp_path: Path) -> None:
    """Regression test: RGBA transparent WebP/PNG with dark garbage RGB inside alpha==0 enclosed loops
    must NOT flatten alpha to RGB or leave black mosaic blocks inside closed cable loops.
    """
    from PIL import Image
    from videosearch.config import settings
    from videosearch.grounding.product_auditor import extract_pure_product_cutout

    rgba = np.zeros((400, 400, 4), dtype=np.uint8)
    # Simulate lossy WebP uninitialized dark blocks (RGB=14) in transparent alpha==0 regions
    rgba[:, :, :3] = 14
    rgba[:, :, 3] = 0

    # Draw metallic body (120..260) + closed thin cable ring (260..340) with transparent hole inside (280..320)
    rgba[120:280, 110:230] = [110, 115, 122, 255]
    cv2.circle(rgba, (270, 220), 55, (40, 42, 45, 255), thickness=12, lineType=cv2.LINE_AA)

    src_webp = tmp_path / "studio_rgba.webp"
    Image.fromarray(rgba, mode="RGBA").save(src_webp, format="WEBP", lossless=True)

    out_dir = settings.entities_dir / "_pytest_rgba_loop_check"
    cut = extract_pure_product_cutout(src_webp, [0, 0, 1000, 1000], out_dir=out_dir, prefix="t_rgba")
    assert cut is not None

    with Image.open(cut.clean_studio_abs) as studio_im:
        studio_rgb = np.asarray(studio_im.convert("RGB"))
    # The center of the enclosed cable ring MUST be pure white (255,255,255), NOT dark RGB=14!
    with Image.open(cut.transparent_png_abs) as cut_rgba_im:
        cut_rgba = np.asarray(cut_rgba_im)
    # Verify considerable transparent hole remains and studio corners/hole are pure white
    assert float(np.mean(studio_rgb > 250)) > 0.65
    assert int(cut_rgba[:, :, 3].min()) == 0
