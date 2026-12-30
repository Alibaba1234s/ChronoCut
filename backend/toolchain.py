"""All-in-One CS2 Cinematic Toolchain Manager (HLAE, Blender, Source2Viewer, SourceIO, S2FM, FFmpeg)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from .config import BASE_DIR, CACHE_DIR, detect_ffmpeg_info, load_settings, save_settings

TOOLS_DIR = BASE_DIR / "tools"
TOOLS_DIR.mkdir(parents=True, exist_ok=True)

_install_lock = threading.Lock()
_install_state: dict[str, dict[str, Any]] = {}


def _set_state(tool_id: str, status: str, message: str, progress: int = 0) -> None:
    with _install_lock:
        _install_state[tool_id] = {
            "status": status,
            "message": message,
            "progress": progress,
            "updated_at": time.time(),
        }


def _find_blender_exe() -> str:
    on_path = shutil.which("blender")
    if on_path:
        return on_path
    roots = [
        Path(r"C:\Program Files\Blender Foundation"),
        TOOLS_DIR / "Blender",
    ]
    for root in roots:
        if root.is_dir():
            hit = next(root.rglob("blender.exe"), None)
            if hit:
                return str(hit)
    return ""


def _find_s2v_exe() -> str:
    s2v_dir = TOOLS_DIR / "Source2Viewer"
    if s2v_dir.is_dir():
        for name in ("Source2Viewer.exe", "VRF-GUI.exe", "Decompiler.exe"):
            hit = next(s2v_dir.rglob(name), None)
            if hit:
                return str(hit)
    return ""


def _find_sourceio_dir() -> str:
    # Check Blender user addons folder first, then tools/SourceIO
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        bf = Path(appdata) / "Blender Foundation" / "Blender"
        if bf.is_dir():
            for hit in bf.rglob("SourceIO"):
                if hit.is_dir() and (hit / "__init__.py").is_file():
                    return str(hit)
    local_dir = TOOLS_DIR / "SourceIO"
    if local_dir.is_dir() and any(local_dir.iterdir()):
        return str(local_dir)
    return ""


def _find_s2fm_status(cs2_exe: str) -> tuple[bool, str]:
    if not cs2_exe:
        return False, ""
    try:
        win64 = Path(cs2_exe).resolve().parent
        tools_dir = win64 / "tools"
        if tools_dir.is_dir():
            cs2cfg = win64 / "cs2.exe"
            return True, str(tools_dir)
    except Exception:
        pass
    return False, ""


def _download_github_zip(repo: str, asset_matcher, dest_dir: Path, tool_id: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    _set_state(tool_id, "running", f"GitHub release bilgisi alınıyor ({repo})...", 15)
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(api_url, headers={"User-Agent": "ChronoCut-Toolchain/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        rel = json.loads(resp.read().decode("utf-8"))

    asset = None
    for a in rel.get("assets", []):
        name = str(a.get("name", ""))
        if asset_matcher(name.lower()):
            asset = a
            break
    if not asset:
        # Fallback to source zipball if repo ships Python addon directly
        zip_url = rel.get("zipball_url")
        zip_name = f"{tool_id}_src.zip"
    else:
        zip_url = asset["browser_download_url"]
        zip_name = asset["name"]

    if not zip_url:
        raise RuntimeError(f"{repo} için uygun indirme dosyası bulunamadı.")

    tmp_zip = CACHE_DIR / zip_name
    _set_state(tool_id, "running", f"İndiriliyor: {zip_name}...", 40)
    dl_req = urllib.request.Request(zip_url, headers={"User-Agent": "ChronoCut-Toolchain/1.0"})
    with urllib.request.urlopen(dl_req, timeout=180) as r, tmp_zip.open("wb") as f:
        shutil.copyfileobj(r, f)

    _set_state(tool_id, "running", f"Arşiv çıkartılıyor: {dest_dir.name}...", 78)
    with zipfile.ZipFile(tmp_zip, "r") as zf:
        zf.extractall(dest_dir)
    tmp_zip.unlink(missing_ok=True)
    return dest_dir


def get_toolchain_status() -> dict[str, Any]:
    s = load_settings()
    ff = detect_ffmpeg_info()
    cs2_exe = s.get("cs2_exe", "")
    cs2_ok = bool(cs2_exe and Path(cs2_exe).is_file())
    hlae_exe = s.get("hlae_exe", "")
    hlae_ok = bool(hlae_exe and Path(hlae_exe).is_file())
    blender_exe = _find_blender_exe()
    s2v_exe = _find_s2v_exe()
    sourceio_dir = _find_sourceio_dir()
    s2fm_ok, s2fm_dir = _find_s2fm_status(cs2_exe)
    winget_ok = bool(shutil.which("winget"))

    tools = [
        {
            "id": "cs2",
            "name": "Counter-Strike 2",
            "category": "Temel Oyun",
            "description": "Demo çözümleme ve gerçek oyun görüntüsü motoru.",
            "installed": cs2_ok,
            "path": cs2_exe,
            "installable": False,
            "can_launch": False,
            "size_hint": "Kurulu",
            "url": "steam://nav/games/details/730",
        },
        {
            "id": "ffmpeg",
            "name": "FFmpeg + GPU Encoder",
            "category": "600–900 FPS Motoru",
            "description": f"360° shutter motion blur birleştirici ({ff['recommended_encoder']}).",
            "installed": ff["available"],
            "path": ff["ffmpeg_path"],
            "installable": not ff["available"] and winget_ok,
            "can_launch": False,
            "size_hint": "~80 MB",
            "url": "https://ffmpeg.org/download.html",
        },
        {
            "id": "hlae",
            "name": "HLAE (advancedfx)",
            "category": "Otomatik POV Kayıt",
            "description": "Gerçek CS2 killerini 1. şahıs POV ve 600–900 FPS yakalar.",
            "installed": hlae_ok,
            "path": hlae_exe,
            "installable": True,
            "can_launch": hlae_ok,
            "size_hint": "~15 MB",
            "url": "https://github.com/advancedfx/advancedfx/releases",
        },
        {
            "id": "blender",
            "name": "Blender 3D",
            "category": "Sinematik / 3D VFX",
            "description": "Ray-tracing Cycles/Eevee, 3D intro ve özel fragmovie efektleri (winget resmi kurulum).",
            "installed": bool(blender_exe),
            "path": blender_exe,
            "installable": winget_ok,
            "can_launch": bool(blender_exe),
            "size_hint": "~350 MB",
            "url": "https://www.blender.org/download/",
        },
        {
            "id": "source2viewer",
            "name": "Source2Viewer (VRF)",
            "category": "CS2 Asset Export",
            "description": "CS2 haritalarını, skinleri ve oyuncu modellerini Blender'a dışa aktarır.",
            "installed": bool(s2v_exe),
            "path": s2v_exe,
            "installable": True,
            "can_launch": bool(s2v_exe),
            "size_hint": "~45 MB",
            "url": "https://github.com/ValveResourceFormat/ValveResourceFormat/releases",
        },
        {
            "id": "sourceio",
            "name": "SourceIO (Blender Eklentisi)",
            "category": "Blender Köprüsü",
            "description": "Source 2 harita/model/materyallerini doğrudan Blender içine alır.",
            "installed": bool(sourceio_dir),
            "path": sourceio_dir,
            "installable": True,
            "can_launch": False,
            "size_hint": "~15 MB",
            "url": "https://github.com/REDxEYE/SourceIO",
        },
        {
            "id": "s2fm",
            "name": "Source 2 Filmmaker (S2FM)",
            "category": "Valve Sinematik DLC",
            "description": "Steam CS2 Workshop Tools DLC'si (~550 MB). Valve nedeniyle Steam ekranından işaretlenir.",
            "installed": s2fm_ok,
            "path": s2fm_dir,
            "installable": False,
            "steam_dlc": True,
            "can_launch": s2fm_ok,
            "size_hint": "~550 MB (Steam DLC)",
            "url": "steam://nav/games/details/730",
        },
    ]

    with _install_lock:
        for t in tools:
            st = dict(_install_state.get(t["id"], {"status": "idle", "message": "", "progress": 0}))
            if t["installed"] and st.get("status") == "failed":
                st = {"status": "idle", "message": "", "progress": 0}
            t["state"] = st

    return {
        "tools": tools,
        "winget_available": winget_ok,
        "installed_count": sum(1 for t in tools if t["installed"]),
        "total_count": len(tools),
    }


def _install_worker(tool_id: str) -> None:
    try:
        if tool_id == "hlae":
            _download_github_zip(
                "advancedfx/advancedfx",
                lambda n: n.startswith("hlae_") and n.endswith(".zip"),
                TOOLS_DIR / "HLAE",
                tool_id,
            )
            exe = next((TOOLS_DIR / "HLAE").rglob("HLAE.exe"), None)
            if not exe:
                raise RuntimeError("HLAE.exe bulunamadı.")
            save_settings({"hlae_exe": str(exe.resolve())})
            _set_state(tool_id, "done", "HLAE başarıyla kuruldu ✓", 100)

        elif tool_id == "source2viewer":
            dest_dir = TOOLS_DIR / "Source2Viewer"
            dest_dir.mkdir(parents=True, exist_ok=True)
            _set_state(tool_id, "running", "GitHub release bilgisi alınıyor (ValveResourceFormat)...", 15)
            api_url = "https://api.github.com/repos/ValveResourceFormat/ValveResourceFormat/releases/latest"
            req = urllib.request.Request(api_url, headers={"User-Agent": "ChronoCut-Toolchain/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                rel = json.loads(resp.read().decode("utf-8"))
            exe_asset = next((a for a in rel.get("assets", []) if str(a.get("name", "")).lower() == "source2viewer.exe"), None)
            if exe_asset:
                out_exe = dest_dir / "Source2Viewer.exe"
                _set_state(tool_id, "running", f"İndiriliyor: Source2Viewer.exe ({rel.get('tag_name', '')})...", 45)
                dl_req = urllib.request.Request(exe_asset["browser_download_url"], headers={"User-Agent": "ChronoCut-Toolchain/1.0"})
                with urllib.request.urlopen(dl_req, timeout=180) as r, out_exe.open("wb") as f:
                    shutil.copyfileobj(r, f)
            else:
                _download_github_zip(
                    "ValveResourceFormat/ValveResourceFormat",
                    lambda n: n.lower() == "cli-windows-x64.zip",
                    dest_dir,
                    tool_id,
                )
            exe = _find_s2v_exe()
            if not exe:
                raise RuntimeError("Source2Viewer.exe bulunamadı.")
            _set_state(tool_id, "done", f"Source2Viewer {rel.get('tag_name', '')} kuruldu ✓", 100)

        elif tool_id == "sourceio":
            out_dir = TOOLS_DIR / "SourceIO"
            if out_dir.is_dir():
                shutil.rmtree(out_dir, ignore_errors=True)
            _download_github_zip(
                "REDxEYE/SourceIO",
                lambda n: n.endswith(".zip") and "sourceio" in n,
                out_dir,
                tool_id,
            )
            # If Blender user addons folder exists, copy SourceIO addon into latest Blender version automatically!
            appdata = os.environ.get("APPDATA", "")
            copied_note = ""
            if appdata:
                bf = Path(appdata) / "Blender Foundation" / "Blender"
                if bf.is_dir():
                    vers = sorted([p for p in bf.iterdir() if p.is_dir()], reverse=True)
                    if vers:
                        addons_dir = vers[0] / "scripts" / "addons"
                        addons_dir.mkdir(parents=True, exist_ok=True)
                        # Find folder containing __init__.py
                        init_py = next(out_dir.rglob("__init__.py"), None)
                        src_root = init_py.parent if init_py else out_dir
                        dst_addon = addons_dir / "SourceIO"
                        if dst_addon.is_dir():
                            shutil.rmtree(dst_addon, ignore_errors=True)
                        shutil.copytree(src_root, dst_addon)
                        copied_note = f" → Blender {vers[0].name} addons klasörüne eklendi"
            _set_state(tool_id, "done", f"SourceIO kuruldu{copied_note} ✓", 100)

        elif tool_id == "blender":
            if not shutil.which("winget"):
                raise RuntimeError("winget bulunamadı.")
            _set_state(tool_id, "running", "Blender winget ile indiriliyor ve kuruluyor (2–4 dk sürebilir)...", 35)
            res = subprocess.run(
                [
                    "winget", "install", "--id", "BlenderFoundation.Blender", "-e",
                    "--silent", "--accept-package-agreements", "--accept-source-agreements",
                ],
                capture_output=True, text=True, timeout=600,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            if res.returncode != 0 and not _find_blender_exe():
                raise RuntimeError(f"winget hatası ({res.returncode}): {(res.stderr or res.stdout)[-300:]}")
            _set_state(tool_id, "done", "Blender başarıyla kuruldu ✓", 100)

        elif tool_id == "ffmpeg":
            if not shutil.which("winget"):
                raise RuntimeError("winget bulunamadı.")
            _set_state(tool_id, "running", "FFmpeg winget ile kuruluyor...", 35)
            res = subprocess.run(
                [
                    "winget", "install", "--id", "Gyan.FFmpeg", "-e",
                    "--silent", "--accept-package-agreements", "--accept-source-agreements",
                ],
                capture_output=True, text=True, timeout=420,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            if res.returncode != 0:
                raise RuntimeError(f"winget hatası ({res.returncode})")
            _set_state(tool_id, "done", "FFmpeg kuruldu ✓", 100)
        else:
            raise RuntimeError(f"Otomatik kurulamayan araç: {tool_id}")
    except Exception as e:
        _set_state(tool_id, "failed", str(e), 0)


def start_tool_install(tool_id: str) -> dict[str, Any]:
    with _install_lock:
        if _install_state.get(tool_id, {}).get("status") == "running":
            return {"started": False, "message": "Zaten kuruluyor..."}
    _set_state(tool_id, "running", "Başlatılıyor...", 5)
    threading.Thread(target=_install_worker, args=(tool_id,), daemon=True).start()
    return {"started": True, "tool_id": tool_id}


def start_install_all_missing() -> dict[str, Any]:
    status = get_toolchain_status()
    started: list[str] = []
    # Install in smart order: HLAE, Source2Viewer, Blender, SourceIO (so SourceIO copies into Blender addons!)
    order = ["ffmpeg", "hlae", "source2viewer", "blender", "sourceio"]
    missing = {t["id"] for t in status["tools"] if not t["installed"] and t["installable"]}
    seq = [tid for tid in order if tid in missing]
    if not seq:
        return {"started": [], "message": "Kurulabilecek eksik araç yok!"}

    def batch_worker() -> None:
        for tid in seq:
            _set_state(tid, "running", "Sıradan başlatılıyor...", 5)
            _install_worker(tid)

    for tid in seq:
        _set_state(tid, "running", "Toplu kurulum sırasında...", 2)
    threading.Thread(target=batch_worker, daemon=True).start()
    started = seq
    return {"started": started}


def launch_tool(tool_id: str) -> dict[str, Any]:
    s = load_settings()
    if tool_id == "blender":
        exe = _find_blender_exe()
        if not exe:
            raise FileNotFoundError("Blender kurulu değil.")
        subprocess.Popen([exe])
        return {"launched": "Blender"}
    if tool_id == "source2viewer":
        exe = _find_s2v_exe()
        if not exe:
            raise FileNotFoundError("Source2Viewer kurulu değil.")
        subprocess.Popen([exe])
        return {"launched": "Source2Viewer"}
    if tool_id == "hlae":
        exe = s.get("hlae_exe", "")
        if not exe or not Path(exe).is_file():
            raise FileNotFoundError("HLAE kurulu değil.")
        subprocess.Popen([exe], cwd=str(Path(exe).parent))
        return {"launched": "HLAE"}
    if tool_id == "s2fm":
        cs2_exe = s.get("cs2_exe", "")
        ok, _ = _find_s2fm_status(cs2_exe)
        if ok and cs2_exe and Path(cs2_exe).is_file():
            subprocess.Popen([cs2_exe, "-tools", "-insecure", "-steam"], cwd=str(Path(cs2_exe).parent))
            return {"launched": "CS2 Workshop Tools (S2FM)"}
        os.startfile("steam://nav/games/details/730")  # type: ignore[attr-defined]
        return {"launched": "Steam CS2 (Workshop Tools / S2FM)"}
    raise ValueError(f"Bilinmeyen araç: {tool_id}")
