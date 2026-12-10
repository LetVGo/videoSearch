from __future__ import annotations

import base64
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

import cv2
import httpx
import numpy as np
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from videosearch.config import settings
from videosearch.db.models import PromotedEntity, VideoAsset


AuditStatusLiteral = Literal[
    "approved",
    "rejected_non_product",
    "rejected_clutter",
    "pending_audit",
]

AngleLiteral = Literal[
    "front",
    "side",
    "back",
    "top",
    "isometric",
    "detail",
    "real_shot",
    "non_product",
]


class SingleImageAuditDecision(BaseModel):
    asset_id: int
    is_target_product: bool = Field(
        description="True ONLY if the target physical product itself is clearly shown; False for model hair/skin before-after, pure text charts, awards, or unrelated accessories."
    )
    audit_status: AuditStatusLiteral = "approved"
    detected_angle: AngleLiteral = "front"
    recommended_slot: Optional[str] = Field(
        default=None,
        description="front | side | back_or_detail | real_shot | rejected",
    )
    product_bbox_norm: list[int] = Field(
        default_factory=lambda: [0, 0, 1000, 1000],
        description="[xmin, ymin, xmax, ymax] in 0..1000 tightly bounding ONLY the physical product body, excluding promo badges ($20 OFF, Wirecutter), marketing headlines, and extra gift items.",
    )
    extract_clean_cutout: bool = True
    audit_reason: str = ""


class EntityGalleryAuditPayload(BaseModel):
    entity_id: int
    product_name: str
    decisions: list[SingleImageAuditDecision]


@dataclass
class CutoutExtractionResult:
    clean_studio_abs: Path
    clean_studio_rel: str
    transparent_png_abs: Path
    transparent_png_rel: str
    width: int
    height: int


def build_entity_audit_contact_sheet(
    session: Session,
    entity_id: int,
    out_path: Optional[Path] = None,
) -> Optional[Path]:
    """Render a numbered candidate grid with 0..1000 coordinate rulers so VLM or Host Agent can audit & locate tight product BBoxes."""
    ent = session.get(PromotedEntity, entity_id)
    if not ent:
        return None

    assets = list(
        session.exec(select(VideoAsset).where(VideoAsset.entity_id == entity_id).order_by(VideoAsset.id)).all()
    )
    valid_items: list[tuple[VideoAsset, Path]] = []
    for a in assets:
        p = (settings.resolved_data_dir / a.local_rel_path).resolve()
        if p.is_file():
            valid_items.append((a, p))

    if not valid_items:
        return None

    cols = min(3, len(valid_items))
    rows = (len(valid_items) + cols - 1) // cols
    tile_w, tile_h = 460, 490
    pad = 36  # Ruler margin inside each tile
    box_size = 380

    canvas = Image.new("RGB", (cols * tile_w, rows * tile_h), (18, 23, 34))
    draw = ImageDraw.Draw(canvas)

    for idx, (asset, img_path) in enumerate(valid_items):
        r, c = divmod(idx, cols)
        ox, oy = c * tile_w, r * tile_h

        # Header label
        header = f"Asset #{asset.id} | slot={asset.asset_slot} | {img_path.name[:24]}"
        draw.rectangle([ox + 4, oy + 4, ox + tile_w - 4, oy + 30], fill=(30, 41, 59))
        draw.text((ox + 12, oy + 10), header, fill=(226, 232, 240))

        # Load & stretch image into exact 380x380 normalized 0..1000 square box so ruler ticks map 1:1 to [0..1000]
        ix0, iy0 = ox + pad + 18, oy + 54
        with Image.open(img_path) as im:
            im_rgb = im.convert("RGB").resize((box_size, box_size), Image.Resampling.LANCZOS)
        canvas.paste(im_rgb, (ix0, iy0))
        draw.rectangle([ix0, iy0, ix0 + box_size, iy0 + box_size], outline=(99, 102, 241), width=2)

        # Draw 0..1000 coordinate ticks & grid lines every 100 units
        for tick in range(0, 1001, 200):
            tx = ix0 + int((tick / 1000.0) * box_size)
            ty = iy0 + int((tick / 1000.0) * box_size)
            draw.text((tx - 10, iy0 - 16), str(tick), fill=(148, 163, 184))
            draw.text((ox + 6, ty - 6), str(tick), fill=(148, 163, 184))
            if 0 < tick < 1000:
                draw.line([(tx, iy0), (tx, iy0 + box_size)], fill=(100, 116, 139), width=1)
                draw.line([(ix0, ty), (ix0 + box_size, ty)], fill=(100, 116, 139), width=1)

    if out_path is None:
        audit_dir = settings.media_dir / "audits"
        audit_dir.mkdir(parents=True, exist_ok=True)
        out_path = audit_dir / f"entity_{entity_id}_audit_ruler.jpg"
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)

    canvas.save(out_path, format="JPEG", quality=90)
    return out_path


def _decontaminate_edge_rgb(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Replace backdrop-contaminated edge RGB (e.g. black halo on dark-bg JPEGs or premultiplied RGBA WebPs)
    with clean interior foreground color dilated outward across the semi-transparent transition band.
    """
    core_mask = (alpha >= 235).astype(np.uint8)
    if int(np.count_nonzero(core_mask)) < 32:
        return rgb

    out = rgb.copy().astype(np.float32)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))

    # Iteratively propagate clean interior RGB outward by ~6px into boundary pixels
    propagated = rgb.copy()
    valid = core_mask.copy()
    for _ in range(3):
        dil_rgb = cv2.dilate(propagated, kernel, iterations=1)
        dil_valid = cv2.dilate(valid, kernel, iterations=1)
        newly_filled = (dil_valid > 0) & (valid == 0)
        propagated[newly_filled] = dil_rgb[newly_filled]
        valid = dil_valid

    edge_band = (alpha > 0) & (alpha < 235)
    if np.any(edge_band):
        w_core = (alpha[edge_band].astype(np.float32) / 235.0)[:, None]
        # Blend toward clean interior RGB as alpha drops so dark backdrop color never bleeds onto white canvas
        out[edge_band] = out[edge_band] * (w_core * 0.55) + propagated[edge_band].astype(np.float32) * (
            1.0 - w_core * 0.55
        )
    out[alpha == 0] = 255.0
    return np.clip(out, 0, 255).astype(np.uint8)


def _smooth_contour_alpha(binary_mask: np.ndarray, guide_gray: Optional[np.ndarray] = None) -> np.ndarray:
    """Convert a binary 0/255 mask into a silky, subpixel anti-aliased alpha matte free of 8x8 JPEG stair-steps."""
    h, w = binary_mask.shape[:2]
    # 2x supersampled morphological + Gaussian contour fairing eliminates pixel staircase jaggedness
    up = cv2.resize(binary_mask, (w * 2, h * 2), interpolation=cv2.INTER_LINEAR)
    up = cv2.GaussianBlur(up, (7, 7), 1.8)
    # Soft smoothstep ramp around contour iso-level 128 -> crisp yet anti-aliased 2px subpixel edge
    up_f = np.clip((up.astype(np.float32) - 96.0) / (172.0 - 96.0), 0.0, 1.0)
    up_smooth = np.round(up_f * up_f * (3.0 - 2.0 * up_f) * 255.0).astype(np.uint8)
    alpha = cv2.resize(up_smooth, (w, h), interpolation=cv2.INTER_AREA)

    if guide_gray is not None and guide_gray.shape == alpha.shape:
        # Light joint bilateral pass snaps soft alpha transitions cleanly onto true luminance edges
        alpha = cv2.bilateralFilter(alpha, d=5, sigmaColor=35, sigmaSpace=3)
    alpha = np.where(alpha >= 252, 255, np.where(alpha <= 3, 0, alpha)).astype(np.uint8)
    return alpha


def extract_pure_product_cutout(
    image_path: Path,
    bbox_norm: list[int],
    out_dir: Path,
    prefix: str,
    canvas_size: int = 1200,
    prefer_neural_rembg: bool = False,
) -> Optional[CutoutExtractionResult]:
    """Isolate pure physical product within VLM-verified `bbox_norm`, strip background & floating text/badges,
    preserve native studio RGBA alpha channels when present, and render silky anti-aliased RGBA + pure #FFFFFF 3-view.
    """
    if not image_path.is_file():
        return None

    with Image.open(image_path) as pil_im:
        has_alpha_mode = pil_im.mode in ("RGBA", "LA") or ("transparency" in pil_im.info)
        if has_alpha_mode:
            rgba_full = np.asarray(pil_im.convert("RGBA"), dtype=np.uint8)
            rgb_full = rgba_full[:, :, :3]
            native_alpha_full: Optional[np.ndarray] = rgba_full[:, :, 3]
        else:
            rgb_full = np.asarray(pil_im.convert("RGB"), dtype=np.uint8)
            native_alpha_full = None

    h_full, w_full, _ = rgb_full.shape
    if len(bbox_norm) == 4:
        xn1, yn1, xn2, yn2 = [max(0, min(1000, int(v))) for v in bbox_norm]
    else:
        xn1, yn1, xn2, yn2 = 0, 0, 1000, 1000

    if xn2 - xn1 < 60 or yn2 - yn1 < 60:
        xn1, yn1, xn2, yn2 = 0, 0, 1000, 1000

    x1 = int(round((xn1 / 1000.0) * w_full))
    y1 = int(round((yn1 / 1000.0) * h_full))
    x2 = int(round((xn2 / 1000.0) * w_full))
    y2 = int(round((yn2 / 1000.0) * h_full))

    roi_rgb = rgb_full[y1:y2, x1:x2].copy()
    if roi_rgb.size == 0:
        return None

    # Path 0: Source image ALREADY carries an authentic transparent studio alpha channel (e.g. RGBA WebP/PNG)!
    # Never flatten to RGB (which exposes raw uninitialized 8x8 WebP VP8 macroblocks in alpha==0 areas!).
    used_native_alpha = False
    if native_alpha_full is not None:
        roi_native_a = native_alpha_full[y1:y2, x1:x2].copy()
        transparent_ratio = float(np.mean(roi_native_a < 24))
        opaque_ratio = float(np.mean(roi_native_a > 220))
        if transparent_ratio >= 0.03 and opaque_ratio >= 0.05:
            alpha = _prune_disconnected_clutter_islands(roi_native_a)
            roi_rgb = _decontaminate_edge_rgb(roi_rgb, alpha)
            used_native_alpha = True

    if not used_native_alpha:
        alpha = _segment_product_alpha(roi_rgb, prefer_neural_rembg=prefer_neural_rembg)
        alpha = _prune_disconnected_clutter_islands(alpha)
        roi_rgb = _decontaminate_edge_rgb(roi_rgb, alpha)

    # Tightly trim transparent margins around isolated product
    ys, xs = np.where(alpha > 20)
    if len(xs) < 50 or len(ys) < 50:
        alpha = np.full(roi_rgb.shape[:2], 255, dtype=np.uint8)
        ys, xs = np.where(alpha > 0)

    tx1, tx2 = max(0, int(xs.min()) - 4), min(roi_rgb.shape[1], int(xs.max()) + 5)
    ty1, ty2 = max(0, int(ys.min()) - 4), min(roi_rgb.shape[0], int(ys.max()) + 5)

    trimmed_rgb = roi_rgb[ty1:ty2, tx1:tx2]
    trimmed_alpha = alpha[ty1:ty2, tx1:tx2]

    out_dir.mkdir(parents=True, exist_ok=True)
    rgba_arr = np.dstack([trimmed_rgb, trimmed_alpha])
    rgba_pil = Image.fromarray(rgba_arr, mode="RGBA")

    transparent_abs = out_dir / f"{prefix}_cutout_rgba.png"
    rgba_pil.save(transparent_abs, format="PNG")

    # Compose standardized pure #FFFFFF square studio 3-view card using float32 premultiplied alpha blending
    tw, th = rgba_pil.size
    scale = min((canvas_size * 0.82) / max(1, tw), (canvas_size * 0.82) / max(1, th))
    nw, nh = max(1, int(round(tw * scale))), max(1, int(round(th * scale)))
    resized_rgba = rgba_pil.resize((nw, nh), Image.Resampling.LANCZOS)
    r_arr = np.asarray(resized_rgba, dtype=np.float32)
    a_norm = r_arr[:, :, 3:4] / 255.0
    comp_patch = np.clip(r_arr[:, :, :3] * a_norm + 255.0 * (1.0 - a_norm), 0, 255).astype(np.uint8)

    studio_arr = np.full((canvas_size, canvas_size, 3), 255, dtype=np.uint8)
    px = (canvas_size - nw) // 2
    py = (canvas_size - nh) // 2
    studio_arr[py : py + nh, px : px + nw] = comp_patch
    studio_pil = Image.fromarray(studio_arr, mode="RGB")

    studio_abs = out_dir / f"{prefix}_clean_3view.png"
    studio_pil.save(studio_abs, format="PNG")

    data_root = settings.resolved_data_dir.resolve()
    return CutoutExtractionResult(
        clean_studio_abs=studio_abs,
        clean_studio_rel=studio_abs.relative_to(data_root).as_posix(),
        transparent_png_abs=transparent_abs,
        transparent_png_rel=transparent_abs.relative_to(data_root).as_posix(),
        width=canvas_size,
        height=canvas_size,
    )


def _punch_enclosed_backdrop_loops(
    fg_mask: np.ndarray,
    exterior_bg: np.ndarray,
    delta_e: np.ndarray,
    grad_mag: np.ndarray,
    is_dark_backdrop: bool,
) -> np.ndarray:
    """Remove enclosed pure-backdrop holes trapped inside thin closed cable/lanyard/handle loops,
    while strictly preserving internal product cavities (e.g. recessed dark USB ports), screens, and keycaps.
    """
    if not is_dark_backdrop:
        return fg_mask

    h, w = fg_mask.shape[:2]
    min_dim = float(min(h, w))
    interior_bg_cand = ((fg_mask > 0) & (delta_e < 10.5) & (grad_mag < 18.0)).astype(np.uint8)
    num_lbl, lbls, stats, _ = cv2.connectedComponentsWithStats(interior_bg_cand, connectivity=4)
    if num_lbl <= 1:
        return fg_mask

    # Distance of every foreground pixel to the exterior backdrop:
    # A lanyard/cable loop hole is separated from exterior_bg along >=65% of its perimeter by ONLY a thin cord!
    fg_binary = (~exterior_bg).astype(np.uint8)
    dist_to_ext = cv2.distanceTransform(fg_binary, cv2.DIST_L2, 5)
    max_cord_thickness = max(12.0, min_dim * 0.048)

    out_mask = fg_mask.copy()
    total_px = float(h * w)
    k_ring = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))

    for idx in range(1, num_lbl):
        area = int(stats[idx, cv2.CC_STAT_AREA])
        if area < max(180, int(total_px * 0.0015)) or area > int(total_px * 0.035):
            continue
        comp = (lbls == idx).astype(np.uint8) * 255

        # 1. Must have zero internal bright text/UI islands (protects OLED/LCD displays)
        contours, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            continue
        filled = np.zeros_like(comp)
        cv2.drawContours(filled, contours, -1, 255, thickness=cv2.FILLED)
        filled_area = max(1, int(np.count_nonzero(filled)))
        if (area / float(filled_area)) < 0.965:
            continue

        # 2. Perimeter thin-cord check: >=76% of the pocket's boundary must lie within `max_cord_thickness`
        # of `exterior_bg`. Recessed ports/slots embedded inside a thick solid chassis fail this check cleanly!
        ring = (cv2.dilate(comp, k_ring, iterations=1) > 0) & (comp == 0)
        if int(np.count_nonzero(ring)) < 16:
            continue
        thin_wall_ratio = float(np.mean(dist_to_ext[ring] <= max_cord_thickness))
        if thin_wall_ratio < 0.76:
            continue

        out_mask[lbls == idx] = 0
    return out_mask


def _segment_product_alpha(roi_rgb: np.ndarray, prefer_neural_rembg: bool = False) -> np.ndarray:
    """Segment product foreground alpha (0..255) with JPEG-mosquito tolerance, enclosed loop clearing,
    and 2x supersampled contour smoothing.
    """
    h, w, _ = roi_rgb.shape
    border_w = max(3, int(min(h, w) * 0.035))

    top = roi_rgb[:border_w, :, :].reshape(-1, 3)
    bottom = roi_rgb[h - border_w :, :, :].reshape(-1, 3)
    left = roi_rgb[:, :border_w, :].reshape(-1, 3)
    right = roi_rgb[:, w - border_w :, :].reshape(-1, 3)
    border_pixels = np.concatenate([top, bottom, left, right], axis=0)

    bg_median = np.median(border_pixels, axis=0)
    border_dists = np.linalg.norm(border_pixels.astype(np.float32) - bg_median.astype(np.float32), axis=1)
    uniform_border_ratio = float(np.mean(border_dists < 26.0))

    # Always use studio backdrop segmentation whenever the image has a uniform studio backdrop (even if slot=='real_shot')!
    if uniform_border_ratio >= 0.58 or not prefer_neural_rembg:
        if uniform_border_ratio >= 0.52:
            # Denoise 8x8 JPEG DCT mosquito blocks BEFORE Lab color distance while preserving sharp product rims
            denoised = cv2.bilateralFilter(roi_rgb, d=5, sigmaColor=22, sigmaSpace=5)
            lab = cv2.cvtColor(denoised, cv2.COLOR_RGB2LAB).astype(np.float32)
            bg_patch = np.uint8([[bg_median]])
            bg_lab = cv2.cvtColor(bg_patch, cv2.COLOR_RGB2LAB).astype(np.float32)[0, 0]
            delta_e = np.linalg.norm(lab - bg_lab, axis=2)

            gray = cv2.cvtColor(denoised, cv2.COLOR_RGB2GRAY)
            gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
            gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
            grad_mag = cv2.magnitude(gx, gy)

            is_dark_backdrop = float(np.mean(bg_median)) < 45.0
            # Eat past 8x8 JPEG block noise (`RGB 0..18`) right up to real Sobel product rim edges
            de_thresh = 13.5 if is_dark_backdrop else 14.0
            grad_thresh = 24.0 if is_dark_backdrop else 28.0

            bg_candidate = ((delta_e < de_thresh) & (grad_mag < grad_thresh)).astype(np.uint8)

            # Keep ONLY background components connected to the outer ROI border (protects internal white keycaps/screens!)
            _, labels = cv2.connectedComponents(bg_candidate, connectivity=4)
            border_labels = set(np.unique(labels[0, :]))
            border_labels.update(np.unique(labels[h - 1, :]))
            border_labels.update(np.unique(labels[:, 0]))
            border_labels.update(np.unique(labels[:, w - 1]))
            border_labels.discard(0)

            exterior_bg = np.isin(labels, list(border_labels))
            fg_mask = (~exterior_bg).astype(np.uint8) * 255

            kernel3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
            if is_dark_backdrop:
                # Clear pure-black pockets trapped inside closed thin lanyard / cable loops
                fg_mask = _punch_enclosed_backdrop_loops(
                    fg_mask, exterior_bg, delta_e, grad_mag, is_dark_backdrop=True
                )
                fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_OPEN, kernel3, iterations=1)
                fg_mask = cv2.erode(fg_mask, kernel3, iterations=1)
            else:
                fg_luma = gray[fg_mask > 0]
                if len(fg_luma) > 100 and float(np.median(fg_luma)) < 95.0:
                    bg_or_ghost = (exterior_bg | (gray > 152)).astype(np.uint8)
                    _, g_labels = cv2.connectedComponents(bg_or_ghost, connectivity=4)
                    g_border = set(np.unique(g_labels[0, :]))
                    g_border.update(np.unique(g_labels[h - 1, :]))
                    g_border.update(np.unique(g_labels[:, 0]))
                    g_border.update(np.unique(g_labels[:, w - 1]))
                    g_border.discard(0)
                    fg_mask = (~np.isin(g_labels, list(g_border))).astype(np.uint8) * 255

            fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_CLOSE, kernel3, iterations=1)
            return _smooth_contour_alpha(fg_mask, guide_gray=gray)

    # Complex non-studio background path (video frame fallback): GrabCut + smooth contour fairing
    mask = np.zeros((h, w), np.uint8)
    bgd_model = np.zeros((1, 65), np.float64)
    fgd_model = np.zeros((1, 65), np.float64)
    mx = max(3, int(w * 0.02))
    my = max(3, int(h * 0.02))
    rect = (mx, my, max(10, w - 2 * mx), max(10, h - 2 * my))
    try:
        bgr = cv2.cvtColor(roi_rgb, cv2.COLOR_RGB2BGR)
        cv2.grabCut(bgr, mask, rect, bgd_model, fgd_model, 4, cv2.GC_INIT_WITH_RECT)
        fg = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
        return _smooth_contour_alpha(fg)
    except Exception:
        return np.full((h, w), 255, dtype=np.uint8)


def _prune_disconnected_clutter_islands(alpha: np.ndarray) -> np.ndarray:
    """Remove detached floating letters, callout lines, or badge fragments while preserving main product components."""
    binary = (alpha > 96).astype(np.uint8)
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    if num_labels <= 2:
        return alpha

    areas = stats[1:, cv2.CC_STAT_AREA]
    max_area = int(areas.max()) if len(areas) else 0
    if max_area <= 0:
        return alpha

    # Keep main product body and any substantial detached companion part >= 4.5% of main body area
    keep_labels = [
        lbl_idx + 1
        for lbl_idx, area in enumerate(areas)
        if int(area) >= max(120, int(max_area * 0.045))
    ]
    keep_mask = np.isin(labels, keep_labels)
    cleaned = np.where(keep_mask, alpha, 0).astype(np.uint8)
    return cleaned


def try_audit_entity_via_external_vlm(
    session: Session,
    entity_id: int,
) -> Optional[EntityGalleryAuditPayload]:
    """Call external OpenAI-compatible VLM API (when configured) to audit non-product images and locate tight product BBoxes."""
    if not settings.vlm_api_key:
        return None
    ent = session.get(PromotedEntity, entity_id)
    if not ent:
        return None
    sheet_path = build_entity_audit_contact_sheet(session, entity_id)
    if not sheet_path or not sheet_path.is_file():
        return None

    assets = list(
        session.exec(select(VideoAsset).where(VideoAsset.entity_id == entity_id).order_by(VideoAsset.id)).all()
    )
    asset_ids = [a.id for a in assets if a.id is not None]

    b64 = base64.b64encode(sheet_path.read_bytes()).decode("ascii")
    prompt = (
        f"你是一名严谨的电商商品三视图审核与抠图定位专家。目标实体商品为：{ent.canonical_name}（品牌：{ent.brand_or_developer or '未知'}）。\n"
        f"请逐格审核图中带 0..1000 坐标尺的候选图片（Asset IDs: {asset_ids}），返回严格 JSON 格式（匹配 EntityGalleryAuditPayload）：\n"
        "1. 若图片不含目标商品实体本身（例如纯人物头发对比、纯文字参数表、无关赠品、纯Logo海报），设 is_target_product=false, audit_status='rejected_non_product', recommended_slot='rejected'。\n"
        "2. 若包含目标商品，识别真实视角 detected_angle (front/side/back/top/isometric/detail/real_shot)，并给出紧贴商品主体的归一化框 product_bbox_norm=[xmin,ymin,xmax,ymax]（0..1000），务必把角落促销贴纸($20 OFF/Wirecutter/奖项徽章)、营销大字标题、底部套装横幅排除在框外！"
    )

    try:
        endpoint = settings.vlm_base_url.rstrip("/") + "/chat/completions"
        resp = httpx.post(
            endpoint,
            headers={
                "Authorization": f"Bearer {settings.vlm_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": settings.vlm_model,
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                        ],
                    }
                ],
                "temperature": 0.1,
            },
            timeout=60.0,
        )
        if resp.status_code != 200:
            return None
        content = resp.json()["choices"][0]["message"]["content"]
        return EntityGalleryAuditPayload.model_validate_json(content)
    except Exception:
        return None


def apply_entity_audit_and_cutout(
    session: Session,
    payload: EntityGalleryAuditPayload,
) -> dict[str, int]:
    """Commit VLM/Host-Agent audit decisions, reject non-product images, and generate pure product cutouts."""
    approved_cnt = 0
    rejected_cnt = 0
    cutout_cnt = 0

    out_dir = settings.entities_dir / f"entity_{payload.entity_id}_clean"

    for dec in payload.decisions:
        asset = session.get(VideoAsset, dec.asset_id)
        if not asset or asset.entity_id != payload.entity_id:
            continue

        asset.detected_angle = dec.detected_angle
        asset.audit_reason = dec.audit_reason
        asset.subject_bbox_json = json.dumps(dec.product_bbox_norm)

        if not dec.is_target_product or dec.audit_status.startswith("rejected") or dec.recommended_slot == "rejected":
            asset.audit_status = (
                dec.audit_status if dec.audit_status.startswith("rejected") else "rejected_non_product"
            )
            rejected_cnt += 1
            session.add(asset)
            continue

        asset.audit_status = "approved"
        if dec.recommended_slot in ("front", "side", "back_or_detail", "real_shot"):
            asset.asset_slot = dec.recommended_slot
            asset.asset_type = "real_shot_orig" if dec.recommended_slot == "real_shot" else "three_view_orig"

        approved_cnt += 1

        if dec.extract_clean_cutout:
            src_abs = (settings.resolved_data_dir / asset.local_rel_path).resolve()
            prefer_neural = dec.recommended_slot == "real_shot"
            cut = extract_pure_product_cutout(
                src_abs,
                bbox_norm=dec.product_bbox_norm,
                out_dir=out_dir,
                prefix=f"asset_{asset.id}_{asset.asset_slot}",
                prefer_neural_rembg=prefer_neural,
            )
            if cut:
                asset.clean_cutout_rel_path = cut.clean_studio_rel
                asset.transparent_png_rel_path = cut.transparent_png_rel
                cutout_cnt += 1

        session.add(asset)

    session.commit()
    return {
        "approved": approved_cnt,
        "rejected": rejected_cnt,
        "cutouts_generated": cutout_cnt,
    }
