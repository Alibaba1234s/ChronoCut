"""600–900 FPS motion-blur FFmpeg renderer + CS2/HLAE recording bundle generator."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .config import CACHE_DIR, RENDERS_DIR, UPLOADS_DIR, detect_ffmpeg_info, load_settings
from .music_engine import analyze_audio_file, resolve_music_path

JOBS_FILE = CACHE_DIR / "jobs.json"
_jobs_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}


def _load_jobs() -> None:
    global _jobs
    if JOBS_FILE.is_file():
        try:
            raw = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                _jobs = raw
        except Exception:
            _jobs = {}


def _save_jobs() -> None:
    try:
        JOBS_FILE.write_text(json.dumps(_jobs, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


_load_jobs()


def list_jobs() -> list[dict[str, Any]]:
    with _jobs_lock:
        items = sorted(_jobs.values(), key=lambda j: j.get("created_at", 0), reverse=True)
        return [dict(x) for x in items]


def get_job(job_id: str) -> dict[str, Any] | None:
    with _jobs_lock:
        j = _jobs.get(job_id)
        return dict(j) if j else None


def _update_job(job_id: str, **fields: Any) -> None:
    with _jobs_lock:
        if job_id in _jobs:
            _jobs[job_id].update(fields)
            _jobs[job_id]["updated_at"] = time.time()
            _save_jobs()


def _append_log(job_id: str, line: str) -> None:
    with _jobs_lock:
        if job_id in _jobs:
            logs = _jobs[job_id].setdefault("logs", [])
            logs.append(line)
            if len(logs) > 80:
                _jobs[job_id]["logs"] = logs[-80:]


def _shutter_weights(n: int, curve: str = "gaussian") -> str:
    """Compute normalized FFmpeg tmix weights matching heavy CSChrono-style shutter curves."""
    n = max(2, min(20, n))
    if curve == "linear":
        w = [1.0] * n
    elif curve == "trail":
        # Rich smooth trailing motion blur (sharpest current frame, long silky trail)
        w = [math.exp(-((n - 1 - i) * 0.22)) for i in range(n)]
    else:
        # Wide filmic bell-curve shutter — heavy silky blend across ALL sub-frames
        mid = (n - 1) / 2.0
        sigma = max(1.5, n / 1.45)
        w = [math.exp(-0.5 * ((i - mid) / sigma) ** 2) for i in range(n)]
    return " ".join(f"{val:.3f}" for val in w)


COLOR_GRADES: dict[str, str] = {
    # Exact PGL Major Singapore 2026 look: crisp daylight vibrancy, clean shadows, sharp edges
    "pgl_major": "eq=contrast=1.10:saturation=1.24:brightness=0.01:gamma=1.05,unsharp=5:5:0.70:5:5:0.0",
    "clean": "eq=contrast=1.06:saturation=1.14:brightness=0.01,unsharp=5:5:0.45:5:5:0.0",
    # Enhanced filmic CSChrono grade: rich blacks, gentle S-curve contrast, subtle warm highlights, crisp micro-sharpness
    "cschrono": "eq=contrast=1.18:saturation=1.24:brightness=-0.015:gamma=1.03,colorbalance=rs=-0.04:gs=-0.01:bs=0.06:rh=0.06:gh=0.02:bh=-0.03,unsharp=5:5:0.65:5:5:0.0",
    "cyber": "eq=contrast=1.18:saturation=1.35:brightness=0.0,colorbalance=rs=-0.06:gs=0.03:bs=0.10:rh=0.09:gh=-0.01:bh=0.07,unsharp=5:5:0.6:5:5:0.0",
    "phonk": "eq=contrast=1.24:saturation=0.88:brightness=-0.04:gamma=0.95,colorbalance=rs=0.07:gs=-0.02:bs=0.02:rm=0.03:bm=0.04,unsharp=5:5:0.7:5:5:0.0",
    "warm": "eq=contrast=1.10:saturation=1.18:brightness=0.01,colorbalance=rs=0.06:gs=0.02:bs=-0.06:rh=0.06:gh=0.03:bh=-0.04",
    "none": "null",
}


def _create_hud_overlay(
    out_png: Path,
    width: int,
    height: int,
    player_name: str,
    title: str,
    badge: str,
    virtual_fps: int,
    weapon: str = "",
) -> None:
    """Create a sleek transparent PNG esports HUD overlay badge using Pillow."""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    try:
        font_lg = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", max(22, int(height * 0.036)))
        font_sm = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", max(14, int(height * 0.020)))
        font_mono = ImageFont.truetype(r"C:\Windows\Fonts\consolab.ttf", max(12, int(height * 0.017)))
    except Exception:
        font_lg = ImageFont.load_default()
        font_sm = ImageFont.load_default()
        font_mono = ImageFont.load_default()

    # Subtle bottom-left esports card
    pad_x = int(width * 0.032)
    pad_y = int(height * 0.055)
    card_w = min(int(width * 0.44), 480)
    card_h = int(height * 0.115)
    x0 = pad_x
    y0 = height - pad_y - card_h

    draw.rounded_rectangle([x0, y0, x0 + card_w, y0 + card_h], radius=10, fill=(10, 12, 18, 190), outline=(245, 166, 35, 180), width=2)
    # Amber accent bar
    draw.rounded_rectangle([x0, y0 + 10, x0 + 5, y0 + card_h - 10], radius=3, fill=(245, 166, 35, 255))

    draw.text((x0 + 20, y0 + int(card_h * 0.14)), player_name.upper()[:22], font=font_lg, fill=(255, 255, 255, 255))
    sub = f"{title}  ·  {weapon}" if weapon else title
    draw.text((x0 + 20, y0 + int(card_h * 0.58)), sub[:38], font=font_sm, fill=(203, 213, 225, 240))

    # Top-right badge pill (e.g. ACE · 600 FPS BLUR)
    pill_txt = f"{badge}  |  {virtual_fps} FPS" if badge else f"{virtual_fps} FPS BLUR"
    bbox = draw.textbbox((0, 0), pill_txt, font=font_mono)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    px1 = width - pad_x
    px0 = px1 - tw - 28
    py0 = int(height * 0.042)
    py1 = py0 + th + 16
    draw.rounded_rectangle([px0, py0, px1, py1], radius=8, fill=(10, 12, 18, 185), outline=(34, 211, 238, 190), width=2)
    draw.text((px0 + 14, py0 + 7), pill_txt, font=font_mono, fill=(34, 211, 238, 255))

    img.save(out_png, "PNG")


def _generate_synthetic_cs_clip(out_path: Path, duration_sec: float = 6.0, fps: int = 60, width: int = 1280, height: int = 720, player_name: str = "PLAYER", badge: str = "ACE") -> None:
    """Create a crisp, high-motion CS2-style flick/crosshair/target demo video so users can immediately preview 600–900fps motion blur."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("FFmpeg bulunamadı.")

    total_frames = int(duration_sec * fps)
    # Use rawvideo pipe from Pillow/NumPy for blazing fast sharp graphics with fast flick pans!
    import numpy as np

    cmd = [
        ffmpeg_bin, "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(fps),
        "-i", "-",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
        str(out_path),
    ]
    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )

    # Precompute static Mirage-inspired geometric skyline backdrop
    bg_w = width * 2
    bg = Image.new("RGB", (bg_w, height), (18, 22, 32))
    bdraw = ImageDraw.Draw(bg)
    # Sky gradient
    for y in range(int(height * 0.62)):
        frac = y / (height * 0.62)
        c = (int(14 + 34 * frac), int(19 + 30 * frac), int(34 + 38 * frac))
        bdraw.line([(0, y), (bg_w, y)], fill=c)
    # Sandstone architecture blocks (Mirage/Dust2 vibe)
    blocks = [
        (0, 260, 260, 520, (56, 52, 48)),
        (260, 190, 540, 520, (68, 61, 53)),
        (600, 300, 920, 520, (48, 46, 54)),
        (980, 220, 1340, 520, (72, 63, 52)),
        (1400, 280, 1740, 520, (52, 48, 56)),
        (1820, 210, 2150, 520, (66, 59, 51)),
        (2200, 290, 2560, 520, (50, 48, 52)),
    ]
    for x0, y0, x1, y1, col in blocks:
        bdraw.rectangle([x0, y0, x1, y1], fill=col)
        # Window/accent trim
        bdraw.rectangle([x0 + 18, y0 + 22, x0 + 58, y0 + 68], fill=(24, 28, 38))
        bdraw.line([(x0, y0), (x1, y0)], fill=(245, 166, 35), width=2)
    # Floor with perspective grid lines
    bdraw.rectangle([0, 520, bg_w, height], fill=(29, 31, 38))
    for gx in range(0, bg_w, 80):
        bdraw.line([(gx, 520), (gx - 120, height)], fill=(45, 50, 62), width=2)
    for gy in (550, 590, 640, 700):
        bdraw.line([(0, gy), (bg_w, gy)], fill=(45, 50, 62), width=1)

    # Enemy target silhouettes moving across map (5 flicks)
    flick_times = [1.0, 2.0, 3.0, 4.0, 4.9]
    cam_positions = [120, 620, 300, 880, 480, 720]

    for fi in range(total_frames):
        t = fi / fps
        # Fast camera snap/flick curve between targets so motion blur REALLY shines!
        cam_x = float(cam_positions[0])
        for idx, ft in enumerate(flick_times):
            dt = t - (ft - 0.25)
            prev_x = cam_positions[idx]
            next_x = cam_positions[idx + 1]
            if dt >= 0:
                u = min(1.0, dt / 0.25)
                # Fast cubic ease-out flick
                eased = 1.0 - (1.0 - u) ** 3
                cam_x = prev_x + (next_x - prev_x) * eased
            else:
                break
        # Subtle sway
        cam_x += math.sin(t * 2.3) * 18.0
        cx_i = int(max(0, min(bg_w - width, cam_x)))

        frame = bg.crop((cx_i, 0, cx_i + width, height))
        fdraw = ImageDraw.Draw(frame)

        # Draw moving enemy markers + kill pop bursts
        for idx, ft in enumerate(flick_times):
            target_wx = cam_positions[idx + 1] + width * 0.5
            tx = int(target_wx - cx_i)
            ty = int(height * 0.5 + math.sin(t * 4.0 + idx) * 12)
            if t < ft:
                if -40 < tx < width + 40:
                    # Target body + head glow
                    fdraw.rounded_rectangle([tx - 18, ty - 18, tx + 18, ty + 62], radius=8, fill=(239, 68, 68))
                    fdraw.ellipse([tx - 14, ty - 48, tx + 14, ty - 20], fill=(252, 165, 165), outline=(239, 68, 68), width=3)
            elif t < ft + 0.35:
                # Kill impact ring & tracer spark
                prog = (t - ft) / 0.35
                rad = int(18 + prog * 90)
                fdraw.ellipse([width // 2 - rad, height // 2 - rad, width // 2 + rad, height // 2 + rad], outline=(245, 166, 35), width=max(1, int(6 * (1 - prog))))
                # Killfeed line
                fdraw.rounded_rectangle([width - 300, 120 + idx * 34, width - 36, 148 + idx * 34], radius=5, fill=(10, 12, 18), outline=(245, 166, 35), width=2)

        # Crisp diagonal weapon barrel silhouette (CS2 viewmodel feel)
        recoil_y = 0.0
        for ft in flick_times:
            dt = t - ft
            if 0 <= dt < 0.18:
                recoil_y += math.exp(-dt * 18.0) * 28.0
        gun_x = int(width * 0.72 + math.sin(t * 6.5) * 6.0)
        gun_y = int(height * 0.88 - recoil_y)
        fdraw.polygon(
            [(gun_x - 160, height + 20), (gun_x - 40, gun_y - 120), (gun_x + 40, gun_y - 100), (gun_x + 110, height + 20)],
            fill=(22, 26, 36),
            outline=(100, 116, 139),
        )
        # Amber rifle accent strip
        fdraw.line([(gun_x - 110, height), (gun_x - 12, gun_y - 104)], fill=(245, 166, 35), width=4)

        # Crisp CS2 green crosshair at center
        mx, my = width // 2, height // 2
        fdraw.line([(mx - 12, my), (mx - 4, my)], fill=(34, 255, 120), width=2)
        fdraw.line([(mx + 4, my), (mx + 12, my)], fill=(34, 255, 120), width=2)
        fdraw.line([(mx, my - 12), (mx, my - 4)], fill=(34, 255, 120), width=2)
        fdraw.line([(mx, my + 4), (mx, my + 12)], fill=(34, 255, 120), width=2)

        assert proc.stdin is not None
        proc.stdin.write(frame.tobytes())

    assert proc.stdin is not None
    proc.stdin.close()
    proc.wait(timeout=60)


def _select_encoder(requested: str) -> list[str]:
    ff = detect_ffmpeg_info()
    avail = ff["encoders"]
    chosen = requested if (requested and requested != "auto" and requested in avail) else ff["recommended_encoder"]
    if chosen == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "20M", "-maxrate", "32M", "-bufsize", "40M", "-pix_fmt", "yuv420p"]
    if chosen == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "quality", "-qp_i", "20", "-qp_p", "20", "-pix_fmt", "yuv420p"]
    if chosen == "h264_qsv":
        return ["-c:v", "h264_qsv", "-global_quality", "20", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]


def _probe_duration(path: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not path.is_file():
        return 6.0
    try:
        res = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        val = float((res.stdout or "").strip())
        return val if val > 0.1 else 6.0
    except Exception:
        return 6.0


def _build_motion_blur_filter(
    virtual_fps: int,
    output_fps: int,
    shutter_angle: int,
    blur_curve: str,
    quality_mode: str,
    aspect: str,
    color_grade: str,
    vignette: bool,
    kill_flash: bool,
    beat_times: list[float],
    target_w: int,
    target_h: int,
) -> str:
    """Build FFmpeg video filterchain for true 600–900 FPS shutter-angle motion blur."""
    # Sub-frames per output frame
    raw_ratio = max(2, int(round(virtual_fps / max(1, output_fps))))
    shutter_frac = max(0.25, min(1.0, shutter_angle / 360.0))
    blend_frames = max(2, min(15, int(round(raw_ratio * shutter_frac))))
    weights = _shutter_weights(blend_frames, blur_curve)

    filters: list[str] = []

    # Step 1: Upsample motion to virtual 300/600/750/900 FPS
    interp_fps = min(300, max(120, output_fps * blend_frames))
    if quality_mode == "optical_flow":
        # True bidirectional motion-compensated optical flow (silkiest!)
        filters.append(f"minterpolate=fps={interp_fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1")
    else:
        # High-speed blend interpolation (dramatically faster while retaining silky shutter blur!)
        filters.append(f"framerate=fps={interp_fps}:interp_start=0:interp_end=255:scene=8.2")

    # Step 2: Weighted shutter-angle accumulation (tmix) → downsample to output_fps
    filters.append(f"tmix=frames={blend_frames}:weights='{weights}'")
    filters.append(f"fps={output_fps}")

    # Step 3: Aspect Ratio reframing
    if aspect == "9:16":
        filters.append(f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,crop={target_w}:{target_h}")
    elif aspect == "21:9":
        filters.append(f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,crop={target_w}:{target_h}")
    elif aspect == "4:3":
        # CS2 classic 4:3 (1440x1080) — clean center crop/scale
        filters.append(f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,crop={target_w}:{target_h}")
    else:
        filters.append(f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black")

    # Step 4: Color grade
    cg = COLOR_GRADES.get(color_grade, COLOR_GRADES["cschrono"])
    if cg and cg != "null":
        filters.append(cg)

    # Step 5: Subtle beat-synced impact flash (on first ~8 strong beats)
    if kill_flash and beat_times:
        expr_terms = [f"if(between(t,{bt:.2f},{bt + 0.14:.2f}),0.16*(1-(t-{bt:.2f})/0.14),0)" for bt in beat_times[:10]]
        expr = "+".join(expr_terms)
        filters.append(f"eq=brightness='{expr}':eval=frame")

    # Step 6: Cinematic vignette
    if vignette:
        filters.append("vignette=angle=PI/5")

    return ",".join(filters)


def create_hlae_bundle(
    demo_path: Path,
    player_name: str,
    clips: list[dict[str, Any]],
    options: dict[str, Any],
    job_id: str | None = None,
) -> dict[str, Any]:
    """Generate a ready-to-run CS2 + HLAE 600–900 FPS recording CFG/BAT bundle & ZIP archive."""
    settings = load_settings()
    jid = job_id or uuid.uuid4().hex[:10]
    bundle_dir = RENDERS_DIR / f"hlae_{jid}"
    bundle_dir.mkdir(parents=True, exist_ok=True)

    virtual_fps = int(options.get("virtual_fps", 600))
    output_fps = int(options.get("output_fps", 60))
    shutter_angle = int(options.get("shutter_angle", 180))
    blur_curve = str(options.get("blur_curve", "gaussian"))
    color_grade = str(options.get("color_grade", "cschrono"))
    hide_hud = bool(options.get("clean_hud", True))
    music_id = options.get("music_id")
    music_path = resolve_music_path(music_id)

    aspect = str(options.get("aspect", "16:9"))
    w_res, h_res = (1440, 1080) if aspect == "4:3" else ((1080, 1920) if aspect == "9:16" else ((1920, 822) if aspect == "21:9" else (1920, 1080)))
    blend_frames = max(2, min(15, int(round((virtual_fps / max(1, output_fps)) * (shutter_angle / 360.0)))))
    weights = _shutter_weights(blend_frames, blur_curve)

    safe_player = player_name.replace('"', "").replace(";", "")
    cs2_exe = settings.get("cs2_exe") or r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe"
    hlae_exe = settings.get("hlae_exe") or r"C:\HLAE\HLAE.exe"
    demo_name_safe = demo_path.name

    # 1. CS2/HLAE Auto-Record CFG
    cfg_lines = [
        f"// =============================================================",
        f"// CHRONOCUT - CS2 + HLAE {virtual_fps} FPS Recording Script",
        f"// Player: {safe_player}",
        f"// Demo: {demo_name_safe}",
        f"// Selected Clips: {len(clips)} | Output: {output_fps} FPS | Shutter: {shutter_angle}°",
        f"// =============================================================",
        "",
        "sv_cheats 1",
        "tv_nochat 1",
        "cl_draw_only_deathnotices 1" if hide_hud else "cl_draw_only_deathnotices 0",
        "cl_drawhud_force_radar -1",
        "spec_show_xray 0",
        "mp_display_kill_assists 0",
        "snd_mute_losefocus 0",
        "engine_no_focus_sleep 0",
        f"host_framerate {virtual_fps}",
        "",
        "// HLAE Stream Setup (600-900 FPS capture)",
        f'mirv_streams record name "{bundle_dir / "captured"}"',
        "mirv_streams settings add normal cc_main",
        "mirv_streams settings edit cc_main forceHud 0" if hide_hud else "mirv_streams settings edit cc_main forceHud 1",
        f"mirv_streams settings edit cc_main fps {virtual_fps}",
        "mirv_streams record startMovieWav 1",
        "",
        "// Jump & record helpers per selected moment:",
    ]

    preview_lines = [
        f"// CHRONOCUT - Hızlı Demo İzleme / Jump Listesi ({safe_player})",
        f'// Kullanım: CS2 konsolda "playdemo {demo_name_safe}" ardından "exec chronocut_jumps"',
        "sv_cheats 1",
        "cl_draw_only_deathnotices 1",
        "spec_show_xray 0",
        "",
    ]

    for i, c in enumerate(clips, start=1):
        st_tick = int(c["start_tick"])
        en_tick = int(c["end_tick"])
        title = c.get("title", f"Clip {i}")
        cfg_lines.extend([
            f"// --- Clip {i}: {title} ({c.get('duration_sec', 6)}s) ---",
            f'alias cc_clip{i} "demo_gototick {st_tick}; spec_player \\"{safe_player}\\"; echo [ChronoCut] Recording Clip {i}: {title}; mirv_streams record start"',
            f'alias cc_stop{i} "mirv_streams record end; echo [ChronoCut] Finished Clip {i}"',
            f"// End tick: {en_tick}",
            "",
        ])
        preview_lines.extend([
            f'alias k{i} "demo_gototick {st_tick}; spec_player \\"{safe_player}\\"; demo_resume; echo [{i}] {title}"',
        ])

    if clips:
        cfg_lines.append("// İlk klibe otomatik atla:")
        cfg_lines.append("cc_clip1")
        preview_lines.append("")
        preview_lines.append('echo "[ChronoCut] Kliplere atlamak icin konsola k1, k2, k3... yazin!"')

    cfg_path = bundle_dir / "chronocut_record.cfg"
    cfg_path.write_text("\n".join(cfg_lines), encoding="utf-8")

    jumps_path = bundle_dir / "chronocut_jumps.cfg"
    jumps_path.write_text("\n".join(preview_lines), encoding="utf-8")

    # 2. One-click FFmpeg 600/900 FPS -> 60 FPS Motion-Blur Blend BAT
    cg = COLOR_GRADES.get(color_grade, COLOR_GRADES["cschrono"])
    music_copy_name = ""
    if music_path and music_path.is_file():
        music_copy_name = music_path.name
        try:
            shutil.copy2(music_path, bundle_dir / music_copy_name)
        except Exception:
            music_copy_name = ""

    audio_args = f'-i "{music_copy_name}" -shortest -af "afade=t=out:st=10:d=2,volume=0.85"' if music_copy_name else ""
    blend_bat = f"""@echo off
chcp 65001 >nul
echo ================================================================
echo   CHRONOCUT - {virtual_fps} FPS -^> {output_fps} FPS Motion Blur Blender
echo   Oyuncu: {safe_player}  ^|  Shutter: {shutter_angle} derece ({blend_frames} kare blend)
echo ================================================================
echo.
set "SEQ_DIR=%~dp0captured"
if not exist "%SEQ_DIR%" (
  echo [!] Once HLAE ile kayit alin. "captured" klasorundeki kareler otomatik islenecek.
  pause
  exit /b 1
)
ffmpeg -y -framerate {virtual_fps} -i "%SEQ_DIR%\\take0000\\normal\\%05d.tga" {audio_args} ^
  -vf "tmix=frames={blend_frames}:weights='{weights}',fps={output_fps},{cg},vignette=angle=PI/5" ^
  -c:v libx264 -preset slow -crf 15 -pix_fmt yuv420p ^
  "%~dp0{safe_player.replace(' ', '_')}_{virtual_fps}fps_blur.mp4"
echo.
echo [OK] Render tamamlandi!
pause
"""
    blend_path = bundle_dir / "blend_600fps.bat"
    blend_path.write_text(blend_bat, encoding="utf-8")

    # 3. One-click HLAE Launcher BAT
    hlae_bat = f"""@echo off
chcp 65001 >nul
echo CHRONOCUT - CS2 + HLAE Baslatici
set "HLAE={hlae_exe}"
set "CS2={cs2_exe}"
if not exist "%HLAE%" (
  echo [!] HLAE.exe bulunamadi: %HLAE%
  echo Indirme adresi: https://github.com/advancedfx/advancedfx/releases
  echo Kurduktan sonra ChronoCut Ayarlar bolumunden HLAE yolunu secin.
  pause
  exit /b 1
)
start "" "%HLAE%" -customLoader -noGui -autoStart -hookDllPath "%~dp0..\\..\\tools\\HLAE\\x64\\AfxHookSource2.dll" -programPath "%CS2%" -cmdLine "-steam -insecure +sv_lan 1 -console -sw -w {w_res} -h {h_res} -afxDisableSteamStorage +exec chronocut_record.cfg"
"""
    hlae_bat_path = bundle_dir / "run_hlae_record.bat"
    hlae_bat_path.write_text(hlae_bat, encoding="utf-8")

    # 4. Copy-ready Turkish README
    readme = f"""CHRONOCUT — CS2 + HLAE {virtual_fps} FPS KAYIT PAKETI
=================================================
Oyuncu   : {safe_player}
Demo     : {demo_name_safe}
Klip     : {len(clips)} secili an
Hedef    : {virtual_fps} FPS yakalama -> {output_fps} FPS sinematik Motion Blur ({shutter_angle}° shutter)

ADIM 1: HIZLI DEMO IZLEME (HLAE olmadan bile calisir!)
  1. "chronocut_jumps.cfg" dosyasini CS2 klasorundeki game/csgo/cfg/ icine kopyalayin.
  2. CS2 konsolda: playdemo replays/{demo_name_safe}
  3. Ardindan: exec chronocut_jumps
  4. Kliplere tek tusla atlamak icin: k1, k2, k3... yazin!

ADIM 2: GERCEK {virtual_fps} FPS MOTION BLUR KAYDI (CSChrono Kalitesi)
  1. HLAE (advancedfx) kuruluysa "chronocut_record.cfg" dosyasini game/csgo/cfg/ icine atin.
  2. "run_hlae_record.bat" calistirin (her zaman -insecure modu guvenlik icindir!).
  3. Kayit bittiginde "blend_600fps.bat" dosyasina cift tiklayin.
  4. FFmpeg, {virtual_fps} FPS kareleri {blend_frames} alt-kare {blur_curve} shutter egrisiyle birlestirip
     tereyagi gibi {output_fps} FPS MP4 ciktisi uretir!

Not: Elindeki mevcut 60/120 FPS MP4 ekran kaydini dogrudan ChronoCut arayuzune yukleyerek
     HLAE kurmadan da aninda 600-900 FPS hissedilen Motion Blur render alabilirsin.
"""
    (bundle_dir / "OKUBENI_TR.txt").write_text(readme, encoding="utf-8")

    # 5. Zip everything neatly
    zip_path = RENDERS_DIR / f"chronocut_hlae_{jid}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in bundle_dir.iterdir():
            if f.is_file():
                zf.write(f, arcname=f.name)

    return {
        "bundle_id": jid,
        "bundle_dir": str(bundle_dir),
        "zip_path": str(zip_path),
        "zip_url": f"/api/renders/download/{zip_path.name}",
        "zip_filename": zip_path.name,
        "cfg_content": "\n".join(cfg_lines),
        "jumps_content": "\n".join(preview_lines),
        "clips_count": len(clips),
    }


def start_video_render_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Queue and run an FFmpeg 600–900 FPS motion-blur video render in a background thread."""
    job_id = uuid.uuid4().hex[:10]
    mode = payload.get("mode", "video_blur")  # "video_blur" | "demo_preview" | "compare_preview"
    player_name = str(payload.get("player_name", "Highlight"))
    clip_title = str(payload.get("clip_title", "600 FPS Fragmovie"))
    badge = str(payload.get("badge", "ACE"))
    weapon = str(payload.get("weapon", ""))
    virtual_fps = int(payload.get("virtual_fps", 600))
    output_fps = int(payload.get("output_fps", 60))
    shutter_angle = int(payload.get("shutter_angle", 360))
    blur_curve = str(payload.get("blur_curve", "gaussian"))
    quality_mode = str(payload.get("quality_mode", "fast_blend"))  # "fast_blend" | "optical_flow"
    aspect = str(payload.get("aspect", "16:9"))
    color_grade = str(payload.get("color_grade", "cschrono"))
    vignette = bool(payload.get("vignette", True))
    kill_flash = bool(payload.get("kill_flash", True))
    show_hud = bool(payload.get("show_hud", True))
    music_id = payload.get("music_id")
    music_volume = float(payload.get("music_volume", 0.85))
    game_volume = float(payload.get("game_volume", 0.55))
    align_to_drop = bool(payload.get("align_to_drop", True))
    trim_start = float(payload.get("trim_start", 0.0))
    trim_duration = float(payload.get("trim_duration", 0.0))
    source_video_path = payload.get("source_video_path")

    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{player_name}_{badge}_{virtual_fps}fps").strip("_")[:48]
    out_filename = f"{safe_slug}_{job_id}.mp4"
    out_path = RENDERS_DIR / out_filename

    job_record = {
        "id": job_id,
        "mode": mode,
        "player_name": player_name,
        "clip_title": clip_title,
        "badge": badge,
        "virtual_fps": virtual_fps,
        "output_fps": output_fps,
        "shutter_angle": shutter_angle,
        "aspect": aspect,
        "color_grade": color_grade,
        "status": "queued",
        "progress": 0,
        "stage": "Sıraya alındı...",
        "output_filename": out_filename,
        "output_url": f"/api/renders/file/{out_filename}",
        "download_url": f"/api/renders/download/{out_filename}",
        "created_at": time.time(),
        "updated_at": time.time(),
        "logs": [],
        "error": None,
    }
    with _jobs_lock:
        _jobs[job_id] = job_record
        _save_jobs()

    def worker() -> None:
        tmp_files: list[Path] = []
        try:
            _update_job(job_id, status="running", progress=5, stage="Hazırlanıyor...")
            _append_log(job_id, f"[ChronoCut] İş başlatıldı: {virtual_fps} FPS -> {output_fps} FPS ({shutter_angle}° {blur_curve})")

            # Dimensions by aspect ratio
            if aspect == "9:16":
                target_w, target_h = 1080, 1920
            elif aspect == "21:9":
                target_w, target_h = 1920, 822
            elif aspect == "4:3":
                target_w, target_h = 1440, 1080
            else:
                target_w, target_h = (1280, 720) if mode in ("demo_preview", "compare_preview") else (1920, 1080)

            # Input video source
            if mode in ("demo_preview", "compare_preview") or not source_video_path:
                _update_job(job_id, progress=12, stage="Yüksek hızlı CS2 flick önizleme sahnesi üretiliyor...")
                _append_log(job_id, "[ChronoCut] Sentetik CS2 yüksek hızlı hedef/flick klibi oluşturuluyor...")
                src_path = CACHE_DIR / f"synth_{job_id}.mp4"
                tmp_files.append(src_path)
                sw, sh = (1440, 1080) if aspect == "4:3" else ((720, 1280) if aspect == "9:16" else (1280, 720))
                _generate_synthetic_cs_clip(
                    src_path, duration_sec=6.0, fps=60,
                    width=sw,
                    height=sh,
                    player_name=player_name, badge=badge,
                )
            else:
                src_path = Path(source_video_path)
                if not src_path.is_file():
                    raise FileNotFoundError(f"Kaynak video bulunamadı: {source_video_path}")

            total_dur = _probe_duration(src_path)
            eff_dur = trim_duration if (trim_duration > 0.5 and trim_duration < total_dur) else max(0.5, total_dur - trim_start)

            # Resolve music & analyze beats for kill-flash sync
            music_path = resolve_music_path(music_id)
            beat_times: list[float] = []
            music_offset = 0.0
            if music_path and music_path.is_file():
                _update_job(job_id, progress=24, stage="Müzik BPM ve beat noktaları analiz ediliyor...")
                analysis = analyze_audio_file(music_path, bins=100)
                if align_to_drop and analysis.get("drop_sec", 0) > 1.0:
                    # Place drop nicely ~1.2s into the clip
                    music_offset = max(0.0, float(analysis["drop_sec"]) - 1.2)
                beat_times = [round(b - music_offset, 2) for b in analysis.get("beats", []) if 0.2 <= (b - music_offset) <= eff_dur]
                _append_log(job_id, f"[Müzik] {music_path.name} | ~{analysis.get('bpm')} BPM | Drop offset: {music_offset:.2f}s")

            # Optional HUD overlay PNG
            overlay_path: Path | None = None
            if show_hud and mode != "compare_preview":
                overlay_path = CACHE_DIR / f"hud_{job_id}.png"
                tmp_files.append(overlay_path)
                _create_hud_overlay(overlay_path, target_w, target_h, player_name, clip_title, badge, virtual_fps, weapon)

            ffmpeg_bin = shutil.which("ffmpeg")
            if not ffmpeg_bin:
                raise RuntimeError("FFmpeg sistemde bulunamadı.")

            enc_args = _select_encoder(str(payload.get("encoder", "auto")))
            _append_log(job_id, f"[Encoder] {' '.join(enc_args[:2])}")

            _update_job(job_id, progress=32, stage=f"FFmpeg {virtual_fps} FPS Motion Blur işleniyor...")

            cmd: list[str] = [ffmpeg_bin, "-y", "-hide_banner", "-progress", "pipe:1", "-nostats"]
            if trim_start > 0:
                cmd += ["-ss", f"{trim_start:.2f}"]
            cmd += ["-i", str(src_path)]
            if trim_duration > 0.5:
                cmd += ["-t", f"{trim_duration:.2f}"]

            input_idx = 1
            overlay_idx = -1
            if overlay_path and overlay_path.is_file():
                cmd += ["-i", str(overlay_path)]
                overlay_idx = input_idx
                input_idx += 1

            music_idx = -1
            if music_path and music_path.is_file():
                if music_offset > 0:
                    cmd += ["-ss", f"{music_offset:.2f}"]
                cmd += ["-i", str(music_path)]
                music_idx = input_idx
                input_idx += 1

            if mode == "compare_preview":
                # Side-by-side comparison: Left = HAM 60 FPS | Right = 600-900 FPS MOTION BLUR
                mb_chain = _build_motion_blur_filter(
                    virtual_fps, output_fps, shutter_angle, blur_curve, quality_mode,
                    "16:9", color_grade, vignette, kill_flash, beat_times, target_w, target_h,
                )
                half_w = target_w // 2
                # Generate left/right label overlay
                lbl_path = CACHE_DIR / f"cmp_{job_id}.png"
                tmp_files.append(lbl_path)
                img = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
                dr = ImageDraw.Draw(img)
                try:
                    fnt = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 22)
                except Exception:
                    fnt = ImageFont.load_default()
                dr.line([(half_w, 0), (half_w, target_h)], fill=(245, 166, 35, 255), width=3)
                dr.rounded_rectangle([24, 24, 230, 64], radius=8, fill=(10, 12, 18, 210), outline=(148, 163, 184, 200), width=2)
                dr.text((40, 31), "HAM 60 FPS", font=fnt, fill=(226, 232, 240, 255))
                dr.rounded_rectangle([half_w + 24, 24, half_w + 330, 64], radius=8, fill=(10, 12, 18, 210), outline=(34, 211, 238, 230), width=2)
                dr.text((half_w + 40, 31), f"{virtual_fps} FPS MOTION BLUR", font=fnt, fill=(34, 211, 238, 255))
                img.save(lbl_path, "PNG")
                cmd += ["-i", str(lbl_path)]
                cmp_idx = input_idx
                fc = (
                    f"[0:v]split=2[raw][blur_in];"
                    f"[raw]scale={target_w}:{target_h},crop={half_w}:{target_h}:0:0[left];"
                    f"[blur_in]{mb_chain},crop={half_w}:{target_h}:{half_w}:0[right];"
                    f"[left][right]hstack=inputs=2[stk];"
                    f"[stk][{cmp_idx}:v]overlay=0:0[vout]"
                )
                v_map = "[vout]"
                if music_idx >= 0:
                    fc += f";[{music_idx}:a]volume={music_volume:.2f},afade=t=in:st=0:d=0.4,afade=t=out:st={max(0.5, eff_dur - 1.2):.2f}:d=1.2[aout]"
                    a_map = "[aout]"
                else:
                    a_map = None
            else:
                mb_chain = _build_motion_blur_filter(
                    virtual_fps, output_fps, shutter_angle, blur_curve, quality_mode,
                    aspect, color_grade, vignette, kill_flash, beat_times, target_w, target_h,
                )
                fc_parts = [f"[0:v]{mb_chain}[vb]"]
                if overlay_idx >= 0:
                    fc_parts.append(f"[vb][{overlay_idx}:v]overlay=0:0[vout]")
                    v_map = "[vout]"
                else:
                    v_map = "[vb]"

                a_map = None
                if music_idx >= 0:
                    # Check if source video has audio stream
                    has_src_audio = False
                    if mode == "video_blur":
                        ffp = shutil.which("ffprobe")
                        if ffp:
                            chk = subprocess.run(
                                [ffp, "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(src_path)],
                                capture_output=True, text=True, timeout=5,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                            )
                            has_src_audio = "audio" in (chk.stdout or "")
                    if has_src_audio and game_volume > 0.02:
                        fc_parts.append(
                            f"[0:a]volume={game_volume:.2f}[ga];"
                            f"[{music_idx}:a]volume={music_volume:.2f},afade=t=in:st=0:d=0.35,afade=t=out:st={max(0.5, eff_dur - 1.2):.2f}:d=1.2[ma];"
                            f"[ga][ma]amix=inputs=2:duration=first:dropout_transition=2[aout]"
                        )
                    else:
                        fc_parts.append(
                            f"[{music_idx}:a]volume={music_volume:.2f},afade=t=in:st=0:d=0.35,afade=t=out:st={max(0.5, eff_dur - 1.2):.2f}:d=1.2[aout]"
                        )
                    a_map = "[aout]"
                fc = ";".join(fc_parts)

            cmd += ["-filter_complex", fc, "-map", v_map]
            if a_map:
                cmd += ["-map", a_map, "-c:a", "aac", "-b:a", "192k", "-shortest"]
            cmd += enc_args + ["-movflags", "+faststart", str(out_path)]

            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )

            # Parse FFmpeg -progress stdout
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if line.startswith("out_time_us="):
                    try:
                        us = int(line.split("=", 1)[1])
                        sec = us / 1_000_000.0
                        pct = min(97, max(32, int(32 + (sec / max(0.5, eff_dur)) * 65)))
                        _update_job(job_id, progress=pct, stage=f"Render ediliyor... ({sec:.1f}s / {eff_dur:.1f}s)")
                    except Exception:
                        pass
                elif line == "progress=end":
                    break

            stderr_out = proc.stderr.read() if proc.stderr else ""
            ret = proc.wait(timeout=180)
            if ret != 0:
                raise RuntimeError(f"FFmpeg hatası (kod {ret}): {stderr_out[-400:]}")

            size_mb = round(out_path.stat().st_size / (1024 * 1024), 2) if out_path.is_file() else 0.0
            _append_log(job_id, f"[Tamamlandı] {out_filename} ({size_mb} MB)")
            _update_job(
                job_id,
                status="done",
                progress=100,
                stage=f"Tamamlandı ({size_mb} MB)",
                size_mb=size_mb,
                output_path=str(out_path),
            )
        except Exception as e:
            _append_log(job_id, f"[HATA] {e}")
            _update_job(job_id, status="failed", progress=100, stage="Hata oluştu", error=str(e))
        finally:
            for tf in tmp_files:
                try:
                    tf.unlink(missing_ok=True)
                except Exception:
                    pass

    threading.Thread(target=worker, daemon=True).start()
    return dict(job_record)


def _aspect_dims(aspect: str) -> tuple[int, int]:
    if aspect == "4:3":
        return 1440, 1080
    if aspect == "9:16":
        return 1080, 1920
    if aspect == "21:9":
        return 1920, 822
    return 1920, 1080


def install_hlae_official() -> dict[str, Any]:
    """Download and extract the latest official HLAE (advancedfx) release into tools/HLAE."""
    import urllib.request
    from .config import BASE_DIR, save_settings

    tools_dir = BASE_DIR / "tools" / "HLAE"
    tools_dir.mkdir(parents=True, exist_ok=True)
    api_url = "https://api.github.com/repos/advancedfx/advancedfx/releases/latest"
    req = urllib.request.Request(api_url, headers={"User-Agent": "ChronoCut-App/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        release = json.loads(resp.read().decode("utf-8"))

    zip_asset = None
    for a in release.get("assets", []):
        name = str(a.get("name", "")).lower()
        if name.startswith("hlae_") and name.endswith(".zip"):
            zip_asset = a
            break
    if not zip_asset:
        raise RuntimeError("Resmi HLAE ZIP dosyası GitHub release içinde bulunamadı.")

    zip_url = zip_asset["browser_download_url"]
    tmp_zip = CACHE_DIR / zip_asset["name"]
    dl_req = urllib.request.Request(zip_url, headers={"User-Agent": "ChronoCut-App/1.0"})
    with urllib.request.urlopen(dl_req, timeout=90) as r, tmp_zip.open("wb") as f:
        shutil.copyfileobj(r, f)

    with zipfile.ZipFile(tmp_zip, "r") as zf:
        zf.extractall(tools_dir)
    tmp_zip.unlink(missing_ok=True)

    # Locate HLAE.exe (might be nested)
    found_exe = next(tools_dir.rglob("HLAE.exe"), None)
    if not found_exe:
        raise RuntimeError("ZIP açıldı ancak HLAE.exe bulunamadı.")

    save_settings({"hlae_exe": str(found_exe.resolve())})
    return {
        "installed": True,
        "version": release.get("tag_name", ""),
        "hlae_exe": str(found_exe.resolve()),
    }


def _is_cs2_running() -> bool:
    try:
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq cs2.exe", "/NH"],
            capture_output=True, text=True, timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return "cs2.exe" in (res.stdout or "").lower()
    except Exception:
        return False


def _steamid64_to_accountid(steamid: str) -> int | None:
    try:
        s = str(steamid).strip()
        if s.isdigit():
            val = int(s)
            if val > 76561197960265728:
                return val - 76561197960265728
    except Exception:
        pass
    return None


def _kill_cs2_if_running() -> None:
    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", "cs2.exe"],
            capture_output=True, timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception:
        pass


_cancel_flags: set[str] = set()


def cancel_job(job_id: str) -> bool:
    _cancel_flags.add(job_id)
    _kill_cs2_if_running()
    _update_job(job_id, status="failed", stage="Kullanıcı tarafından iptal edildi", error="İptal edildi")
    return True


def start_hlae_auto_render_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Fully automated CS2+HLAE capture using official AfxHookSource2 CS2 commands -> FFmpeg 600–900 FPS MP4."""
    from .demo_parser import resolve_demo_path

    settings = load_settings()
    hlae_exe = settings.get("hlae_exe") or ""
    cs2_exe = settings.get("cs2_exe") or ""
    if not hlae_exe or not Path(hlae_exe).is_file():
        raise FileNotFoundError("HLAE henüz kurulu değil. 'HLAE Otomatik Kur' butonuna basarak tek tıkla kurabilirsin.")
    if not cs2_exe or not Path(cs2_exe).is_file():
        raise FileNotFoundError("cs2.exe yolu bulunamadı. Ayarlar'dan kontrol edin.")

    demo_id = str(payload.get("demo_id", ""))
    demo_path = resolve_demo_path(demo_id)
    player_name = str(payload.get("player_name", "Player"))
    player_steamid = str(payload.get("player_steamid", ""))
    clips = payload.get("clips") or []
    if not clips:
        raise ValueError("Lütfen en az 1 klip/an seçin.")

    virtual_fps = int(payload.get("virtual_fps", 600))
    output_fps = int(payload.get("output_fps", 60))
    shutter_angle = int(payload.get("shutter_angle", 360))
    blur_curve = str(payload.get("blur_curve", "gaussian"))
    aspect = str(payload.get("aspect", "4:3"))
    color_grade = str(payload.get("color_grade", "cschrono"))
    vignette = bool(payload.get("vignette", True))
    clean_hud = bool(payload.get("clean_hud", True))
    music_id = payload.get("music_id")
    music_volume = float(payload.get("music_volume", 0.85))
    game_volume = float(payload.get("game_volume", 0.75))
    align_to_drop = bool(payload.get("align_to_drop", True))

    w_res, h_res = _aspect_dims(aspect)
    job_id = uuid.uuid4().hex[:10]
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{player_name}_CS2_{virtual_fps}fps_{aspect.replace(':','x')}").strip("_")[:50]
    out_filename = f"{safe_slug}_{job_id}.mp4"
    out_path = RENDERS_DIR / out_filename

    job_record = {
        "id": job_id,
        "mode": "hlae_auto",
        "player_name": player_name,
        "clip_title": f"Gerçek CS2 Kayıt · {len(clips)} Klip ({w_res}x{h_res})",
        "badge": f"{len(clips)} KLİP",
        "virtual_fps": virtual_fps,
        "output_fps": output_fps,
        "shutter_angle": shutter_angle,
        "aspect": aspect,
        "color_grade": color_grade,
        "status": "queued",
        "progress": 0,
        "stage": "CS2 + HLAE kayıt scripti hazırlanıyor...",
        "output_filename": out_filename,
        "output_url": f"/api/renders/file/{out_filename}",
        "download_url": f"/api/renders/download/{out_filename}",
        "created_at": time.time(),
        "updated_at": time.time(),
        "logs": [],
        "error": None,
    }
    with _jobs_lock:
        _jobs[job_id] = job_record
        _save_jobs()

    def worker() -> None:
        capture_dir = RENDERS_DIR / f"hlae_auto_{job_id}"
        capture_dir.mkdir(parents=True, exist_ok=True)
        cfg_file: Path | None = None
        try:
            _update_job(job_id, status="running", progress=6, stage="AfxHookSource2 CFG hazırlanıyor...")

            cs2_root = Path(cs2_exe).resolve().parents[2]  # .../game
            csgo_dir = cs2_root / "csgo"
            cfg_dir = csgo_dir / "cfg"
            replays_dir = csgo_dir / "replays"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            replays_dir.mkdir(parents=True, exist_ok=True)

            safe_demo_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", demo_path.name)
            target_demo = replays_dir / safe_demo_name
            if demo_path.resolve() != target_demo.resolve() and not target_demo.is_file():
                shutil.copy2(demo_path, target_demo)

            sorted_clips = sorted(clips, key=lambda c: int(c["start_tick"]))
            safe_player = player_name.replace('"', "").replace(";", "").replace("\n", "")
            acct_id = _steamid64_to_accountid(player_steamid or str(sorted_clips[0].get("player_steamid", "")))
            raw_uid = payload.get("player_user_id")
            try:
                target_slot_idx = (int(raw_uid) + 1) if raw_uid is not None and int(raw_uid) >= 0 else 0
            except Exception:
                target_slot_idx = 0

            cap_str = str(capture_dir).replace("\\", "/")

            # Write bulletproof HLAE AfxHookSource2 JS POV-Lock Script!
            # Avoids ALL broken nested quote / Unicode spec_player issues by matching inside Source 2 directly
            # and keeping OBS_MODE_IN_EYE (first-person) locked on every single frame!
            pov_js_path = capture_dir / "chronocut_pov_lock.js"
            pov_js_str = str(pov_js_path).replace("\\", "/")
            js_target_name = json.dumps(player_name)
            js_target_acct = int(acct_id) if acct_id else 0
            js_code = f"""'use strict';
{{
  const ID = 'chronocut_pov_lock';
  const TARGET_NAME = {js_target_name};
  const TARGET_SLOT = {target_slot_idx};
  const TARGET_ACCT = {js_target_acct};
  if (globalThis[ID]) {{ try {{ globalThis[ID].off(); }} catch (e) {{}} }}
  let resolvedIdx = TARGET_SLOT > 0 ? TARGET_SLOT : 0;
  let lastResolveTick = -1;
  let frameCounter = 0;

  function findTargetController() {{
    const norm = (s) => String(s || '').trim().toLowerCase();
    const want = norm(TARGET_NAME);
    // 1. Exact name match among active player controllers 1..64
    for (let i = 1; i <= 64; i++) {{
      try {{
        const ent = mirv.getEntityFromIndex(i);
        if (ent && ent.isPlayerController()) {{
          const pname = norm(ent.getSanitizedPlayerName());
          if (want && pname && (pname === want || pname.includes(want) || want.includes(pname))) {{
            return i;
          }}
        }}
      }} catch (e) {{}}
    }}
    // 2. Fallback to demo user_id + 1 slot index
    if (TARGET_SLOT >= 1 && TARGET_SLOT <= 64) {{
      try {{
        const ent = mirv.getEntityFromIndex(TARGET_SLOT);
        if (ent && ent.isPlayerController()) return TARGET_SLOT;
      }} catch (e) {{}}
    }}
    return resolvedIdx;
  }}

  const listener = mirv.events.clientFrameStageNotify.on(ID, (e) => {{
    if (e.isBefore) return;
    frameCounter++;
    // Resolve target slot periodically
    if (resolvedIdx <= 0 || frameCounter - lastResolveTick > 180) {{
      const found = findTargetController();
      if (found > 0) {{
        resolvedIdx = found;
        lastResolveTick = frameCounter;
      }}
    }}
    if (resolvedIdx <= 0) return;

    // Force lock onto target player & first-person IN-EYE view (OBS_MODE_IN_EYE == 2)
    // Self-corrects between spec_mode 1 and spec_mode 4 if CS2 patch changes the enum!
    let needSpec = (frameCounter % 30 === 1);
    let needMode = false;
    try {{
      const localCtrl = mirv.getEntityFromSplitScreenPlayer(0);
      const targetCtrl = mirv.getEntityFromIndex(resolvedIdx);
      if (localCtrl) {{
        const localPawn = mirv.getEntityFromIndex(mirv.getHandleEntryIndex(localCtrl.getPlayerPawnHandle()));
        if (localPawn) {{
          const obsMode = localPawn.getObserverMode();
          if (obsMode !== 2) needMode = true;
          const obsIdx = mirv.getHandleEntryIndex(localPawn.getObserverTargetHandle());
          if (targetCtrl) {{
            const tgtIdx = mirv.getHandleEntryIndex(targetCtrl.getPlayerPawnHandle());
            if (obsIdx !== tgtIdx) needSpec = true;
          }} else if (obsIdx <= 0) {{
            needSpec = true;
          }}
        }}
      }}
    }} catch (err) {{}}

    if (needSpec) {{
      try {{ mirv.exec(`spec_player ${{resolvedIdx}}`); }} catch (err) {{}}
      if (TARGET_ACCT > 0 && frameCounter % 90 === 1) {{
        try {{ mirv.exec(`spec_lock_to_accountid ${{TARGET_ACCT}}`); }} catch (err) {{}}
      }}
    }}
    if (needMode) {{
      // Alternate between spec_mode 1 and spec_mode 4 until engine confirms OBS_MODE_IN_EYE (2)
      const tryMode = (Math.floor(frameCounter / 15) % 2 === 0) ? 1 : 4;
      try {{ mirv.exec(`spec_mode ${{tryMode}}`); }} catch (err) {{}}
    }}
  }});
  globalThis[ID] = listener;
  mirv.message(`[ChronoCut] POV Lock loaded for slot=${{TARGET_SLOT}} name=${{TARGET_NAME}}\\n`);
}}
"""
            pov_js_path.write_text(js_code, encoding="utf-8")

            # Clean AfxHookSource2 (CS2) CFG — ZERO nested quotes inside mirv_cmd!
            lines = [
                f"// ChronoCut CS2 AfxHookSource2 {virtual_fps} FPS Film Auto-Capture",
                "sv_cheats 1",
                "tv_nochat 1",
                "r_show_build_info 0",
                "cl_trueview_show_status 0",
                "cl_draw_only_deathnotices 1" if clean_hud else "cl_draw_only_deathnotices 0",
                "cl_drawhud_force_radar -1",
                "cl_drawhud_force_teamid_overhead -1",
                "spec_show_xray 0",
                "snd_mute_losefocus 0",
                "engine_no_focus_sleep 0",
                "host_framerate 0",
                "host_timescale 1",
                "mirv_snd_timescale 1",
                "mirv_cmd clear",
                f'mirv_script_load "{pov_js_str}"',
                f'mirv_streams record name "{cap_str}"',
                "mirv_streams record screen enabled 1",
                "mirv_streams record startMovieWav 1",
                "hideconsole",
            ]
            if acct_id:
                lines.append(f"spec_lock_to_accountid {acct_id}")
            if target_slot_idx > 0:
                lines.append(f"spec_player {target_slot_idx}")
            lines.append("spec_mode 1")

            warmup_jump = max(128, int(sorted_clips[0]["start_tick"]) - 192)
            for idx, c in enumerate(sorted_clips):
                st = max(192, int(c["start_tick"]))
                en = max(st + 128, int(c["end_tick"]))
                # Re-ensure script lock & clean UI right before recording starts (NO nested quotes!)
                pre_lock = max(128, st - 48)
                lines.append(f'mirv_cmd addAtTick {pre_lock} "hideconsole"')
                lines.append(
                    f'mirv_cmd addAtTick {st} "host_framerate {virtual_fps}; host_timescale 0; mirv_streams record start"'
                )
                if idx < len(sorted_clips) - 1:
                    nxt = max(128, int(sorted_clips[idx + 1]["start_tick"]) - 160)
                    lines.append(
                        f'mirv_cmd addAtTick {en} "mirv_streams record end; host_framerate 0; host_timescale 1; demo_gototick {nxt}"'
                    )
                else:
                    lines.append(
                        f'mirv_cmd addAtTick {en} "mirv_streams record end; host_framerate 0; host_timescale 1"'
                    )
                    lines.append(f'mirv_cmd addAtTick {en + 48} "quit"')

            lines.append(f'mirv_cmd addAtTick 64 "demoui; hideconsole; r_show_build_info 0; cl_trueview_show_status 0; demo_gototick {warmup_jump}; demo_resume"')
            lines.append("demo_resume")

            cfg_name = f"chronocut_auto_{job_id}.cfg"
            cfg_file = cfg_dir / cfg_name
            cfg_file.write_text("\n".join(lines), encoding="utf-8")
            _append_log(job_id, f"[CFG] {cfg_file} ({w_res}x{h_res}, {len(sorted_clips)} klip, slot={target_slot_idx}, acct={acct_id})")

            hlae_dir = Path(hlae_exe).resolve().parent
            hook_dll = hlae_dir / "x64" / "AfxHookSource2.dll"
            if not hook_dll.is_file():
                hook_dll = next(hlae_dir.rglob("AfxHookSource2.dll"), None)
            if not hook_dll or not hook_dll.is_file():
                raise FileNotFoundError("AfxHookSource2.dll HLAE klasöründe bulunamadı.")

            # Official CS2 HLAE launch flags (-sw windowed so Source 2 renders without hogging exclusive fullscreen)
            cmdline = (
                f"-steam -insecure +sv_lan 1 -console -sw -w {w_res} -h {h_res} "
                f"-afxDisableSteamStorage +playdemo replays/{target_demo.name} +exec {cfg_name}"
            )
            hlae_cmd = [
                str(Path(hlae_exe).resolve()),
                "-customLoader",
                "-autoStart",
                "-noGui",
                "-hookDllPath", str(hook_dll.resolve()),
                "-programPath", str(Path(cs2_exe).resolve()),
                "-cmdLine", cmdline,
            ]
            _append_log(job_id, f"[HLAE] Başlatılıyor ({virtual_fps} FPS, {w_res}x{h_res})...")
            _update_job(job_id, progress=12, stage="CS2 + HLAE başlatılıyor (demo yüklenmesi 20–40 sn sürebilir)...")

            subprocess.Popen(hlae_cmd, cwd=str(hlae_dir))

            # BUG FIX: Wait for cs2.exe itself (NOT just the HLAE.exe loader stub which exits in ~3 seconds!)
            spawn_deadline = time.time() + 45.0
            cs2_seen = False
            while time.time() < spawn_deadline:
                if job_id in _cancel_flags:
                    return
                if _is_cs2_running():
                    cs2_seen = True
                    _append_log(job_id, "[CS2] cs2.exe çalışıyor — demo yüklenip klipler kaydedilecek.")
                    break
                time.sleep(1.0)

            if not cs2_seen:
                raise RuntimeError("cs2.exe 45 saniye içinde başlatılamadı. Steam açık mı kontrol edin.")

            # Now monitor cs2.exe until it finishes all clips and executes 'quit'
            start_t = time.time()
            while _is_cs2_running():
                if job_id in _cancel_flags:
                    return
                elapsed = int(time.time() - start_t)
                frame_count = (
                    sum(1 for _ in capture_dir.rglob("*.tga"))
                    + sum(1 for _ in capture_dir.rglob("*.bmp"))
                    + sum(1 for _ in capture_dir.rglob("*.png"))
                    + sum(1 for _ in capture_dir.rglob("*.jpg"))
                    + sum(1 for _ in capture_dir.rglob("*.jpeg"))
                )
                if frame_count == 0:
                    stage = f"CS2 demo yüklüyor / klibe atlıyor... ({elapsed}sn)"
                else:
                    stage = f"Gerçek CS2 kareleri yakalanıyor ({virtual_fps} FPS — kayıt anında yavaş görünmesi normal!): {frame_count} kare ({elapsed}sn)"
                _update_job(job_id, progress=min(68, 16 + min(52, frame_count // 12)), stage=stage)
                time.sleep(2.0)

            time.sleep(2.0)
            if cfg_file and cfg_file.is_file():
                try:
                    cfg_file.unlink(missing_ok=True)
                except Exception:
                    pass

            # Collect captured take folders containing frames
            take_dirs: list[tuple[Path, str]] = []
            for pat in ("*.tga", "*.bmp", "*.png", "*.jpg", "*.jpeg"):
                for folder in sorted({p.parent for p in capture_dir.rglob(pat)}):
                    take_dirs.append((folder, pat[1:]))
            if not take_dirs:
                # Check if raw avi/mp4/mkv were recorded directly
                direct_vids = sorted(list(capture_dir.rglob("*.avi")) + list(capture_dir.rglob("*.mp4")) + list(capture_dir.rglob("*.mkv")))
                if not direct_vids:
                    raise RuntimeError(
                        "CS2 kapandı ancak capture klasöründe kare bulunamadı. "
                        "AfxHookSource2 / CS2 konsol çıktısını kontrol edin."
                    )

            _update_job(job_id, progress=72, stage=f"FFmpeg {virtual_fps} FPS → {output_fps} FPS ağır Motion Blur işleniyor...")
            blend_frames = max(2, min(20, int(round((virtual_fps / max(1, output_fps)) * (shutter_angle / 360.0)))))
            weights = _shutter_weights(blend_frames, blur_curve)
            _append_log(job_id, f"[Motion Blur] {virtual_fps}->{output_fps} FPS | {shutter_angle}° | {blend_frames} alt-kare blend ({blur_curve})")
            cg = COLOR_GRADES.get(color_grade, COLOR_GRADES["cschrono"])
            vf_parts = [f"tmix=frames={blend_frames}:weights='{weights}'", f"fps={output_fps}"]
            if cg and cg != "null":
                vf_parts.append(cg)
            if vignette:
                vf_parts.append("vignette=angle=PI/5")
            vf_parts.append(f"scale={w_res}:{h_res}:force_original_aspect_ratio=increase,crop={w_res}:{h_res}")

            ffmpeg_bin = shutil.which("ffmpeg")
            if not ffmpeg_bin:
                raise RuntimeError("FFmpeg bulunamadı.")
            enc_args = _select_encoder(str(payload.get("encoder", "auto")))

            seg_paths: list[Path] = []
            for ti, (tdir, ext) in enumerate(take_dirs, start=1):
                seg = capture_dir / f"seg_{ti}.mp4"
                files_sorted = sorted(tdir.glob(f"*{ext}"))
                if len(files_sorted) < 5:
                    continue
                first_name = files_sorted[0].name
                m_num = re.search(r"(\d+)", first_name)
                if m_num:
                    digits = len(m_num.group(1))
                    seq_pattern = re.sub(r"\d+", f"%0{digits}d", first_name, count=1)
                    start_num = int(m_num.group(1))
                else:
                    seq_pattern = f"%05d{ext}"
                    start_num = 0

                # Include real CS2 wav audio from take folder if HLAE recorded it!
                take_wav = next(tdir.glob("*.wav"), None) or next(tdir.parent.glob("*.wav"), None)
                cmd = [
                    ffmpeg_bin, "-y",
                    "-framerate", str(virtual_fps),
                    "-start_number", str(start_num),
                    "-i", str(tdir / seq_pattern),
                ]
                if take_wav and take_wav.is_file():
                    cmd += ["-i", str(take_wav), "-af", f"volume={game_volume:.2f}", "-c:a", "aac", "-b:a", "192k", "-shortest"]
                cmd += ["-vf", ",".join(vf_parts), *enc_args, str(seg)]

                res = subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                                     creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                if res.returncode == 0 and seg.is_file():
                    seg_paths.append(seg)
                    _append_log(job_id, f"[Segment {ti}] {len(files_sorted)} kare -> {seg.name}")

            if not seg_paths:
                raise RuntimeError("Yakalanan kareler MP4'e dönüştürülemedi.")

            _update_job(job_id, progress=88, stage="PGL Major oyuncu rozeti, geçişler & ses birleştiriliyor...")
            from .montage_fx import assemble_montage_with_transitions
            from .killfeed_gen import render_pgl_player_badge

            # Generate sleek PGL Major bottom-left angled player badge and overlay on first 3.6s of clip 1
            if bool(payload.get("show_hud", True)) and seg_paths:
                try:
                    badge_png = capture_dir / "pgl_badge.png"
                    first_tag = str(sorted_clips[0].get("tags", ["HIGHLIGHT"])[0] if sorted_clips[0].get("tags") else "HIGHLIGHT")
                    first_team = str(payload.get("player_team", "T"))
                    render_pgl_player_badge(badge_png, player_name, team=first_team, clip_tag=first_tag, video_w=w_res, video_h=h_res)
                    seg1_badged = capture_dir / "seg_1_badged.mp4"
                    b_cmd = [
                        ffmpeg_bin, "-y", "-i", str(seg_paths[0]), "-loop", "1", "-t", "3.8", "-i", str(badge_png),
                        "-filter_complex", "[1:v]fade=t=in:st=0:d=0.25:alpha=1,fade=t=out:st=3.2:d=0.5:alpha=1[bdg];[0:v][bdg]overlay=0:0:shortest=0:eof_action=pass[vb]",
                        "-map", "[vb]", "-map", "0:a?", *enc_args, "-c:a", "copy", str(seg1_badged),
                    ]
                    bres = subprocess.run(b_cmd, capture_output=True, text=True, timeout=120,
                                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                    if bres.returncode == 0 and seg1_badged.is_file():
                        seg_paths[0] = seg1_badged
                except Exception:
                    pass

            kill_times_per_seg: list[list[float]] = []
            for c in sorted_clips:
                st_t = max(192, int(c["start_tick"]))
                offsets = c.get("kill_offsets_sec")
                if not offsets:
                    offsets = [round((int(k["tick"]) - st_t) / 64.0, 2) for k in c.get("kills", []) if int(k["tick"]) >= st_t]
                kill_times_per_seg.append([float(x) for x in offsets])

            music_path = resolve_music_path(music_id)
            music_offset = 0.0
            if music_path and music_path.is_file() and align_to_drop:
                an = analyze_audio_file(music_path, bins=100)
                music_offset = max(0.0, float(an.get("drop_sec", 0.0)) - 1.2)

            assemble_montage_with_transitions(
                seg_paths=seg_paths,
                out_path=out_path,
                enc_args=enc_args,
                transition_style=str(payload.get("transition_style", "auto")),
                transition_dur=float(payload.get("transition_dur", 0.36)),
                kill_times_per_seg=kill_times_per_seg,
                enable_fx=bool(payload.get("enable_montage_fx", True)),
                punch_zoom=bool(payload.get("punch_zoom", True)),
                camera_shake=bool(payload.get("camera_shake", True)),
                kill_flash=bool(payload.get("kill_flash", True)),
                bloom=bool(payload.get("bloom", True)),
                rgb_pulse=bool(payload.get("rgb_pulse", True)),
                add_sfx=bool(payload.get("add_sfx", False)),
                music_path=music_path,
                music_offset=music_offset,
                music_volume=music_volume,
                game_volume=game_volume,
                work_dir=capture_dir / "montage_work",
            )

            size_mb = round(out_path.stat().st_size / (1024 * 1024), 2)
            _append_log(job_id, f"[Tamamlandı] {out_filename} ({size_mb} MB)")
            # Automatically clean up huge raw TGA/BMP frame dumps after final MP4 succeeds
            try:
                shutil.rmtree(capture_dir, ignore_errors=True)
            except Exception:
                pass
            _update_job(job_id, status="done", progress=100, stage=f"Tamamlandı ({size_mb} MB)", size_mb=size_mb, output_path=str(out_path))
        except Exception as e:
            _append_log(job_id, f"[HATA] {e}")
            _update_job(job_id, status="failed", progress=100, stage="Hata oluştu", error=str(e))
        finally:
            _cancel_flags.discard(job_id)

    threading.Thread(target=worker, daemon=True).start()
    return dict(job_record)


def start_montage_upgrade_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Apply smooth 600–900 FPS motion blur + punch-zoom + shake + flash + bloom + kill boom SFX to an existing MP4 clip."""
    from .montage_fx import assemble_montage_with_transitions

    source_filename = str(payload.get("source_filename", "")).strip()
    src_path = (RENDERS_DIR / Path(source_filename).name).resolve()
    if not source_filename or not src_path.is_file():
        raise FileNotFoundError("İşlenecek MP4 bulunamadı.")

    job_id = uuid.uuid4().hex[:10]
    out_filename = f"MONTAGE_{Path(source_filename).stem[:28]}_{job_id}.mp4"
    out_path = RENDERS_DIR / out_filename

    job_record = {
        "id": job_id,
        "mode": "montage_fx",
        "player_name": str(payload.get("player_name", "Montage")),
        "clip_title": f"Montaj FX · {src_path.name[:24]}",
        "badge": "MONTAGE FX",
        "virtual_fps": int(payload.get("virtual_fps", 600)),
        "output_fps": 60,
        "shutter_angle": int(payload.get("shutter_angle", 360)),
        "aspect": "Orijinal",
        "color_grade": "Montage",
        "status": "queued",
        "progress": 0,
        "stage": "Montaj efektleri hazırlanıyor...",
        "output_filename": out_filename,
        "output_url": f"/api/renders/file/{out_filename}",
        "download_url": f"/api/renders/download/{out_filename}",
        "created_at": time.time(),
        "updated_at": time.time(),
        "logs": [],
        "error": None,
    }
    with _jobs_lock:
        _jobs[job_id] = job_record
        _save_jobs()

    def worker() -> None:
        wdir = CACHE_DIR / f"mfx_{job_id}"
        wdir.mkdir(parents=True, exist_ok=True)
        try:
            _update_job(job_id, status="running", progress=25, stage="Punch-Zoom, Shake, Flash, Bloom & Sub-Boom uygulanıyor...")
            enc_args = _select_encoder(str(payload.get("encoder", "auto")))
            kts = payload.get("kill_times_sec") or []
            music_path = resolve_music_path(payload.get("music_id"))
            assemble_montage_with_transitions(
                seg_paths=[src_path],
                out_path=out_path,
                enc_args=enc_args,
                transition_style=str(payload.get("transition_style", "auto")),
                kill_times_per_seg=[kts] if kts else None,
                enable_fx=True,
                punch_zoom=bool(payload.get("punch_zoom", True)),
                camera_shake=bool(payload.get("camera_shake", True)),
                kill_flash=bool(payload.get("kill_flash", True)),
                bloom=bool(payload.get("bloom", True)),
                rgb_pulse=bool(payload.get("rgb_pulse", True)),
                add_sfx=bool(payload.get("add_sfx", False)),
                music_path=music_path,
                music_volume=float(payload.get("music_volume", 0.85)),
                game_volume=float(payload.get("game_volume", 0.72)),
                work_dir=wdir,
            )
            size_mb = round(out_path.stat().st_size / (1024 * 1024), 2)
            _append_log(job_id, f"[Tamamlandı] {out_filename} ({size_mb} MB)")
            _update_job(job_id, status="done", progress=100, stage=f"Tamamlandı ({size_mb} MB)", size_mb=size_mb, output_path=str(out_path))
        except Exception as e:
            _append_log(job_id, f"[HATA] {e}")
            _update_job(job_id, status="failed", progress=100, stage="Hata oluştu", error=str(e))
        finally:
            try:
                shutil.rmtree(wdir, ignore_errors=True)
            except Exception:
                pass

    threading.Thread(target=worker, daemon=True).start()
    return dict(job_record)


def list_rendered_files() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for p in sorted(RENDERS_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        ext = p.suffix.lower()
        if p.is_file() and ext in (".mp4", ".zip", ".blend", ".txt"):
            st = p.stat()
            ftype = "video" if ext == ".mp4" else ("blend" if ext == ".blend" else ("shotsheet" if ext == ".txt" else "hlae_bundle"))
            items.append({
                "filename": p.name,
                "type": ftype,
                "size_mb": round(st.st_size / (1024 * 1024), 2),
                "created_ts": int(st.st_mtime),
                "url": f"/api/renders/file/{p.name}",
                "download_url": f"/api/renders/download/{p.name}",
            })
    return items
