"""Pieces shared by the automatic CS2 recording and the manual HLAE package."""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

TICKRATE = 64.0
IMAGE_EXTS = (".tga", ".bmp", ".png", ".jpg", ".jpeg")
MIN_FREE_GB = 3.0  # recording stops here, so a full disk never takes Windows down with it


def find_hook_dll(hlae_exe: str | Path) -> Path:
    """AfxHookSource2.dll of the configured HLAE, wherever that is installed."""
    folder = Path(hlae_exe).resolve().parent
    dll = folder / "x64" / "AfxHookSource2.dll"
    if not dll.is_file():
        dll = next(folder.rglob("AfxHookSource2.dll"), None)
    if not dll or not dll.is_file():
        raise FileNotFoundError(f"AfxHookSource2.dll bulunamadı: {folder}. HLAE'yi Araçlar & Kurulum sekmesinden yeniden kur.")
    return dll


def plan_takes(clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Clips in demo order. Clips that touch each other become one take, so the demo never has to jump back."""
    takes: list[dict[str, Any]] = []
    for c in sorted(clips, key=lambda c: int(c["start_tick"])):
        start = max(192, int(c["start_tick"]))
        end = max(start + 128, int(c["end_tick"]))
        kills = {int(k["tick"]) for k in c.get("kills") or [] if k.get("tick") is not None}
        if not kills:
            kills = {int(c["start_tick"]) + round(float(o) * TICKRATE) for o in c.get("kill_offsets_sec") or []}
        score = float(c.get("score") or 0)
        if takes and start <= takes[-1]["end"] + 32:
            last = takes[-1]
            last["end"] = max(last["end"], end)
            last["ticks"] |= kills
            last["score"] = max(last["score"], score)
        else:
            takes.append({"start": start, "end": end, "ticks": kills, "score": score, "clip": c})
    for t in takes:
        t["kill_times"] = [round((k - t["start"]) / TICKRATE, 2) for k in sorted(t["ticks"]) if t["start"] <= k <= t["end"]]
        # Most kills first, then the highlight score
        t["rank"] = len(t["kill_times"]) * 10000 + t["score"]
    return takes


def capture_cfg_lines(
    takes: list[dict[str, Any]],
    virtual_fps: int,
    clean_hud: bool,
    capture_path: str,
    pov_script_path: str,
    account_id: int | None,
    slot: int,
) -> list[str]:
    """AfxHookSource2 (CS2) recording script. No nested quotes inside mirv_cmd."""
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
        f'mirv_script_load "{pov_script_path}"',
        f'mirv_streams record name "{capture_path}"',
        "mirv_streams record screen enabled 1",
        "mirv_streams record startMovieWav 1",
        "hideconsole",
    ]
    if account_id:
        lines.append(f"spec_lock_to_accountid {account_id}")
    if slot > 0:
        lines.append(f"spec_player {slot}")
    lines.append("spec_mode 1")

    for i, t in enumerate(takes):
        st, en = t["start"], t["end"]
        lines.append(f'mirv_cmd addAtTick {max(128, st - 48)} "hideconsole"')
        lines.append(f'mirv_cmd addAtTick {st} "host_framerate {virtual_fps}; host_timescale 0; mirv_streams record start"')
        stop = "mirv_streams record end; host_framerate 0; host_timescale 1"
        if i < len(takes) - 1:
            jump = max(128, takes[i + 1]["start"] - 160)
            if jump > en + 8:  # never jump backwards: that would replay this take's own commands
                stop += f"; demo_gototick {jump}"
        lines.append(f'mirv_cmd addAtTick {en} "{stop}"')
    lines.append(f'mirv_cmd addAtTick {takes[-1]["end"] + 48} "quit"')

    warmup = max(128, takes[0]["start"] - 192)
    lines.append(f'mirv_cmd addAtTick 64 "demoui; hideconsole; r_show_build_info 0; cl_trueview_show_status 0; demo_gototick {warmup}; demo_resume"')
    lines.append("demo_resume")
    return lines


def scan_frames(capture_dir: Path) -> dict[Path, list[str]]:
    """Folders that hold captured frames, in recording order, with their frame names."""
    found: dict[Path, list[str]] = {}
    for root, _dirs, files in os.walk(capture_dir):
        frames = [f for f in files if f.lower().endswith(IMAGE_EXTS)]
        if frames:
            found[Path(root)] = sorted(frames)
    return dict(sorted(found.items(), key=lambda x: str(x[0])))


def sequence_input(folder: Path, frames: list[str]) -> list[str]:
    """FFmpeg arguments for an image sequence such as 00000.tga"""
    first = frames[0]
    m = re.search(r"(\d+)(?=\.\w+$)", first) or re.search(r"(\d+)", first)
    if not m:
        raise RuntimeError(f"Kare adı tanınmadı: {first}")
    pattern = f"{first[:m.start(1)].replace('%', '%%')}%0{len(m.group(1))}d{first[m.end(1):].replace('%', '%%')}"
    return ["-start_number", str(int(m.group(1))), "-i", str(folder / pattern)]


def free_gb(folder: Path) -> float:
    return shutil.disk_usage(folder).free / 1024 ** 3


def pov_lock_script(player_name: str, slot: int, account_id: int | None) -> str:
    """HLAE script that keeps the camera on the chosen player in first person."""
    return _POV_JS.replace("@NAME@", json.dumps(player_name)).replace("@SLOT@", str(int(slot))).replace("@ACCT@", str(int(account_id or 0)))


_POV_JS = """'use strict';
{
  const ID = 'chronocut_pov_lock';
  const TARGET_NAME = @NAME@;
  const TARGET_SLOT = @SLOT@;
  const TARGET_ACCT = @ACCT@;
  if (globalThis[ID]) { try { globalThis[ID].off(); } catch (e) {} }
  let resolvedIdx = TARGET_SLOT > 0 ? TARGET_SLOT : 0;
  let lastResolveTick = -1;
  let frameCounter = 0;

  function findTargetController() {
    const norm = (s) => String(s || '').trim().toLowerCase();
    const want = norm(TARGET_NAME);
    // 1. Exact name match among active player controllers 1..64
    for (let i = 1; i <= 64; i++) {
      try {
        const ent = mirv.getEntityFromIndex(i);
        if (ent && ent.isPlayerController()) {
          const pname = norm(ent.getSanitizedPlayerName());
          if (want && pname && (pname === want || pname.includes(want) || want.includes(pname))) {
            return i;
          }
        }
      } catch (e) {}
    }
    // 2. Fallback to demo user_id + 1 slot index
    if (TARGET_SLOT >= 1 && TARGET_SLOT <= 64) {
      try {
        const ent = mirv.getEntityFromIndex(TARGET_SLOT);
        if (ent && ent.isPlayerController()) return TARGET_SLOT;
      } catch (e) {}
    }
    return resolvedIdx;
  }

  const listener = mirv.events.clientFrameStageNotify.on(ID, (e) => {
    if (e.isBefore) return;
    frameCounter++;
    // Resolve target slot periodically
    if (resolvedIdx <= 0 || frameCounter - lastResolveTick > 180) {
      const found = findTargetController();
      if (found > 0) {
        resolvedIdx = found;
        lastResolveTick = frameCounter;
      }
    }
    if (resolvedIdx <= 0) return;

    // Force lock onto target player & first-person IN-EYE view (OBS_MODE_IN_EYE == 2)
    // Self-corrects between spec_mode 1 and spec_mode 4 if CS2 patch changes the enum!
    let needSpec = (frameCounter % 30 === 1);
    let needMode = false;
    try {
      const localCtrl = mirv.getEntityFromSplitScreenPlayer(0);
      const targetCtrl = mirv.getEntityFromIndex(resolvedIdx);
      if (localCtrl) {
        const localPawn = mirv.getEntityFromIndex(mirv.getHandleEntryIndex(localCtrl.getPlayerPawnHandle()));
        if (localPawn) {
          const obsMode = localPawn.getObserverMode();
          if (obsMode !== 2) needMode = true;
          const obsIdx = mirv.getHandleEntryIndex(localPawn.getObserverTargetHandle());
          if (targetCtrl) {
            const tgtIdx = mirv.getHandleEntryIndex(targetCtrl.getPlayerPawnHandle());
            if (obsIdx !== tgtIdx) needSpec = true;
          } else if (obsIdx <= 0) {
            needSpec = true;
          }
        }
      }
    } catch (err) {}

    if (needSpec) {
      try { mirv.exec(`spec_player ${resolvedIdx}`); } catch (err) {}
      if (TARGET_ACCT > 0 && frameCounter % 90 === 1) {
        try { mirv.exec(`spec_lock_to_accountid ${TARGET_ACCT}`); } catch (err) {}
      }
    }
    if (needMode) {
      // Alternate between spec_mode 1 and spec_mode 4 until engine confirms OBS_MODE_IN_EYE (2)
      const tryMode = (Math.floor(frameCounter / 15) % 2 === 0) ? 1 : 4;
      try { mirv.exec(`spec_mode ${tryMode}`); } catch (err) {}
    }
  });
  globalThis[ID] = listener;
  mirv.message(`[ChronoCut] POV Lock loaded for slot=${TARGET_SLOT} name=${TARGET_NAME}\\n`);
}
"""
