"""Thin wrappers around ffmpeg / ffprobe."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


def ffmpeg_bin() -> str:
    return os.environ.get("AUTODEMO_FFMPEG_BIN") or shutil.which("ffmpeg") or "ffmpeg"


def ffprobe_bin() -> str:
    return os.environ.get("AUTODEMO_FFPROBE_BIN") or shutil.which("ffprobe") or "ffprobe"


def resolve_tool(name: str) -> str | None:
    env_name = f"AUTODEMO_{name.upper()}_BIN"
    configured = os.environ.get(env_name)
    if configured:
        candidate = Path(configured)
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(configured)
        return found
    return shutil.which(name)


def ensure_tool(name: str, hint: str = "") -> str:
    resolved = resolve_tool(name)
    if resolved is None:
        msg = f"未找到 {name}，请先安装"
        if hint:
            msg += f"（{hint}）"
        raise SystemExit(msg)
    return resolved


def ffprobe_duration(path: str | Path) -> float:
    out = subprocess.run(
        [
            ffprobe_bin(), "-v", "error", "-show_entries", "format=duration",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    return float(json.loads(out.stdout)["format"]["duration"])


def probe_media(path: str | Path) -> dict[str, Any]:
    """Return duration and stream presence information for a media file."""
    out = subprocess.run(
        [
            ffprobe_bin(), "-v", "error",
            "-show_entries", "format=duration:stream=codec_type",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    data = json.loads(out.stdout)
    streams = data.get("streams") or []
    return {
        "duration": float((data.get("format") or {}).get("duration") or 0.0),
        "has_video": any(s.get("codec_type") == "video" for s in streams),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def ffmpeg_version() -> str:
    """First line of `ffmpeg -version`, used in cache keys; '' when unavailable."""
    try:
        out = subprocess.run(
            [ffmpeg_bin(), "-version"], capture_output=True, text=True, timeout=15,
        )
    except Exception:
        return ""
    text = out.stdout or out.stderr or ""
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def ffmpeg(args: list[str], cwd: str | Path | None = None) -> None:
    subprocess.run(
        [ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error", *args],
        check=True, cwd=str(cwd) if cwd else None,
    )
