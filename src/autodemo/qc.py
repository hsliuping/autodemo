"""Built-in quality checks: blank pages, black frames and silent audio."""

from __future__ import annotations

import io
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .av import ffmpeg_bin, ffprobe_duration, probe_media

BLANK_PAGE = "BLANK_PAGE"
BLACK_FRAME = "BLACK_FRAME"
SILENCE = "SILENCE"

_BODY_TEXT_JS = "() => document.body ? document.body.innerText.trim() : ''"
_SELECTOR_TEXT_JS = "el => (el.innerText || el.textContent || '').trim()"
_BLACK_RE = re.compile(r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*([\d.]+)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([\d.]+)")
_SILENCE_DURATION_RE = re.compile(r"silence_duration:\s*([\d.]+)")


@dataclass
class QualityConfig:
    min_text_length: int = 20
    blank_pixel_stddev: float = 5.0
    allow_blank_selectors: list[str] = field(default_factory=list)
    black_frame_ratio: float = 0.02
    min_black_duration: float = 0.5
    silence_ratio: float = 0.5
    min_silence_duration: float = 1.0


def make_finding(
    code: str,
    shot_id: str,
    message: str,
    *,
    severity: str = "error",
    step_index: int | None = None,
    evidence: list[str] | None = None,
    retryable: bool = True,
    suggested_action: str = "",
) -> dict:
    """Build one machine-readable quality finding."""
    return {
        "severity": severity,
        "code": code,
        "shot_id": shot_id,
        "step_index": step_index,
        "message": message,
        "evidence": [str(item) for item in (evidence or [])],
        "retryable": retryable,
        "suggested_action": suggested_action,
    }


def _selector_text(page, selector: str) -> str:
    try:
        return str(page.eval_on_selector(selector, _SELECTOR_TEXT_JS) or "")
    except Exception:
        return ""


def _screenshot_stddev(page) -> float | None:
    """Grayscale standard deviation of the current page; None when PIL is absent."""
    try:
        from PIL import Image, ImageStat
    except ImportError:
        return None
    try:
        png = page.screenshot()
        if not png:
            return None
        gray = Image.open(io.BytesIO(png)).convert("L")
        return float(ImageStat.Stat(gray).stddev[0])
    except Exception:
        return None


def check_blank_page(
    page,
    shot_id: str,
    config: QualityConfig,
    *,
    step_index: int | None = None,
    evidence_dir: str | Path | None = None,
) -> list[dict]:
    """Flag a recorded page with almost no visible text and a flat screenshot."""
    findings: list[dict] = []
    try:
        text = str(page.evaluate(_BODY_TEXT_JS) or "").strip()
    except Exception:
        text = ""

    if len(text) >= config.min_text_length:
        return findings
    if any(
        len(_selector_text(page, selector).strip()) >= config.min_text_length
        for selector in config.allow_blank_selectors
    ):
        return findings

    detail = f"页面可见文本长度 {len(text)} 低于阈值 {config.min_text_length}"
    evidence_paths: list[str] = []
    stddev = _screenshot_stddev(page)
    if stddev is not None:
        detail += f"；截图灰度标准差 {stddev:.1f} 低于 {config.blank_pixel_stddev}"
        if evidence_dir is not None:
            try:
                target = Path(evidence_dir) / f"{shot_id}.blank.png"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(page.screenshot())
                evidence_paths.append(str(target))
            except Exception:
                pass

    findings.append(
        make_finding(
            BLANK_PAGE,
            shot_id,
            detail,
            step_index=step_index,
            evidence=evidence_paths,
            suggested_action=(
                "确认页面是否加载完成；若为合法空状态，"
                "在 demo.quality.allow_blank_selectors 声明承载内容的选择器"
            ),
        )
    )
    return findings


def _analyze_media(
    video: Path, config: QualityConfig
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Return (black segments, silence segments) detected by ffmpeg."""
    proc = subprocess.run(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostats",
            "-i",
            str(video),
            "-vf",
            f"blackdetect=d={config.min_black_duration:g}",
            "-af",
            f"silencedetect=noise=-60dB:d={config.min_silence_duration:g}",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    )
    stderr = proc.stderr or ""

    blacks = [(float(a), float(b)) for a, b, _ in _BLACK_RE.findall(stderr)]
    starts = [float(v) for v in _SILENCE_START_RE.findall(stderr)]
    ends = [float(v) for v in _SILENCE_END_RE.findall(stderr)]
    durations = [float(v) for v in _SILENCE_DURATION_RE.findall(stderr)]
    silences: list[tuple[float, float]] = []
    for i, start in enumerate(starts):
        end = ends[i] if i < len(ends) else start + (durations[i] if i < len(durations) else 0.0)
        silences.append((start, max(end, start)))
    return blacks, silences


def check_video_quality(
    video,
    shot_id: str,
    config: QualityConfig,
    *,
    narration_window: tuple[float, float] | None = None,
) -> list[dict]:
    """Detect black frames and narration-window silence in a composed clip."""
    video = Path(video)
    findings: list[dict] = []
    try:
        duration = ffprobe_duration(video)
    except Exception:
        return findings
    if duration <= 0:
        return findings

    blacks, silences = _analyze_media(video, config)

    if blacks:
        black_time = sum(end - start for start, end in blacks)
        ratio = black_time / duration
        if ratio >= config.black_frame_ratio:
            spans = ", ".join(f"{s:.1f}-{e:.1f}s" for s, e in blacks[:5])
            findings.append(
                make_finding(
                    BLACK_FRAME,
                    shot_id,
                    f"成片存在黑帧：占比 {ratio:.0%}（{black_time:.1f}s / {duration:.1f}s），黑场区间 {spans}",
                    suggested_action="检查录制画面是否全黑（窗口未前置/录屏失败），更新素材后重跑该镜头",
                )
            )

    if not silences:
        return findings
    try:
        has_audio = bool(probe_media(video).get("has_audio"))
    except Exception:
        has_audio = True
    if not has_audio:
        return findings

    if narration_window is not None:
        lo, hi = narration_window
        window = max(hi - lo, 0.0)
        silent = sum(max(0.0, min(end, hi) - max(start, lo)) for start, end in silences)
    else:
        window = duration
        silent = sum(end - start for start, end in silences)
    if window <= 0:
        return findings

    ratio = silent / window
    if ratio >= config.silence_ratio:
        spans = ", ".join(f"{s:.1f}-{e:.1f}s" for s, e in silences[:5])
        findings.append(
            make_finding(
                SILENCE,
                shot_id,
                f"旁白窗口内静音占比 {ratio:.0%}（{silent:.1f}s / {window:.1f}s），静音区间 {spans}",
                suggested_action="检查 TTS 配音是否生成成功、音频是否被截断，必要时 --force 重新配音",
            )
        )
    return findings
