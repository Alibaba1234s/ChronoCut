"""Authentic CS2-style transparent HD Killfeed PNG generator powered by Pillow."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"]
        if bold
        else [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"]
    )
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def render_killfeed_strip(
    out_png: Path,
    kills: list[dict[str, Any]],
    video_w: int = 1920,
    video_h: int = 1080,
    highlight_player: str = "",
) -> Path:
    """Render a full-frame transparent PNG containing stacked CS2-style killfeed banners in the top-right corner."""
    img = Image.new("RGBA", (video_w, video_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    scale = max(0.65, min(1.5, video_h / 1080.0))
    font_name = _load_font(int(21 * scale), bold=True)
    font_wep = _load_font(int(17 * scale), bold=True)
    font_tag = _load_font(int(13 * scale), bold=True)

    pad_right = int(34 * scale)
    y_cursor = int(38 * scale)
    row_h = int(42 * scale)
    gap_y = int(8 * scale)
    px = int(14 * scale)
    item_gap = int(9 * scale)

    hl_low = highlight_player.strip().lower()

    for k in kills[-5:]:
        atk = str(k.get("attacker_name", "Player"))[:22]
        vic = str(k.get("victim_name", "Enemy"))[:22]
        atk_team = str(k.get("attacker_team", "T")).upper()
        vic_team = str(k.get("victim_team", "CT")).upper()
        wep = str(k.get("weapon", "RIFLE")).upper()
        hs = bool(k.get("headshot"))
        ns = bool(k.get("noscope"))
        wb = bool(k.get("wallbang"))
        sm = bool(k.get("thrusmoke"))
        bl = bool(k.get("blind"))

        atk_col = (103, 193, 245, 255) if atk_team == "CT" else (245, 192, 92, 255)
        vic_col = (103, 193, 245, 255) if vic_team == "CT" else (245, 192, 92, 255)
        is_hl = bool(hl_low and hl_low == atk.lower())

        # Build badge list between attacker and victim
        badges: list[tuple[str, tuple[int, int, int, int]]] = [(wep, (235, 240, 248, 255))]
        if wb:
            badges.append(("WB", (251, 191, 36, 255)))
        if sm:
            badges.append(("SMK", (148, 163, 184, 255)))
        if bl:
            badges.append(("BLD", (226, 232, 240, 255)))
        if ns:
            badges.append(("NS", (34, 211, 238, 255)))
        if hs:
            badges.append(("HS", (239, 68, 68, 255)))

        atk_w = draw.textbbox((0, 0), atk, font=font_name)[2]
        vic_w = draw.textbbox((0, 0), vic, font=font_name)[2]
        badges_w = 0
        badge_metrics: list[tuple[str, int, tuple[int, int, int, int]]] = []
        for idx_b, (btxt, bcol) in enumerate(badges):
            fnt = font_wep if idx_b == 0 else font_tag
            bw = draw.textbbox((0, 0), btxt, font=fnt)[2] + (int(10 * scale) if idx_b > 0 else 0)
            badge_metrics.append((btxt, bw, bcol))
            badges_w += bw + item_gap

        total_w = px * 2 + atk_w + item_gap + badges_w + vic_w
        x1 = video_w - pad_right
        x0 = max(int(20 * scale), x1 - total_w)
        y0 = y_cursor
        y1 = y0 + row_h

        bg = (12, 15, 22, 215) if is_hl else (12, 15, 22, 178)
        border = (229, 72, 77, 255) if is_hl else (255, 255, 255, 55)
        draw.rounded_rectangle([x0, y0, x1, y1], radius=int(6 * scale), fill=bg, outline=border, width=max(1, int(2 * scale)))

        cx = x0 + px
        ty_name = y0 + int((row_h - int(22 * scale)) / 2) - 1
        draw.text((cx, ty_name), atk, font=font_name, fill=atk_col)
        cx += atk_w + item_gap

        for idx_b, (btxt, bw, bcol) in enumerate(badge_metrics):
            if idx_b == 0:
                ty_w = y0 + int((row_h - int(18 * scale)) / 2) - 1
                draw.text((cx, ty_w), btxt, font=font_wep, fill=bcol)
            else:
                pill_y0 = y0 + int(9 * scale)
                pill_y1 = y1 - int(9 * scale)
                pill_bg = (bcol[0], bcol[1], bcol[2], 42)
                draw.rounded_rectangle([cx, pill_y0, cx + bw, pill_y1], radius=int(4 * scale), fill=pill_bg, outline=bcol, width=1)
                tw = draw.textbbox((0, 0), btxt, font=font_tag)[2]
                ty_t = y0 + int((row_h - int(14 * scale)) / 2) - 1
                draw.text((cx + (bw - tw) // 2, ty_t), btxt, font=font_tag, fill=bcol)
            cx += bw + item_gap

        draw.text((cx, ty_name), vic, font=font_name, fill=vic_col)
        y_cursor = y1 + gap_y

    img.save(out_png, "PNG")
    return out_png


def render_pgl_player_badge(
    out_png: Path,
    player_name: str,
    team: str = "T",
    clip_tag: str = "",
    video_w: int = 1920,
    video_h: int = 1080,
) -> Path:
    """Render a sleek angled dark-glass PGL Major-style bottom-left player nameplate PNG."""
    img = Image.new("RGBA", (video_w, video_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    scale = max(0.65, min(1.5, video_h / 1080.0))
    font_name = _load_font(int(26 * scale), bold=True)
    font_tag = _load_font(int(14 * scale), bold=True)

    is_ct = str(team).upper() == "CT"
    accent = (56, 189, 248, 255) if is_ct else (245, 190, 45, 255)
    accent_glow = (56, 189, 248, 70) if is_ct else (245, 190, 45, 70)

    clean_name = (player_name or "PLAYER").strip()[:22]
    tag_txt = (clip_tag or "HIGHLIGHT").strip().upper()[:14]

    nw = draw.textbbox((0, 0), clean_name, font=font_name)[2]
    tw = draw.textbbox((0, 0), tag_txt, font=font_tag)[2]

    x0 = int(42 * scale)
    h_bar = int(64 * scale)
    y1 = video_h - int(48 * scale)
    y0 = y1 - h_bar
    sl = int(15 * scale)  # PGL-style angled edge slant
    badge_w = int(68 * scale) + max(nw, tw) + int(42 * scale)

    # Subtle outer glow stroke
    outer = [(x0 + sl, y0), (x0 + badge_w + sl, y0), (x0 + badge_w, y1), (x0, y1)]
    draw.polygon(outer, fill=(10, 12, 18, 224), outline=accent)
    draw.line([outer[0], outer[1]], fill=accent, width=max(2, int(2.5 * scale)))
    draw.line([outer[2], outer[3]], fill=accent, width=max(2, int(2.5 * scale)))

    # Angled left hex/emblem block
    emb_x0 = x0 + int(12 * scale)
    emb_cy = (y0 + y1) // 2
    emb_r = int(18 * scale)
    draw.polygon(
        [
            (emb_x0 + emb_r, emb_cy - emb_r),
            (emb_x0 + emb_r * 2, emb_cy),
            (emb_x0 + emb_r, emb_cy + emb_r),
            (emb_x0, emb_cy),
        ],
        fill=accent_glow,
        outline=accent,
    )
    # Center crisp team letter / icon dot
    draw.text((emb_x0 + int(12 * scale), emb_cy - int(9 * scale)), "C" if is_ct else "T", font=font_tag, fill=accent)

    # Name + subtle tag (clean vertical spacing)
    tx = x0 + int(62 * scale)
    draw.text((tx, y0 + int(9 * scale)), clean_name, font=font_name, fill=(248, 250, 252, 255))
    draw.text((tx, y0 + int(41 * scale)), tag_txt, font=font_tag, fill=accent)

    # Crisp diagonal accent slash on right edge
    rx = x0 + badge_w - int(18 * scale)
    draw.line([(rx + int(8 * scale), y0 + int(10 * scale)), (rx, y1 - int(10 * scale))], fill=accent, width=max(2, int(3 * scale)))

    img.save(out_png, "PNG")
    return out_png
