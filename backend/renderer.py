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
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from . import jobproc
from .config import CACHE_DIR, detect_ffmpeg_info, find_output_file, get_output_dir, is_own_output, load_settings, output_dirs
from .hlae_capture import (
    MIN_FREE_GB, TICKRATE, capture_cfg_lines, find_hook_dll, free_gb, plan_takes, pov_lock_script, scan_frames, sequence_input,
)
from .jobproc import JobCancelled
from .motion_blur import accumulate_filter, blend_count, fast_blur_filter, flow_workers, optical_flow_blur, shutter_weights
from .music_engine import align_music, analyze_audio_file, describe_alignment, music_duration, resolve_music_path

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
            if _jobs[job_id].get("cancelled"):
                return  # a worker that is still winding down must not revive a cancelled job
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


def _build_look_filter(
    aspect: str,
    color_grade: str,
    vignette: bool,
    kill_flash: bool,
    beat_times: list[float],
    target_w: int,
    target_h: int,
) -> str:
    """Framing, colour, beat flash and vignette: everything that follows the motion blur."""
    filters: list[str] = []
    if aspect in ("9:16", "21:9", "4:3"):
        filters.append(f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,crop={target_w}:{target_h}")
    else:
        filters.append(f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black")

    cg = COLOR_GRADES.get(color_grade, COLOR_GRADES["cschrono"])
    if cg and cg != "null":
        filters.append(cg)

    # Subtle beat-synced impact flash (on the first strong beats)
    if kill_flash and beat_times:
        expr_terms = [f"if(between(t,{bt:.2f},{bt + 0.14:.2f}),0.16*(1-(t-{bt:.2f})/0.14),0)" for bt in beat_times[:10]]
        filters.append(f"eq=brightness='{'+'.join(expr_terms)}':eval=frame")

    if vignette:
        filters.append("vignette=angle=PI/5")

    return ",".join(filters)


def _has_audio(path: Path) -> bool:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return False
    try:
        chk = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return "audio" in (chk.stdout or "")
    except Exception:
        return False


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
    out_dir = get_output_dir()
    bundle_dir = out_dir / f"hlae_{jid}"
    bundle_dir.mkdir(parents=True, exist_ok=True)

    virtual_fps = int(options.get("virtual_fps", 600))
    output_fps = int(options.get("output_fps", 60))
    shutter_angle = int(options.get("shutter_angle", 180))
    blur_curve = str(options.get("blur_curve", "gaussian"))
    color_grade = str(options.get("color_grade", "cschrono"))
    hide_hud = bool(options.get("clean_hud", True))
    music_path = resolve_music_path(options.get("music_id"))
    w_res, h_res = _aspect_dims(str(options.get("aspect", "16:9")))
    blend_frames = blend_count(virtual_fps, output_fps, shutter_angle)

    safe_player = re.sub(r'["%;&|<>^!\r\n]', "", player_name).strip() or "Player"
    file_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", player_name).strip("_")[:40] or "player"
    cs2_exe = settings.get("cs2_exe") or ""
    hlae_exe = settings.get("hlae_exe") or ""
    demo_name_safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", demo_path.name)
    try:
        hook_dll = str(find_hook_dll(hlae_exe)) if hlae_exe else ""
    except FileNotFoundError:
        hook_dll = ""  # the .bat explains what to install

    # 1. The same recording script as the automatic mode. @PAKET@ becomes the real folder when the .bat runs,
    #    so the ZIP can be extracted anywhere.
    takes = plan_takes(clips)
    account_id = _steamid64_to_accountid(str(clips[0].get("player_steamid", "")))
    (bundle_dir / "chronocut_pov_lock.js").write_text(pov_lock_script(player_name, 0, account_id), encoding="utf-8")
    cfg_lines = [
        f"// Oyuncu: {safe_player} | Demo: {demo_name_safe} | {len(takes)} kayit | {virtual_fps} -> {output_fps} FPS",
        *capture_cfg_lines(takes, virtual_fps, hide_hud, "@PAKET@/captured", "@PAKET@/chronocut_pov_lock.js", account_id, 0),
    ]
    (bundle_dir / "chronocut_record.cfg").write_text("\n".join(cfg_lines), encoding="utf-8")

    preview_lines = [
        f"// CHRONOCUT - Hızlı Demo İzleme / Jump Listesi ({safe_player})",
        f'// Kullanım: CS2 konsolda "playdemo replays/{demo_name_safe}" ardından "exec chronocut_jumps"',
        "sv_cheats 1",
        "cl_draw_only_deathnotices 1",
        "spec_show_xray 0",
        "",
    ]
    for i, c in enumerate(clips, start=1):
        title = re.sub(r'[";]', "", str(c.get("title", f"Clip {i}")))
        preview_lines.append(
            f'alias k{i} "demo_gototick {int(c["start_tick"])}; spec_player {safe_player}; demo_resume; echo [{i}] {title}"'
        )
    preview_lines += ["", 'echo "[ChronoCut] Kliplere atlamak icin konsola k1, k2, k3... yazin!"']
    (bundle_dir / "chronocut_jumps.cfg").write_text("\n".join(preview_lines), encoding="utf-8")

    # 2. Raw frames -> motion blur, one MP4 per take. Works with any frame format HLAE wrote.
    cg = COLOR_GRADES.get(color_grade, COLOR_GRADES["cschrono"])
    vf = accumulate_filter(virtual_fps, output_fps, shutter_angle, blur_curve)
    if cg and cg != "null":
        vf += "," + cg
    vf += ",vignette=angle=PI/5"
    music_name = ""
    if music_path and music_path.is_file():
        try:
            music_name = "muzik" + music_path.suffix.lower()
            shutil.copy2(music_path, bundle_dir / music_name)
        except OSError:
            music_name = ""
    if music_name:
        audio_in, audio_out = f'-i "%~dp0{music_name}"', '-map 0:v -map 1:a -af "volume=0.85,apad" -c:a aac -b:a 192k -shortest'
    else:
        audio_in, audio_out = "", ""

    blend_bat = f"""@echo off
setlocal
chcp 65001 >nul
echo CHRONOCUT - {virtual_fps} FPS -^> {output_fps} FPS Motion Blur ({blend_frames} kare)
where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo [!] FFmpeg bulunamadi. ChronoCut - Araclar ve Kurulum sekmesinden kur.
  pause
  exit /b 1
)
if not exist "%~dp0captured" (
  echo [!] Once run_hlae_record.bat ile kayit al.
  pause
  exit /b 1
)
set /a N=0
for /r "%~dp0captured" %%F in (00000.*) do call :blend "%%~dpF" "%%~xF"
if %N%==0 echo [!] "captured" klasorunde kare bulunamadi.
pause
exit /b 0

:blend
if /i "%~2"==".wav" exit /b 0
set /a N+=1
set "OUT=%~dp0{file_slug}_{virtual_fps}fps_%N%.mp4"
ffmpeg -y -v error -stats -framerate {virtual_fps} -i "%~1%%05d%~2" {audio_in} -vf "{vf}" {audio_out} -c:v libx264 -preset slow -crf 15 -pix_fmt yuv420p "%OUT%"
if errorlevel 1 (echo [!] Kayit %N% islenemedi.) else (echo [OK] "%OUT%")
exit /b 0
"""
    (bundle_dir / "blend_600fps.bat").write_text(blend_bat, encoding="utf-8", newline="\r\n")

    # 3. One-click recorder. Every path is absolute and checked before anything starts.
    hlae_bat = rf"""@echo off
setlocal
chcp 65001 >nul
echo CHRONOCUT - CS2 + HLAE Kayit
set "HLAE={hlae_exe}"
set "HOOK={hook_dll}"
set "CS2={cs2_exe}"
set "DEMO={demo_path.resolve()}"
set "PAKET=%~dp0"
if not exist "%HLAE%" goto hlae_yok
if not exist "%HOOK%" goto hlae_yok
if not exist "%CS2%" (
  echo [!] cs2.exe bulunamadi: "%CS2%"
  echo ChronoCut Ayarlar bolumunden CS2 yolunu sec ve paketi yeniden uret.
  pause
  exit /b 1
)
tasklist /FI "IMAGENAME eq cs2.exe" /NH | "%SystemRoot%\System32\find.exe" /i "cs2.exe" >nul
if not errorlevel 1 (
  echo [!] CS2 acik. Once oyunu kapat, sonra bu dosyayi yeniden calistir.
  pause
  exit /b 1
)
for %%I in ("%CS2%\..\..\..\csgo") do set "CSGO=%%~fI"
if not exist "%CSGO%\cfg" mkdir "%CSGO%\cfg"
if not exist "%CSGO%\replays" mkdir "%CSGO%\replays"
if not exist "%CSGO%\replays\{demo_name_safe}" copy /y "%DEMO%" "%CSGO%\replays\{demo_name_safe}" >nul
if not exist "%CSGO%\replays\{demo_name_safe}" (
  echo [!] Demo bulunamadi: "%DEMO%"
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p=$env:PAKET.TrimEnd('\').Replace('\','/'); $t=[IO.File]::ReadAllText($env:PAKET+'chronocut_record.cfg').Replace('@PAKET@',$p); [IO.File]::WriteAllText($env:CSGO+'\cfg\chronocut_record.cfg',$t)"
if errorlevel 1 (
  echo [!] Kayit dosyasi CS2 klasorune yazilamadi: "%CSGO%\cfg"
  pause
  exit /b 1
)
start "" "%HLAE%" -customLoader -noGui -autoStart -hookDllPath "%HOOK%" -programPath "%CS2%" -cmdLine "-steam -insecure +sv_lan 1 -console -sw -w {w_res} -h {h_res} -afxDisableSteamStorage +playdemo replays/{demo_name_safe} +exec chronocut_record.cfg"
echo CS2 aciliyor. Kayit bitince oyun kendisi kapanir, sonra blend_600fps.bat dosyasini calistir.
pause
exit /b 0

:hlae_yok
echo [!] HLAE bulunamadi: "%HLAE%"
echo ChronoCut - Araclar ve Kurulum sekmesinden HLAE kur, sonra paketi yeniden uret.
pause
exit /b 1
"""
    (bundle_dir / "run_hlae_record.bat").write_text(hlae_bat, encoding="utf-8", newline="\r\n")

    # 4. Turkish guide
    readme = f"""CHRONOCUT — CS2 + HLAE {virtual_fps} FPS KAYIT PAKETI
=================================================
Oyuncu   : {safe_player}
Demo     : {demo_name_safe}
Kayıt    : {len(takes)}
Hedef    : {virtual_fps} FPS yakalama -> {output_fps} FPS ({shutter_angle}° shutter, {blend_frames} kare)

KAYIT
  1. ZIP'i bir klasöre çıkart. Ham kareler çok yer kaplar, en az 50 GB boş diski olan bir yer seç.
  2. CS2 açıksa kapat, "run_hlae_record.bat" dosyasına çift tıkla.
     Demoyu ve ayar dosyasını CS2 klasörüne kendisi kopyalar, kayıt bitince oyun kapanır.
     Oyun -insecure ile açılır. Çevrimiçi oynamadan önce CS2'yi normal şekilde yeniden başlat.
  3. "blend_600fps.bat" dosyasına çift tıkla. Her kayıt için bir MP4 çıkar.
  4. Videolar tamamsa "captured" klasörünü silebilirsin.

YALNIZ İZLEMEK İÇİN (HLAE gerekmez)
  1. "chronocut_jumps.cfg" dosyasını game/csgo/cfg/ içine kopyala.
  2. CS2 konsolunda: playdemo replays/{demo_name_safe}
  3. Sonra: exec chronocut_jumps  (k1, k2, k3... yazınca o ana atlar)

Paket bu bilgisayardaki HLAE ve CS2 yollarıyla üretildi. Yollar değişirse paketi yeniden üret.
"""
    (bundle_dir / "OKUBENI_TR.txt").write_text(readme, encoding="utf-8")

    zip_path = out_dir / f"chronocut_hlae_{jid}.zip"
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
        "cfg_content": "\n".join(cfg_lines).replace("@PAKET@", str(bundle_dir).replace("\\", "/")),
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
    out_path = get_output_dir() / out_filename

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
        from .montage_fx import probe_fps

        tmp_files: list[Path] = []
        flow_dir = CACHE_DIR / f"flow_{job_id}"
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
            if trim_start >= total_dur - 0.1:
                raise ValueError(f"Başlangıç ({trim_start:.1f} sn) videonun süresinden ({total_dur:.1f} sn) uzun.")
            eff_dur = total_dur - trim_start
            if trim_duration > 0.5:
                eff_dur = min(eff_dur, trim_duration)
            src_fps = probe_fps(src_path)

            # Resolve music & analyze beats for kill-flash sync
            music_path = resolve_music_path(music_id)
            beat_times: list[float] = []
            music_offset = 0.0
            if music_path and music_path.is_file():
                _update_job(job_id, progress=24, stage="Müzik BPM ve beat noktaları analiz ediliyor...")
                analysis = analyze_audio_file(music_path, bins=100)
                if align_to_drop:
                    # A plain video has no kill data: aim at 35% of the clip, between 1 and 5 seconds
                    hit = align_music(analysis, min(5.0, max(1.0, eff_dur * 0.35)), eff_dur, music_duration(music_path))
                    music_offset = hit["offset"]
                    _append_log(job_id, f"[Müzik Hizalama] {describe_alignment(hit)}")
                beat_times = [round(b - music_offset, 2) for b in analysis.get("beats", []) if 0.2 <= (b - music_offset) <= eff_dur]
                _append_log(job_id, f"[Müzik] {music_path.name} | ~{analysis.get('bpm')} BPM | Müzik {music_offset:.2f}. saniyeden başlıyor")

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

            n_blend = blend_count(virtual_fps, output_fps, shutter_angle)
            flow_path: Path | None = None
            if quality_mode == "optical_flow":
                _append_log(job_id, f"[Optical Flow] {src_fps:g} FPS kaynak -> 240 FPS akış -> {virtual_fps} FPS -> {output_fps} FPS | {n_blend} alt-kare | {flow_workers()} paralel işlem")
                _update_job(job_id, progress=26, stage="Optical Flow hesaplanıyor (yavaş ama en temiz sonuç)...")
                last = [0]

                def flow_progress(frac: float) -> None:
                    pct = 26 + int(frac * 54)
                    if pct > last[0]:
                        last[0] = pct
                        _update_job(job_id, progress=pct, stage=f"Optical Flow hesaplanıyor... %{int(frac * 100)}")

                flow_path = optical_flow_blur(
                    job_id, ffmpeg_bin, src_path, trim_start, eff_dur, src_fps, virtual_fps, output_fps,
                    shutter_angle, blur_curve, max(1080, target_h), flow_dir, flow_progress,
                )
            else:
                _append_log(job_id, f"[Motion Blur] {src_fps:g} FPS kaynak -> {virtual_fps} FPS -> {output_fps} FPS | {n_blend} alt-kare")
            base_pct = 80 if flow_path else 32
            _update_job(job_id, progress=base_pct, stage=f"FFmpeg {virtual_fps} FPS Motion Blur işleniyor...")

            cmd: list[str] = [ffmpeg_bin, "-y", "-hide_banner", "-progress", "pipe:1", "-nostats"]
            if trim_start > 0:
                cmd += ["-ss", f"{trim_start:.3f}"]
            cmd += ["-t", f"{eff_dur:.3f}", "-i", str(src_path)]

            input_idx = 1
            blur_src = "[0:v]"
            blur_steps = fast_blur_filter(virtual_fps, output_fps, shutter_angle, blur_curve, src_fps) + ","
            if flow_path:
                cmd += ["-i", str(flow_path)]
                blur_src = f"[{input_idx}:v]"
                blur_steps = ""
                input_idx += 1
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
                look = _build_look_filter("16:9", color_grade, vignette, kill_flash, beat_times, target_w, target_h)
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
                split = "[0:v]null[raw];" if flow_path else "[0:v]split=2[raw][blur_in];"
                if not flow_path:
                    blur_src = "[blur_in]"
                fc = (
                    split
                    + f"[raw]fps={output_fps},scale={target_w}:{target_h},crop={half_w}:{target_h}:0:0[left];"
                    f"{blur_src}{blur_steps}{look},crop={half_w}:{target_h}:{half_w}:0[right];"
                    f"[left][right]hstack=inputs=2[stk];"
                    f"[stk][{cmp_idx}:v]overlay=0:0[vout]"
                )
                v_map = "[vout]"
                if music_idx >= 0:
                    fc += f";[{music_idx}:a]volume={music_volume:.2f},afade=t=in:st=0:d=0.4,afade=t=out:st={max(0.5, eff_dur - 1.2):.2f}:d=1.2,apad[aout]"
                    a_map = "[aout]"
                else:
                    a_map = None
            else:
                look = _build_look_filter(aspect, color_grade, vignette, kill_flash, beat_times, target_w, target_h)
                fc_parts = [f"{blur_src}{blur_steps}{look}[vb]"]
                if overlay_idx >= 0:
                    fc_parts.append(f"[vb][{overlay_idx}:v]overlay=0:0[vout]")
                    v_map = "[vout]"
                else:
                    v_map = "[vb]"

                a_map = None
                has_src_audio = mode == "video_blur" and _has_audio(src_path)
                if has_src_audio and music_idx < 0:
                    # No music chosen: keep the recording's own sound
                    fc_parts.append(f"[0:a]volume={game_volume:.2f}[aout]")
                    a_map = "[aout]"
                elif music_idx >= 0:
                    if has_src_audio and game_volume > 0.02:
                        fc_parts.append(
                            f"[0:a]volume={game_volume:.2f}[ga];"
                            f"[{music_idx}:a]volume={music_volume:.2f},afade=t=in:st=0:d=0.35,afade=t=out:st={max(0.5, eff_dur - 1.2):.2f}:d=1.2[ma];"
                            f"[ga][ma]amix=inputs=2:duration=first:dropout_transition=2[aout]"
                        )
                    else:
                        fc_parts.append(
                            f"[{music_idx}:a]volume={music_volume:.2f},afade=t=in:st=0:d=0.35,afade=t=out:st={max(0.5, eff_dur - 1.2):.2f}:d=1.2,apad[aout]"
                        )
                    a_map = "[aout]"
                fc = ";".join(fc_parts)

            cmd += ["-filter_complex", fc, "-map", v_map]
            if a_map:
                cmd += ["-map", a_map, "-c:a", "aac", "-b:a", "192k", "-shortest"]
            cmd += enc_args + ["-movflags", "+faststart", str(out_path)]

            def on_line(line: str) -> None:
                if line.startswith("out_time_us=") and line[12:].isdigit():
                    sec = int(line[12:]) / 1_000_000.0
                    pct = min(97, int(base_pct + (sec / max(0.5, eff_dur)) * (97 - base_pct)))
                    _update_job(job_id, progress=pct, stage=f"Render ediliyor... ({sec:.1f}s / {eff_dur:.1f}s)")

            jobproc.run(job_id, cmd, timeout=6 * 3600, check=True, on_line=on_line)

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
            _fail_job(job_id, e, out_path)
        finally:
            shutil.rmtree(flow_dir, ignore_errors=True)
            for tf in tmp_files:
                try:
                    tf.unlink(missing_ok=True)
                except Exception:
                    pass
            jobproc.finish(job_id)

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


def _fail_job(job_id: str, error: Exception, out_path: Path | None = None) -> None:
    """Record a failed or cancelled job and remove its half-written output."""
    if out_path is not None:
        try:
            out_path.unlink(missing_ok=True)
        except OSError:
            pass
    if isinstance(error, JobCancelled) or jobproc.is_cancelled(job_id):
        _append_log(job_id, "[İptal] İş durduruldu, geçici dosyalar silindi.")
        return
    _append_log(job_id, f"[HATA] {error}")
    _update_job(job_id, status="failed", progress=100, stage="Hata oluştu", error=str(error))


START_LIMIT = 300.0  # seconds CS2 may take to load the demo and record its first frame
STALL_LIMIT = 240.0  # seconds without a new frame before a recording counts as stuck


def cancel_job(job_id: str) -> bool:
    """Stop one job and only the processes it started. A CS2 the user opened keeps running."""
    job = get_job(job_id)
    if not job or job.get("status") not in ("queued", "running"):
        return False
    _update_job(job_id, status="failed", stage="Kullanıcı tarafından iptal edildi", error="İptal edildi", cancelled=True)
    jobproc.cancel(job_id)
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

    if jobproc.running_cs2_pids():
        raise RuntimeError("CS2 şu anda açık. Kayıt kendi CS2 penceresini açar, önce oyunu kapat. (ChronoCut senin açtığın oyunu kapatmaz.)")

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
    out_path = get_output_dir() / out_filename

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
        capture_dir = out_path.parent / f"hlae_auto_{job_id}"
        capture_dir.mkdir(parents=True, exist_ok=True)
        cfg_file: Path | None = None
        cfg_name = ""
        launched = claimed = False
        before: set[int] = set()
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

            takes = plan_takes(clips)
            if len(takes) < len(clips):
                _append_log(job_id, f"[Plan] Birbirine değen klipler birleştirildi: {len(clips)} klip -> {len(takes)} kayıt")
            acct_id = _steamid64_to_accountid(player_steamid or str(takes[0]["clip"].get("player_steamid", "")))
            raw_uid = payload.get("player_user_id")
            try:
                target_slot_idx = (int(raw_uid) + 1) if raw_uid is not None and int(raw_uid) >= 0 else 0
            except Exception:
                target_slot_idx = 0

            pov_js_path = capture_dir / "chronocut_pov_lock.js"
            pov_js_path.write_text(pov_lock_script(player_name, target_slot_idx, acct_id), encoding="utf-8")
            lines = capture_cfg_lines(
                takes, virtual_fps, clean_hud,
                str(capture_dir).replace("\\", "/"), str(pov_js_path).replace("\\", "/"), acct_id, target_slot_idx,
            )
            cfg_name = f"chronocut_auto_{job_id}.cfg"
            cfg_file = cfg_dir / cfg_name
            cfg_file.write_text("\n".join(lines), encoding="utf-8")
            _append_log(job_id, f"[CFG] {cfg_file} ({w_res}x{h_res}, {len(takes)} kayıt, slot={target_slot_idx}, acct={acct_id})")

            hook_dll = find_hook_dll(hlae_exe)
            hlae_dir = Path(hlae_exe).resolve().parent

            # Everything FFmpeg needs is settled before CS2 opens, so a bad setup fails early
            ffmpeg_bin = shutil.which("ffmpeg")
            if not ffmpeg_bin:
                raise RuntimeError("FFmpeg bulunamadı.")
            enc_args = _select_encoder(str(payload.get("encoder", "auto")))
            blend_frames = blend_count(virtual_fps, output_fps, shutter_angle)
            vf_parts = [accumulate_filter(virtual_fps, output_fps, shutter_angle, blur_curve)]
            cg = COLOR_GRADES.get(color_grade, COLOR_GRADES["cschrono"])
            if cg and cg != "null":
                vf_parts.append(cg)
            if vignette:
                vf_parts.append("vignette=angle=PI/5")
            vf_parts.append(f"scale={w_res}:{h_res}:force_original_aspect_ratio=increase,crop={w_res}:{h_res}")
            _append_log(job_id, f"[Motion Blur] {virtual_fps}->{output_fps} FPS | {shutter_angle}° | {blend_frames} alt-kare blend ({blur_curve})")

            def encode_take(number: int, folder: Path) -> Path | None:
                """One finished take -> MP4, then its raw frames are deleted to free the disk."""
                frames = scan_frames(folder).get(folder, [])
                seg = capture_dir / f"seg_{number}.mp4"
                if len(frames) < 5:
                    return None
                cmd = [ffmpeg_bin, "-y", "-v", "error", "-framerate", str(virtual_fps), *sequence_input(folder, frames)]
                wav = next(folder.glob("*.wav"), None) or next(folder.parent.glob("*.wav"), None)
                if wav:
                    cmd += ["-i", str(wav), "-af", f"volume={game_volume:.2f},apad", "-c:a", "aac", "-b:a", "192k", "-shortest"]
                cmd += ["-vf", ",".join(vf_parts), *enc_args, str(seg)]
                res = jobproc.run(job_id, cmd, timeout=2 * 3600)
                if res.returncode != 0 or not seg.is_file():
                    raise RuntimeError(f"Kayıt {number} videoya çevrilemedi: {res.stderr[-300:]}")
                for name in frames:
                    (folder / name).unlink(missing_ok=True)
                _append_log(job_id, f"[Kayıt {number}] {len(frames)} kare -> {seg.name}, ham kareler silindi")
                return seg

            # Official CS2 HLAE launch flags (-sw windowed so Source 2 renders without exclusive fullscreen)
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
            _append_log(job_id, f"[Disk] {capture_dir.anchor} sürücüsünde {free_gb(capture_dir):.0f} GB boş")
            _append_log(job_id, f"[HLAE] Başlatılıyor ({virtual_fps} FPS, {w_res}x{h_res})...")
            _update_job(job_id, progress=12, stage="CS2 + HLAE başlatılıyor (demo yüklenmesi 20–40 sn sürebilir)...")

            jobproc.check_cancelled(job_id)
            before = jobproc.running_cs2_pids()
            launched = True
            jobproc.track(job_id, subprocess.Popen(hlae_cmd, cwd=str(hlae_dir)))

            # HLAE.exe is only a loader and exits early, so wait for the cs2.exe it started
            deadline = time.time() + 60.0
            while not jobproc.claim_cs2(job_id, before, cfg_name):
                if time.time() > deadline:
                    raise RuntimeError("cs2.exe 60 saniye içinde başlatılamadı. Steam açık mı kontrol edin.")
                jobproc.sleep(job_id, 1.0)
            claimed = True
            _append_log(job_id, "[CS2] cs2.exe çalışıyor — demo yüklenip klipler kaydedilecek.")

            start_t = last_change = time.time()
            seen: dict[Path, int] = {}      # frames seen per take, also after they were deleted
            encoding: dict[Path, Future] = {}
            size_logged = False
            with ThreadPoolExecutor(max_workers=1) as pool:
                try:
                    while jobproc.owned_cs2_running(job_id):
                        now = time.time()
                        folders = scan_frames(capture_dir)
                        before_count = sum(seen.values())
                        for folder, frames in folders.items():
                            seen[folder] = max(seen.get(folder, 0), len(frames))
                        frame_count = sum(seen.values())
                        if frame_count != before_count:
                            last_change = now

                        if not size_logged and frame_count > 60:
                            folder, frames = next(iter(folders.items()))
                            need = (folder / frames[0]).stat().st_size * virtual_fps * max(t["end"] - t["start"] for t in takes) / TICKRATE / 1024 ** 3
                            _append_log(job_id, f"[Disk] En uzun kayıt ham haliyle yaklaşık {need:.0f} GB, boş alan {free_gb(capture_dir):.0f} GB")
                            size_logged = True

                        # Every take except the one being recorded is complete: encode it and free its space now
                        for folder in sorted(seen, key=str)[:-1]:
                            if folder not in encoding:
                                encoding[folder] = pool.submit(encode_take, sorted(seen, key=str).index(folder) + 1, folder)
                        for fut in encoding.values():
                            if fut.done():
                                fut.result()

                        if free_gb(capture_dir) < MIN_FREE_GB:
                            raise RuntimeError(
                                f"Disk doldu ({MIN_FREE_GB:.0f} GB altına indi), kayıt durduruldu. Daha kısa klip ya da daha düşük FPS seç "
                                "veya Ayarlar'dan çıktı klasörünü daha boş bir diske al."
                            )
                        if now - last_change > (STALL_LIMIT if frame_count else START_LIMIT):
                            if not frame_count:
                                raise RuntimeError(
                                    "CS2 açıldı ama hiç kare kaydedilmedi. CS2 yeni güncellendiyse HLAE henüz uyumlu olmayabilir: "
                                    "Araçlar & Kurulum sekmesinden HLAE'yi güncelle. Eski demolar da yeni CS2 sürümünde açılmayabilir."
                                )
                            _append_log(job_id, "[Uyarı] Kayıt uzun süre ilerlemedi. CS2 kapatıldı, eldeki kareler işleniyor.")
                            jobproc.kill_owned_cs2(job_id)

                        elapsed = int(now - start_t)
                        if frame_count == 0:
                            stage = f"CS2 demo yüklüyor / klibe atlıyor... ({elapsed}sn)"
                        else:
                            stage = f"Gerçek CS2 kareleri yakalanıyor ({virtual_fps} FPS — kayıt anında yavaş görünmesi normal!): {frame_count} kare ({elapsed}sn)"
                        _update_job(job_id, progress=min(68, 16 + min(52, frame_count // 12)), stage=stage)
                        jobproc.sleep(job_id, 2.0)
                except BaseException:
                    jobproc.kill_owned_cs2(job_id)  # before the pool waits for its encoder
                    raise

                jobproc.sleep(job_id, 1.0)
                for folder, frames in scan_frames(capture_dir).items():
                    seen.setdefault(folder, len(frames))
                if not seen:
                    raise RuntimeError(
                        "CS2 kapandı ama hiç kare kaydedilmedi. CS2 yeni güncellendiyse Araçlar & Kurulum sekmesinden "
                        "HLAE'yi güncelle, sonra yeniden dene."
                    )
                order = sorted(seen, key=str)
                _update_job(job_id, progress=72, stage=f"FFmpeg {virtual_fps} FPS → {output_fps} FPS ağır Motion Blur işleniyor...")
                for folder in order:
                    if folder not in encoding:
                        encoding[folder] = pool.submit(encode_take, order.index(folder) + 1, folder)
                results = [encoding[folder].result() for folder in order]

            # Keep each video paired with its own take, even if one take came out empty
            pairs = [(seg, takes[i]) for i, seg in enumerate(results) if seg and i < len(takes)]
            if not pairs:
                raise RuntimeError("Yakalanan kareler MP4'e dönüştürülemedi.")
            if len(pairs) < len(takes):
                _append_log(job_id, f"[Uyarı] {len(takes)} kayıttan {len(pairs)} tanesi alınabildi.")
            seg_paths = [seg for seg, _ in pairs]
            used = [t for _, t in pairs]

            _update_job(job_id, progress=88, stage="PGL Major oyuncu rozeti, geçişler & ses birleştiriliyor...")
            from .montage_fx import assemble_montage_with_transitions
            from .killfeed_gen import render_pgl_player_badge

            # Generate sleek PGL Major bottom-left angled player badge and overlay on first 3.6s of clip 1
            if bool(payload.get("show_hud", True)) and seg_paths:
                try:
                    badge_png = capture_dir / "pgl_badge.png"
                    first_tag = str((used[0]["clip"].get("tags") or ["HIGHLIGHT"])[0])
                    first_team = str(payload.get("player_team", "T"))
                    render_pgl_player_badge(badge_png, player_name, team=first_team, clip_tag=first_tag, video_w=w_res, video_h=h_res)
                    seg1_badged = capture_dir / "seg_1_badged.mp4"
                    b_cmd = [
                        ffmpeg_bin, "-y", "-i", str(seg_paths[0]), "-loop", "1", "-t", "3.8", "-i", str(badge_png),
                        "-filter_complex", "[1:v]fade=t=in:st=0:d=0.25:alpha=1,fade=t=out:st=3.2:d=0.5:alpha=1[bdg];[0:v][bdg]overlay=0:0:shortest=0:eof_action=pass[vb]",
                        "-map", "[vb]", "-map", "0:a?", *enc_args, "-c:a", "copy", str(seg1_badged),
                    ]
                    bres = jobproc.run(job_id, b_cmd)
                    if bres.returncode == 0 and seg1_badged.is_file():
                        seg_paths[0] = seg1_badged
                except JobCancelled:
                    raise
                except Exception as e:
                    _append_log(job_id, f"[Uyarı] Oyuncu rozeti eklenemedi: {e}")

            music_path = resolve_music_path(music_id)
            analysis = None
            if music_path and music_path.is_file() and align_to_drop:
                analysis = analyze_audio_file(music_path, bins=100)
            info: dict[str, Any] = {}

            assemble_montage_with_transitions(
                seg_paths=seg_paths,
                out_path=out_path,
                enc_args=enc_args,
                transition_style=str(payload.get("transition_style", "auto")),
                transition_dur=float(payload.get("transition_dur", 0.36)),
                kill_times_per_seg=[t["kill_times"] for t in used],
                seg_scores=[t["rank"] for t in used],
                enable_fx=bool(payload.get("enable_montage_fx", True)),
                punch_zoom=bool(payload.get("punch_zoom", True)),
                camera_shake=bool(payload.get("camera_shake", True)),
                kill_flash=bool(payload.get("kill_flash", True)),
                bloom=bool(payload.get("bloom", True)),
                rgb_pulse=bool(payload.get("rgb_pulse", True)),
                add_sfx=bool(payload.get("add_sfx", False)),
                music_path=music_path,
                music_analysis=analysis,
                music_volume=music_volume,
                game_volume=game_volume,
                work_dir=capture_dir / "montage_work",
                output_fps=output_fps,
                job_id=job_id,
                info=info,
            )
            if info.get("alignment"):
                _append_log(job_id, f"[Müzik Hizalama] {describe_alignment(info['alignment'])} (kayıt {info['alignment']['best_segment']})")

            size_mb = round(out_path.stat().st_size / (1024 * 1024), 2)
            _append_log(job_id, f"[Tamamlandı] {out_filename} ({size_mb} MB)")
            _update_job(job_id, status="done", progress=100, stage=f"Tamamlandı ({size_mb} MB)", size_mb=size_mb, output_path=str(out_path))
        except Exception as e:
            if launched and not claimed:
                # Cancelled while HLAE was still starting the game: catch our cs2.exe when it appears
                late = time.time() + 10.0
                while time.time() < late and not jobproc.claim_cs2(job_id, before, cfg_name):
                    time.sleep(1.0)
            jobproc.kill_owned_cs2(job_id)
            _fail_job(job_id, e, out_path)
        finally:
            # Raw frames can take tens of GB, so they never outlive the job
            for _ in range(5):
                shutil.rmtree(capture_dir, ignore_errors=True)
                if not capture_dir.exists():
                    break
                time.sleep(1.0)
            if cfg_file:
                try:
                    cfg_file.unlink(missing_ok=True)
                except OSError:
                    pass
            jobproc.finish(job_id)

    threading.Thread(target=worker, daemon=True).start()
    return dict(job_record)


def start_montage_upgrade_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Apply smooth 600–900 FPS motion blur + punch-zoom + shake + flash + bloom + kill boom SFX to an existing MP4 clip."""
    from .montage_fx import assemble_montage_with_transitions, probe_fps

    source_filename = str(payload.get("source_filename", "")).strip()
    src_path = find_output_file(source_filename)
    if not src_path:
        raise FileNotFoundError("İşlenecek MP4 bulunamadı.")
    source_fps = probe_fps(src_path)

    job_id = uuid.uuid4().hex[:10]
    out_filename = f"MONTAGE_{Path(source_filename).stem[:28]}_{job_id}.mp4"
    out_path = get_output_dir() / out_filename

    job_record = {
        "id": job_id,
        "mode": "montage_fx",
        "player_name": str(payload.get("player_name", "Montage")),
        "clip_title": f"Montaj FX · {src_path.name[:24]}",
        "badge": "MONTAGE FX",
        "virtual_fps": int(payload.get("virtual_fps", 600)),
        "output_fps": round(source_fps),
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
            analysis = None
            if music_path and music_path.is_file() and bool(payload.get("align_to_drop", True)):
                analysis = analyze_audio_file(music_path, bins=100)
            info: dict[str, Any] = {}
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
                output_fps=source_fps,
                music_analysis=analysis,
                job_id=job_id,
                info=info,
            )
            if info.get("alignment"):
                _append_log(job_id, f"[Müzik Hizalama] {describe_alignment(info['alignment'])}")
            size_mb = round(out_path.stat().st_size / (1024 * 1024), 2)
            _append_log(job_id, f"[Tamamlandı] {out_filename} ({size_mb} MB)")
            _update_job(job_id, status="done", progress=100, stage=f"Tamamlandı ({size_mb} MB)", size_mb=size_mb, output_path=str(out_path))
        except Exception as e:
            _fail_job(job_id, e, out_path)
        finally:
            shutil.rmtree(wdir, ignore_errors=True)
            jobproc.finish(job_id)

    threading.Thread(target=worker, daemon=True).start()
    return dict(job_record)


def list_rendered_files() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    found = [p for folder in output_dirs() if folder.is_dir() for p in folder.iterdir()]
    for p in sorted(found, key=lambda x: x.stat().st_mtime, reverse=True):
        ext = p.suffix.lower()
        if p.is_file() and ext in (".mp4", ".zip", ".blend", ".txt") and p.name not in seen and is_own_output(p):
            seen.add(p.name)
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
