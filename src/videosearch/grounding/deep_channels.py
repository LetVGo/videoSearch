from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

import pymupdf as fitz  # PyMuPDF
import httpx
from bs4 import BeautifulSoup
from PIL import Image

from videosearch.config import settings
from videosearch.grounding.master_image import (
    BROWSER_HEADERS,
    DownloadedMasterImage,
    download_master_image,
    measure_border_whiteness,
    unwrap_master_image_url,
)
from videosearch.grounding.product_auditor import extract_pure_product_cutout

NON_MERCHANT_DOMAINS = (
    "bilibili.com",
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "douyin.com",
    "xiaohongshu.com",
    "zhihu.com",
    "reddit.com",
    "wikipedia.org",
    "baidu.com",
    "weibo.com",
    "twitter.com",
    "x.com",
    "facebook.com",
    "instagram.com",
    "csdn.net",
    "smzdm.com",
)


def _find_opencli_bin() -> Optional[str]:
    found = shutil.which("opencli") or shutil.which("opencli.cmd")
    if found:
        return found
    candidate = Path.home() / "AppData" / "Roaming" / "npm" / "opencli.CMD"
    return str(candidate) if candidate.is_file() else None


def _run_opencli_json(args: list[str], timeout_sec: int = 25) -> list[dict]:
    exe = _find_opencli_bin()
    if not exe:
        return []
    cmd = [exe, *args, "-f", "json"]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
        raw = (proc.stdout or "").strip()
        if not raw:
            return []
        # Strip any trailing CLI update banner after JSON array/object
        start_arr = raw.find("[")
        start_obj = raw.find("{")
        if start_arr != -1 and (start_obj == -1 or start_arr < start_obj):
            end_arr = raw.rfind("]")
            if end_arr > start_arr:
                data = json.loads(raw[start_arr : end_arr + 1])
                return data if isinstance(data, list) else []
        if start_obj != -1:
            end_obj = raw.rfind("}")
            if end_obj > start_obj:
                obj = json.loads(raw[start_obj : end_obj + 1])
                if isinstance(obj, list):
                    return obj
                if isinstance(obj, dict):
                    for key in ("items", "results", "data", "notes", "videos"):
                        if isinstance(obj.get(key), list):
                            return obj[key]
                    return [obj]
    except Exception:
        return []
    return []


def auto_discover_official_product_url(
    product_query: str,
    brand_hint: Optional[str] = None,
) -> Optional[str]:
    """Bridge video OCR/caption model clues -> official brand product page URL without paid search keys."""
    q = f"{brand_hint or ''} {product_query}".strip()
    if not q:
        return None

    candidates: list[tuple[str, str]] = []  # (url, title)

    # Route 1: Direct headless DuckDuckGo HTML endpoint (zero browser dependency, fast)
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True, headers=BROWSER_HEADERS) as client:
            resp = client.post(
                "https://html.duckduckgo.com/html/",
                data={"q": f"{q} official store product"},
            )
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "lxml")
                for a in soup.select("a.result__a"):
                    href = str(a.get("href") or "").strip()
                    if "uddg=" in href:
                        qs = parse_qs(urlparse(href).query)
                        if qs.get("uddg"):
                            href = unquote(qs["uddg"][0])
                    if href.startswith(("http://", "https://")):
                        candidates.append((href, a.get_text(" ", strip=True)))
    except Exception:
        pass

    # Route 2: OpenCLI DuckDuckGo fallback if Route 1 was rate-limited
    if not candidates:
        rows = _run_opencli_json(["duckduckgo", "search", f"{q} product", "--limit", "8"], timeout_sec=20)
        for r in rows:
            u = str(r.get("url") or "").strip()
            if u.startswith(("http://", "https://")):
                candidates.append((u, str(r.get("title") or "")))

    if not candidates:
        return None

    brand_tokens = [
        tok.lower()
        for tok in re.findall(r"[A-Za-z0-9]{3,}", f"{brand_hint or ''} {product_query}")
        if tok.lower() not in ("pro", "max", "mini", "plus", "the", "for", "with")
    ]

    scored: list[tuple[float, str]] = []
    for url, title in candidates:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        path = parsed.path.lower()
        if any(bad in host for bad in NON_MERCHANT_DOMAINS):
            continue

        score = 10.0
        if any(bt in host for bt in brand_tokens):
            score += 35.0
        if "/products/" in path or "/product/" in path:
            score += 28.0
        elif any(seg in path for seg in ("/shop/", "/store/", "/item/", "/dp/")):
            score += 16.0
        if "amazon." in host:
            score += 8.0  # Keep as solid fallback behind brand's own domain
        if any(bt in (path + " " + title.lower()) for bt in brand_tokens):
            score += 12.0

        scored.append((score, url))

    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1]


def borrow_clean_white_bg_from_amazon_or_1688(
    product_query: str,
    entity_slug: str,
    max_images: int = 3,
) -> list[DownloadedMasterImage]:
    """Cross-platform white-background net-image borrower (Amazon RGB-255 main gallery + 1688 factory gallery)."""
    downloaded: list[DownloadedMasterImage] = []
    seen_urls: set[str] = set()

    # 1. Try Amazon product search via OpenCLI or direct Amazon URL if query is an Amazon link
    amz_urls: list[str] = []
    if "amazon." in product_query and product_query.startswith("http"):
        amz_urls.append(product_query)
    else:
        rows = _run_opencli_json(["amazon", "search", product_query], timeout_sec=22)
        for r in rows[:3]:
            u = str(r.get("url") or r.get("link") or "").strip()
            if u.startswith("http"):
                amz_urls.append(u)

    for amz_u in amz_urls[:2]:
        img_urls = extract_amazon_hires_images(amz_u)
        for idx, iu in enumerate(img_urls[:6], start=1):
            if iu in seen_urls:
                continue
            seen_urls.add(iu)
            dl = download_master_image(iu, entity_slug, prefix=f"amz_clean_{idx:02d}", min_dim=360)
            if dl and dl.border_whiteness >= 0.78:
                downloaded.append(dl)
                if len(downloaded) >= max_images:
                    return downloaded

    # 2. Try 1688 factory product assets via OpenCLI when available
    if len(downloaded) < max_images:
        ali_rows = _run_opencli_json(["1688", "search", product_query], timeout_sec=22)
        for r in ali_rows[:2]:
            item_url = str(r.get("url") or r.get("item_url") or r.get("id") or "").strip()
            if not item_url:
                continue
            assets = _run_opencli_json(["1688", "assets", item_url], timeout_sec=22)
            for idx, a in enumerate(assets[:6], start=1):
                iu = unwrap_master_image_url(str(a.get("url") or a.get("src") or "").strip())
                if not iu.startswith("http") or iu in seen_urls:
                    continue
                seen_urls.add(iu)
                dl = download_master_image(iu, entity_slug, prefix=f"ali1688_{idx:02d}", min_dim=360)
                if dl and dl.border_whiteness >= 0.75:
                    downloaded.append(dl)
                    if len(downloaded) >= max_images:
                        return downloaded

    return downloaded


def extract_amazon_hires_images(amazon_url: str) -> list[str]:
    """Extract uncompressed master `hiRes` / `large` studio white-bg image URLs from an Amazon product page."""
    urls: list[str] = []
    try:
        with httpx.Client(timeout=20.0, follow_redirects=True, headers=BROWSER_HEADERS) as client:
            resp = client.get(amazon_url)
            if resp.status_code >= 400:
                return []
            html = resp.text
    except Exception:
        return []

    for m in re.finditer(r'"hiRes"\s*:\s*"(https://m\.media-amazon\.com/images/I/[^"]+)"', html):
        clean = unwrap_master_image_url(m.group(1))
        if clean not in urls:
            urls.append(clean)

    if not urls:
        for m in re.finditer(r'"large"\s*:\s*"(https://m\.media-amazon\.com/images/I/[^"]+)"', html):
            clean = unwrap_master_image_url(m.group(1))
            if clean not in urls:
                urls.append(clean)
    return urls


def extract_diagrams_from_manual_pdf(
    pdf_url_or_path: str | Path,
    entity_slug: str,
    max_diagrams: int = 2,
) -> list[DownloadedMasterImage]:
    """Extract orthographic product structure / dimension diagrams from a seller's PDF user manual via PyMuPDF."""
    out_dir = settings.entities_dir / re.sub(r"[^A-Za-z0-9_.-]+", "_", entity_slug)
    out_dir.mkdir(parents=True, exist_ok=True)
    data_root = settings.resolved_data_dir.resolve()

    pdf_bytes: Optional[bytes] = None
    src_label = str(pdf_url_or_path)
    p_cand = Path(str(pdf_url_or_path))
    if p_cand.is_file():
        pdf_bytes = p_cand.read_bytes()
    elif src_label.startswith(("http://", "https://")):
        try:
            with httpx.Client(timeout=25.0, follow_redirects=True, headers=BROWSER_HEADERS) as client:
                r = client.get(src_label)
                if r.status_code == 200 and r.content[:4] == b"%PDF":
                    pdf_bytes = r.content
        except Exception:
            return []

    if not pdf_bytes:
        return []

    results: list[DownloadedMasterImage] = []
    diagram_keywords = ("overview", "diagram", "dimension", "structure", "appearance", "外观", "结构", "尺寸", "部件")

    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return []

    try:
        # Prioritize pages mentioning product overview / dimensions in first 12 pages
        candidate_pages: list[int] = []
        for pno in range(min(12, len(doc))):
            txt = (doc[pno].get_text("text") or "").lower()
            if any(k in txt for k in diagram_keywords):
                candidate_pages.append(pno)
        if not candidate_pages:
            candidate_pages = list(range(min(5, len(doc))))

        for pno in candidate_pages:
            page = doc[pno]
            # 1) Try embedded crisp raster diagrams first
            for img_idx, img_info in enumerate(page.get_images(full=True)):
                xref = img_info[0]
                base_img = doc.extract_image(xref)
                raw = base_img.get("image")
                if not raw or len(raw) < 4000:
                    continue
                out_p = out_dir / f"pdf_p{pno+1}_img{img_idx+1}.png"
                with Image.open(fitz.Pixmap(doc, xref).pil_image() if False else __import__("io").BytesIO(raw)) as pil_im:
                    w, h = pil_im.size
                    if w < 260 or h < 260:
                        continue
                    wh = measure_border_whiteness(pil_im)
                    pil_im.convert("RGB").save(out_p, format="PNG")
                results.append(
                    DownloadedMasterImage(
                        local_path=out_p,
                        rel_path=out_p.relative_to(data_root).as_posix(),
                        final_source_url=f"{src_label}#page={pno+1}",
                        width=w,
                        height=h,
                        border_whiteness=wh,
                    )
                )
                if len(results) >= max_diagrams:
                    return results

            # 2) If diagrams are vector line-art (no embedded raster XObject), render the diagram page at 180 DPI
            if len(results) < max_diagrams:
                pix = page.get_pixmap(dpi=180, alpha=False)
                out_p = out_dir / f"pdf_vector_p{pno+1}.png"
                pix.save(str(out_p))
                with Image.open(out_p) as pil_im:
                    w, h = pil_im.size
                    wh = measure_border_whiteness(pil_im)
                results.append(
                    DownloadedMasterImage(
                        local_path=out_p,
                        rel_path=out_p.relative_to(data_root).as_posix(),
                        final_source_url=f"{src_label}#page={pno+1}",
                        width=w,
                        height=h,
                        border_whiteness=wh,
                    )
                )
                if len(results) >= max_diagrams:
                    return results
    finally:
        doc.close()

    return results


def borrow_cutout_view_from_video_keyframes(
    keyframe_paths: list[Path],
    entity_slug: str,
    bbox_norm: Optional[list[int]] = None,
) -> Optional[DownloadedMasterImage]:
    """Last-mile fallback: take the sharpest unobscured video keyframe, isolate the physical product onto pure #FFFFFF."""
    if not keyframe_paths:
        return None
    out_dir = settings.entities_dir / re.sub(r"[^A-Za-z0-9_.-]+", "_", entity_slug)
    best_frame = keyframe_paths[0]
    cut = extract_pure_product_cutout(
        best_frame,
        bbox_norm=bbox_norm or [120, 100, 880, 900],
        out_dir=out_dir,
        prefix=f"vidframe_fallback_{best_frame.stem}",
        prefer_neural_rembg=True,
    )
    if not cut:
        return None
    return DownloadedMasterImage(
        local_path=cut.clean_studio_abs,
        rel_path=cut.clean_studio_rel,
        final_source_url=f"local_keyframe://{best_frame.name}",
        width=cut.width,
        height=cut.height,
        border_whiteness=0.99,
    )


YUNET_MIRRORS = [
    "https://hf-mirror.com/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
    "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
]

RF_WIRELESS_KEYWORDS = (
    "bluetooth",
    "wireless",
    "wifi",
    "wi-fi",
    "2.4g",
    "keyboard",
    "pocket",
    "osmo",
    "camera",
    "gimbal",
    "earbud",
    "headphone",
    "mouse",
    "magsafe",
    "qi2",
    "drone",
    "speaker",
    "smartwatch",
    "蓝牙",
    "无线",
    "磁吸无线",
    "机械键盘",
    "运动相机",
    "耳机",
)


def _ensure_yunet_face_model() -> Optional[Path]:
    dest = settings.models_dir / "yunet" / "face_detection_yunet_2023mar.onnx"
    if dest.is_file() and dest.stat().st_size >= 150_000:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    for url in YUNET_MIRRORS:
        try:
            with httpx.Client(timeout=25.0, follow_redirects=True) as client:
                r = client.get(url)
                if r.status_code == 200 and len(r.content) >= 150_000:
                    dest.write_bytes(r.content)
                    return dest
        except Exception:
            continue
    return None


def frame_contains_human_face(image_path: Path, score_threshold: float = 0.72) -> bool:
    """Use OpenCV YuNet (`FaceDetectorYN`) to filter out talking-head reviewer frames during unboxing borrowing."""
    import cv2
    import numpy as np

    if not image_path.is_file():
        return False
    model_path = _ensure_yunet_face_model()
    if not model_path or not hasattr(cv2, "FaceDetectorYN"):
        return False
    try:
        raw = np.fromfile(str(image_path), dtype=np.uint8)
        bgr = cv2.imdecode(raw, cv2.IMREAD_COLOR)
        if bgr is None:
            return False
        h, w = bgr.shape[:2]
        scale = min(1.0, 480.0 / float(max(h, w)))
        resized = cv2.resize(bgr, (max(32, int(w * scale)), max(32, int(h * scale))))
        rh, rw = resized.shape[:2]
        detector = cv2.FaceDetectorYN.create(
            str(model_path),
            "",
            (rw, rh),
            score_threshold=score_threshold,
            nms_threshold=0.3,
            top_k=10,
        )
        _, faces = detector.detect(resized)
        if faces is None or len(faces) == 0:
            return False
        for face in faces:
            fw, fh = float(face[2]), float(face[3])
            if (fw * fh) / float(rw * rh) >= 0.008:
                return True
    except Exception:
        return False
    return False


def borrow_frames_from_unboxing_video(
    product_query: str,
    entity_slug: str,
    max_views: int = 2,
) -> list[DownloadedMasterImage]:
    """Channel 4: Search Bilibili high-res unboxing review (`3~12 min`), strip human-face talking shots,
    and isolate crisp multi-angle product cutouts from the first 40% unboxing showcase window.
    """
    import tempfile
    from videosearch.connectors.sources import BilibiliPublicConnector
    from videosearch.media.keyframes import compute_image_sharpness, extract_single_frame

    q = f"{product_query.strip()} 开箱 外观"
    try:
        cands = BilibiliPublicConnector().discover(q, limit=6, seed_category="ecommerce_product")
    except Exception:
        return []

    # Pick 2~14 min horizontal unboxing reviews with strong views
    suitable = [
        c for c in cands if (c.duration_sec or 0) >= 90.0 and (c.duration_sec or 0) <= 840.0
    ]
    if not suitable:
        return []

    ytdlp = settings.get_ytdlp()
    if not ytdlp:
        return []

    target = suitable[0]
    dur = float(target.duration_sec or 240.0)
    showcase_end = min(110.0, max(35.0, round(dur * 0.40, 1)))
    out_dir = settings.entities_dir / re.sub(r"[^A-Za-z0-9_.-]+", "_", entity_slug)
    out_dir.mkdir(parents=True, exist_ok=True)

    results: list[DownloadedMasterImage] = []
    with tempfile.TemporaryDirectory(prefix="vs_unbox_") as tmp:
        clip_path = Path(tmp) / "unbox_clip.mp4"
        cmd = [
            ytdlp,
            "--no-playlist",
            "--download-sections",
            f"*10-{int(showcase_end)}",
            "-f",
            "bv*[height<=1080][ext=mp4]/b[ext=mp4]/b",
            "-o",
            str(clip_path),
            target.source_url,
        ]
        try:
            subprocess.run(cmd, capture_output=True, timeout=45, check=False)
        except Exception:
            return []

        actual_clips = list(Path(tmp).glob("unbox_clip*"))
        if not actual_clips or actual_clips[0].stat().st_size < 50_000:
            return []
        vid_file = actual_clips[0]

        clip_span = max(15.0, showcase_end - 10.0)
        scored_frames: list[tuple[float, Path]] = []
        for idx in range(1, 7):
            ts = round((clip_span * idx) / 7.0, 2)
            fp = Path(tmp) / f"cand_{idx:02d}.jpg"
            if not extract_single_frame(vid_file, ts, fp):
                continue
            if frame_contains_human_face(fp):
                continue
            try:
                with Image.open(fp) as im:
                    sharp = compute_image_sharpness(im)
                scored_frames.append((sharp, fp))
            except Exception:
                continue

        scored_frames.sort(key=lambda x: x[0], reverse=True)
        for pick_i, (_, fp) in enumerate(scored_frames[:max_views], start=1):
            cut = extract_pure_product_cutout(
                fp,
                bbox_norm=[140, 110, 860, 890],
                out_dir=out_dir,
                prefix=f"unbox4k_{pick_i:02d}",
                prefer_neural_rembg=True,
            )
            if cut:
                results.append(
                    DownloadedMasterImage(
                        local_path=cut.clean_studio_abs,
                        rel_path=cut.clean_studio_rel,
                        final_source_url=f"{target.source_url}#unboxing_borrow_{pick_i}",
                        width=cut.width,
                        height=cut.height,
                        border_whiteness=0.99,
                    )
                )

    return results


def is_eligible_for_fcc_lookup(product_text: str) -> bool:
    """Only RF/wireless electronic hardware marketed in the US carries FCC ID filings."""
    low = (product_text or "").lower()
    if re.search(r"\bfcc\s*id\s*[:#]?\s*[a-z0-9-]{5,18}", low):
        return True
    return any(k in low for k in RF_WIRELESS_KEYWORDS)


def fetch_fccid_external_photos(
    product_query: str,
    entity_slug: str,
    explicit_fcc_id: Optional[str] = None,
    max_photos: int = 2,
) -> list[DownloadedMasterImage]:
    """Channel 6: Query public `fccid.io` mirror (HTTP 200, bypassing apps.fcc.gov 403) for RF hardware
    `External Photos` PDF exhibits and extract orthographic lab 6-view photos via PyMuPDF.
    """
    if not explicit_fcc_id and not is_eligible_for_fcc_lookup(product_query):
        return []

    fcc_page_url: Optional[str] = None
    if explicit_fcc_id:
        clean_id = re.sub(r"[^A-Za-z0-9-]+", "", explicit_fcc_id.strip())
        if len(clean_id) >= 5:
            fcc_page_url = f"https://fccid.io/{clean_id}"

    if not fcc_page_url:
        try:
            with httpx.Client(timeout=15.0, follow_redirects=True, headers=BROWSER_HEADERS) as client:
                resp = client.post(
                    "https://html.duckduckgo.com/html/",
                    data={"q": f"site:fccid.io {product_query} External Photos"},
                )
                if resp.status_code == 200:
                    soup = BeautifulSoup(resp.text, "lxml")
                    for a in soup.select("a.result__a"):
                        href = str(a.get("href") or "").strip()
                        if "uddg=" in href:
                            qs = parse_qs(urlparse(href).query)
                            if qs.get("uddg"):
                                href = unquote(qs["uddg"][0])
                        if "fccid.io/" in href and href.startswith("https://fccid.io/"):
                            fcc_page_url = href
                            break
        except Exception:
            return []

    if not fcc_page_url:
        return []

    # Parse fccid.io detail or exhibit page for External Photos PDF / subpage
    pdf_url: Optional[str] = None
    try:
        with httpx.Client(timeout=20.0, follow_redirects=True, headers=BROWSER_HEADERS) as client:
            r = client.get(fcc_page_url)
            if r.status_code != 200:
                return []
            soup = BeautifulSoup(r.text, "lxml")
            exhibit_page_url: Optional[str] = None
            for a in soup.find_all("a", href=True):
                href = str(a["href"])
                txt = (a.get_text(" ", strip=True) or "").lower()
                full_u = href if href.startswith("http") else f"https://fccid.io{href if href.startswith('/') else '/' + href}"
                if full_u.lower().endswith(".pdf") and ("external" in txt or "photo" in txt or "ext" in full_u.lower()):
                    pdf_url = full_u
                    break
                if ("external-photos" in full_u.lower() or "external photos" in txt) and "fccid.io/" in full_u:
                    exhibit_page_url = full_u

            if not pdf_url and exhibit_page_url:
                r2 = client.get(exhibit_page_url)
                if r2.status_code == 200:
                    soup2 = BeautifulSoup(r2.text, "lxml")
                    for a2 in soup2.find_all("a", href=True):
                        h2 = str(a2["href"])
                        if ".pdf" in h2.lower():
                            pdf_url = h2 if h2.startswith("http") else f"https://fccid.io{h2 if h2.startswith('/') else '/' + h2}"
                            break
    except Exception:
        return []

    if not pdf_url:
        return []

    return extract_diagrams_from_manual_pdf(pdf_url, entity_slug=entity_slug, max_diagrams=max_photos)
