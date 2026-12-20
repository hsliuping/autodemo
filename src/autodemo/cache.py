"""镜头录屏与配音音频的确定性缓存键。"""

from __future__ import annotations

import copy
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path

from .schema import Demo, Shot

META_SUFFIX = ".meta.json"


def package_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except Exception:
        return ""


def browser_version() -> str:
    """Playwright 包版本；Chromium 构建与之绑定。"""
    return package_version("playwright")


def _digest(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def cache_key(payload: dict) -> dict:
    """把任意输入载荷（如 clip 输入）转成缓存键条目。"""
    return {"key": _digest(payload), "inputs": payload}


def _secret_values() -> list[str]:
    values: list[str] = []
    for name, value in os.environ.items():
        upper = name.upper()
        if not value or len(value) < 6:
            continue
        if name == "AUTODEMO_APP_TOKEN" or any(
            word in upper for word in ("TOKEN", "PASSWORD", "PASS", "SECRET", "KEY")
        ):
            values.append(value)
    return sorted(set(values), key=len, reverse=True)


def _redact_secrets(value, secrets: list[str]):
    if isinstance(value, dict):
        return {k: _redact_secrets(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_secrets(v, secrets) for v in value]
    if isinstance(value, str):
        redacted = value
        for secret in secrets:
            if secret and secret in redacted:
                redacted = redacted.replace(secret, "***redacted***")
        return redacted
    return value


def _safe_cache_payload(payload: dict) -> dict:
    """Remove runtime secrets from cache metadata while retaining change fingerprints."""
    safe_payload = copy.deepcopy(payload)
    raw = json.dumps(safe_payload, ensure_ascii=False, default=str)
    secrets = _secret_values()
    fingerprints = sorted(
        hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16]
        for secret in secrets
        if secret in raw
    )
    safe_payload = _redact_secrets(safe_payload, secrets)
    if fingerprints:
        safe_payload["secret_fingerprints"] = fingerprints
    return safe_payload


def artifact_key(
    demo: Demo,
    shot: Shot,
    *,
    browser_version: str = "",
    ffmpeg_version: str = "",
    audio: bool = False,
) -> dict:
    """构建描述单个产物全部影响输入的缓存键。"""
    payload: dict = {
        "platform": demo.platform,
        "base_url": demo.base_url,
        "shot_id": shot.id,
        "narration": shot.narration,
        "steps": shot.steps,
        "fresh_context": shot.fresh_context,
        "continuation": shot.continuation,
        "record_after_ready": shot.record_after_ready,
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
        # 录制行为版本：以 goto 开场的镜头由引擎默认裁掉片头导航遮罩段
        # （见 record.leading_mask_gate_seconds）。旧片段首帧含加载遮罩且尺寸/mtime
        # 不变时会误复用，这里标记失效重录；配音不受影响，不写入 audio 键。
        if (
            not audio
            and not shot.record_after_ready
            and shot.steps
            and isinstance(shot.steps[0], dict)
            and "goto" in shot.steps[0]
        ):
            payload["trim_leading_nav_mask"] = 1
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
    safe_payload = _safe_cache_payload(payload)
    return {"key": _digest(safe_payload), "inputs": safe_payload}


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
    """为旧版本产物回填 meta，保证后续运行能一致地复用。"""
    artifact = Path(artifact)
    if artifact.is_file() and read_meta(artifact) is None:
        write_meta(artifact, key)
