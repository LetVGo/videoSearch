from __future__ import annotations

from pathlib import Path

from videosearch.connectors.stream_resolvers import (
    detect_anti_bot_challenge,
    parse_douyin_aweme_item,
    parse_xhs_initial_state,
)
from videosearch.core.config import Settings
from videosearch.media.downloader import _infer_platform_referer, _looks_like_valid_video_binary


def test_split_tunnel_proxy_routing() -> None:
    cfg = Settings(proxy_url="http://127.0.0.1:7897", force_proxy_all=False)

    # Domestic CN platforms MUST connect direct (None) to avoid overseas-IP risk control
    assert cfg.get_outbound_proxy("https://www.bilibili.com/video/BV1xx411c7mD") is None
    assert cfg.get_outbound_proxy("https://www.xiaohongshu.com/explore/66a1b2c3d4e5f60001") is None
    assert cfg.get_outbound_proxy("https://sns-video-bd.xhscdn.com/stream/110/258/test.mp4") is None
    assert cfg.get_outbound_proxy("https://www.douyin.com/video/7391234567890123456") is None
    assert cfg.get_outbound_proxy("https://v26-web.douyinvod.com/abc/video.mp4") is None

    # International platforms MUST use configured outbound proxy
    assert cfg.get_outbound_proxy("https://www.youtube.com/watch?v=KiuvTw8jzXg") == "http://127.0.0.1:7897"
    assert cfg.get_outbound_proxy("https://www.facebook.com/ads/library/?id=123456") == "http://127.0.0.1:7897"
    assert cfg.get_outbound_proxy("https://www.tiktok.com/@brand/video/123456") == "http://127.0.0.1:7897"


def test_parse_xhs_initial_state_extracts_watermark_free_mp4_and_metrics() -> None:
    sample_html = """
    <html><body>
    <script>
    window.__INITIAL_STATE__={"note":{"firstNoteId":undefined,"noteDetailMap":{"67123456000000001a2b3c4d":{"note":{
      "noteId":"67123456000000001a2b3c4d",
      "type":"video",
      "title":"自带线磁吸充电宝实测：出门少带两根线",
      "desc":"实测 Sharge Pouch Mini 快充移动电源 #充电宝测评",
      "time":1762000000000,
      "user":{"userId":"5f0123456789abcd","nickname":"数码开箱局","avatar":"https://sns-avatar-qc.xhscdn.com/a.jpg"},
      "interactInfo":{"likedCount":"1.8万","collectedCount":"6420","commentCount":"432","shareCount":"890"},
      "imageList":[{"urlDefault":"http://sns-webpic-qc.xhscdn.com/cover1.webp"}],
      "video":{"media":{"stream":{"h264":[{"masterUrl":"http://sns-video-bd.xhscdn.com/stream/110/258/01e70a_master.mp4","duration":28400}]}}}
    }}}}}
    </script>
    </body></html>
    """
    cand = parse_xhs_initial_state(
        sample_html,
        fallback_url="https://www.xiaohongshu.com/explore/67123456000000001a2b3c4d?xsec_token=abc",
        seed_category="ecommerce_product",
    )
    assert cand is not None
    assert cand.platform == "xiaohongshu"
    assert cand.platform_video_id == "67123456000000001a2b3c4d"
    assert cand.download_url == "https://sns-video-bd.xhscdn.com/stream/110/258/01e70a_master.mp4"
    assert cand.likes == 18000
    assert cand.favorites == 6420
    assert cand.comments == 432
    assert cand.shares == 890
    assert cand.duration_sec == 28.4
    assert cand.creator_profile_url == "https://www.xiaohongshu.com/user/profile/5f0123456789abcd"


def test_parse_douyin_aweme_item_converts_playwm_to_watermark_free_play() -> None:
    aweme = {
        "aweme_id": "7412345678901234567",
        "desc": "矮轴机械键盘HIFI麻将音实测 #机械键盘 #Lofree",
        "create_time": 1762100000,
        "author": {"sec_uid": "MS4wLjABAAAA_test_uid", "nickname": "外设研究所", "follower_count": 42000},
        "statistics": {
            "play_count": 580000,
            "digg_count": 31200,
            "collect_count": 14500,
            "comment_count": 960,
            "share_count": 3400,
        },
        "video": {
            "duration": 24500,
            "play_addr": {
                "url_list": [
                    "https://aweme.snssdk.com/aweme/v1/playwm/?video_id=v0200fg10000abc&ratio=720p&line=0"
                ]
            },
            "cover": {"url_list": ["https://p3-pc.douyinpic.com/img/cover.jpeg"]},
        },
    }
    cand = parse_douyin_aweme_item(aweme, platform="douyin", seed_category="ecommerce_product")
    assert cand is not None
    assert cand.platform == "douyin"
    assert cand.platform_video_id == "7412345678901234567"
    assert cand.download_url is not None
    assert "/play/?" in cand.download_url and "/playwm/" not in cand.download_url
    assert cand.duration_sec == 24.5
    assert cand.likes == 31200
    assert cand.favorites == 14500
    assert cand.follower_count == 42000


def test_anti_bot_challenge_detector_flags_captcha_gates() -> None:
    assert detect_anti_bot_challenge("https://www.xiaohongshu.com/website-login/captcha?redirect=...") is not None
    assert detect_anti_bot_challenge("https://www.douyin.com/video/123", "<div>请完成安全验证 拖动滑块</div>") is not None
    assert detect_anti_bot_challenge("https://www.bilibili.com/video/BV1xx411c7mD", "<html>正常视频播放页</html>") is None


def test_video_binary_header_validator_and_referer_inference(tmp_path: Path) -> None:
    assert _infer_platform_referer("https://sns-video-bd.xhscdn.com/stream/1.mp4", None) == "https://www.xiaohongshu.com/"
    assert _infer_platform_referer("https://v26-web.douyinvod.com/1.mp4", None) == "https://www.douyin.com/"

    bad_html = tmp_path / "disguised.mp4"
    bad_html.write_bytes(b"<!DOCTYPE html><html><body>403 Forbidden</body></html>" * 400)
    assert _looks_like_valid_video_binary(bad_html) is False

    valid_mp4 = tmp_path / "real.mp4"
    valid_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + (b"\x00" * 15000))
    assert _looks_like_valid_video_binary(valid_mp4) is True
