"""Deterministic cache keys for recorded shots and synthesized audio."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
from pathlib import Path

from .schema import Demo, Shot

META_SUFFIX = ".meta.json"


def package_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except Exception:
        return ""


def browser_version() -> str:
    """Playwright package version; Chromium build is pinned to it."""
    return package_version("playwright")


def _digest(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def cache_key(payload: dict) -> dict:
    """Build a cache key entry from an arbitrary input payload (e.g. clip inputs)."""
    return {"key": _digest(payload), "inputs": payload}


def artifact_key(
    demo: Demo,
    shot: Shot,
    *,
    browser_version: str = "",
    ffmpeg_version: str = "",
    audio: bool = False,
) -> dict:
    """Build the cache key describing every input that shapes one artifact."""
    payload: dict = {
        "platform": demo.platform,
        "base_url": demo.base_url,
        "shot_id": shot.id,
        "narration": shot.narration,
        "steps": shot.steps,
        "fresh_context": shot.fresh_context,
        "continuation": shot.continuation,
    }
    if demo.platform == "web":
        payload["viewport"] = {
            "width": demo.viewport.width,
            "height": demo.viewport.height,
        }
        payload["browser_version"] = browser_version
        payload["cursor_highlight"] = demo.cursor_highlight
        payload["mask_selectors"] = demo.mask_selectors
        payload["page_background"] = demo.page_background
        # 镜头级 freeze_animations 覆盖进 key，避免开关切换后误复用旧片段
        payload["freeze_animations"] = (
            shot.freeze_animations if shot.freeze_animations is not None else demo.freeze_animations
        )
        payload["setup"] = demo.setup
        payload["shared_setup"] = demo.shared_setup
        payload["fingerprint"] = demo.fingerprint
    else:
        payload["window"] = demo.window
        payload["desktop"] = {
            "size": demo.desktop.size,
            "fps": demo.desktop.fps,
            "monitor": demo.desktop.monitor,
        }
        payload["ffmpeg_version"] = ffmpeg_version
    if audio:
        payload["voice"] = demo.voice
        payload["rate"] = demo.rate
    return {"key": _digest(payload), "inputs": payload}


def meta_path(artifact: str | Path) -> Path:
    return Path(artifact).with_name(Path(artifact).stem + META_SUFFIX)


def write_meta(artifact: str | Path, meta: dict) -> Path:
    target = meta_path(artifact)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def read_meta(artifact: str | Path) -> dict | None:
    target = meta_path(artifact)
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def is_reusable(artifact: str | Path, key: dict) -> bool:
    """True when the artifact exists and its meta either matches or is absent.

    Legacy artifacts recorded before cache keys existed have no meta file; they
    are trusted once and backfilled via ``mark_reused`` so later runs compare
    against a real key.
    """
    artifact = Path(artifact)
    if not artifact.is_file():
        return False
    if not meta_path(artifact).exists():
        return True
    meta = read_meta(artifact)
    if not meta or "key" not in meta:
        return False
    return meta.get("key") == key.get("key")


def mark_reused(artifact: str | Path, key: dict) -> None:
    """Backfill meta for legacy artifacts so later runs reuse them consistently."""
    artifact = Path(artifact)
    if artifact.is_file() and read_meta(artifact) is None:
        write_meta(artifact, key)
