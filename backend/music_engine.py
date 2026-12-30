"""Real music library manager (user MP3/WAV/FLAC import + BPM/drop/waveform analysis + NCS catalog)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from .config import BUILTIN_MUSIC_DIR, CACHE_DIR, CUSTOM_MUSIC_DIR

MUSIC_META_FILE = CACHE_DIR / "music_meta.json"

# Curated NCS & popular montage reference catalog (official links only — user downloads/drops real MP3s).
NCS_REFERENCE_CATALOG: list[dict[str, Any]] = [
    {"title": "Electro-Light - Symbolism", "artist": "NCS", "genre": "Glitch Hop", "bpm": 128, "drop_sec": 30.0, "vibe": "Klasik CS Edit", "search_url": "https://ncs.io/symbolism"},
    {"title": "Cartoon, Jéja - On & On (feat. Daniel Levi)", "artist": "NCS", "genre": "Electronic / Vocal", "bpm": 172, "drop_sec": 32.0, "vibe": "Fast Highlight", "search_url": "https://ncs.io/onandon"},
    {"title": "DEAF KEV - Invincible", "artist": "NCS", "genre": "Glitch Hop", "bpm": 120, "drop_sec": 28.0, "vibe": "Clean Fragmovie", "search_url": "https://ncs.io/invincible"},
    {"title": "Elektronomia - Sky High", "artist": "NCS", "genre": "House / EDM", "bpm": 128, "drop_sec": 30.0, "vibe": "Upbeat Ace", "search_url": "https://ncs.io/skyhigh"},
    {"title": "Warriyo - Mortals (feat. Laura Brehm)", "artist": "NCS", "genre": "Trap / Cinematic", "bpm": 98, "drop_sec": 45.0, "vibe": "Epic AWP Clutch", "search_url": "https://ncs.io/mortals"},
    {"title": "Unknown Brain - Superhero", "artist": "NCS", "genre": "Trap / Bass", "bpm": 150, "drop_sec": 29.0, "vibe": "Aggressive Montage", "search_url": "https://ncs.io/superhero"},
    {"title": "Different Heaven & EH!DE - My Heart", "artist": "NCS", "genre": "Drumstep", "bpm": 110, "drop_sec": 26.0, "vibe": "Enerjik Montage", "search_url": "https://ncs.io/myheart"},
    {"title": "Kordhell - Murder In My Mind", "artist": "Phonk", "genre": "Drift Phonk", "bpm": 120, "drop_sec": 16.0, "vibe": "TikTok / Reels Phonk", "search_url": "https://www.youtube.com/results?search_query=Kordhell+Murder+In+My+Mind"},
    {"title": "DVRST - Close Eyes", "artist": "Phonk", "genre": "Phonk", "bpm": 95, "drop_sec": 12.0, "vibe": "Slow-Mo 900 FPS", "search_url": "https://www.youtube.com/results?search_query=DVRST+Close+Eyes"},
    {"title": "Skeler - Tel Aviv", "artist": "Hardwave", "genre": "Hardwave", "bpm": 140, "drop_sec": 24.0, "vibe": "CSChrono Style", "search_url": "https://www.youtube.com/results?search_query=Skeler+Tel+Aviv"},
    {"title": "Hensonn - Sahara", "artist": "Phonk", "genre": "Phonk", "bpm": 118, "drop_sec": 14.0, "vibe": "Deagle / Flick Edit", "search_url": "https://www.youtube.com/results?search_query=Hensonn+Sahara"},
    {"title": "INTERWORLD - METAMORPHOSIS", "artist": "Phonk", "genre": "Drift Phonk", "bpm": 175, "drop_sec": 15.0, "vibe": "Ultra Hızlı ACE", "search_url": "https://www.youtube.com/results?search_query=INTERWORLD+METAMORPHOSIS"},
]


def ensure_builtin_tracks() -> None:
    """No fake toy synthesized tracks — keep music folder clean for real MP3/WAV/FLAC tracks."""
    BUILTIN_MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    CUSTOM_MUSIC_DIR.mkdir(parents=True, exist_ok=True)


def analyze_audio_file(audio_path: Path, bins: int = 200) -> dict[str, Any]:
    """Decode audio via FFmpeg to mono PCM and extract waveform peaks, duration, BPM, and beat/drop timestamps."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin or not audio_path.is_file():
        return {"duration_sec": 30.0, "bpm": 128, "drop_sec": 0.0, "peaks": [0.4] * bins, "beats": []}

    target_sr = 11025
    try:
        res = subprocess.run(
            [
                ffmpeg_bin, "-v", "error", "-i", str(audio_path),
                "-t", "180",
                "-ac", "1", "-ar", str(target_sr), "-f", "s16le", "pipe:1",
            ],
            capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        samples = np.frombuffer(res.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:
        samples = np.zeros(0, dtype=np.float32)

    if samples.size < target_sr:
        return {"duration_sec": 30.0, "bpm": 128, "drop_sec": 0.0, "peaks": [0.3] * bins, "beats": []}

    duration = round(samples.size / target_sr, 2)

    chunk = max(1, samples.size // bins)
    trimmed = samples[: chunk * bins].reshape(bins, chunk)
    rms_bins = np.sqrt(np.mean(trimmed ** 2, axis=1))
    peak_max = float(np.max(rms_bins)) + 1e-9
    peaks = [round(float(v / peak_max), 3) for v in rms_bins]

    hop = target_sr // 50
    nf = samples.size // hop
    frames = samples[: nf * hop].reshape(nf, hop)
    energy = np.sqrt(np.mean(frames ** 2, axis=1))
    onset = np.maximum(0.0, np.diff(energy, prepend=energy[0]))

    ac_min = int(50 * 60 / 180)
    ac_max = int(50 * 60 / 80)
    o_centered = onset - np.mean(onset)
    ac = np.correlate(o_centered, o_centered, mode="full")[len(o_centered) - 1 :]
    if ac_max < len(ac):
        best_lag = ac_min + int(np.argmax(ac[ac_min:ac_max]))
        bpm = int(round(50.0 * 60.0 / max(1, best_lag)))
    else:
        bpm = 128

    thresh = float(np.mean(onset) + 1.35 * np.std(onset))
    min_gap = max(8, int(50 * 60 / max(bpm, 80) * 0.7))
    beats: list[float] = []
    last_b = -min_gap
    for i in range(1, len(onset) - 1):
        if onset[i] > thresh and onset[i] >= onset[i - 1] and onset[i] >= onset[i + 1] and (i - last_b) >= min_gap:
            beats.append(round(i / 50.0, 2))
            last_b = i
            if len(beats) >= 120:
                break

    win = 75
    drop_sec = 0.0
    if len(energy) > win * 2:
        smooth = np.convolve(energy, np.ones(win) / win, mode="valid")
        jump = np.zeros_like(smooth)
        step_d = win
        if len(smooth) > step_d:
            jump[step_d:] = smooth[step_d:] - smooth[:-step_d] * 0.85
            drop_idx = int(np.argmax(jump[: min(len(jump), 50 * 60)]))
            drop_sec = round(drop_idx / 50.0, 2)

    return {
        "duration_sec": duration,
        "bpm": bpm,
        "drop_sec": drop_sec,
        "peaks": peaks,
        "beats": beats,
    }


def _load_meta_cache() -> dict[str, Any]:
    if MUSIC_META_FILE.is_file():
        try:
            return json.loads(MUSIC_META_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_meta_cache(data: dict[str, Any]) -> None:
    try:
        MUSIC_META_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def list_music_tracks() -> dict[str, Any]:
    ensure_builtin_tracks()
    meta_cache = _load_meta_cache()
    tracks: list[dict[str, Any]] = []
    dirty = False

    supported_ext = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"}
    for source_key, directory in (("custom", CUSTOM_MUSIC_DIR), ("builtin", BUILTIN_MUSIC_DIR)):
        if not directory.is_dir():
            continue
        for p in sorted(directory.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if not p.is_file() or p.suffix.lower() not in supported_ext:
                continue
            ck = f"{source_key}:{p.name}:{p.stat().st_size}:{int(p.stat().st_mtime)}"
            if ck not in meta_cache:
                meta_cache[ck] = analyze_audio_file(p)
                dirty = True
            info = meta_cache[ck]
            title = p.stem.replace("_", " ").replace("-", " · ")
            tracks.append({
                "id": f"{source_key}_{p.stem}",
                "title": title,
                "artist": "Kişisel Kütüphane" if source_key == "custom" else "Müzik Kütüphanesi",
                "genre": p.suffix.upper().lstrip("."),
                "bpm": info.get("bpm", 128),
                "drop_sec": info.get("drop_sec", 0.0),
                "duration_sec": info.get("duration_sec", 30.0),
                "accent": "#f5a623",
                "mood": "Gerçek Müzik Dosyası",
                "source": source_key,
                "filename": p.name,
                "path": str(p.resolve()),
                "url": f"/api/music/file/{source_key}/{p.name}",
                "peaks": info.get("peaks", []),
                "beats": info.get("beats", []),
            })

    if dirty:
        _save_meta_cache(meta_cache)

    return {
        "tracks": tracks,
        "reference_catalog": NCS_REFERENCE_CATALOG,
    }


def resolve_music_path(track_id: str | None) -> Path | None:
    if not track_id or track_id == "none":
        return None
    data = list_music_tracks()
    for t in data["tracks"]:
        if t["id"] == track_id or t["filename"] == track_id:
            p = Path(t["path"])
            if p.is_file():
                return p
    return None
