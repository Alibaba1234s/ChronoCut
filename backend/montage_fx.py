"""Real Montage FX Engine: xfade transitions, kill punch-zoom, camera shake,
exposure flash, speed-ramp velocity curve, Fog Glow bloom, and kill boom/whoosh SFX.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np

from . import jobproc
from .config import CACHE_DIR
from .music_engine import align_music, music_duration

SFX_DIR = CACHE_DIR / "sfx"
SFX_DIR.mkdir(parents=True, exist_ok=True)
SR = 44100

TRANSITION_CYCLE = ["smoothleft", "fadewhite", "smoothright", "circleopen", "radial", "smoothup"]


def ensure_sfx_assets() -> tuple[Path, Path]:
    """Generate crisp, clean studio SFX: sub-bass kill boom & filtered air transition whoosh."""
    boom_path = SFX_DIR / "kill_boom.wav"
    whoosh_path = SFX_DIR / "whoosh.wav"

    if not boom_path.is_file():
        dur = 0.55
        n = int(SR * dur)
        t = np.linspace(0, dur, n, endpoint=False)
        # Punchy cinema sub drop: 110Hz -> 32Hz exponential drop + subtle transient click
        freq = 32.0 + 95.0 * np.exp(-t * 18.0)
        phase = 2.0 * np.pi * np.cumsum(freq) / SR
        sub = np.sin(phase) * np.exp(-t * 6.5) * np.minimum(1.0, t / 0.006)
        punch = np.sin(2.0 * np.pi * 240.0 * t) * np.exp(-t * 36.0) * 0.25
        sig = np.tanh((sub * 0.92 + punch) * 1.4) * 0.72
        pcm = np.int16(np.clip(np.column_stack([sig, sig]), -1.0, 1.0) * 32767)
        with wave.open(str(boom_path), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.writeframes(pcm.tobytes())

    if not whoosh_path.is_file():
        dur = 0.42
        n = int(SR * dur)
        t = np.linspace(0, dur, n, endpoint=False)
        rng = np.random.default_rng(1337)
        noise_l = rng.uniform(-1.0, 1.0, n)
        noise_r = rng.uniform(-1.0, 1.0, n)
        # Smooth bandpass-like moving average sweep feel
        env = np.sin(np.pi * (t / dur)) ** 2.2
        k_wide = np.ones(18) / 18.0
        wl = np.convolve(noise_l, k_wide, mode="same") * env
        wr = np.convolve(noise_r, k_wide, mode="same") * env
        # Subtle stereo pan left->right
        pan = np.linspace(0.35, 1.0, n)
        left = wl * (1.35 - pan) * 0.55
        right = wr * pan * 0.55
        pcm = np.int16(np.clip(np.column_stack([left, right]), -1.0, 1.0) * 32767)
        with wave.open(str(whoosh_path), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.writeframes(pcm.tobytes())

    return boom_path, whoosh_path


def _probe_video_info(path: Path) -> tuple[float, int, int, bool]:
    """Return (duration_sec, width, height, has_audio)."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not path.is_file():
        return 5.0, 1920, 1080, False
    dur, w, h, has_a = 5.0, 1920, 1080, False
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        dur = max(0.5, float((r.stdout or "5").strip()))
    except Exception:
        pass
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        parts = (r.stdout or "").strip().split(",")
        if len(parts) == 2:
            w, h = int(parts[0]), int(parts[1])
    except Exception:
        pass
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        has_a = "audio" in (r.stdout or "")
    except Exception:
        pass
    return dur, w, h, has_a


def probe_fps(path: Path) -> float:
    """Real frame rate of a video (60.0 if it cannot be read)."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe and path.is_file():
        try:
            r = subprocess.run(
                [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=avg_frame_rate,r_frame_rate",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                capture_output=True, text=True, timeout=8,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            rates = []
            for line in (r.stdout or "").split():  # r_frame_rate, then avg_frame_rate
                num, _, den = line.partition("/")
                if float(den or 1) > 0 and 1 <= float(num) / float(den or 1) <= 1000:
                    rates.append(float(num) / float(den or 1))
            if rates:
                # A joined clip can average 59.92 although it is 60 FPS; a real VFR file differs much more
                nominal, average = rates[0], rates[-1]
                return round(nominal if abs(nominal - average) <= nominal * 0.01 else average, 3)
        except Exception:
            pass
    return 60.0


def build_kill_camera_fx_filter(
    w: int,
    h: int,
    kill_times_sec: list[float],
    punch_zoom: bool = True,
    camera_shake: bool = True,
    kill_flash: bool = True,
    bloom: bool = True,
    rgb_pulse: bool = True,
    bloom_opacity: float = 0.28,
) -> str:
    """Build an FFmpeg filter expression adding smooth punch-zoom, damped recoil shake,
    exposure flash, RGB chromatic shift, and Fog Glow bloom on every exact kill timestamp!
    """
    kts = [round(max(0.05, float(t)), 2) for t in kill_times_sec[:12]]
    chain: list[str] = []

    if (punch_zoom or camera_shake) and kts:
        # Scale up with generous headroom for zoom + shake without black borders
        pad_scale = 1.16
        sw = int(round(w * pad_scale / 2)) * 2
        sh = int(round(h * pad_scale / 2)) * 2
        chain.append(f"scale={sw}:{sh}")

        # Smooth dynamic zoom expression: 1.00 -> 1.095 -> 1.00 (cubic ease decay over 0.30s)
        zoom_terms = []
        if punch_zoom:
            for kt in kts:
                zoom_terms.append(f"if(between(t,{kt:.2f},{kt + 0.30:.2f}),0.095*pow(1-(t-{kt:.2f})/0.30\\,2),0)")
        zoom_expr = f"1+{'+'.join(zoom_terms)}" if zoom_terms else "1"

        # Crop window size = base / zoom (centered + damped shake offset)
        cw_expr = f"trunc({w}/({zoom_expr})/2)*2"
        ch_expr = f"trunc({h}/({zoom_expr})/2)*2"

        shake_x_terms = []
        shake_y_terms = []
        if camera_shake:
            for kt in kts:
                shake_x_terms.append(f"if(between(t,{kt:.2f},{kt + 0.20:.2f}),16*exp(-14*(t-{kt:.2f}))*sin(85*(t-{kt:.2f})),0)")
                shake_y_terms.append(f"if(between(t,{kt:.2f},{kt + 0.20:.2f}),12*exp(-14*(t-{kt:.2f}))*cos(92*(t-{kt:.2f})),0)")

        sx_expr = f"+{'+'.join(shake_x_terms)}" if shake_x_terms else ""
        sy_expr = f"+{'+'.join(shake_y_terms)}" if shake_y_terms else ""
        cx_expr = f"clip((iw-ow)/2{sx_expr}\\,0\\,iw-ow)"
        cy_expr = f"clip((ih-oh)/2{sy_expr}\\,0\\,ih-oh)"
        # Note: FFmpeg crop uses static w/h unless scaled back; use scale+crop with fixed base or zoompan-safe dynamic crop!
        # Safest high-quality dynamic zoom + shake in FFmpeg uses `scale=eval=frame` + `crop` centered!
        chain = [
            f"scale=w='trunc({w}*({zoom_expr})*1.06/2)*2':h='trunc({h}*({zoom_expr})*1.06/2)*2':eval=frame",
            f"crop=w={w}:h={h}:x='clip((iw-{w})/2{sx_expr}\\,0\\,iw-{w})':y='clip((ih-{h})/2{sy_expr}\\,0\\,ih-{h})'",
        ]

    if kill_flash and kts:
        fl_terms = [f"if(between(t,{kt:.2f},{kt + 0.16:.2f}),0.22*pow(1-(t-{kt:.2f})/0.16\\,2),0)" for kt in kts]
        ct_terms = [f"if(between(t,{kt:.2f},{kt + 0.18:.2f}),0.18*pow(1-(t-{kt:.2f})/0.18\\,2),0)" for kt in kts]
        chain.append(f"eq=brightness='{'+'.join(fl_terms)}':contrast='1+{'+'.join(ct_terms)}':eval=frame")

    if rgb_pulse:
        chain.append("rgbashift=rh=2:bh=-2:edge=smear")

    if bloom:
        op = max(0.08, min(0.55, bloom_opacity))
        # Split -> isolate highlights -> soft Gaussian Fog Glow -> screen blend back
        pre = ",".join(chain) + "," if chain else ""
        return (
            f"{pre}split=2[fx_base][fx_glsrc];"
            f"[fx_glsrc]curves=m='0/0 0.58/0 1/1',gblur=sigma=22[fx_glow];"
            f"[fx_base][fx_glow]blend=all_mode=screen:all_opacity={op:.2f}"
        )

    return ",".join(chain) if chain else "null"


def assemble_montage_with_transitions(
    seg_paths: list[Path],
    out_path: Path,
    enc_args: list[str],
    transition_style: str = "auto",
    transition_dur: float = 0.36,
    kill_times_per_seg: list[list[float]] | None = None,
    enable_fx: bool = True,
    punch_zoom: bool = True,
    camera_shake: bool = True,
    kill_flash: bool = True,
    bloom: bool = True,
    rgb_pulse: bool = True,
    add_sfx: bool = False,
    music_path: Path | None = None,
    music_offset: float = 0.0,
    music_volume: float = 0.85,
    game_volume: float = 0.72,
    work_dir: Path | None = None,
    output_fps: int | float | None = None,
    music_analysis: dict[str, Any] | None = None,
    seg_scores: list[float] | None = None,
    job_id: str | None = None,
    info: dict[str, Any] | None = None,
) -> Path:
    """Stitch rendered CS2 segments with REAL xfade whip/flash/zoom transitions,
    kill-synced punch-zoom/shake/flash/bloom, and sub-bass kill boom + whoosh SFX!

    output_fps: frame rate of the joined video. None keeps the highest rate among the segments.
    music_analysis: if given, the song is aligned to the first kill of the best-scored segment,
    using the final timeline (after transition overlaps). `info` receives the values that were used.
    """
    info = info if info is not None else {}
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("FFmpeg bulunamadı.")
    if not seg_paths:
        raise RuntimeError("Birleştirilecek segment bulunamadı.")
    fps = float(output_fps) if output_fps else max(probe_fps(p) for p in seg_paths)
    info["output_fps"] = fps

    tmp_dir = work_dir or (CACHE_DIR / "montage_tmp")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    boom_path, whoosh_path = ensure_sfx_assets() if add_sfx else (None, None)

    # Step 1: Apply per-segment kill camera FX (punch-zoom, shake, flash, bloom, RGB pulse)
    fx_segs: list[Path] = []
    seg_infos: list[tuple[float, int, int, bool]] = []
    for idx, sp in enumerate(seg_paths):
        dur, w, h, has_a = _probe_video_info(sp)
        kts = (kill_times_per_seg[idx] if (kill_times_per_seg and idx < len(kill_times_per_seg)) else [])
        # Fallback: if no explicit kill timestamp, place punch at 55% of clip
        if enable_fx and not kts and dur > 1.2:
            kts = [round(dur * 0.55, 2)]

        if enable_fx:
            fx_seg = tmp_dir / f"fx_{idx + 1}.mp4"
            fx_expr = build_kill_camera_fx_filter(
                w, h, kts,
                punch_zoom=punch_zoom,
                camera_shake=camera_shake,
                kill_flash=kill_flash,
                bloom=bloom,
                rgb_pulse=rgb_pulse,
            )
            cmd = [ffmpeg_bin, "-y", "-i", str(sp), "-filter_complex", f"[0:v]{fx_expr}[vout]", "-map", "[vout]"]
            if has_a:
                cmd += ["-map", "0:a", "-c:a", "aac", "-b:a", "192k"]
            cmd += [*enc_args, str(fx_seg)]
            res = jobproc.run(job_id, cmd)
            if res.returncode == 0 and fx_seg.is_file():
                fx_segs.append(fx_seg)
                seg_infos.append(_probe_video_info(fx_seg))
                continue
        fx_segs.append(sp)
        seg_infos.append((dur, w, h, has_a))

    # Step 2: Join segments with real xfade + acrossfade transitions!
    joined_path = tmp_dir / "xfade_joined.mp4"
    transition_times: list[float] = []
    all_kill_times_global: list[float] = []
    seg_starts: list[float] = [0.0]

    if len(fx_segs) == 1:
        shutil.copy2(fx_segs[0], joined_path)
        kts0 = (kill_times_per_seg[0] if kill_times_per_seg else [])
        all_kill_times_global.extend(kts0 if kts0 else [seg_infos[0][0] * 0.55])
        total_dur = seg_infos[0][0]
    else:
        inputs: list[str] = []
        for sp in fx_segs:
            inputs += ["-i", str(sp)]

        # Ensure uniform fps/timebase before xfade
        fc_parts: list[str] = []
        for i in range(len(fx_segs)):
            fc_parts.append(f"[{i}:v]fps={fps:g},settb=AVTB,format=yuv420p[vs{i}]")
            if seg_infos[i][3]:
                fc_parts.append(f"[{i}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[as{i}]")
            else:
                fc_parts.append(f"anullsrc=r=44100:cl=stereo,atrim=duration={seg_infos[i][0]:.2f}[as{i}]")

        cur_v = "[vs0]"
        cur_a = "[as0]"
        cur_end = seg_infos[0][0]

        kts0 = (kill_times_per_seg[0] if kill_times_per_seg else [])
        all_kill_times_global.extend(kts0 if kts0 else [seg_infos[0][0] * 0.55])

        for i in range(1, len(fx_segs)):
            td = min(transition_dur, seg_infos[i - 1][0] * 0.32, seg_infos[i][0] * 0.32)
            td = max(0.14, td)
            offset = max(0.05, cur_end - td)
            transition_times.append(offset)
            seg_starts.append(offset)

            if transition_style == "auto" or not transition_style:
                tname = TRANSITION_CYCLE[(i - 1) % len(TRANSITION_CYCLE)]
            else:
                tname = transition_style

            nxt_v = f"[vx{i}]"
            nxt_a = f"[ax{i}]"
            fc_parts.append(f"{cur_v}[vs{i}]xfade=transition={tname}:duration={td:.3f}:offset={offset:.3f}{nxt_v}")
            fc_parts.append(f"{cur_a}[as{i}]acrossfade=d={td:.2f}:c1=tri:c2=tri{nxt_a}")

            seg_kts = (kill_times_per_seg[i] if (kill_times_per_seg and i < len(kill_times_per_seg)) else [])
            for kt in (seg_kts if seg_kts else [seg_infos[i][0] * 0.55]):
                all_kill_times_global.append(round(offset + kt, 2))

            cur_v = nxt_v
            cur_a = nxt_a
            cur_end = offset + seg_infos[i][0]

        total_dur = cur_end
        cmd = [
            ffmpeg_bin, "-y", *inputs,
            "-filter_complex", ";".join(fc_parts),
            "-map", cur_v, "-map", cur_a,
            *enc_args,
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(joined_path),
        ]
        res = jobproc.run(job_id, cmd)
        if res.returncode != 0:
            # Safe fallback to concat if xfade ever hits odd resolution mismatch
            concat_txt = tmp_dir / "fallback_concat.txt"
            concat_txt.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in fx_segs), encoding="utf-8")
            jobproc.run(job_id, [ffmpeg_bin, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(joined_path)], check=True)
            # Plain cuts have no overlap, so later segments start later than planned.
            info["transitions_failed"] = res.stderr[-300:]
            planned = seg_starts
            seg_starts = [sum(x[0] for x in seg_infos[:i]) for i in range(len(seg_infos))]
            all_kill_times_global = [
                round(kt + seg_starts[i] - planned[i], 2)
                for i in range(len(seg_infos))
                for kt in all_kill_times_global
                if planned[i] <= kt < (planned[i + 1] if i + 1 < len(planned) else float("inf"))
            ]
            transition_times = seg_starts[1:]
            total_dur = sum(x[0] for x in seg_infos)

    # Line the music up with the first kill of the best clip, on the final timeline.
    if music_analysis and music_path is not None and music_path.is_file():
        scores = seg_scores if seg_scores and len(seg_scores) == len(seg_infos) else [0.0] * len(seg_infos)
        best = max(range(len(seg_infos)), key=lambda i: (scores[i], -i))
        best_kts = kill_times_per_seg[best] if (kill_times_per_seg and best < len(kill_times_per_seg)) else []
        if best_kts:
            target = seg_starts[best] + min(best_kts)
        else:
            target = min(5.0, max(1.0, total_dur * 0.35))
        hit = align_music(music_analysis, target, total_dur, music_duration(music_path))
        music_offset = hit["offset"]
        info["alignment"] = {**hit, "best_segment": best + 1}

    # Step 3: Mix audio — real CS2 gunshots + optional user music + kill sub-boom & transition whoosh SFX!
    need_mix = (music_path is not None and music_path.is_file()) or (add_sfx and (all_kill_times_global or transition_times))
    if not need_mix:
        shutil.copy2(joined_path, out_path)
        return out_path

    inputs = ["-i", str(joined_path)]
    audio_labels = []
    fc_a: list[str] = []

    _, _, _, has_main_a = _probe_video_info(joined_path)
    if has_main_a:
        fc_a.append(f"[0:a]volume={game_volume:.2f}[a_game]")
        audio_labels.append("[a_game]")

    idx_in = 1
    if music_path and music_path.is_file():
        if music_offset > 0:
            inputs += ["-ss", f"{music_offset:.2f}"]
        inputs += ["-i", str(music_path)]
        fc_a.append(f"[{idx_in}:a]volume={music_volume:.2f},afade=t=in:st=0:d=0.35,afade=t=out:st={max(0.5, total_dur - 1.2):.2f}:d=1.2[a_mus]")
        audio_labels.append("[a_mus]")
        idx_in += 1

    if add_sfx and boom_path and whoosh_path:
        # Optional SFX disabled by default
        for bi, kt in enumerate(all_kill_times_global[:10]):
            delay_ms = max(0, int(round(kt * 1000)))
            inputs += ["-i", str(boom_path)]
            fc_a.append(f"[{idx_in}:a]adelay={delay_ms}|{delay_ms},volume=0.58[a_b{bi}]")
            audio_labels.append(f"[a_b{bi}]")
            idx_in += 1
        for wi, tt in enumerate(transition_times[:8]):
            delay_ms = max(0, int(round(max(0.0, tt - 0.14) * 1000)))
            inputs += ["-i", str(whoosh_path)]
            fc_a.append(f"[{idx_in}:a]adelay={delay_ms}|{delay_ms},volume=0.45[a_w{wi}]")
            audio_labels.append(f"[a_w{wi}]")
            idx_in += 1

    if not audio_labels:
        shutil.copy2(joined_path, out_path)
        return out_path

    if len(audio_labels) == 1:
        fc_a.append(f"{audio_labels[0]}anull[a_final]")
    else:
        fc_a.append(f"{''.join(audio_labels)}amix=inputs={len(audio_labels)}:duration=first:normalize=0,alimiter=limit=0.95[a_final]")

    mix_cmd = [
        ffmpeg_bin, "-y", *inputs,
        "-filter_complex", ";".join(fc_a),
        "-map", "0:v", "-map", "[a_final]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-t", f"{total_dur:.3f}",
        "-movflags", "+faststart",
        str(out_path),
    ]
    res = jobproc.run(job_id, mix_cmd)
    if res.returncode != 0:
        shutil.copy2(joined_path, out_path)
    return out_path
