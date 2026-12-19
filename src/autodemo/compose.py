"""Per-shot clip assembly and final compositing with ffmpeg."""

from __future__ import annotations

import shutil
from pathlib import Path

from .av import ffmpeg, ffprobe_duration

VIDEO_CODEC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
AUDIO_CODEC = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]


def build_shot_clip(
    video: Path,
    audio: Path,
    target: float,
    out: Path,
    lead: float = 0.0,
) -> None:
    """Fit the recorded segment and narration to the shot duration.

    The video's last frame is cloned when needed; the narration is delayed by
    ``lead`` and padded with silence to the exact ``target`` duration.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    vdur = ffprobe_duration(video)
    delta = max(target - vdur, 0.0)
    lead_ms = max(0, round(lead * 1000))

    filter_complex = (
        f"[0:v]tpad=stop_mode=clone:stop_duration={delta:.3f},"
        "fps=30,format=yuv420p[v];"
        f"[1:a]adelay={lead_ms}:all=1,apad[a]"
    )

    ffmpeg(
        [
            "-i", str(video), "-i", str(audio),
            "-filter_complex", filter_complex,
            "-map", "[v]", "-map", "[a]",
            "-t", f"{target:.3f}",
            *VIDEO_CODEC, *AUDIO_CODEC,
            str(out.resolve()),
        ]
    )


def concat_clips(clips: list[Path], out: Path, workdir: Path) -> None:
    workdir.mkdir(parents=True, exist_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    list_file = workdir / "concat.txt"
    list_file.write_text(
        "\n".join(f"file '{clip.name}'" for clip in clips), encoding="utf-8"
    )
    ffmpeg(
        [
            "-f", "concat", "-safe", "0",
            "-i", list_file.name,
            "-c", "copy",
            str(out.resolve()),
        ],
        cwd=workdir,
    )


def burn_subtitles(video: Path, srt: Path, out: Path, font: str = "Microsoft YaHei") -> None:
    """Burn an SRT into a video.

    ffmpeg's subtitles filter is sensitive to Windows drive colons in paths.
    Copy the SRT next to the video and run ffmpeg with that directory as cwd,
    while passing an absolute output path.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    workdir = video.parent
    workdir.mkdir(parents=True, exist_ok=True)
    local_srt = workdir / f".{video.stem}.burn.srt"
    shutil.copy2(srt, local_srt)

    # libass scales script-resolution coordinates to the output frame, so these
    # modest values remain proportional at both 720p and 1080p.
    style = (
        f"FontName={font},FontSize=14,Outline=1,Shadow=0,"
        "MarginL=40,MarginR=40,MarginV=18"
    )
    try:
        ffmpeg(
            [
                "-i", video.name,
                "-vf", f"subtitles={local_srt.name}:force_style='{style}'",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-c:a", "copy",
                str(out.resolve()),
            ],
            cwd=workdir,
        )
    finally:
        try:
            local_srt.unlink()
        except FileNotFoundError:
            pass
