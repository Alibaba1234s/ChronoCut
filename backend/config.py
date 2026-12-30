"""Configuration, path auto-detection, and persistent settings for ChronoCut."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
MUSIC_DIR = BASE_DIR / "music"
BUILTIN_MUSIC_DIR = MUSIC_DIR / "builtin"
CUSTOM_MUSIC_DIR = MUSIC_DIR / "custom"
RENDERS_DIR = BASE_DIR / "renders"
UPLOADS_DIR = BASE_DIR / "uploads"
CACHE_DIR = BASE_DIR / "cache"
SETTINGS_FILE = CACHE_DIR / "settings.json"

for _d in (BUILTIN_MUSIC_DIR, CUSTOM_MUSIC_DIR, RENDERS_DIR, UPLOADS_DIR, CACHE_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def _detect_cs2_paths() -> tuple[str, str]:
    """Search common Steam install paths on Windows for CS2 and its replays dir."""
    candidates: list[Path] = [
        Path(r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive"),
        Path(r"C:\Program Files\Steam\steamapps\common\Counter-Strike Global Offensive"),
        Path(r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive"),
        Path(r"E:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive"),
        Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive"),
    ]
    # Parse Steam libraryfolders.vdf if present
    vdf_paths = [
        Path(r"C:\Program Files (x86)\Steam\steamapps\libraryfolders.vdf"),
        Path(r"C:\Program Files\Steam\steamapps\libraryfolders.vdf"),
    ]
    for vdf in vdf_paths:
        if vdf.is_file():
            try:
                text = vdf.read_text(encoding="utf-8", errors="ignore")
                for line in text.splitlines():
                    if '"path"' in line:
                        parts = line.split('"')
                        if len(parts) >= 4:
                            lib = Path(parts[3].replace("\\\\", "\\"))
                            candidates.append(lib / "steamapps" / "common" / "Counter-Strike Global Offensive")
            except Exception:
                pass

    cs2_exe = ""
    replays_dir = ""
    for base in candidates:
        exe = base / "game" / "bin" / "win64" / "cs2.exe"
        rep = base / "game" / "csgo" / "replays"
        if not cs2_exe and exe.is_file():
            cs2_exe = str(exe)
        if not replays_dir and rep.is_dir():
            replays_dir = str(rep)
        if cs2_exe and replays_dir:
            break
    return cs2_exe, replays_dir


def _detect_hlae_path() -> str:
    home = Path.home()
    candidates = [
        BASE_DIR / "tools" / "HLAE" / "HLAE.exe",
        Path(r"C:\HLAE\HLAE.exe"),
        Path(r"C:\Program Files\HLAE\HLAE.exe"),
        Path(r"C:\Program Files (x86)\HLAE\HLAE.exe"),
        Path(r"D:\HLAE\HLAE.exe"),
        home / "Desktop" / "HLAE" / "HLAE.exe",
        home / "Downloads" / "HLAE" / "HLAE.exe",
        home / "Tools" / "HLAE" / "HLAE.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return ""


_encoder_lock = threading.Lock()
_encoder_works: dict[tuple[str, str], bool] = {}


def encoder_works(ffmpeg_bin: str, name: str) -> bool:
    """True only if this PC can really encode with it. FFmpeg lists NVENC even without an NVIDIA card."""
    key = (ffmpeg_bin, name)
    with _encoder_lock:
        if key not in _encoder_works:
            try:
                res = subprocess.run(
                    [ffmpeg_bin, "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x240:r=30:d=0.2",
                     "-pix_fmt", "yuv420p", "-c:v", name, "-f", "null", "-"],
                    capture_output=True, timeout=15, stdin=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                _encoder_works[key] = res.returncode == 0
            except Exception:
                _encoder_works[key] = False
        return _encoder_works[key]


def detect_ffmpeg_info() -> dict[str, Any]:
    ffmpeg_bin = shutil.which("ffmpeg") or ""
    ffprobe_bin = shutil.which("ffprobe") or ""
    encoders: list[str] = []
    version = ""
    if ffmpeg_bin:
        try:
            ver = subprocess.run(
                [ffmpeg_bin, "-version"],
                capture_output=True, text=True, timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            if ver.stdout:
                version = ver.stdout.splitlines()[0].strip()
        except Exception:
            pass
        try:
            enc = subprocess.run(
                [ffmpeg_bin, "-hide_banner", "-encoders"],
                capture_output=True, text=True, timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            for candidate in ("h264_nvenc", "h264_amf", "h264_qsv", "libx264"):
                if candidate in (enc.stdout or "") and encoder_works(ffmpeg_bin, candidate):
                    encoders.append(candidate)
        except Exception:
            encoders = ["libx264"]
    return {
        "available": bool(ffmpeg_bin),
        "ffmpeg_path": ffmpeg_bin,
        "ffprobe_path": ffprobe_bin,
        "version": version,
        "encoders": encoders or ["libx264"],
        "recommended_encoder": (
            "h264_nvenc" if "h264_nvenc" in encoders
            else "h264_amf" if "h264_amf" in encoders
            else "h264_qsv" if "h264_qsv" in encoders
            else "libx264"
        ),
    }


def _default_settings() -> dict[str, Any]:
    cs2_exe, replays_dir = _detect_cs2_paths()
    return {
        "cs2_exe": cs2_exe,
        "replays_dir": replays_dir,
        "hlae_exe": _detect_hlae_path(),
        "output_dir": str(RENDERS_DIR),
        "default_virtual_fps": 600,
        "default_output_fps": 60,
        "default_shutter_angle": 360,
        "default_encoder": "auto",
        "default_pre_roll": 2.5,
        "default_post_roll": 2.0,
    }


def load_settings() -> dict[str, Any]:
    defaults = _default_settings()
    if SETTINGS_FILE.is_file():
        try:
            stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                for k, v in stored.items():
                    if k in defaults and (v not in (None, "") or k in ("hlae_exe",)):
                        defaults[k] = v
                # Re-detect empty paths automatically
                if not defaults["cs2_exe"] or not Path(defaults["cs2_exe"]).is_file():
                    cs2_exe, _ = _detect_cs2_paths()
                    defaults["cs2_exe"] = cs2_exe
                if not defaults["replays_dir"] or not Path(defaults["replays_dir"]).is_dir():
                    _, rep = _detect_cs2_paths()
                    defaults["replays_dir"] = rep
                if not defaults["hlae_exe"] or not Path(defaults["hlae_exe"]).is_file():
                    detected = _detect_hlae_path()
                    if detected:
                        defaults["hlae_exe"] = detected
        except Exception:
            pass
    return defaults


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    current = load_settings()
    allowed = set(_default_settings().keys())
    for k, v in updates.items():
        if k in allowed:
            if k == "output_dir":
                v = str(check_output_dir(v)) if str(v).strip() else str(RENDERS_DIR)
            current[k] = v
    SETTINGS_FILE.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
    return current


def check_output_dir(raw: str) -> Path:
    """Create the folder if needed and prove it is writable. Raises ValueError with a readable reason."""
    folder = Path(os.path.expandvars(str(raw).strip().strip('"'))).expanduser()
    if not folder.is_absolute():
        raise ValueError("Çıktı klasörü tam yol olmalı, örneğin D:\\Klipler")
    probe = folder / ".chronocut_write_test"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as e:
        raise ValueError(f"Çıktı klasörüne yazılamıyor: {folder} ({e.strerror or e})")
    return folder.resolve()


def get_output_dir() -> Path:
    """Folder for new clips: the user's setting, or the project's renders folder if that is unusable."""
    raw = str(load_settings().get("output_dir") or "").strip()
    if raw:
        folder = Path(raw)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            return folder
        except OSError:
            pass  # e.g. an unplugged drive
    return RENDERS_DIR


def output_dirs() -> list[Path]:
    """Folders that can hold clips. The default folder stays listed, so older clips never vanish."""
    dirs = [get_output_dir()]
    if RENDERS_DIR.resolve() != dirs[0].resolve():
        dirs.append(RENDERS_DIR)
    return dirs


_OWN_NAME = re.compile(r"(_[0-9a-f]{10}\.(mp4|blend|zip)|^S2FM_ShotSheet_.*\.txt)$", re.IGNORECASE)


def is_own_output(path: Path) -> bool:
    """In a folder the user picked, only files ChronoCut made may be listed, served or deleted."""
    return path.resolve().parent == RENDERS_DIR.resolve() or bool(_OWN_NAME.search(path.name))


def find_output_file(filename: str) -> Path | None:
    name = Path(str(filename).replace("\\", "/")).name
    if not name:
        return None
    for folder in output_dirs():
        target = (folder / name).resolve()
        if target.parent == folder.resolve() and target.is_file() and is_own_output(target):
            return target
    return None


def get_system_status() -> dict[str, Any]:
    s = load_settings()
    ff = detect_ffmpeg_info()
    return {
        "settings": s,
        "cs2_found": bool(s["cs2_exe"] and Path(s["cs2_exe"]).is_file()),
        "replays_found": bool(s["replays_dir"] and Path(s["replays_dir"]).is_dir()),
        "output_dir": str(get_output_dir()),
        "hlae_found": bool(s["hlae_exe"] and Path(s["hlae_exe"]).is_file()),
        "ffmpeg": ff,
        "platform": os.name,
    }
