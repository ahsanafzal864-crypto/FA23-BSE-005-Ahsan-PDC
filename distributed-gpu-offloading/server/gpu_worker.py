"""FFmpeg rendering helpers with NVENC detection and streamed progress."""
from __future__ import annotations

import re
import shutil
import subprocess
import time
import math
from pathlib import Path
from typing import Callable

ProgressCallback = Callable[[float, str], None]
_TIME_PATTERN = re.compile(r"(?:out_time|time)=(\d+):(\d+):(\d+(?:\.\d+)?)")
_MICROSECONDS_PATTERN = re.compile(r"(?:out_time_us|out_time_ms)=(\d+)")


def _run_capture(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


def probe_duration(input_path: Path) -> float:
    """Return media duration in seconds using ffprobe."""
    if not shutil.which("ffprobe"):
        raise RuntimeError("ffprobe was not found; install FFmpeg and add it to PATH")
    result = _run_capture(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(input_path),
        ]
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr.strip() or 'unknown error'}")
    try:
        duration = float(result.stdout.strip())
    except ValueError as exc:
        raise RuntimeError("ffprobe did not return a valid media duration") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("Input video has no positive duration")
    return duration


def nvenc_available() -> bool:
    """Check whether this FFmpeg build advertises the h264_nvenc encoder."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg was not found; install FFmpeg and add it to PATH")
    result = _run_capture(["ffmpeg", "-hide_banner", "-encoders"])
    return result.returncode == 0 and re.search(r"\bh264_nvenc\b", result.stdout) is not None


def _timestamp_seconds(value: str) -> float:
    hours, minutes, seconds = value.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def render_video(
    input_path: Path,
    output_path: Path,
    config: dict[str, str],
    on_progress: ProgressCallback,
) -> dict[str, object]:
    """Transcode a video and report FFmpeg progress through ``on_progress``."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg was not found; install FFmpeg and add it to PATH")

    duration = probe_duration(input_path)
    requested_encoder = config["encoder"]
    available = nvenc_available() if requested_encoder == "h264_nvenc" else False
    actual_encoder = "h264_nvenc" if available else "libx264"
    resolution = config["resolution"]
    width, height = (int(part) for part in resolution.split("x"))
    started = time.perf_counter()

    def run_encoder(encoder: str) -> str | None:
        selected_preset = config["preset"]
        if encoder == "libx264":
            selected_preset = {"p1": "ultrafast", "p4": "medium", "p7": "slow"}[selected_preset]
        command = [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-y",
            "-i",
            str(input_path),
            "-vf",
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
            "-c:v",
            encoder,
            "-preset",
            selected_preset,
            "-b:v",
            config["bitrate"],
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            "-progress",
            "pipe:1",
            str(output_path),
        ]
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        last_line = "FFmpeg started"
        assert process.stdout is not None
        try:
            for raw_line in process.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                last_line = line
                time_match = _TIME_PATTERN.search(line)
                microseconds_match = _MICROSECONDS_PATTERN.search(line)
                if time_match:
                    hours, minutes, seconds = time_match.groups()
                    current_seconds = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
                    pct = min(100.0, round((current_seconds / duration) * 100.0, 1))
                    on_progress(pct, line)
                elif microseconds_match:
                    current_seconds = int(microseconds_match.group(1)) / 1_000_000
                    pct = min(100.0, round((current_seconds / duration) * 100.0, 1))
                    on_progress(pct, line)
                elif line.startswith(("frame=", "speed=", "progress=")):
                    on_progress(0.0, line)
            return_code = process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        if return_code != 0:
            return f"FFmpeg exited with code {return_code}: {last_line}"
        if not output_path.is_file() or output_path.stat().st_size == 0:
            return "FFmpeg completed without producing an output file"
        return None

    failure = run_encoder(actual_encoder)
    if failure and actual_encoder == "h264_nvenc":
        output_path.unlink(missing_ok=True)
        on_progress(0.0, f"NVENC failed ({failure}); retrying with libx264")
        actual_encoder = "libx264"
        failure = run_encoder(actual_encoder)
    if failure:
        raise RuntimeError(failure)
    elapsed = time.perf_counter() - started
    on_progress(100.0, "Rendering complete")
    return {"encoder": actual_encoder, "gpu_elapsed_sec": elapsed}
