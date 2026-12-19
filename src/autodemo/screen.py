"""Manual screen recording via ffmpeg (for shots that cannot be automated)."""

from __future__ import annotations

from pathlib import Path

from .av import ffmpeg


def record_screen(out: Path, seconds: int, size: str = "1920x1080", fps: int = 30, monitor: int = 0) -> None:
    """Record the physical screen.

    Prefers the DXGI Desktop Duplication filter (ddagrab, ffmpeg 6+); falls
    back to gdigrab (primary monitor only). Stop with --seconds or Ctrl+C.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    w, h = size.split("x")
    try:
        ffmpeg(
            [
                "-filter_complex",
                f"ddagrab=output_idx={monitor}:output_size={w}x{h}:framerate={fps},hwdownload,format=bgra",
                "-t", str(seconds),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                str(out),
            ]
        )
    except Exception:
        ffmpeg(
            [
                "-f", "gdigrab", "-framerate", str(fps),
                "-video_size", size, "-i", "desktop",
                "-t", str(seconds),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                str(out),
            ]
        )
