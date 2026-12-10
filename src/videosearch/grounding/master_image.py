from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
import numpy as np
from PIL import Image

from videosearch.core.config import settings

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
}


@dataclass
class DownloadedMasterImage:
    local_path: Path
    rel_path: str
    final_source_url: str
    width: int
    height: int
    border_whiteness: float  # 0.0 ~ 1.0: >=0.78 strongly indicates clean studio white-bg image


def unwrap_master_image_url(url: str) -> str:
    """Strip CDN thumbnail/resize suffixes to recover uncompressed master original URLs."""
    if not url or not url.startswith(("http://", "https://")):
        return url

    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()
    path = parsed.path

    # 1. Shopify CDN: strip _480x480, _720x, _large, _grande and width/height query params
    if "shopify.com" in host or "/cdn/shop/" in path:
        path = re.sub(
            r"_(?:\d+x\d*|\d*x\d+|pico|icon|thumb|small|compact|medium|large|grande|master|crop_center)(?=\.[a-zA-Z]{3,4}$)",
            "",
            path,
        )
        kept_qs = [
            (k, v)
            for k, v in parse_qsl(parsed.query)
            if k.lower() not in ("width", "height", "crop")
        ]
        return urlunparse(parsed._replace(path=path, query=urlencode(kept_qs)))

    # 2. Amazon Media CDN: strip ._AC_SX679_ / ._AC_UL320_ / ._SS100_ modifiers
    if "media-amazon.com" in host or "ssl-images-amazon.com" in host:
        path = re.sub(r"\._[^/]+_(?=\.[a-zA-Z]{3,4}$)", "", path)
        return urlunparse(parsed._replace(path=path, query=""))

    # 3. Alibaba / Taobao / Tmall / 1688 / Aliyun OSS / Tencent COS
    if any(d in host for d in ("alicdn.com", "taobaocdn.com", "aliyuncs.com", "myqcloud.com")):
        path = re.sub(r"_\d+x\d+[a-zA-Z0-9_]*\.[a-zA-Z]{3,4}$", "", path)
        path = re.sub(r"\.summ\.[a-zA-Z]{3,4}$", "", path)
        kept_qs = [
            (k, v)
            for k, v in parse_qsl(parsed.query)
            if not k.lower().startswith(("x-oss-process", "imageview", "image_process"))
        ]
        return urlunparse(parsed._replace(path=path, query=urlencode(kept_qs)))

    # 4. JD 360buyimg CDN: upgrade /n1/..n9/ or /s400x400_jfs/ to /n0/jfs/
    if "360buyimg.com" in host:
        path = re.sub(r"/n[1-9]/", "/n0/", path)
        path = re.sub(r"/s\d+x\d+_jfs/", "/jfs/", path)
        return urlunparse(parsed._replace(path=path))

    # 5. Apple App Store mzstatic CDN: upgrade artwork icon to 1024x1024bb.png
    if "mzstatic.com" in host:
        path = re.sub(r"/\d+x\d+bb\.(?:jpg|png|webp)$", "/1024x1024bb.png", path)
        return urlunparse(parsed._replace(path=path))

    return url


def measure_border_whiteness(img: Image.Image) -> float:
    """Measure fraction of outer border pixels that are near pure white (RGB >= 240)."""
    rgb = np.asarray(img.convert("RGB"), dtype=np.uint8)
    h, w, _ = rgb.shape
    if h < 16 or w < 16:
        return 0.0
    bw = max(4, int(min(h, w) * 0.05))
    top = rgb[:bw, :, :].reshape(-1, 3)
    bottom = rgb[h - bw :, :, :].reshape(-1, 3)
    left = rgb[:, :bw, :].reshape(-1, 3)
    right = rgb[:, w - bw :, :].reshape(-1, 3)
    border = np.concatenate([top, bottom, left, right], axis=0)
    white_mask = (border[:, 0] >= 240) & (border[:, 1] >= 240) & (border[:, 2] >= 240)
    return round(float(np.mean(white_mask)), 3)


def download_master_image(
    url: str,
    entity_slug: str,
    prefix: str = "img",
    min_dim: int = 240,
) -> Optional[DownloadedMasterImage]:
    """Unwrap CDN URL to master original, download, verify dimensions, and save under data/media/entities/."""
    if not url:
        return None
    if url.startswith("//"):
        url = "https:" + url

    master_url = unwrap_master_image_url(url)
    candidates = [master_url] if master_url == url else [master_url, url]

    safe_slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", entity_slug).strip("_") or "entity"
    out_dir = settings.entities_dir / safe_slug
    out_dir.mkdir(parents=True, exist_ok=True)

    proxy = settings.get_outbound_proxy(master_url)
    with httpx.Client(timeout=25.0, follow_redirects=True, headers=BROWSER_HEADERS, proxy=proxy) as client:
        for candidate_url in candidates:
            try:
                resp = client.get(candidate_url)
                if resp.status_code >= 400 or len(resp.content) < 1500:
                    continue
                digest = hashlib.sha1(resp.content).hexdigest()[:10]
                tmp_path = out_dir / f"{prefix}_{digest}.tmp"
                tmp_path.write_bytes(resp.content)

                with Image.open(tmp_path) as im:
                    w, h = im.size
                    if w < min_dim or h < min_dim:
                        tmp_path.unlink(missing_ok=True)
                        continue
                    whiteness = measure_border_whiteness(im)
                    fmt = (im.format or "JPEG").upper()
                    ext = ".png" if fmt == "PNG" else (".webp" if fmt == "WEBP" else ".jpg")
                    final_path = out_dir / f"{prefix}_{digest}{ext}"
                    rgb_or_rgba = im.copy()

                if not final_path.exists():
                    if ext == ".jpg":
                        rgb_or_rgba.convert("RGB").save(final_path, format="JPEG", quality=95)
                    else:
                        rgb_or_rgba.save(final_path)
                tmp_path.unlink(missing_ok=True)

                return DownloadedMasterImage(
                    local_path=final_path,
                    rel_path=final_path.relative_to(settings.resolved_data_dir).as_posix(),
                    final_source_url=str(resp.url),
                    width=w,
                    height=h,
                    border_whiteness=whiteness,
                )
            except Exception:
                continue
    return None
