"""Thin wrappers around ffmpeg / ffprobe."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sysconfig
from pathlib import Path
from typing import Any

_TOOL_NAMES = {"ffmpeg": ("ffmpeg", "ffmpeg.exe"), "ffprobe": ("ffprobe", "ffprobe.exe")}
_INSTALL_HINT = (
    "未找到 {name}，请先安装：winget install Gyan.FFmpeg，"
    "或设置环境变量 AUTODEMO_{env}_BIN 指向可执行文件"
)


def _find_in_site_packages(name: str) -> str | None:
    """F11：在 site-packages（含 .venv）常见目录里探测 ffmpeg/ffprobe。"""
    exe_names = _TOOL_NAMES.get(name, (name, f"{name}.exe"))
    roots: list[Path] = []
    try:
        paths = sysconfig.get_paths()
        for key in ("purelib", "platlib"):
            value = paths.get(key)
            if value:
                roots.append(Path(value))
    except Exception:
        pass
    # 常见 bundled 位置：pip 包 ffmpeg/binaries/bin、imageio_ffmpeg/binaries
    patterns = (
        "ffmpeg/binaries/bin",
        "ffmpeg/binaries",
        "ffmpeg_binaries/bin",
        "imageio_ffmpeg/binaries",
        "static_ffmpeg/bin",
    )
    for root in roots:
        if not root.is_dir():
            continue
        for pattern in patterns:
            folder = root / pattern
            if not folder.is_dir():
                continue
            for exe in exe_names:
                candidate = folder / exe
                if candidate.is_file():
                    return str(candidate)
            for candidate in sorted(folder.glob(f"{name}*")):
                if candidate.is_file() and candidate.suffix.lower() in {"", ".exe"}:
                    return str(candidate)
    return None


def _find_via_imageio(name: str) -> str | None:
    """F11：imageio-ffmpeg 内置 ffmpeg 可执行文件（仅 ffmpeg）。"""
    if name != "ffmpeg":
        return None
    try:
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        return exe if exe and Path(exe).is_file() else None
    except Exception:
        return None


def resolve_tool(name: str) -> str | None:
    """按序探测：环境变量 → PATH → imageio-ffmpeg → site-packages 常见路径。"""
    env_name = f"AUTODEMO_{name.upper()}_BIN"
    configured = os.environ.get(env_name)
    if configured:
        candidate = Path(configured)
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(configured)
        if found:
            return found
    found = shutil.which(name)
    if found:
        return found
    found = _find_via_imageio(name)
    if found:
        return found
    return _find_in_site_packages(name)


def ensure_tool(name: str, hint: str = "") -> str:
    resolved = resolve_tool(name)
    if resolved is None:
        msg = _INSTALL_HINT.format(name=name, env=name.upper())
        if hint:
            msg += f"（{hint}）"
        raise SystemExit(msg)
    return resolved


def ffmpeg_bin() -> str:
    return os.environ.get("AUTODEMO_FFMPEG_BIN") or resolve_tool("ffmpeg") or "ffmpeg"


def ffprobe_bin() -> str:
    return os.environ.get("AUTODEMO_FFPROBE_BIN") or resolve_tool("ffprobe") or "ffprobe"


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
