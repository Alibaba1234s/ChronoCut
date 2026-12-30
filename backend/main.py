"""FastAPI backend for ChronoCut — CS2 600–900 FPS Player Clip Studio."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import (
    BASE_DIR,
    BUILTIN_MUSIC_DIR,
    CUSTOM_MUSIC_DIR,
    RENDERS_DIR,
    UPLOADS_DIR,
    get_system_status,
    load_settings,
    save_settings,
)
from .demo_parser import (
    PARSED_CACHE_DIR,
    list_available_demos,
    parse_demo,
    resolve_demo_path,
)
from .music_engine import ensure_builtin_tracks, list_music_tracks
from .renderer import (
    cancel_job,
    create_hlae_bundle,
    get_job,
    install_hlae_official,
    list_jobs,
    list_rendered_files,
    start_hlae_auto_render_job,
    start_montage_upgrade_job,
    start_video_render_job,
)
from .toolchain import (
    get_toolchain_status,
    launch_tool,
    start_install_all_missing,
    start_tool_install,
)
from .blender_pipeline import (
    open_blend_in_blender,
    start_blender_3d_job,
    start_blender_finalize_job,
)
from .s2fm_helper import (
    generate_s2fm_shot_sheet,
    launch_s2fm,
)

app = FastAPI(title="ChronoCut API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = BASE_DIR / "frontend"


def _safe_filename(name: str) -> str:
    cleaned = Path(name).name
    cleaned = re.sub(r"[^a-zA-Z0-9._\- ]+", "_", cleaned).strip()
    return cleaned or f"file_{uuid.uuid4().hex[:8]}"


@app.on_event("startup")
def _on_startup() -> None:
    # Ensure built-in edit music library exists right away
    ensure_builtin_tracks()


# ---------------- System & Settings ----------------
@app.get("/api/status")
def api_status() -> dict[str, Any]:
    return get_system_status()


class SettingsUpdate(BaseModel):
    cs2_exe: str | None = None
    replays_dir: str | None = None
    hlae_exe: str | None = None
    output_dir: str | None = None
    default_virtual_fps: int | None = None
    default_output_fps: int | None = None
    default_shutter_angle: int | None = None
    default_encoder: str | None = None
    default_pre_roll: float | None = None
    default_post_roll: float | None = None


@app.post("/api/settings")
def api_save_settings(body: SettingsUpdate) -> dict[str, Any]:
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    save_settings(updates)
    return get_system_status()


@app.post("/api/cache/clear")
def api_clear_cache() -> dict[str, Any]:
    removed = 0
    for f in PARSED_CACHE_DIR.glob("*.json"):
        try:
            f.unlink()
            removed += 1
        except Exception:
            pass
    return {"cleared": removed}


@app.post("/api/open-folder")
def api_open_folder(payload: dict[str, Any]) -> dict[str, Any]:
    target = str(payload.get("target", "renders"))
    folder_map = {
        "renders": RENDERS_DIR,
        "custom_music": CUSTOM_MUSIC_DIR,
        "uploads": UPLOADS_DIR,
        "replays": Path(load_settings().get("replays_dir") or RENDERS_DIR),
    }
    folder = folder_map.get(target, RENDERS_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            os.startfile(str(folder))  # type: ignore[attr-defined]
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))
    return {"opened": str(folder)}


# ---------------- Demos ----------------
@app.get("/api/demos")
def api_list_demos() -> dict[str, Any]:
    return {"demos": list_available_demos(), "replays_dir": load_settings().get("replays_dir", "")}


@app.post("/api/demos/upload")
async def api_upload_demo(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".dem"):
        raise HTTPException(status_code=400, detail="Lütfen geçerli bir CS2 .dem dosyası seçin.")
    safe_name = _safe_filename(file.filename)
    dest = UPLOADS_DIR / safe_name
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)
    return {"filename": safe_name, "path": str(dest), "size_mb": round(dest.stat().st_size / (1024 * 1024), 1)}


@app.post("/api/demos/add-path")
def api_add_demo_path(payload: dict[str, Any]) -> dict[str, Any]:
    raw_path = str(payload.get("path", "")).strip().strip('"')
    if not raw_path:
        raise HTTPException(status_code=400, detail="Lütfen geçerli bir dosya veya klasör yolu girin.")
    p = Path(raw_path)
    if not p.exists():
        raise HTTPException(status_code=404, detail=f"Yol bulunamadı: {raw_path}")
    copied: list[str] = []
    if p.is_file():
        if p.suffix.lower() != ".dem":
            raise HTTPException(status_code=400, detail="Seçilen dosya .dem uzantılı olmalıdır.")
        dest = UPLOADS_DIR / _safe_filename(p.name)
        shutil.copy2(p, dest)
        copied.append(dest.name)
    elif p.is_dir():
        for dem in sorted(p.glob("*.dem")):
            dest = UPLOADS_DIR / _safe_filename(dem.name)
            shutil.copy2(dem, dest)
            copied.append(dest.name)
        if not copied:
            raise HTTPException(status_code=404, detail="Bu klasörde .dem dosyası bulunamadı.")
    return {"added": copied, "count": len(copied)}


@app.post("/api/hlae/install")
def api_install_hlae() -> dict[str, Any]:
    try:
        info = install_hlae_official()
        return {"ok": True, **info, "status": get_system_status()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"HLAE indirilemedi: {e}")


@app.post("/api/render/hlae-auto")
def api_hlae_auto(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        job = start_hlae_auto_render_job(payload)
        return {"job": job}
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Otomatik HLAE başlatılamadı: {e}")


@app.post("/api/render/montage-fx")
def api_montage_fx(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        job = start_montage_upgrade_job(payload)
        return {"job": job}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------- All-in-One Toolchain Installer ----------------
@app.get("/api/toolchain")
def api_toolchain_status() -> dict[str, Any]:
    return get_toolchain_status()


@app.post("/api/toolchain/install/{tool_id}")
def api_toolchain_install(tool_id: str) -> dict[str, Any]:
    if tool_id == "all":
        return start_install_all_missing()
    return start_tool_install(tool_id)


@app.post("/api/toolchain/launch/{tool_id}")
def api_toolchain_launch(tool_id: str) -> dict[str, Any]:
    try:
        return launch_tool(tool_id)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------- Blender 5.3 & S2FM Pipelines ----------------
@app.post("/api/blender/3d-export")
def api_blender_3d_export(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        job = start_blender_3d_job(payload)
        return {"job": job}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/blender/finalize")
def api_blender_finalize(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        job = start_blender_finalize_job(payload)
        return {"job": job}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/blender/open/{filename}")
def api_blender_open(filename: str) -> dict[str, Any]:
    try:
        return open_blend_in_blender(filename)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/s2fm/shotsheet")
def api_s2fm_shotsheet(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return generate_s2fm_shot_sheet(
            demo_name=str(payload.get("demo_name", "demo.dem")),
            map_name=str(payload.get("map_name", "de_inferno")),
            player_name=str(payload.get("player_name", "Player")),
            clips=payload.get("clips") or [],
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/s2fm/launch")
def api_s2fm_launch() -> dict[str, Any]:
    try:
        return launch_s2fm()
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


class ParseDemoRequest(BaseModel):
    demo_id: str
    force: bool = False


@app.post("/api/demos/parse")
def api_parse_demo(body: ParseDemoRequest) -> dict[str, Any]:
    try:
        demo_path = resolve_demo_path(body.demo_id)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    try:
        return parse_demo(demo_path, force=body.force)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Demo okunamadı: {e}")


# ---------------- Music ----------------
@app.get("/api/music")
def api_list_music() -> dict[str, Any]:
    return list_music_tracks()


@app.post("/api/music/upload")
async def api_upload_music(file: UploadFile = File(...)) -> dict[str, Any]:
    allowed = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"}
    ext = Path(file.filename or "").suffix.lower()
    if ext not in allowed:
        raise HTTPException(status_code=400, detail="Desteklenen formatlar: MP3, WAV, FLAC, OGG, M4A, AAC")
    safe_name = _safe_filename(file.filename or f"track{ext}")
    dest = CUSTOM_MUSIC_DIR / safe_name
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)
    data = list_music_tracks()
    return {"uploaded": safe_name, "tracks": data["tracks"]}


@app.delete("/api/music/custom/{filename}")
def api_delete_custom_music(filename: str) -> dict[str, Any]:
    safe = Path(filename).name
    target = CUSTOM_MUSIC_DIR / safe
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Dosya bulunamadı.")
    target.unlink()
    return {"deleted": safe}


@app.get("/api/music/file/{source}/{filename}")
def api_serve_music(source: str, filename: str) -> FileResponse:
    base = BUILTIN_MUSIC_DIR if source == "builtin" else CUSTOM_MUSIC_DIR
    target = (base / Path(filename).name).resolve()
    if not str(target).startswith(str(base.resolve())) or not target.is_file():
        raise HTTPException(status_code=404, detail="Müzik dosyası bulunamadı.")
    return FileResponse(target)


# ---------------- Video Clips Upload (for direct 600–900fps Motion Blur) ----------------
@app.post("/api/video/upload")
async def api_upload_video(file: UploadFile = File(...)) -> dict[str, Any]:
    allowed = {".mp4", ".mkv", ".mov", ".avi", ".webm"}
    ext = Path(file.filename or "").suffix.lower()
    if ext not in allowed:
        raise HTTPException(status_code=400, detail="Desteklenen video formatları: MP4, MKV, MOV, AVI, WEBM")
    safe_name = f"{uuid.uuid4().hex[:6]}_{_safe_filename(file.filename or f'clip{ext}')}"
    dest = UPLOADS_DIR / safe_name
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)
    return {
        "filename": safe_name,
        "path": str(dest.resolve()),
        "size_mb": round(dest.stat().st_size / (1024 * 1024), 2),
        "url": f"/api/video/file/{safe_name}",
    }


@app.get("/api/video/file/{filename}")
def api_serve_uploaded_video(filename: str) -> FileResponse:
    target = (UPLOADS_DIR / Path(filename).name).resolve()
    if not str(target).startswith(str(UPLOADS_DIR.resolve())) or not target.is_file():
        raise HTTPException(status_code=404, detail="Video bulunamadı.")
    return FileResponse(target, media_type="video/mp4")


# ---------------- Render & HLAE Bundle ----------------
@app.post("/api/render/hlae-bundle")
def api_hlae_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    demo_id = str(payload.get("demo_id", ""))
    player_name = str(payload.get("player_name", "Player"))
    clips = payload.get("clips") or []
    options = payload.get("options") or {}
    if not demo_id:
        raise HTTPException(status_code=400, detail="Lütfen önce bir demo seçin.")
    if not clips:
        raise HTTPException(status_code=400, detail="Lütfen en az bir klip / an seçin.")
    try:
        demo_path = resolve_demo_path(demo_id)
        return create_hlae_bundle(demo_path, player_name, clips, options)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"HLAE paketi oluşturulamadı: {e}")


@app.post("/api/render/video")
def api_render_video(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        job = start_video_render_job(payload)
        return {"job": job}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Render başlatılamadı: {e}")


@app.get("/api/jobs")
def api_list_jobs() -> dict[str, Any]:
    return {"jobs": list_jobs(), "files": list_rendered_files()}


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    j = get_job(job_id)
    if not j:
        raise HTTPException(status_code=404, detail="İş bulunamadı.")
    return j


@app.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: str) -> dict[str, Any]:
    cancel_job(job_id)
    return {"cancelled": True, "job_id": job_id}


@app.get("/api/renders/file/{filename}")
def api_serve_render(filename: str) -> FileResponse:
    target = (RENDERS_DIR / Path(filename).name).resolve()
    if not str(target).startswith(str(RENDERS_DIR.resolve())) or not target.is_file():
        raise HTTPException(status_code=404, detail="Dosya bulunamadı.")
    media = "video/mp4" if target.suffix.lower() == ".mp4" else "application/zip"
    return FileResponse(target, media_type=media)


@app.get("/api/renders/download/{filename}")
def api_download_render(filename: str) -> FileResponse:
    target = (RENDERS_DIR / Path(filename).name).resolve()
    if not str(target).startswith(str(RENDERS_DIR.resolve())) or not target.is_file():
        raise HTTPException(status_code=404, detail="Dosya bulunamadı.")
    return FileResponse(target, filename=target.name, media_type="application/octet-stream")


@app.post("/api/renders/save-to-downloads/{filename}")
def api_save_to_downloads(filename: str) -> dict[str, Any]:
    """Copy render straight into the user's Windows Downloads folder and highlight it in Explorer."""
    target = (RENDERS_DIR / Path(filename).name).resolve()
    if not str(target).startswith(str(RENDERS_DIR.resolve())) or not target.is_file():
        raise HTTPException(status_code=404, detail="Dosya bulunamadı.")
    downloads_dir = Path.home() / "Downloads"
    downloads_dir.mkdir(parents=True, exist_ok=True)
    dest = downloads_dir / target.name
    shutil.copy2(target, dest)
    if os.name == "nt":
        try:
            subprocess.Popen(["explorer", "/select,", str(dest)])
        except Exception:
            pass
    return {"saved_to": str(dest), "filename": target.name}


@app.delete("/api/renders/{filename}")
def api_delete_render(filename: str) -> dict[str, Any]:
    target = (RENDERS_DIR / Path(filename).name).resolve()
    if not str(target).startswith(str(RENDERS_DIR.resolve())) or not target.is_file():
        raise HTTPException(status_code=404, detail="Dosya bulunamadı.")
    target.unlink()
    return {"deleted": target.name}


# Static frontend assets
if FRONTEND_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def api_index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")
