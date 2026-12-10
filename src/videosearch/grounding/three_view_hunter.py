from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from videosearch.grounding.master_image import (
    BROWSER_HEADERS,
    DownloadedMasterImage,
    download_master_image,
    unwrap_master_image_url,
)

WEB_HEADERS = {
    "User-Agent": BROWSER_HEADERS["User-Agent"],
    "Accept": "application/json,text/html,application/xhtml+xml,*/*;q=0.9",
}


@dataclass
class ExtractedWebProduct:
    source_url: str
    extraction_tier: str  # shopify_json | schema_json_ld | opengraph_dom
    name: str
    brand: Optional[str] = None
    sku_or_model: Optional[str] = None
    price_display: Optional[str] = None
    gallery_image_urls: list[str] = field(default_factory=list)
    spin_360_urls: list[str] = field(default_factory=list)
    spec_diagram_urls: list[str] = field(default_factory=list)
    manual_pdf_urls: list[str] = field(default_factory=list)


@dataclass
class ThreeViewPackResult:
    product: ExtractedWebProduct
    front_img: Optional[DownloadedMasterImage] = None
    side_img: Optional[DownloadedMasterImage] = None
    back_or_detail_img: Optional[DownloadedMasterImage] = None
    real_shot_imgs: list[DownloadedMasterImage] = field(default_factory=list)
    spec_sheet_imgs: list[DownloadedMasterImage] = field(default_factory=list)
    short_circuited_at: str = "tier1_official_gallery"


def extract_product_from_url(url: str) -> Optional[ExtractedWebProduct]:
    """4-Tier resilient product & original-image extractor (zero brittle CSS class dependency)."""
    if not url or not url.startswith(("http://", "https://")):
        return None

    # Tier 1A: Shopify universal `.json` zero-DOM endpoint
    shopify_prod = _try_shopify_json_endpoint(url)
    if shopify_prod:
        return shopify_prod

    # Fetch HTML once for Tier 1B (JSON-LD / NextData / OpenGraph) + Tier 2/3 (360 spin / spec diagrams / PDFs)
    try:
        with httpx.Client(timeout=25.0, follow_redirects=True, headers=WEB_HEADERS) as client:
            resp = client.get(url)
            if resp.status_code >= 400:
                return None
            final_url = str(resp.url)
            html = resp.text
    except Exception:
        return None

    soup = BeautifulSoup(html, "lxml")

    # Tier 1B: Schema.org JSON-LD (@type == "Product")
    ld_prod = _parse_json_ld_product(soup, final_url)

    # Supplement with DOM high-res image & 360-spin & spec-sheet & manual PDF discovery
    dom_gallery, spin_urls, spec_urls, pdf_urls = _scan_dom_media_assets(soup, final_url)

    if ld_prod:
        seen = set(ld_prod.gallery_image_urls)
        for u in dom_gallery:
            if u not in seen:
                seen.add(u)
                ld_prod.gallery_image_urls.append(u)
        ld_prod.spin_360_urls = spin_urls
        ld_prod.spec_diagram_urls = spec_urls
        ld_prod.manual_pdf_urls = pdf_urls
        return ld_prod

    # Tier 1C: OpenGraph & Heuristic Semantic Fallback
    og_title = _meta_content(soup, "og:title") or (soup.title.string.strip() if soup.title and soup.title.string else "")
    og_image = _meta_content(soup, "og:image")
    og_price = _meta_content(soup, "product:price:amount") or _meta_content(soup, "og:price:amount")
    og_currency = _meta_content(soup, "product:price:currency") or _meta_content(soup, "og:price:currency") or ""
    og_brand = _meta_content(soup, "product:brand") or _meta_content(soup, "og:site_name")

    gallery: list[str] = []
    if og_image:
        gallery.append(unwrap_master_image_url(urljoin(final_url, og_image)))
    for u in dom_gallery:
        if u not in gallery:
            gallery.append(u)

    if not og_title and not gallery:
        return None

    return ExtractedWebProduct(
        source_url=final_url,
        extraction_tier="opengraph_dom",
        name=og_title[:160] or "Unnamed Product",
        brand=og_brand,
        price_display=f"{og_currency} {og_price}".strip() if og_price else None,
        gallery_image_urls=gallery,
        spin_360_urls=spin_urls,
        spec_diagram_urls=spec_urls,
        manual_pdf_urls=pdf_urls,
    )


def build_three_view_pack_from_web(
    url: str,
    entity_slug: str,
    max_real_shots: int = 3,
) -> Optional[ThreeViewPackResult]:
    """Run short-circuit waterfall to assemble authentic Front / Side / Back-Detail 3-Views + Real-Shots."""
    prod = extract_product_from_url(url)
    if not prod:
        return None

    result = ThreeViewPackResult(product=prod)

    # Priority Channel 1: If 360-spin sequence (e.g. 24 or 36 frames) exists, pick 0°, 90°, 180° directly!
    if len(prod.spin_360_urls) >= 8:
        n = len(prod.spin_360_urls)
        picks = [
            ("front", prod.spin_360_urls[0]),
            ("side", prod.spin_360_urls[n // 4]),
            ("back", prod.spin_360_urls[n // 2]),
        ]
        for slot_name, u in picks:
            dl = download_master_image(u, entity_slug, prefix=f"spin360_{slot_name}")
            if dl:
                if slot_name == "front":
                    result.front_img = dl
                elif slot_name == "side":
                    result.side_img = dl
                else:
                    result.back_or_detail_img = dl
        if result.front_img and result.side_img and result.back_or_detail_img:
            result.short_circuited_at = "channel1_360_spin_turntable"
            return result

    # Channel 1B: Download master gallery images (including all hidden SKU variant images)
    # Classify pure white-background studio images into Front / Side / Back-Detail 3-view slots,
    # and non-white-background rich images into Seller Official Real-Shot slots!
    clean_white_imgs: list[DownloadedMasterImage] = []
    lifestyle_imgs: list[DownloadedMasterImage] = []

    for idx, img_url in enumerate(prod.gallery_image_urls[:14], start=1):
        dl = download_master_image(img_url, entity_slug, prefix=f"master_{idx:02d}", min_dim=300)
        if not dl:
            continue
        if dl.border_whiteness >= 0.75:
            clean_white_imgs.append(dl)
        else:
            lifestyle_imgs.append(dl)

        # Short-circuit once we have >=3 clean white-bg views AND >=2 real-shot photos!
        if len(clean_white_imgs) >= 3 and len(lifestyle_imgs) >= 2:
            break

    # Assign 3-View slots prioritizing clean white-background studio shots, falling back to sharp product shots
    pool_for_3view = clean_white_imgs + [x for x in lifestyle_imgs if x not in clean_white_imgs]
    if len(pool_for_3view) >= 1 and not result.front_img:
        result.front_img = pool_for_3view[0]
    if len(pool_for_3view) >= 2 and not result.side_img:
        result.side_img = pool_for_3view[1]
    if len(pool_for_3view) >= 3 and not result.back_or_detail_img:
        result.back_or_detail_img = pool_for_3view[2]

    used_paths = {
        x.local_path
        for x in (result.front_img, result.side_img, result.back_or_detail_img)
        if x is not None
    }
    for lf in lifestyle_imgs:
        if lf.local_path not in used_paths and len(result.real_shot_imgs) < max_real_shots:
            result.real_shot_imgs.append(lf)

    # Channel 2 Fallback: Cross-platform Amazon / 1688 pure white-bg net-image borrowing if brand site lacks white-bg views
    if len(clean_white_imgs) < 2 and prod.name:
        from videosearch.grounding.deep_channels import borrow_clean_white_bg_from_amazon_or_1688

        q_borrow = f"{prod.brand or ''} {prod.name}".strip()
        borrowed = borrow_clean_white_bg_from_amazon_or_1688(q_borrow, entity_slug=entity_slug, max_images=3)
        for b_img in borrowed:
            if not result.front_img:
                result.front_img = b_img
                result.short_circuited_at = "channel2_amazon_1688_white_bg"
            elif not result.side_img:
                result.side_img = b_img
                result.short_circuited_at = "channel2_amazon_1688_white_bg"
            elif not result.back_or_detail_img:
                result.back_or_detail_img = b_img
                result.short_circuited_at = "channel2_amazon_1688_white_bg"

    # Channel 3A Fallback: If 3-view slots still incomplete, pull bottom Spec / Dimension structure diagrams
    if not (result.front_img and result.side_img and result.back_or_detail_img) and prod.spec_diagram_urls:
        for s_idx, s_url in enumerate(prod.spec_diagram_urls[:2], start=1):
            dl = download_master_image(s_url, entity_slug, prefix=f"spec_dim_{s_idx}", min_dim=320)
            if dl:
                result.spec_sheet_imgs.append(dl)
                if not result.back_or_detail_img:
                    result.back_or_detail_img = dl
                    result.short_circuited_at = "channel3_spec_dimension_diagram"

    # Channel 3B Fallback: Extract vector/raster product structure diagrams from PDF user manuals
    if not (result.front_img and result.side_img and result.back_or_detail_img) and prod.manual_pdf_urls:
        from videosearch.grounding.deep_channels import extract_diagrams_from_manual_pdf

        for pdf_u in prod.manual_pdf_urls[:1]:
            pdf_diagrams = extract_diagrams_from_manual_pdf(pdf_u, entity_slug=entity_slug, max_diagrams=2)
            for p_img in pdf_diagrams:
                result.spec_sheet_imgs.append(p_img)
                if not result.side_img:
                    result.side_img = p_img
                    result.short_circuited_at = "channel3b_pdf_manual_diagram"
                elif not result.back_or_detail_img:
                    result.back_or_detail_img = p_img
                    result.short_circuited_at = "channel3b_pdf_manual_diagram"

    # Channel 4 Fallback: Borrow unobscured (face-filtered) product views from 4K unboxing review video
    if not (result.front_img and result.side_img and result.back_or_detail_img) and prod.name:
        from videosearch.grounding.deep_channels import borrow_frames_from_unboxing_video

        q_unbox = f"{prod.brand or ''} {prod.sku_or_model or prod.name}".strip()
        unbox_imgs = borrow_frames_from_unboxing_video(q_unbox, entity_slug=entity_slug, max_views=2)
        for u_img in unbox_imgs:
            if not result.side_img:
                result.side_img = u_img
                result.short_circuited_at = "channel4_unboxing_4k_borrow"
            elif not result.back_or_detail_img:
                result.back_or_detail_img = u_img
                result.short_circuited_at = "channel4_unboxing_4k_borrow"

    # Channel 6 Fallback: Public FCC ID (`fccid.io`) External Photos 6-Views for RF/wireless electronics
    if not (result.front_img and result.side_img and result.back_or_detail_img) and prod.name:
        from videosearch.grounding.deep_channels import fetch_fccid_external_photos

        q_fcc = f"{prod.brand or ''} {prod.sku_or_model or prod.name}".strip()
        fcc_imgs = fetch_fccid_external_photos(q_fcc, entity_slug=entity_slug, max_photos=2)
        for f_img in fcc_imgs:
            result.spec_sheet_imgs.append(f_img)
            if not result.side_img:
                result.side_img = f_img
                result.short_circuited_at = "channel6_fccid_external_photos"
            elif not result.back_or_detail_img:
                result.back_or_detail_img = f_img
                result.short_circuited_at = "channel6_fccid_external_photos"

    return result


def _try_shopify_json_endpoint(url: str) -> Optional[ExtractedWebProduct]:
    """Probe `<shopify_product_url>.json` for zero-DOM access to full SKU variants & master images."""
    parsed = urlparse(url)
    if "/products/" not in parsed.path.lower():
        return None
    clean_path = parsed.path.rstrip("/")
    if not clean_path.endswith(".json"):
        clean_path = clean_path + ".json"
    json_url = parsed._replace(path=clean_path, query="", fragment="").geturl()

    payload = None
    for hdrs in ({"Accept": "application/json"}, WEB_HEADERS):
        try:
            with httpx.Client(timeout=15.0, follow_redirects=True, headers=hdrs) as client:
                resp = client.get(json_url)
                if resp.status_code == 200 and "json" in resp.headers.get("content-type", "").lower():
                    payload = resp.json()
                    break
        except Exception:
            continue
    if not payload:
        return None

    p = payload.get("product")
    if not isinstance(p, dict) or not p.get("title"):
        return None

    imgs: list[str] = []
    for im in p.get("images") or []:
        src = im.get("src") if isinstance(im, dict) else None
        if src:
            master = unwrap_master_image_url(src)
            if master not in imgs:
                imgs.append(master)

    variants = p.get("variants") or []
    first_var = variants[0] if variants and isinstance(variants[0], dict) else {}
    price = first_var.get("price")
    sku = first_var.get("sku") or str(p.get("id") or "")

    return ExtractedWebProduct(
        source_url=url,
        extraction_tier="shopify_json",
        name=str(p["title"]).strip(),
        brand=str(p.get("vendor") or "").strip() or None,
        sku_or_model=str(sku).strip() or None,
        price_display=str(price) if price else None,
        gallery_image_urls=imgs,
    )


def _parse_json_ld_product(soup: BeautifulSoup, base_url: str) -> Optional[ExtractedWebProduct]:
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw.strip())
        except Exception:
            continue
        prod_obj = _find_product_node(data)
        if not prod_obj:
            continue

        name = str(prod_obj.get("name") or "").strip()
        if not name:
            continue

        brand_val = prod_obj.get("brand")
        if isinstance(brand_val, dict):
            brand = str(brand_val.get("name") or "").strip() or None
        elif isinstance(brand_val, str):
            brand = brand_val.strip() or None
        else:
            brand = None

        sku = str(prod_obj.get("sku") or prod_obj.get("mpn") or prod_obj.get("model") or "").strip() or None

        offers = prod_obj.get("offers")
        if isinstance(offers, list) and offers:
            offers = offers[0]
        price_disp: Optional[str] = None
        if isinstance(offers, dict):
            pr = offers.get("price") or offers.get("lowPrice")
            cur = offers.get("priceCurrency") or ""
            if pr is not None:
                price_disp = f"{cur} {pr}".strip()

        raw_imgs = prod_obj.get("image") or []
        if isinstance(raw_imgs, str):
            raw_imgs = [raw_imgs]
        elif isinstance(raw_imgs, dict):
            raw_imgs = [raw_imgs.get("url") or raw_imgs.get("contentUrl")]

        imgs: list[str] = []
        for u in raw_imgs:
            if isinstance(u, dict):
                u = u.get("url") or u.get("contentUrl")
            if isinstance(u, str) and u.strip():
                full = unwrap_master_image_url(urljoin(base_url, u.strip()))
                if full not in imgs:
                    imgs.append(full)

        return ExtractedWebProduct(
            source_url=base_url,
            extraction_tier="schema_json_ld",
            name=name,
            brand=brand,
            sku_or_model=sku,
            price_display=price_disp,
            gallery_image_urls=imgs,
        )
    return None


def _find_product_node(node: Any) -> Optional[dict[str, Any]]:
    if isinstance(node, dict):
        t = node.get("@type")
        types = [t] if isinstance(t, str) else (t if isinstance(t, list) else [])
        if any(str(x).lower() in ("product", "productgroup") for x in types):
            return node
        for key in ("@graph", "mainEntity", "item"):
            if key in node:
                found = _find_product_node(node[key])
                if found:
                    return found
    elif isinstance(node, list):
        for item in node:
            found = _find_product_node(item)
            if found:
                return found
    return None


def _scan_dom_media_assets(
    soup: BeautifulSoup,
    base_url: str,
) -> tuple[list[str], list[str], list[str], list[str]]:
    gallery: list[str] = []
    spin_360: list[str] = []
    spec_diagrams: list[str] = []
    manual_pdfs: list[str] = []

    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, str(a["href"]).strip())
        if href.lower().split("?")[0].endswith(".pdf"):
            anchor = (a.get_text(" ", strip=True) + " " + href).lower()
            if any(k in anchor for k in ("manual", "guide", "spec", "说明", "手册", "参数")):
                if href not in manual_pdfs:
                    manual_pdfs.append(href)

    for img in soup.find_all("img"):
        src = (
            img.get("data-zoom-image")
            or img.get("data-large_image")
            or img.get("data-master")
            or img.get("data-src")
            or img.get("src")
        )
        srcset = img.get("srcset") or img.get("data-srcset")
        if srcset:
            # Take largest candidate from srcset
            parts = [p.strip().split(" ")[0] for p in str(srcset).split(",") if p.strip()]
            if parts:
                src = parts[-1]
        if not src or str(src).startswith("data:"):
            continue
        full = unwrap_master_image_url(urljoin(base_url, str(src).strip()))
        low = full.lower()
        if any(
            skip in low
            for skip in (
                "logo",
                "icon",
                "avatar",
                "payment",
                "badge",
                "sprite",
                ".svg",
                ".gif",
                "1x1",
                "facebook.com/tr",
                "google-analytics",
                "doubleclick",
                "bat.bing.com",
                "pixel",
                "noscript=1",
            )
        ):
            continue
        alt = str(img.get("alt") or "").lower()

        if re.search(r"(?:spin|360|turntable|frame)[_-]?\d{1,3}\.", low):
            if full not in spin_360:
                spin_360.append(full)
        elif any(k in (low + " " + alt) for k in ("dimension", "spec", "size-chart", "diagram", "尺寸", "规格", "参数")):
            if full not in spec_diagrams:
                spec_diagrams.append(full)
        else:
            if full not in gallery:
                gallery.append(full)

    return gallery, spin_360, spec_diagrams, manual_pdfs


def _meta_content(soup: BeautifulSoup, prop: str) -> Optional[str]:
    tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
    if tag and tag.get("content"):
        return str(tag["content"]).strip()
    return None
