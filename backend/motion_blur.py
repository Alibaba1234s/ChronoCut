"""Virtual-FPS motion blur: one formula for every render path, plus parallel optical flow."""
from __future__ import annotations

import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from . import jobproc

FLOW_FPS = 240  # optical flow runs at this rate, frame blending fills the rest up to the virtual FPS


def blend_count(virtual_fps: int, output_fps: int, shutter_angle: int) -> int:
    """How many virtual frames one output frame accumulates: the open-shutter part of its duration."""
    shutter = max(0.0, min(2.0, shutter_angle / 360.0))  # above 360° neighbouring frames share light: heavier blur
    return max(2, min(60, int(virtual_fps / max(1, output_fps) * shutter + 0.5)))


def shutter_weights(n: int, curve: str = "gaussian") -> str:
    n = max(2, n)
    if curve == "linear":
        w = [1.0] * n
    elif curve == "trail":
        # Sharpest current frame, long trail behind it (same shape for any frame count)
        w = [math.exp(-((n - 1 - i) / (n - 1)) * 2.0) for i in range(n)]
    else:
        # Wide bell curve across all sub-frames
        mid = (n - 1) / 2.0
        sigma = max(1.5, n / 1.45)
        w = [math.exp(-0.5 * ((i - mid) / sigma) ** 2) for i in range(n)]
    return " ".join(f"{v:.3f}" for v in w)


def accumulate_filter(virtual_fps: int, output_fps: int, shutter_angle: int, curve: str) -> str:
    n = blend_count(virtual_fps, output_fps, shutter_angle)
    return f"tmix=frames={n}:weights='{shutter_weights(n, curve)}',fps={output_fps}:start_time=0"


def _upsample(fps: int) -> str:
    return f"framerate=fps={fps}:interp_start=0:interp_end=255:scene=8.2"


def fast_blur_filter(virtual_fps: int, output_fps: int, shutter_angle: int, curve: str, source_fps: float) -> str:
    """Frame blending at the full virtual FPS, then the shutter."""
    steps = [] if source_fps >= virtual_fps else [_upsample(virtual_fps)]
    return ",".join(steps + [accumulate_filter(virtual_fps, output_fps, shutter_angle, curve)])


def flow_workers() -> int:
    return max(1, min(8, (os.cpu_count() or 4) // 2))


def optical_flow_blur(
    job_id: str | None,
    ffmpeg_bin: str,
    src: Path,
    start_sec: float,
    duration_sec: float,
    source_fps: float,
    virtual_fps: int,
    output_fps: int,
    shutter_angle: int,
    curve: str,
    max_height: int,
    work_dir: Path,
    on_progress: Callable[[float], None] | None = None,
) -> Path:
    """Motion-compensated blur. minterpolate uses one core, so the clip is cut into chunks that run in parallel.

    Every chunk starts early (overlap) and is trimmed on exact output frames, so the joins do not show.
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    total = max(1, round(duration_sec * output_fps))
    workers = flow_workers()
    size = max(output_fps // 3, min(2 * output_fps, math.ceil(total / workers)))
    lead = math.ceil(0.12 * output_fps)  # covers the longest shutter plus the frames minterpolate needs to start

    steps = [f"scale=-2:'min(ih,{max_height})'"]
    if source_fps < FLOW_FPS:
        steps.append(f"minterpolate=fps={FLOW_FPS}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1")
    if max(FLOW_FPS, source_fps) < virtual_fps:
        steps.append(_upsample(virtual_fps))
    steps.append(accumulate_filter(virtual_fps, output_fps, shutter_angle, curve))
    chain = ",".join(steps)

    spans = [(s, min(size, total - s)) for s in range(0, total, size)]
    done = [0.0] * len(spans)
    lock = threading.Lock()

    def render(i: int) -> Path:
        first, count = spans[i]
        pre = min(lead, first)
        out = work_dir / f"flow_{i:04d}.mp4"

        def on_line(line: str) -> None:
            if on_progress and line.startswith("frame="):
                with lock:
                    done[i] = min(float(count), float(line[6:].strip() or 0))
                    on_progress(sum(done) / total)

        jobproc.run(job_id, [
            ffmpeg_bin, "-y", "-v", "error", "-progress", "pipe:1", "-nostats",
            "-ss", f"{start_sec + (first - pre) / output_fps:.6f}",
            "-t", f"{(pre + count) / output_fps + 0.08:.6f}",
            "-i", str(src), "-an",
            "-vf", f"{chain},tpad=stop_mode=clone:stop_duration=1,"
                   f"trim=start_frame={pre}:end_frame={pre + count},setpts=PTS-STARTPTS",
            "-frames:v", str(count),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "10", "-bf", "0", "-pix_fmt", "yuv420p",
            "-threads", "2", str(out),
        ], timeout=6 * 3600, check=True, on_line=on_line)
        return out

    with ThreadPoolExecutor(max_workers=workers) as pool:
        parts = list(pool.map(render, range(len(spans))))

    listing = work_dir / "flow.txt"
    listing.write_text("\n".join(f"file '{p.name}'" for p in parts), encoding="utf-8")
    joined = work_dir / "flow.mp4"
    jobproc.run(job_id, [ffmpeg_bin, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
                         "-c", "copy", str(joined)], check=True)
    return joined
