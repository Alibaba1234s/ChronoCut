"""Blender pipeline:
1) Film look for finished clips: fast FFmpeg filters, or the real AgX + Fog Glow in Blender's compositor
2) .dem -> Blender scene: clay map, all players, the real camera and tracers (.blend + Eevee preview)
"""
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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from demoparser2 import DemoParser

from . import jobproc
from .blender_scripts import AGX_COMPOSITOR, MAP_CLAY, SCENE_3D
from .config import BASE_DIR, CACHE_DIR, find_output_file, get_output_dir, load_settings
from .demo_parser import CS2_TICKRATE, resolve_demo_path
from .jobproc import JobCancelled
from .killfeed_gen import render_killfeed_strip
from .renderer import _append_log, _fail_job, _jobs, _jobs_lock, _save_jobs, _select_encoder, _update_job

SOURCE_TO_METERS = 0.0254
EYE_STANDING, EYE_CROUCHED = 64.0, 46.0  # eye height in Source units
# AgX darkens and mutes normal video (it is made for scene light), so exposure compensates
AGX_LOOK = {"exposure": 0.3, "saturation": 1.0, "threshold": 0.8, "look": "AgX - Medium High Contrast"}


def find_blender_exe() -> str:
    on_path = shutil.which("blender")
    if on_path:
        return on_path
    root = Path(r"C:\Program Files\Blender Foundation")
    if root.is_dir():
        hit = next(root.rglob("blender.exe"), None)
        if hit:
            return str(hit)
    local = BASE_DIR / "tools" / "Blender"
    if local.is_dir():
        hit = next(local.rglob("blender.exe"), None)
        if hit:
            return str(hit)
    return ""


def _source_angles_to_blender_euler(pitch_deg: float, yaw_deg: float) -> list[float]:
    """Convert Source 2 (pitch, yaw) degrees to Blender camera XYZ Euler radians (camera looks along -Z)."""
    # In Blender: camera default looks down -Z with +Y up.
    # Rotate +90° around X so it looks along +Y (horizontal), then tilt pitch (-pitch) and rotate yaw (yaw - 90°).
    rx = math.radians(90.0 - float(pitch_deg))
    ry = 0.0
    rz = math.radians(float(yaw_deg) - 90.0)
    return [round(rx, 5), round(ry, 5), round(rz, 5)]


def _num(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


def extract_camera_trajectory(
    demo_path: Path,
    player_steamid: str,
    player_name: str,
    start_tick: int,
    end_tick: int,
    kills: list[dict[str, Any]],
) -> dict[str, Any]:
    """Real 64-tick data for the 3D scene: the player's camera plus every other living player."""
    start, end = max(0, int(start_tick)), max(int(start_tick) + 2, int(end_tick))
    df = DemoParser(str(demo_path)).parse_ticks(
        ["X", "Y", "Z", "pitch", "yaw", "is_alive", "duck_amount", "team_num"], ticks=list(range(start, end + 1)),
    )
    rows = df.to_dict(orient="records") if hasattr(df, "to_dict") else []

    sid = str(player_steamid).strip()
    name_low = player_name.strip().lower()
    tracks: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        x, y, z, yaw = (_num(r.get(k)) for k in ("X", "Y", "Z", "yaw"))
        if None in (x, y, z, yaw) or r.get("is_alive") is False:
            continue
        key = str(r.get("steamid") or r.get("name") or "").strip()
        tracks.setdefault(key, []).append({
            "tick": int(r["tick"]),
            "frame": int(r["tick"]) - start + 1,
            "x": x * SOURCE_TO_METERS, "y": y * SOURCE_TO_METERS, "z": z * SOURCE_TO_METERS,
            "pitch": _num(r.get("pitch")) or 0.0, "yaw": yaw,
            "duck": max(0.0, min(1.0, _num(r.get("duck_amount")) or 0.0)),
            "team": "T" if _num(r.get("team_num")) == 2 else "CT",
            "name": str(r.get("name") or ""),
        })
    for track in tracks.values():
        track.sort(key=lambda k: k["tick"])
        # Turning past 180 degrees must stay one small step, or motion blur smears a full spin
        for prev, cur in zip(track, track[1:]):
            while cur["yaw"] - prev["yaw"] > 180.0:
                cur["yaw"] -= 360.0
            while cur["yaw"] - prev["yaw"] < -180.0:
                cur["yaw"] += 360.0

    pov = sid if sid in tracks else next((k for k, t in tracks.items() if name_low and t[0]["name"].strip().lower() == name_low), "")

    def eye(k: dict[str, Any]) -> float:
        return k["z"] + (EYE_STANDING - (EYE_STANDING - EYE_CROUCHED) * k["duck"]) * SOURCE_TO_METERS

    frames = [
        {
            "frame": k["frame"],
            "loc": [round(k["x"], 4), round(k["y"], 4), round(eye(k), 4)],
            "feet": round(k["z"], 4),
            "rot": _source_angles_to_blender_euler(k["pitch"], k["yaw"]),
        }
        for k in tracks.get(pov, [])
    ]

    in_clip = [k for k in kills if start <= int(k["tick"]) <= end]
    died = {str(k.get("victim_steamid", "")).strip() for k in in_clip}
    players = [
        {
            "name": track[0]["name"],
            "team": track[0]["team"],
            "dies": key in died,
            "keys": [
                {"frame": k["frame"], "x": round(k["x"], 4), "y": round(k["y"], 4), "z": round(k["z"], 4),
                 "yaw": round(math.radians(k["yaw"]), 4), "duck": round(k["duck"], 3)}
                for k in track
            ],
        }
        for key, track in tracks.items() if key != pov
    ]

    def at(key: str, tick: int) -> dict[str, Any] | None:
        """State at that tick, or the last one before it (a victim is no longer alive on the kill tick)."""
        past = [k for k in tracks.get(key, []) if k["tick"] <= tick]
        return past[-1] if past else None

    kills_3d = []
    for k in in_clip:
        shooter, victim = at(pov, int(k["tick"])), at(str(k.get("victim_steamid", "")).strip(), int(k["tick"]))
        if shooter and victim:
            height = eye(victim) + (0.05 if k.get("headshot") else -0.35)
            kills_3d.append({
                "frame": int(k["tick"]) - start + 1,
                "attacker_loc": [round(shooter["x"], 4), round(shooter["y"], 4), round(eye(shooter), 4)],
                "victim_loc": [round(victim["x"], 4), round(victim["y"], 4), round(height, 4)],
            })
    return {"frames": frames, "players": players, "kills_3d": kills_3d}


def _run_blender(job_id: str, blender_exe: str, work_dir: Path, name: str, script: str, cfg: dict[str, Any],
                 timeout: float, on_line: Callable[[str], None] | None = None) -> subprocess.CompletedProcess:
    py = work_dir / f"{name}.py"
    data = work_dir / f"{name}.json"
    py.write_text(script, encoding="utf-8")
    data.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    return jobproc.run(
        job_id, [blender_exe, "--background", "--factory-startup", "--python-exit-code", "3", "--python", str(py), "--", str(data)],
        timeout=timeout, on_line=on_line,
    )


def prepare_map_clay(job_id: str, blender_exe: str, demo_path: Path, work_dir: Path) -> tuple[Path | None, str]:
    """Clay model of the demo's map from the user's own CS2 files, made once per map version.

    Runs in its own Blender process: if SourceIO, CS2 or the map is missing or changed,
    the 3D scene is still built, just without the map. Returns (blend, reason if missing).
    """
    try:
        map_name = str(DemoParser(str(demo_path)).parse_header().get("map_name") or "")
    except Exception:
        map_name = ""
    if not re.fullmatch(r"[A-Za-z0-9_]+", map_name):
        return None, "haritanın adı okunamadı"
    cs2_exe = str(load_settings().get("cs2_exe") or "")
    if not cs2_exe or not Path(cs2_exe).is_file():
        return None, "CS2 kurulu değil"
    vpk = Path(cs2_exe).resolve().parents[2] / "csgo" / "maps" / f"{map_name}.vpk"
    if not vpk.is_file():
        return None, f"{map_name} haritası CS2 klasöründe yok"
    init_py = next((p for p in (BASE_DIR / "tools" / "SourceIO").glob("**/SourceIO/__init__.py")), None)
    if not init_py:
        return None, "SourceIO kurulu değil (Araçlar & Kurulum sekmesinden kurabilirsin)"

    st = vpk.stat()
    cache = CACHE_DIR / "maps"
    cache.mkdir(parents=True, exist_ok=True)
    blend = cache / f"{map_name}_{st.st_size:x}_{int(st.st_mtime):x}_clay.blend"
    if blend.is_file():
        return blend, ""
    fresh = work_dir / "map_clay.blend"
    try:
        res = _run_blender(job_id, blender_exe, work_dir, "map_clay", MAP_CLAY, {
            "vpk": str(vpk), "map": map_name, "sourceio_parent": str(init_py.parent.parent),
            "scale": SOURCE_TO_METERS, "out": str(fresh),
        }, timeout=180)
    except JobCancelled:
        raise
    except Exception as e:
        return None, str(e)
    if res.returncode != 0 or not fresh.is_file():
        errors = re.findall(r"^\w*(?:Error|Exception|Exit)\b.*$", res.stderr + "\n" + res.stdout, re.MULTILINE)
        return None, f"SourceIO haritayı okuyamadı ({errors[0][:140] if errors else 'bilinmeyen hata'})"
    for old in cache.glob(f"{map_name}_*_clay.blend"):
        old.unlink(missing_ok=True)
    shutil.move(str(fresh), blend)
    return blend, ""


def start_blender_3d_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Export one CS2 clip as a Blender scene: map (clay), all players, the real camera and tracers."""
    blender_exe = find_blender_exe()
    if not blender_exe:
        raise FileNotFoundError("Blender bulunamadı. Araçlar & Kurulum sekmesinden kurun.")

    demo_path = resolve_demo_path(str(payload.get("demo_id", "")))
    player_name = str(payload.get("player_name", "Player"))
    player_steamid = str(payload.get("player_steamid", ""))
    clip = payload.get("clip")
    if not clip:
        raise ValueError("Lütfen 3D aktarım için en az 1 klip seçin.")
    render_preview = bool(payload.get("render_preview", True))
    include_map = bool(payload.get("include_map", True))
    shutter = float(payload.get("shutter", 1.0))  # 1.0 = 360°
    aspect = str(payload.get("aspect", "16:9"))
    w_res, h_res = {"4:3": (1440, 1080), "9:16": (1080, 1920), "21:9": (1680, 720)}.get(aspect, (1280, 720))

    job_id = uuid.uuid4().hex[:10]
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{player_name}_BLENDER3D_R{clip.get('round', 0)}").strip("_")[:48]
    out_dir = get_output_dir()
    blend_path = out_dir / f"{safe_slug}_{job_id}.blend"
    mp4_path = out_dir / f"{safe_slug}_{job_id}.mp4"
    main_out = mp4_path if render_preview else blend_path

    job_record = {
        "id": job_id,
        "mode": "blender_3d",
        "player_name": player_name,
        "clip_title": f"Blender 3D Sahne · {clip.get('title', 'Clip')}",
        "badge": "BLENDER 3D",
        "virtual_fps": 64,
        "output_fps": 64,
        "shutter_angle": int(round(shutter * 360)),
        "aspect": aspect,
        "color_grade": "AgX",
        "status": "queued",
        "progress": 0,
        "stage": "Demo verisi çıkarılıyor...",
        "output_filename": main_out.name,
        "output_url": f"/api/renders/{'file' if render_preview else 'download'}/{main_out.name}",
        "download_url": f"/api/renders/download/{main_out.name}",
        "blend_path": str(blend_path),
        "created_at": time.time(),
        "updated_at": time.time(),
        "logs": [],
        "error": None,
    }
    with _jobs_lock:
        _jobs[job_id] = job_record
        _save_jobs()

    def worker() -> None:
        work_dir = CACHE_DIR / f"b3d_{job_id}"
        work_dir.mkdir(parents=True, exist_ok=True)
        try:
            _update_job(job_id, status="running", progress=8, stage="Oyuncuların 64-tick hareketleri çıkarılıyor...")
            st_tick, en_tick = int(clip["start_tick"]), int(clip["end_tick"])
            kills = clip.get("kills") or []
            traj = extract_camera_trajectory(demo_path, player_steamid, player_name, st_tick, en_tick, kills)
            if len(traj["frames"]) < 5:
                raise RuntimeError("Seçilen klip aralığında yeterli kamera koordinatı bulunamadı.")
            _append_log(job_id, f"[Demo] {len(traj['frames'])} kamera karesi, {len(traj['players'])} oyuncu, {len(traj['kills_3d'])} kill")

            map_blend, reason = None, "harita kapalı"
            if include_map:
                _update_job(job_id, progress=14, stage="Harita geometrisi hazırlanıyor (haritanın ilk seferinde yaklaşık yarım dakika)...")
                map_blend, reason = prepare_map_clay(job_id, blender_exe, demo_path, work_dir)
            scene_kind = "Kil Harita + Oyuncu Figürleri" if map_blend else "Soyut Sahne + Oyuncu Figürleri"
            _append_log(job_id, f"[Sahne] {scene_kind}" + (f" (harita eklenemedi: {reason})" if reason and include_map else ""))
            _update_job(job_id, badge="HARİTA + OYUNCULAR" if map_blend else "SOYUT SAHNE", clip_title=f"Blender 3D · {scene_kind}")

            kf_stages: list[dict[str, Any]] = []
            accum: list[dict[str, Any]] = []
            for i, k in enumerate(sorted(kills, key=lambda x: int(x["tick"])), start=1):
                accum.append(k)
                kf_png = work_dir / f"kf_{i}.png"
                render_killfeed_strip(kf_png, accum, video_w=w_res, video_h=h_res, highlight_player=player_name)
                kf_stages.append({"path": str(kf_png), "start_sec": max(0.0, (int(k["tick"]) - st_tick) / CS2_TICKRATE)})

            total = max(f["frame"] for f in traj["frames"])
            _update_job(job_id, progress=24, stage="Blender sahnesi (.blend) kuruluyor...")

            def on_line(line: str) -> None:
                if line.startswith("CC_FRAME "):
                    n = int(line.split()[1])
                    _update_job(job_id, progress=min(90, 28 + int(n / total * 62)), stage=f"Blender kareleri üretiyor... {n}/{total}")

            frames_dir = work_dir / "frames"
            res = _run_blender(job_id, blender_exe, work_dir, "scene", SCENE_3D, {
                "frames": traj["frames"], "players": traj["players"], "kills": traj["kills_3d"],
                "map_blend": str(map_blend) if map_blend else "", "width": w_res, "height": h_res, "shutter": shutter,
                "blend": str(blend_path), "render": render_preview, "frames_dir": str(frames_dir).replace("\\", "/"),
            }, timeout=4 * 3600, on_line=on_line)
            if res.returncode != 0 or not blend_path.is_file():
                raise RuntimeError(f"Blender sahneyi oluşturamadı: {(res.stderr or res.stdout)[-400:]}")

            if render_preview:
                _update_job(job_id, progress=92, stage="Kareler ve killfeed birleştiriliyor...")
                ffmpeg_bin = shutil.which("ffmpeg")
                if not ffmpeg_bin:
                    raise RuntimeError("FFmpeg bulunamadı.")
                inputs = ["-framerate", "64", "-i", str(frames_dir / "f_%04d.png")]
                fc, last_v = _killfeed_overlay("[0:v]", 1, kf_stages, inputs)
                cmd = [ffmpeg_bin, "-y", "-v", "error", *inputs]
                if fc:
                    cmd += ["-filter_complex", fc, "-map", last_v]
                cmd += [*_select_encoder("auto"), "-movflags", "+faststart", str(mp4_path)]
                jobproc.run(job_id, cmd, check=True)

            size_mb = round(main_out.stat().st_size / (1024 * 1024), 2)
            _append_log(job_id, f"[Tamamlandı] {main_out.name} ({size_mb} MB)" + (f" + {blend_path.name}" if render_preview else ""))
            _update_job(job_id, status="done", progress=100, stage=f"Tamamlandı · {scene_kind} ({size_mb} MB)", size_mb=size_mb, output_path=str(main_out))
        except Exception as e:
            _fail_job(job_id, e, mp4_path)
            if jobproc.is_cancelled(job_id):
                blend_path.unlink(missing_ok=True)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
            jobproc.finish(job_id)

    threading.Thread(target=worker, daemon=True).start()
    return dict(job_record)


def _killfeed_overlay(last_v: str, first_input: int, stages: list[dict[str, Any]], inputs: list[str]) -> tuple[str, str]:
    """Overlay chain that swaps the killfeed picture at every kill. Appends the pictures to `inputs`."""
    parts: list[str] = []
    for i, st in enumerate(stages):
        inputs += ["-i", st["path"]]
        end = stages[i + 1]["start_sec"] if i + 1 < len(stages) else 1e6
        out_v = f"[kf{i}]"
        parts.append(f"{last_v}[{first_input + i}:v]overlay=0:0:enable='gte(t,{st['start_sec']:.3f})*lt(t,{end:.3f})'{out_v}")
        last_v = out_v
    return ";".join(parts), last_v


def _agx_through_blender(job_id: str, blender_exe: str, ffmpeg_bin: str, src: Path, bloom: float, work_dir: Path) -> Path:
    """Every frame goes through Blender's compositor: Fog Glow, then the AgX view transform."""
    from .montage_fx import probe_fps

    fps = probe_fps(src)
    # Blender counts frames, so give it a constant frame rate that it can seek exactly
    even = work_dir / "even.mp4"
    whole = max(1, round(fps))
    ntsc = abs(fps - whole / 1.001) < 0.01
    rate = f"{whole}000/1001" if ntsc else str(whole)
    jobproc.run(job_id, [ffmpeg_bin, "-y", "-v", "error", "-i", str(src), "-an", "-vf", f"fps={rate}",
                         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "8", "-g", "12", "-bf", "0", "-pix_fmt", "yuv420p", str(even)], check=True)
    pr = jobproc.run(job_id, [shutil.which("ffprobe") or "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
                              "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(even)], check=True)
    total = int(re.sub(r"\D", "", pr.stdout) or 0)
    if total < 1:
        raise RuntimeError("Videonun kareleri sayılamadı.")

    # Two Blender processes share the clip; each writes its own part
    parts_n = 2 if total >= 240 else 1
    size = math.ceil(total / parts_n)
    spans = [(i * size + 1, min(total, (i + 1) * size)) for i in range(parts_n)]
    done = [0] * parts_n

    def render(i: int) -> Path:
        out = work_dir / f"agx_{i}.mp4"

        def on_line(line: str) -> None:
            if line.startswith("CC_FRAME "):
                done[i] = int(line.split()[1])
                n = sum(done)
                _update_job(job_id, progress=min(86, 14 + int(n / total * 72)), stage=f"Blender AgX işliyor... {n}/{total} kare")

        res = _run_blender(job_id, blender_exe, work_dir, f"agx_{i}", AGX_COMPOSITOR, {
            "src": str(even), "out": str(out), "fps": whole, "fps_base": 1.001 if ntsc else 1.0,
            "first": spans[i][0], "last": spans[i][1], "bloom": bloom, **AGX_LOOK,
        }, timeout=6 * 3600, on_line=on_line)
        if res.returncode != 0 or not out.is_file():
            raise RuntimeError(f"Blender compositor hatası: {(res.stderr or res.stdout)[-400:]}")
        return out

    with ThreadPoolExecutor(max_workers=parts_n) as pool:
        files = list(pool.map(render, range(parts_n)))
    if parts_n == 1:
        return files[0]
    listing = work_dir / "agx.txt"
    listing.write_text("\n".join(f"file '{f.name}'" for f in files), encoding="utf-8")
    joined = work_dir / "agx.mp4"
    jobproc.run(job_id, [ffmpeg_bin, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined)], check=True)
    return joined


def start_blender_finalize_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Film look + bloom + killfeed for a finished clip.

    engine "ffmpeg" (default): fast FFmpeg filters, Blender is not needed.
    engine "blender": the real AgX view transform and Fog Glow, computed by Blender's compositor.
    """
    use_blender = str(payload.get("engine", "ffmpeg")) == "blender"
    blender_exe = find_blender_exe() if use_blender else ""
    if use_blender and not blender_exe:
        raise FileNotFoundError("Gerçek AgX için Blender gerekli. Araçlar & Kurulum sekmesinden kur ya da Hızlı seçeneğini kullan.")

    source_filename = str(payload.get("source_filename", "")).strip()
    src_path = find_output_file(source_filename)
    if not src_path:
        raise FileNotFoundError("İşlenecek MP4 klibi bulunamadı. Önce Kuyruk & Çıktı'da gerçek bir klip seçin.")

    from .montage_fx import _probe_video_info, probe_fps

    player_name = str(payload.get("player_name", "Player"))
    kills = payload.get("kills") or []
    clip_start_tick = int(payload.get("clip_start_tick", 0))
    bloom_mix = max(0.05, min(0.65, float(payload.get("bloom_mix", 0.35))))
    add_killfeed = bool(payload.get("add_killfeed", True))
    source_fps = round(probe_fps(src_path))

    job_id = uuid.uuid4().hex[:10]
    out_filename = f"{'BLENDER_AgX' if use_blender else 'FILM'}_{Path(source_filename).stem[:28]}_{job_id}.mp4"
    out_path = get_output_dir() / out_filename
    label = "Blender AgX + Fog Glow" if use_blender else "Film Görünümü + Bloom"

    job_record = {
        "id": job_id,
        "mode": "blender_finalize",
        "player_name": player_name,
        "clip_title": f"{label} · {src_path.name[:24]}",
        "badge": "AgX FİLM" if use_blender else "FİLM",
        "virtual_fps": source_fps,
        "output_fps": source_fps,
        "shutter_angle": int(payload.get("shutter_angle", 360)),
        "aspect": "Orijinal",
        "color_grade": "Blender AgX" if use_blender else "Film (FFmpeg)",
        "status": "queued",
        "progress": 0,
        "stage": f"{label} hazırlanıyor...",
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
        work_dir = CACHE_DIR / f"bfin_{job_id}"
        work_dir.mkdir(parents=True, exist_ok=True)
        try:
            _update_job(job_id, status="running", progress=8, stage="Video okunuyor & killfeed hazırlanıyor...")
            duration, w, h, _ = _probe_video_info(src_path)
            ffmpeg_bin = shutil.which("ffmpeg")
            if not ffmpeg_bin:
                raise RuntimeError("FFmpeg bulunamadı.")

            kf_stages: list[dict[str, Any]] = []
            if add_killfeed and kills:
                accum: list[dict[str, Any]] = []
                for i, k in enumerate(sorted(kills, key=lambda x: int(x.get("tick", 0))), start=1):
                    accum.append(k)
                    kf_png = work_dir / f"kf_{i}.png"
                    render_killfeed_strip(kf_png, accum, video_w=w, video_h=h, highlight_player=player_name)
                    rel_sec = max(0.2, (int(k.get("tick", clip_start_tick)) - clip_start_tick) / CS2_TICKRATE) if clip_start_tick else i * 1.4
                    kf_stages.append({"path": str(kf_png), "start_sec": rel_sec})

            # The clip already has its motion blur, so neither engine adds it a second time.
            if use_blender:
                _update_job(job_id, progress=12, stage="Blender açılıyor (gerçek AgX + Fog Glow)...")
                picture = _agx_through_blender(job_id, blender_exe, ffmpeg_bin, src_path, bloom_mix, work_dir)
                _append_log(job_id, "[Blender] Tüm kareler compositor'dan geçti: Fog Glow + AgX")
                inputs = ["-i", str(picture), "-i", str(src_path)]
                look, first_png, audio = "[0:v]null[vfin]", 2, "1:a?"
            else:
                inputs = ["-i", str(src_path)]
                look = (
                    "[0:v]eq=contrast=1.14:saturation=1.20:gamma=1.04:brightness=-0.01,"
                    "colorbalance=rs=-0.03:gs=-0.01:bs=0.05:rh=0.06:gh=0.02:bh=-0.02,"
                    "rgbashift=rh=1:bh=-1:edge=smear,split=2[sharp][glow_src];"
                    "[glow_src]curves=m='0/0 0.55/0 1/1',gblur=sigma=24[glow];"
                    f"[sharp][glow]blend=all_mode=screen:all_opacity={bloom_mix:.2f},"
                    "unsharp=5:5:0.55:5:5:0.0,vignette=angle=PI/5[vfin]"
                )
                first_png, audio = 1, "0:a?"

            _update_job(job_id, progress=88 if use_blender else 30, stage="Görüntü, killfeed ve orijinal ses birleştiriliyor...")
            overlay, last_v = _killfeed_overlay("[vfin]", first_png, kf_stages, inputs)
            jobproc.run(job_id, [
                ffmpeg_bin, "-y", "-v", "error", *inputs,
                "-filter_complex", ";".join(x for x in (look, overlay) if x),
                "-map", last_v, "-map", audio, *_select_encoder(str(payload.get("encoder", "auto"))),
                "-c:a", "copy", "-t", f"{duration:.3f}", "-movflags", "+faststart", str(out_path),
            ], check=True)

            size_mb = round(out_path.stat().st_size / (1024 * 1024), 2)
            _append_log(job_id, f"[Tamamlandı] {out_filename} ({size_mb} MB, Killfeed={len(kf_stages)})")
            _update_job(job_id, status="done", progress=100, stage=f"Tamamlandı ({size_mb} MB)", size_mb=size_mb, output_path=str(out_path))
        except Exception as e:
            _fail_job(job_id, e, out_path)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
            jobproc.finish(job_id)

    threading.Thread(target=worker, daemon=True).start()
    return dict(job_record)


def open_blend_in_blender(blend_filename: str) -> dict[str, Any]:
    blender_exe = find_blender_exe()
    if not blender_exe:
        raise FileNotFoundError("Blender kurulu değil.")
    target = find_output_file(blend_filename)
    if not target or target.suffix.lower() != ".blend":
        raise FileNotFoundError(f"Dosya bulunamadı: {blend_filename}")
    subprocess.Popen([blender_exe, str(target)])
    return {"opened": target.name}
