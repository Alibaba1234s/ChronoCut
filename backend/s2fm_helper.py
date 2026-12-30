"""Source 2 Filmmaker (S2FM / CS2 Workshop Tools) shot sheet generator & launcher."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .config import get_output_dir, load_settings


def _find_s2fm_tools_dir() -> Path | None:
    s = load_settings()
    cs2_exe = s.get("cs2_exe", "")
    if cs2_exe:
        p = Path(cs2_exe).resolve().parent / "tools"
        if p.is_dir():
            return p
    return None


def generate_s2fm_shot_sheet(
    demo_name: str,
    map_name: str,
    player_name: str,
    clips: list[dict[str, Any]],
) -> dict[str, Any]:
    """Create a clean copy-ready Turkish shot sheet for staging selected CS2 kills in S2FM."""
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{player_name}_{map_name}").strip("_")[:42]
    out_file = get_output_dir() / f"S2FM_ShotSheet_{safe_slug}.txt"

    lines = [
        "====================================================================",
        "  CHRONOCUT — SOURCE 2 FILMMAKER (S2FM) SAHNE REHBERİ",
        "====================================================================",
        f"Harita  : {map_name}",
        f"Demo    : {demo_name}",
        f"Oyuncu  : {player_name}",
        f"Klip    : {len(clips)} seçili an",
        "",
        "S2FM HIZLI BAŞLANGIÇ (3 ADIM):",
        "  1. Steam'de Counter-Strike 2 → Başlat → 'Counter-Strike 2 Workshop Tools'",
        "  2. 'Create New Addon' oluştur (ör: chronocut_edit) → Launch Tools",
        f"  3. Asset Browser → SFM simgesi → '{map_name}' haritasını yükle ve aşağıdaki anları sahnele!",
        "",
        "ÖNERİLEN S2FM FİLMİK AYARLAR:",
        "  - Render FPS: 60  |  Shutter Angle: 360° (Progressive Motion Blur = ON)",
        "  - Depth of Field: Açık (Aperture f/2.8 civarı)",
        "  - Sample Count: 64+ (Motion Blur + DOF için cam gibi görüntü)",
        "",
        "====================================================================",
        "  SEÇİLİ KİLL / KLİP ZAMAN LİSTESİ",
        "====================================================================",
    ]
    for i, c in enumerate(clips, start=1):
        lines.append(f"\n[SAHNE {i}] {c.get('title', 'Clip')}  |  Süre: {c.get('duration_sec', 0)} sn")
        lines.append(f"  Round {c.get('round')} · Tick {c.get('start_tick')} → {c.get('end_tick')} · Etiketler: {', '.join(c.get('tags', []))}")
        for k in c.get("kills", []):
            flags = " ".join(
                fl for fl, on in [("HS", k.get("headshot")), ("NOSCOPE", k.get("noscope")), ("WALLBANG", k.get("wallbang")), ("SMOKE", k.get("thrusmoke"))] if on
            )
            lines.append(f"    • Tick {k.get('tick')} | {k.get('weapon')} → {k.get('victim_name')} {flags} ({k.get('distance_m', 0)}m)")
        lines.append(f"  CS2 Referans Komut: {c.get('console_cmd', '')}")

    out_file.write_text("\n".join(lines), encoding="utf-8")
    return {
        "filename": out_file.name,
        "path": str(out_file),
        "download_url": f"/api/renders/download/{out_file.name}",
        "content": "\n".join(lines),
        "s2fm_installed": _find_s2fm_tools_dir() is not None,
    }


def launch_s2fm() -> dict[str, Any]:
    s = load_settings()
    cs2_exe = s.get("cs2_exe", "")
    if not cs2_exe or not Path(cs2_exe).is_file():
        raise FileNotFoundError("cs2.exe bulunamadı.")
    # Launch CS2 Workshop Tools (official -tools launch arg!)
    subprocess.Popen([cs2_exe, "-tools", "-insecure", "-steam"], cwd=str(Path(cs2_exe).parent))
    return {"launched": "CS2 Workshop Tools (S2FM)"}
