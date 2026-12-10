from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw
from sqlalchemy import select
from sqlalchemy.orm import Session

from videosearch.connectors.opencli_and_ads import MetaAdLibraryConnector, parse_compact_count
from videosearch.core.config import settings
from videosearch.core.database import init_db
from videosearch.entities.entity import PromotedEntity
from videosearch.entities.video import Video, VideoAsset
from videosearch.grounding.master_image import measure_border_whiteness, unwrap_master_image_url
from videosearch.media.validator import validate_image_asset_file
from videosearch.schemas.domain import RawVideoCandidate
from videosearch.scoring.classifier import (
    classify_candidate,
    extract_search_passcodes,
    scan_compliance_flags,
)
from videosearch.scoring.viral_engine import score_candidate
from videosearch.services.collection.service import run_funnel_ingestion
from videosearch.services.export.service import export_videos_to_excel
from videosearch.services.grounding.service import (
    EntityGalleryAuditPayload,
    SingleImageAuditDecision,
    apply_entity_gallery_audit,
)


def test_cdn_master_image_unwrapper() -> None:
    s_url = "https://cdn.shopify.com/s/files/1/0123/products/charger_600x600.jpg?v=123&width=480"
    assert unwrap_master_image_url(s_url) == "https://cdn.shopify.com/s/files/1/0123/products/charger.jpg?v=123"

    amz = "https://m.media-amazon.com/images/I/71abcXYZ._AC_SX679_.jpg"
    assert unwrap_master_image_url(amz) == "https://m.media-amazon.com/images/I/71abcXYZ.jpg"

    ali = "https://img.alicdn.com/imgextra/i1/O1CN01xyz.jpg_400x400q90.jpg?x-oss-process=image/resize,w_300"
    assert unwrap_master_image_url(ali) == "https://img.alicdn.com/imgextra/i1/O1CN01xyz.jpg"

    icon = "https://is1-ssl.mzstatic.com/image/thumb/Purple211/v4/icon/512x512bb.jpg"
    assert unwrap_master_image_url(icon).endswith("/1024x1024bb.png")


def test_white_background_detection() -> None:
    white_studio = Image.new("RGB", (200, 200), (252, 252, 252))
    assert measure_border_whiteness(white_studio) >= 0.95

    dark_scene = Image.new("RGB", (200, 200), (40, 55, 70))
    assert measure_border_whiteness(dark_scene) < 0.05


def test_dual_track_viral_scoring() -> None:
    now = datetime.now(timezone.utc)

    breakout = RawVideoCandidate(
        platform="bilibili",
        platform_video_id="BV1test1",
        source_url="https://www.bilibili.com/video/BV1test1",
        title="急用周转测额实测：三步看清真实年化利率",
        follower_count=1800,
        views=260_000,
        likes=18_000,
        favorites=9_500,
        comments=1_200,
        shares=2_400,
        published_at=now - timedelta(hours=20),
    )
    _, cat, _ = classify_candidate(breakout)
    assert cat == "finance_microloan"
    res = score_candidate(breakout, vertical_category=cat, now=now)
    assert res.viral_tier in ("S", "A")
    assert res.viral_score >= 75.0
    assert res.watch_72h_recommended is True

    evergreen_ad = RawVideoCandidate(
        platform="meta_ads",
        platform_video_id="ad_998877",
        source_url="https://www.facebook.com/ads/library/?id=998877",
        title="The Double Life of My Billionaire Husband - Watch on ReelShort",
        traffic_type="paid_ad",
        active_ad_days=34,
        ad_variant_count=16,
        platform_cvr_tier="CTR Top 10%",
    )
    _, ad_cat, _ = classify_candidate(evergreen_ad)
    assert ad_cat == "short_drama"
    ad_res = score_candidate(evergreen_ad, vertical_category=ad_cat, now=now)
    assert ad_res.scoring_track == "ad_longevity_track"
    assert ad_res.viral_tier == "S"
    assert ad_res.viral_score >= 85.0


def test_compliance_and_passcode_extraction() -> None:
    risky_copy = "无视征信百分百下款！打开微信搜口令【周转888】立拿额度"
    flags = scan_compliance_flags(risky_copy, "finance_microloan")
    assert len(flags) >= 2
    codes = extract_search_passcodes(risky_copy)
    assert "周转888" in codes


def test_sqlalchemy2_1_to_n_entity_clustering_and_excel_export(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    eng = init_db(db_url)

    c1 = RawVideoCandidate(
        platform="meta_ads",
        platform_video_id="ad_1",
        source_url="https://www.facebook.com/ads/library/?id=1",
        title="《闪婚总裁契约妻》开场退婚高能反转 ReelShort 热投",
        traffic_type="paid_ad",
        seed_category="short_drama",
        active_ad_days=22,
        ad_variant_count=8,
    )
    c2 = RawVideoCandidate(
        platform="meta_ads",
        platform_video_id="ad_2",
        source_url="https://www.facebook.com/ads/library/?id=2",
        title="《闪婚总裁契约妻》第二版钩子：黑卡亮出全场震惊 ReelShort",
        traffic_type="paid_ad",
        seed_category="short_drama",
        active_ad_days=31,
        ad_variant_count=15,
    )

    with Session(eng) as session:
        summary = run_funnel_ingestion(session, [c1, c2], min_viral_tier="B", download_media=False)
        assert summary.viral_passed_count == 2

        shared_ent = PromotedEntity(
            entity_key="drama:reelshort:contract-marriage",
            entity_kind="short_drama",
            canonical_name="《闪婚总裁契约妻》",
            brand_or_developer="ReelShort",
            asset_pack_mode="drama_poster_and_stills",
            grounding_confidence=0.95,
        )
        session.add(shared_ent)
        session.flush()
        for v in session.scalars(select(Video)).all():
            v.promoted_entity_id = shared_ent.id
        session.commit()

        out_xlsx = tmp_path / "report.xlsx"
        export_videos_to_excel(session, output_path=out_xlsx)
        assert out_xlsx.is_file() and out_xlsx.stat().st_size > 3000


def test_asset_validator_heals_prefix_and_rejects_html_disguised_image(tmp_path: Path, monkeypatch) -> None:
    fake_data = tmp_path / "data"
    ent_dir = fake_data / "media" / "entities" / "sku_test"
    ent_dir.mkdir(parents=True)
    monkeypatch.setattr(settings, "data_dir", fake_data)

    img_path = ent_dir / "front.jpg"
    im = Image.new("RGB", (400, 400), (255, 255, 255))
    draw = ImageDraw.Draw(im)
    draw.rectangle([100, 100, 300, 300], fill=(30, 40, 60))
    im.save(img_path, format="JPEG", quality=92)

    res_ok = validate_image_asset_file("entities/sku_test/front.jpg")
    assert res_ok.ok is True
    assert res_ok.healed_path is True
    assert res_ok.normalized_rel_path == "media/entities/sku_test/front.jpg"
    assert res_ok.width == 400 and res_ok.height == 400

    bad_html_jpg = ent_dir / "bad.jpg"
    bad_html_jpg.write_bytes(b"<!DOCTYPE html><html><body>403 Forbidden</body></html>" * 30)
    res_bad = validate_image_asset_file("media/entities/sku_test/bad.jpg")
    assert res_bad.ok is False
    assert "HTML" in (res_bad.error or "")


def test_original_gallery_audit_preserves_unmodified_originals_without_cutout(tmp_path: Path) -> None:
    """Verify non-product clutter screening filters out irrelevant images while keeping 100% unmodified originals."""
    db_url = f"sqlite:///{(tmp_path / 'audit.db').as_posix()}"
    eng = init_db(db_url)

    with Session(eng) as session:
        ent = PromotedEntity(
            entity_key="sku:sharge:pouch-mini",
            entity_kind="physical_product",
            canonical_name="Sharge Pouch Mini Power Bank",
            brand_or_developer="SHARGE",
        )
        session.add(ent)
        session.flush()

        a_orig = VideoAsset(
            entity_id=ent.id,
            asset_type="three_view_orig",
            asset_slot="front",
            provenance="shopify_json_orig",
            local_rel_path="media/entities/sharge/front_orig.webp",
        )
        a_clutter = VideoAsset(
            entity_id=ent.id,
            asset_type="real_shot_orig",
            asset_slot="real_shot",
            provenance="shopify_json_orig",
            local_rel_path="media/entities/sharge/spec_chart.webp",
        )
        session.add_all([a_orig, a_clutter])
        session.commit()

        payload = EntityGalleryAuditPayload(
            entity_id=ent.id,
            product_name=ent.canonical_name,
            decisions=[
                SingleImageAuditDecision(
                    asset_id=a_orig.id,
                    is_target_product=True,
                    audit_status="approved",
                    detected_angle="front",
                    recommended_slot="front",
                    audit_reason="官方正视无损母版原图",
                ),
                SingleImageAuditDecision(
                    asset_id=a_clutter.id,
                    is_target_product=False,
                    audit_status="rejected_non_product",
                    detected_angle="non_product",
                    recommended_slot="rejected",
                    audit_reason="纯文字参数表，非实物图片",
                ),
            ],
        )
        stats = apply_entity_gallery_audit(session, payload)
        assert stats == {"approved": 1, "rejected": 1}
        assert a_orig.local_rel_path == "media/entities/sharge/front_orig.webp"
        assert a_orig.clean_cutout_rel_path is None
        assert a_clutter.audit_status == "rejected_non_product"


def test_opencli_compact_count_and_meta_ad_parser() -> None:
    assert parse_compact_count("12.5万") == 125000
    assert parse_compact_count("1.5M") == 1500000
    assert parse_compact_count("48.2k") == 48200

    sample_relay = (
        '{"ad_archive_id":"9876543210","page_name":"Lofree Official","page_id":"102938",'
        '"start_date":1759000000,"collation_count":14,'
        '"link_url":"https:\\/\\/www.lofree.co\\/products\\/flow84",'
        '"text":"Creamy low-profile mechanical keyboard for Mac & Windows"}'
    )
    cands = MetaAdLibraryConnector.parse_meta_relay_payload(sample_relay, limit=5, seed_category="ecommerce_product")
    assert len(cands) == 1
    assert cands[0].platform_video_id == "9876543210"
    assert cands[0].ad_variant_count == 14
    assert cands[0].landing_page_url == "https://www.lofree.co/products/flow84"
