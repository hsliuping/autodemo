"""Built-in quality checks: blank pages, black frames and silent audio."""

from __future__ import annotations

import io
import re
import shutil
import statistics
import subprocess
import tempfile
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from .av import ffmpeg, ffmpeg_bin, ffprobe_duration, probe_media

BLANK_PAGE = "BLANK_PAGE"
BLACK_FRAME = "BLACK_FRAME"
FREEZE_FRAME = "FREEZE_FRAME"
WHITE_SCREEN = "WHITE_SCREEN"
UNIFORM_FRAME = "UNIFORM_FRAME"
SILENCE = "SILENCE"
AUDIO_MISSING = "AUDIO_MISSING"
AUDIO_TRUNCATED = "AUDIO_TRUNCATED"
SUBTITLE_MISSING = "SUBTITLE_MISSING"
SUBTITLE_COVERAGE = "SUBTITLE_COVERAGE"
CONSOLE_ERROR = "CONSOLE_ERROR"
NETWORK_ERROR = "NETWORK_ERROR"

_BODY_TEXT_JS = "() => document.body ? document.body.innerText.trim() : ''"
_SELECTOR_TEXT_JS = "el => (el.innerText || el.textContent || '').trim()"
_BLACK_RE = re.compile(r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)")
_FREEZE_START_RE = re.compile(r"freeze_start:\s*([\d.]+)")
_FREEZE_END_RE = re.compile(r"freeze_end:\s*([\d.]+)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*([\d.]+)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([\d.]+)")
_SILENCE_DURATION_RE = re.compile(r"silence_duration:\s*([\d.]+)")
_SRT_TIME_RE = re.compile(r"\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->")


@dataclass
class QualityConfig:
    min_text_length: int = 20
    blank_pixel_stddev: float = 5.0
    allow_blank_selectors: list[str] = field(default_factory=list)
    black_frame_ratio: float = 0.02
    min_black_duration: float = 0.5
    freeze_frame_ratio: float = 0.5
    min_freeze_duration: float = 2.0
    uniform_frame_fps: int = 4
    uniform_frame_width: int = 320
    uniform_frame_height: int = 180
    uniform_std_threshold: float = 6.0
    uniform_min_duration: float = 0.5
    uniform_error_duration: float = 2.0
    silence_ratio: float = 0.5
    min_silence_duration: float = 1.0
    audio_truncation_tolerance: float = 0.5
    min_subtitle_coverage: float = 0.9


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

    stddev = _screenshot_stddev(page)
    if stddev is not None and stddev >= config.blank_pixel_stddev:
        # 文本很少但画面有明显图形/色彩变化（图表、图片页等），不视为空白页。
        return findings

    detail = f"页面可见文本长度 {len(text)} 低于阈值 {config.min_text_length}"
    evidence_paths: list[str] = []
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
) -> tuple[list[tuple[float, float]], list[tuple[float, float]], list[tuple[float, float]]]:
    """Return (black segments, silence segments, freeze segments) detected by ffmpeg."""
    video_filter = (
        f"blackdetect=d={config.min_black_duration:g},"
        f"freezedetect=n=-60dB:d={config.min_freeze_duration:g}"
    )
    proc = subprocess.run(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostats",
            "-i",
            str(video),
            "-vf",
            video_filter,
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

    freeze_starts = [float(v) for v in _FREEZE_START_RE.findall(stderr)]
    freeze_ends = [float(v) for v in _FREEZE_END_RE.findall(stderr)]
    freezes: list[tuple[float, float]] = []
    for i, start in enumerate(freeze_starts):
        end = freeze_ends[i] if i < len(freeze_ends) else None
        if end is None:
            try:
                end = ffprobe_duration(video)
            except Exception:
                end = start
        freezes.append((start, max(end, start)))
    return blacks, silences, freezes


def _frame_is_white(image) -> bool:
    """F2：纯白判定——近白像素占比 >90% 且整帧无结构（灰度标准差近 0），避免浅色页误报。"""
    small = image.resize((64, 36))
    pixels = list(small.getdata())
    near_white = sum(1 for p in pixels if min(p[:3]) > 238)
    if near_white / len(pixels) <= 0.9:
        return False
    gray = [(p[0] * 299 + p[1] * 587 + p[2] * 114) // 1000 for p in pixels]
    return statistics.pstdev(gray) < 3.0


def _white_run_finding(
    frames: list[Path], fps: int, shot_id: str, evidence_dir: Path | None
) -> dict:
    """把一段连续纯白帧转成 finding（起止时间 + 代表帧路径）。"""
    start = (int(frames[0].stem[1:]) - 1) / fps
    end = (int(frames[-1].stem[1:]) - 1) / fps
    evidence = [str(frames[len(frames) // 2])]
    if evidence_dir is not None:
        try:
            evidence_dir.mkdir(parents=True, exist_ok=True)
            target = evidence_dir / f"{shot_id}.white-run.jpg"
            shutil.copy2(frames[len(frames) // 2], target)
            evidence = [str(target)]
        except Exception:
            pass
    return make_finding(
        WHITE_SCREEN,
        shot_id,
        f"连续纯白段：{start:.1f}s–{end:.1f}s（{fps}fps 抽帧，{len(frames)} 帧纯白）",
        severity="warning",
        retryable=False,
        evidence=evidence,
        suggested_action="检查应用页首屏加载；可为 demo 配置 page_background 与 ready 遮罩",
    )


def check_white_screen(
    video,
    shot_id: str,
    config: QualityConfig,
    *,
    fps: int = 2,
    min_frames: int = 3,
    evidence_dir: str | Path | None = None,
) -> list[dict]:
    """F2：视频级白屏质检——连续 ≥min_frames 帧纯白/单色即报 WHITE_SCREEN。"""
    try:
        from PIL import Image
    except ImportError:
        return []
    findings: list[dict] = []
    frames_dir = Path(tempfile.mkdtemp(prefix="autodemo-white-"))
    ev_dir = Path(evidence_dir) if evidence_dir is not None else None
    try:
        ffmpeg(
            [
                "-y",
                "-i",
                str(video),
                "-vf",
                f"fps={fps}",
                "-q:v",
                "2",
                str(frames_dir / "f%04d.jpg"),
            ]
        )
        frames = sorted(frames_dir.glob("f*.jpg"))
        run: list[Path] = []
        for frame in frames:
            is_white = False
            try:
                is_white = _frame_is_white(Image.open(frame).convert("RGB"))
            except Exception:
                is_white = False
            if is_white:
                run.append(frame)
            else:
                if len(run) >= min_frames:
                    findings.append(_white_run_finding(run, fps, shot_id, ev_dir))
                run = []
        if len(run) >= min_frames:
            findings.append(_white_run_finding(run, fps, shot_id, ev_dir))
    finally:
        shutil.rmtree(frames_dir, ignore_errors=True)
    return findings


def _uniform_frame_metrics(image) -> tuple[float, tuple[float, float, float]]:
    """Return top-region grayscale stddev and average RGB for a sampled frame.

    裁掉底部 18%，避免烧录字幕/底部页脚给纯色背景人为增加结构方差，与既有
    uniform-scan 的口径保持一致。
    """
    from PIL import ImageStat

    width, height = image.size
    top_height = max(1, int(height * 0.82))
    top = image.crop((0, 0, width, top_height))
    gray = top.convert("L")
    stddev = float(ImageStat.Stat(gray).stddev[0])
    mean = tuple(float(v) for v in ImageStat.Stat(top.convert("RGB")).mean[:3])
    return stddev, (mean[0], mean[1], mean[2])


def _classify_uniform_color(mean: tuple[float, float, float]) -> str:
    r, g, b = mean
    if max(r, g, b) < 70:
        return "dark"
    if min(r, g, b) > 238:
        return "white"
    average = (r + g + b) / 3
    if b >= r and 205 <= average <= 248:
        return "bg-bluegray"
    return f"other-r{r:.0f}-g{g:.0f}-b{b:.0f}"


def _uniform_run_finding(
    run: list[tuple[Path, float, tuple[float, float, float]]],
    fps: int,
    shot_id: str,
    config: QualityConfig,
    evidence_dir: Path | None,
) -> dict:
    first_index = int(run[0][0].stem[1:])
    last_index = int(run[-1][0].stem[1:])
    start = (first_index - 1) / fps
    end = (last_index - 1) / fps + 1 / fps
    duration = max(0.0, end - start)
    min_std = min(item[1] for item in run)
    mean = tuple(round(sum(item[2][i] for item in run) / len(run), 1) for i in range(3))
    color_kind = _classify_uniform_color(mean)  # type: ignore[arg-type]
    evidence: list[str] = []
    middle_frame = run[len(run) // 2][0]
    if evidence_dir is not None:
        try:
            evidence_dir.mkdir(parents=True, exist_ok=True)
            target = evidence_dir / f"{shot_id}.uniform-run.jpg"
            shutil.copy2(middle_frame, target)
            evidence = [str(target)]
        except Exception:
            evidence = []
    severity = "error" if duration >= config.uniform_error_duration else "warning"
    return make_finding(
        UNIFORM_FRAME,
        shot_id,
        (
            f"连续纯色/低结构段：{start:.2f}s–{end:.2f}s（{duration:.2f}s，"
            f"分类={color_kind}，平均 RGB={mean}，最小灰度 std={min_std:.2f}）"
        ),
        severity=severity,
        retryable=False,
        evidence=evidence,
        suggested_action=(
            "确认整页导航已配置 ready 判据和加载遮罩，或开启 record_after_ready 裁剪加载段；"
            "若为合法静态卡，请增加文字/卡片对比或在质检配置中调整阈值"
        ),
    )


def check_uniform_frame(
    video,
    shot_id: str,
    config: QualityConfig,
    *,
    evidence_dir: str | Path | None = None,
) -> list[dict]:
    """Detect flat colored gaps such as SPA navigation background #e6ebf4."""
    try:
        from PIL import Image
    except ImportError:
        return []

    findings: list[dict] = []
    frames_dir = Path(tempfile.mkdtemp(prefix="autodemo-uniform-"))
    ev_dir = Path(evidence_dir) if evidence_dir is not None else None
    fps = max(1, int(config.uniform_frame_fps))
    width = max(16, int(config.uniform_frame_width))
    height = max(16, int(config.uniform_frame_height))
    try:
        ffmpeg(
            [
                "-y",
                "-i",
                str(video),
                "-vf",
                f"fps={fps},scale={width}:{height}",
                "-q:v",
                "2",
                str(frames_dir / "u%04d.jpg"),
            ]
        )
        run: list[tuple[Path, float, tuple[float, float, float]]] = []
        for frame in sorted(frames_dir.glob("u*.jpg")):
            try:
                image = Image.open(frame).convert("RGB")
                stddev, mean = _uniform_frame_metrics(image)
            except Exception:
                stddev, mean = float("inf"), (0.0, 0.0, 0.0)
            if stddev < config.uniform_std_threshold:
                run.append((frame, stddev, mean))
            else:
                if run and len(run) / fps >= config.uniform_min_duration:
                    findings.append(_uniform_run_finding(run, fps, shot_id, config, ev_dir))
                run = []
        if run and len(run) / fps >= config.uniform_min_duration:
            findings.append(_uniform_run_finding(run, fps, shot_id, config, ev_dir))
    finally:
        shutil.rmtree(frames_dir, ignore_errors=True)
    return findings


def check_video_quality(
    video,
    shot_id: str,
    config: QualityConfig,
    *,
    narration_window: tuple[float, float] | None = None,
    allow_freeze: bool = False,
) -> list[dict]:
    """Detect black frames, frozen video, missing/truncated audio and silence."""
    video = Path(video)
    findings: list[dict] = []
    try:
        duration = ffprobe_duration(video)
    except Exception:
        return findings
    if duration <= 0:
        return findings

    blacks, silences, freezes = _analyze_media(video, config)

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

    if freezes:
        freeze_time = sum(end - start for start, end in freezes)
        ratio = freeze_time / duration
        if ratio >= config.freeze_frame_ratio:
            spans = ", ".join(f"{s:.1f}-{e:.1f}s" for s, e in freezes[:5])
            findings.append(
                make_finding(
                    FREEZE_FRAME,
                    shot_id,
                    (
                        f"（图卡/读屏豁免）成片存在长时间静止画面：占比 {ratio:.0%}"
                        f"（{freeze_time:.1f}s / {duration:.1f}s），冻结区间 {spans}"
                        if allow_freeze
                        else f"成片存在长时间静止画面：占比 {ratio:.0%}（{freeze_time:.1f}s / {duration:.1f}s），冻结区间 {spans}"
                    ),
                    severity="info" if allow_freeze else "warning",
                    retryable=False,
                    suggested_action=(
                        "图卡/读屏镜头默认豁免，可设 allow_freeze: true 显式声明"
                        if allow_freeze
                        else "确认页面是否卡住或长时间未变化；静态讲解页可提高 "
                        "demo.quality.freeze_frame_ratio 或 min_freeze_duration，"
                        "或给镜头设 allow_freeze: true"
                    ),
                )
            )

    try:
        media = probe_media(video)
    except Exception:
        media = {}
    has_audio = media.get("has_audio")

    if narration_window is not None:
        lo, hi = narration_window
        if hi - lo > config.audio_truncation_tolerance:
            if has_audio is False:
                findings.append(
                    make_finding(
                        AUDIO_MISSING,
                        shot_id,
                        f"成片缺少音轨，旁白窗口 {lo:.1f}-{hi:.1f}s 无配音",
                        suggested_action="检查 TTS 配音是否生成成功，重新执行 voice 或 build --force",
                    )
                )
            elif duration + config.audio_truncation_tolerance < hi:
                findings.append(
                    make_finding(
                        AUDIO_TRUNCATED,
                        shot_id,
                        f"成片时长 {duration:.1f}s 短于旁白窗口结束点 {hi:.1f}s，音频可能被截断",
                        suggested_action="检查配音文件时长与合成目标时长，必要时重新配音并重跑该镜头",
                    )
                )

    if not silences or has_audio is False:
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


def _normalize_text(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum()).lower()


def _srt_cues_text(srt_path: Path) -> str:
    lines: list[str] = []
    for line in srt_path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.isdigit() or _SRT_TIME_RE.search(stripped):
            continue
        lines.append(stripped)
    return " ".join(lines)


def check_subtitles(
    srt_path: str | Path,
    shot_id: str,
    narration: str,
    config: QualityConfig,
    *,
    evidence: list[str] | None = None,
) -> list[dict]:
    """Check that SRT exists, has cues, and covers the shot narration text."""
    srt = Path(srt_path)
    evidence_paths = [str(srt)] if srt.is_file() and evidence is None else list(evidence or [])
    if not srt.is_file():
        return [
            make_finding(
                SUBTITLE_MISSING,
                shot_id,
                f"字幕文件不存在：{srt}",
                evidence=evidence_paths,
                suggested_action="检查配音与字幕后处理是否执行成功，重新运行 build",
            )
        ]
    cues_text = _normalize_text(_srt_cues_text(srt))
    if not cues_text:
        return [
            make_finding(
                SUBTITLE_MISSING,
                shot_id,
                f"字幕文件没有任何字幕条目：{srt}",
                evidence=evidence_paths,
                suggested_action="检查 narrations 是否为空以及字幕切分逻辑，重新运行 build",
            )
        ]

    needle = _normalize_text(narration)
    if not needle:
        return []
    matcher = SequenceMatcher(None, needle, cues_text, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    coverage = matched / len(needle)
    if coverage < config.min_subtitle_coverage:
        return [
            make_finding(
                SUBTITLE_COVERAGE,
                shot_id,
                f"旁白文本在字幕中覆盖率 {coverage:.0%}，低于阈值 {config.min_subtitle_coverage:.0%}",
                evidence=evidence_paths,
                suggested_action="检查该镜头旁白是否被字幕切分遗漏，重新运行 build 生成 SRT",
            )
        ]
    return []


def check_page_diagnostics(
    diag: dict,
    shot_id: str,
    *,
    evidence: list[str] | None = None,
) -> list[dict]:
    """Turn collected browser console/page errors and failed requests into findings."""
    findings: list[dict] = []
    evidence_paths = [str(item) for item in (evidence or [])]

    console_errors = [
        item
        for item in diag.get("console", [])
        if str(item.get("type", "")).lower() in {"error", "assert"}
    ]
    page_errors = [str(item) for item in diag.get("pageerror", [])]
    if console_errors or page_errors:
        samples = [str(item.get("text", "")) for item in console_errors[:3]]
        samples.extend(page_errors[:3])
        samples = [sample for sample in samples if sample]
        findings.append(
            make_finding(
                CONSOLE_ERROR,
                shot_id,
                f"页面出现控制台错误/未捕获异常：{'; '.join(samples)[:300]}",
                severity="warning",
                retryable=False,
                evidence=evidence_paths,
                suggested_action="查看证据 console.log；若为第三方脚本噪音可忽略，否则修复页面错误后重录该镜头",
            )
        )

    failed = list(diag.get("failed_requests", [])) + list(diag.get("request_failed", []))
    if failed:
        samples = []
        for item in failed[:3]:
            if "status" in item:
                samples.append(f"{item.get('status')} {item.get('url', '')}")
            else:
                samples.append(f"{item.get('failure', 'request failed')} {item.get('url', '')}")
        findings.append(
            make_finding(
                NETWORK_ERROR,
                shot_id,
                f"页面有失败的网络请求：{'; '.join(samples)[:300]}",
                severity="warning",
                retryable=False,
                evidence=evidence_paths,
                suggested_action="查看证据 network.json；确认接口是否可用，必要时修复环境或 mock 后重录",
            )
        )
    return findings
