"""Per-shot clip assembly, final compositing and subtitle burning with ffmpeg."""

from __future__ import annotations

import shutil
from pathlib import Path

from .av import ffmpeg, ffprobe_duration
from .cache import cache_key
from .schema import ComposeConfig, SubtitleStyle
from .subtitles import build_force_style


def _video_args(spec: ComposeConfig) -> list[str]:
    return [
        "-c:v", "libx264",
        "-preset", spec.preset,
        "-crf", str(spec.crf),
        "-pix_fmt", "yuv420p",
    ]


def _audio_args(spec: ComposeConfig) -> list[str]:
    return [
        "-c:a", "aac",
        "-b:a", spec.audio_bitrate,
        "-ar", "48000",
        "-ac", "2",
    ]


def build_shot_clip(
    video: Path,
    audio: Path,
    target: float,
    out: Path,
    lead: float = 0.0,
    spec: ComposeConfig | None = None,
) -> None:
    """Fit the recorded segment and narration to the shot duration and compose spec.

    The video is scaled and letter-padded to ``spec.size``; its last frame is
    cloned when needed. The narration is delayed by ``lead`` and padded with
    silence to the exact ``target`` duration.
    """
    spec = spec or ComposeConfig()
    out.parent.mkdir(parents=True, exist_ok=True)
    vdur = ffprobe_duration(video)
    delta = max(target - vdur, 0.0)
    lead_ms = max(0, round(lead * 1000))

    filter_complex = (
        f"[0:v]tpad=stop_mode=clone:stop_duration={delta:.3f},"
        f"fps={spec.fps},"
        f"scale={spec.width}:{spec.height}:force_original_aspect_ratio=decrease,"
        f"pad={spec.width}:{spec.height}:(ow-iw)/2:(oh-ih)/2:color=black,"
        "setsar=1,format=yuv420p[v];"
        f"[1:a]adelay={lead_ms}:all=1,apad[a]"
    )

    ffmpeg(
        [
            "-i", str(video), "-i", str(audio),
            "-filter_complex", filter_complex,
            "-map", "[v]", "-map", "[a]",
            "-t", f"{target:.3f}",
            *_video_args(spec), *_audio_args(spec),
            str(out.resolve()),
        ]
    )


def clip_cache_key(video: Path, audio: Path, target: float, lead: float, spec: ComposeConfig) -> dict:
    """Cache key for a shot clip; changed sources or compose spec invalidate it."""
    def stamp(path: Path) -> dict:
        stat = Path(path).stat()
        return {"path": str(Path(path).resolve()), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}

    payload = {
        "video": stamp(video),
        "audio": stamp(audio),
        "target": round(float(target), 3),
        "lead": round(float(lead), 3),
        "size": spec.size,
        "fps": spec.fps,
        "crf": spec.crf,
        "preset": spec.preset,
        "audio_bitrate": spec.audio_bitrate,
    }
    return cache_key(payload)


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
            "-movflags", "+faststart",
            str(out.resolve()),
        ],
        cwd=workdir,
    )


def burn_subtitles(
    video: Path,
    srt: Path,
    out: Path,
    style: SubtitleStyle | None = None,
) -> None:
    """Burn an SRT into a video with the configured subtitle style.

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
    force_style = build_force_style(style)
    try:
        ffmpeg(
            [
                "-i", video.name,
                "-vf", f"subtitles={local_srt.name}:force_style='{force_style}'",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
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
