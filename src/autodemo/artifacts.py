"""Multi-format deliverables exported from one built demo.

From the same action graph (demo.yaml) and built media this module derives:

- keyframes: one representative frame per shot (ffmpeg seek + 1 frame)
- cover: title card composed from the first keyframe (Pillow)
- cards: one illustrated text card per shot (Pillow)
- pptx: widescreen deck, one slide per shot with speaker notes
- transcript.md: chapters + full narration
- manifest.json: machine-readable index of every artifact + chapter timeline

Optional dependencies: ``python-pptx`` and ``Pillow`` (extra ``artifacts``).
Missing dependencies raise ``RuntimeError`` with an install hint (``TOOL``).
"""

from __future__ import annotations

import importlib.util
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .av import ensure_tool, ffmpeg, ffprobe_duration, probe_media
from .schema import Demo

NAVY = (14, 27, 51)
NAVY_LIGHT = (24, 42, 76)
GOLD = (232, 194, 104)
WHITE = (245, 245, 245)
MUTED = (158, 172, 198)

CARD_SIZE = (1920, 1080)
_FONT_NAMES_BOLD = ("msyhbd.ttc", "msyhbd.ttf", "simhei.ttf", "Dengb.ttf", "NotoSansCJK-Bold.ttc")
_FONT_NAMES_REGULAR = ("msyh.ttc", "msyh.ttf", "simhei.ttf", "Deng.ttf", "NotoSansCJK-Regular.ttc")
_FONT_DIRS = (
    Path("C:/Windows/Fonts"),
    Path("/usr/share/fonts/opentype/noto"),
    Path("/usr/share/fonts/truetype"),
    Path("/System/Library/Fonts"),
)


def _require_optional(module_name: str, pip_name: str, used_for: str) -> None:
    if importlib.util.find_spec(module_name) is None:
        raise RuntimeError(
            f"缺少可选依赖 {pip_name}，{used_for}；请执行 pip install -e \".[artifacts]\""
        )


def _load_report(report_path: Path | None) -> dict[str, Any]:
    if report_path is None or not report_path.is_file():
        return {}
    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _resolve_video(
    demo: Demo, work: Path, video: Path | None, report: dict[str, Any]
) -> Path | None:
    candidates: list[Path] = []
    if video is not None:
        candidates.append(video)
    if report.get("output"):
        candidates.append(Path(str(report["output"])))
    candidates.extend(
        [
            work / f"{demo.name}.mp4",
            Path("dist") / f"{demo.name}.mp4",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    if video is not None:
        raise FileNotFoundError(f"未找到指定视频：{video}")
    return None


def _shot_title(narration: str, max_chars: int = 18) -> str:
    text = re.split(r"[。！？；：，、\n]", narration.strip(), 1)[0].strip()
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"
    return text or narration.strip()[:max_chars]


def _fmt_ts(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _local_media(work: Path, idx: int, shot_id: str) -> Path | None:
    stem = f"{idx:02d}-{shot_id}"
    for candidate in (
        work / "clips" / f"{stem}.mp4",
        work / "shots" / f"{stem}.webm",
        work / "shots" / f"{stem}.mp4",
    ):
        if candidate.is_file():
            return candidate
    return None


def _timeline(demo: Demo, work: Path, report: dict[str, Any]) -> list[dict[str, Any]]:
    """Per-shot timeline: start/duration/audio window plus a per-shot fallback source."""
    report_shots = {
        str(entry.get("id")): entry
        for entry in report.get("shots") or []
        if isinstance(entry, dict) and entry.get("id")
    }
    shots: list[dict[str, Any]] = []
    cursor = 0.0
    for idx, shot in enumerate(demo.shots, 1):
        entry = report_shots.get(shot.id) or {}
        source = _local_media(work, idx, shot.id)
        audio_duration = entry.get("audio_duration")
        if not isinstance(audio_duration, (int, float)):
            audio_duration = None

        duration = entry.get("target_duration")
        if not isinstance(duration, (int, float)) or duration <= 0:
            if source is not None:
                duration = ffprobe_duration(source)
            elif audio_duration is not None:
                duration = demo.lead + float(audio_duration) + demo.tail
            else:
                raise FileNotFoundError(
                    f"镜头 {shot.id} 缺少时长信息：请先运行 autodemo build，"
                    f"或确保 {work / 'clips'} 中存在该镜头素材"
                )
        shots.append(
            {
                "index": idx,
                "id": shot.id,
                "title": _shot_title(shot.narration),
                "narration": shot.narration,
                "start": round(cursor, 3),
                "duration": float(duration),
                "end": round(cursor + float(duration), 3),
                "audio_duration": audio_duration,
                "source": source,
            }
        )
        cursor += float(duration)
    return shots


def _extract_frame(video: Path, at: float, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg(["-ss", f"{max(at, 0.0):.3f}", "-i", str(video), "-frames:v", "1", str(out)])


def _font(size: int, bold: bool = False):
    from PIL import ImageFont

    names = _FONT_NAMES_BOLD if bold else _FONT_NAMES_REGULAR
    for directory in _FONT_DIRS:
        for name in names:
            candidate = directory / name
            if candidate.is_file():
                return ImageFont.truetype(str(candidate), size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _wrap(text: str, font, max_width: float) -> list[str]:
    lines: list[str] = []
    line = ""
    for ch in text:
        if ch == "\n":
            lines.append(line)
            line = ""
            continue
        if font.getlength(line + ch) <= max_width or not line:
            line += ch
        else:
            lines.append(line)
            line = ch
    if line:
        lines.append(line)
    return lines


def _draw_lines(draw, x: float, y: float, lines: list[str], font, fill, line_height: int) -> float:
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += line_height
    return y


def _fit_image(src: Path, box_w: int, box_h: int):
    from PIL import Image

    with Image.open(src) as raw:
        img = raw.convert("RGB")
    scale = min(box_w / img.width, box_h / img.height)
    size = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
    return img.resize(size)


def _make_cover(
    src: Path,
    out: Path,
    title: str,
    subtitle: str,
    footer: str,
) -> None:
    from PIL import Image, ImageDraw, ImageFilter

    with Image.open(src) as raw:
        base = raw.convert("RGBA")
    blurred = base.filter(ImageFilter.GaussianBlur(radius=max(8, base.width // 90)))
    overlay = Image.new("RGBA", base.size, (8, 15, 30, 165))
    img = Image.alpha_composite(blurred, overlay).convert("RGB")
    draw = ImageDraw.Draw(img)
    width, height = img.size

    title_font = _font(max(28, min(96, width // 14)), bold=True)
    sub_font = _font(max(18, min(44, width // 30)))
    foot_font = _font(max(14, min(30, width // 48)))

    margin = max(40, width // 20)
    title_lines = _wrap(title, title_font, width - margin * 2)
    sub_lines = _wrap(subtitle, sub_font, width - margin * 2) if subtitle else []
    title_step = title_font.size + 16
    sub_step = sub_font.size + 10
    total = len(title_lines) * title_step + (len(sub_lines) * sub_step + 18 if sub_lines else 0)
    y = max(40, int(height * 0.46 - total / 2))
    y = _draw_lines(draw, margin, y, title_lines, title_font, WHITE, title_step)
    y += 18
    if sub_lines:
        _draw_lines(draw, margin, y, sub_lines, sub_font, GOLD, sub_step)

    if footer:
        draw.line([(margin, height - margin - 34), (width - margin, height - margin - 34)], fill=GOLD, width=2)
        draw.text((margin, height - margin - 26), footer, font=foot_font, fill=MUTED)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)


def _make_card(
    src: Path,
    out: Path,
    *,
    index: int,
    shot_id: str,
    title: str,
    narration: str,
    time_range: str,
) -> None:
    from PIL import Image, ImageDraw

    width, height = CARD_SIZE
    img = Image.new("RGB", (width, height), NAVY)
    draw = ImageDraw.Draw(img)

    # Left: framed keyframe.
    box_x, box_y, box_w, box_h = 48, 196, 1180, 664
    fitted = _fit_image(src, box_w, box_h)
    paste_x = box_x + (box_w - fitted.width) // 2
    paste_y = box_y + (box_h - fitted.height) // 2
    img.paste(fitted, (paste_x, paste_y))
    draw.rectangle(
        [paste_x - 3, paste_y - 3, paste_x + fitted.width + 2, paste_y + fitted.height + 2],
        outline=GOLD,
        width=3,
    )

    # Header above the frame.
    idx_font = _font(72, bold=True)
    draw.text((box_x, 34), f"{index:02d}", font=idx_font, fill=GOLD)

    # Right column: title + narration.
    col_x = box_x + box_w + 42
    col_w = width - col_x - 48
    title_font = _font(44, bold=True)
    body_font = _font(28)
    y = box_y - 4
    title_lines = _wrap(title, title_font, col_w)[:4]
    y = _draw_lines(draw, col_x, y, title_lines, title_font, WHITE, title_font.size + 14)
    y += 18
    draw.line([(col_x, y), (col_x + col_w, y)], fill=GOLD, width=2)
    y += 24
    body_lines = _wrap(narration, body_font, col_w)
    max_lines = max(1, (height - 170 - y) // (body_font.size + 16))
    if len(body_lines) > max_lines:
        body_lines = body_lines[:max_lines]
        body_lines[-1] = body_lines[-1][:-1] + "…"
    _draw_lines(draw, col_x, y, body_lines, body_font, MUTED, body_font.size + 16)

    # Footer.
    foot_font = _font(26)
    draw.line([(48, height - 76), (width - 48, height - 76)], fill=NAVY_LIGHT, width=2)
    draw.text((48, height - 62), f"{shot_id} · {time_range}", font=foot_font, fill=GOLD)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)


def _set_bg(slide, rgb: tuple[int, int, int]) -> None:
    from pptx.dml.color import RGBColor

    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = RGBColor(*rgb)


def _add_text(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    text: str,
    *,
    size: int = 18,
    color: tuple[int, int, int] = WHITE,
    bold: bool = False,
    align=None,
):
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    frame = box.text_frame
    frame.word_wrap = True
    paragraph = frame.paragraphs[0]
    if align is not None:
        paragraph.alignment = align
    run = paragraph.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor(*color)
    run.font.name = "Microsoft YaHei"
    return box


def _build_pptx(
    out: Path,
    *,
    title: str,
    subtitle: str,
    cover: Path,
    shots: list[dict[str, Any]],
    total_duration: float,
) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    slide_w = 13.333

    # 1) Cover slide: full-bleed cover image.
    cover_slide = prs.slides.add_slide(blank)
    cover_slide.shapes.add_picture(str(cover), 0, 0, width=prs.slide_width, height=prs.slide_height)
    cover_slide.notes_slide.notes_text_frame.text = (
        f"{title}\n{subtitle}\n共 {len(shots)} 个镜头 · 时长 {_fmt_ts(total_duration)}"
    )

    # 2) Agenda slide: chapter timeline.
    agenda = prs.slides.add_slide(blank)
    _set_bg(agenda, NAVY)
    _add_text(agenda, 0.7, 0.45, 11.9, 0.8, "目录 / Chapters", size=30, color=GOLD, bold=True)
    lines = [
        f"{shot['index']:02d}   {shot['title']}    [{_fmt_ts(shot['start'])} – {_fmt_ts(shot['end'])}]"
        for shot in shots
    ]
    body_size = 16 if len(lines) <= 8 else 13
    _add_text(agenda, 0.7, 1.5, 11.9, 5.4, "\n".join(lines), size=body_size)
    agenda.notes_slide.notes_text_frame.text = "目录：按镜头顺序与时间轴排列。"

    # 3) One slide per shot.
    for shot in shots:
        slide = prs.slides.add_slide(blank)
        _set_bg(slide, NAVY)
        _add_text(
            slide,
            0.6,
            0.4,
            12.1,
            0.9,
            f"{shot['index']:02d} · {shot['title']}",
            size=28,
            color=GOLD,
            bold=True,
        )
        # Screenshot on the right, narration on the left.
        slide.shapes.add_picture(
            str(shot["keyframe"]),
            Inches(7.1),
            Inches(1.45),
            width=Inches(5.65),
        )
        _add_text(
            slide,
            0.6,
            1.45,
            6.2,
            4.7,
            shot["narration"],
            size=15,
            color=WHITE,
        )
        _add_text(
            slide,
            0.6,
            6.35,
            6.2,
            0.5,
            f"镜头 {shot['id']} · {_fmt_ts(shot['start'])} – {_fmt_ts(shot['end'])}（{shot['duration']:.1f}s）",
            size=12,
            color=MUTED,
        )
        slide.notes_slide.notes_text_frame.text = (
            f"{shot['narration']}\n\n"
            f"镜头 {shot['id']} · {_fmt_ts(shot['start'])} – {_fmt_ts(shot['end'])} · "
            f"旁白 {shot['duration']:.1f}s"
        )

    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))


def _write_transcript(
    out: Path,
    *,
    title: str,
    subtitle: str,
    shots: list[dict[str, Any]],
    total_duration: float,
) -> None:
    lines = [f"# {title}", ""]
    if subtitle:
        lines.extend([f"> {subtitle}", ""])
    lines.append(f"> 共 {len(shots)} 个镜头 · 时长 {_fmt_ts(total_duration)}")
    lines.extend(["", "## 章节", "", "| # | 镜头 id | 章节 | 起始 | 时长 |", "| --- | --- | --- | --- | --- |"])
    for shot in shots:
        lines.append(
            f"| {shot['index']} | `{shot['id']}` | {shot['title']} | "
            f"{_fmt_ts(shot['start'])} | {_fmt_ts(shot['duration'])} |"
        )
    lines.extend(["", "## 完整文字稿", ""])
    for shot in shots:
        lines.extend(
            [
                f"### {shot['index']}. {shot['id']}（{_fmt_ts(shot['start'])} – {_fmt_ts(shot['end'])}）",
                "",
                shot["narration"],
                "",
            ]
        )
    out.write_text("\n".join(lines), encoding="utf-8")


def export_artifacts(
    demo: Demo,
    *,
    work: str | Path = "build_demo",
    out_dir: str | Path = "",
    video: str | Path | None = None,
    report_path: str | Path | None = None,
    title: str | None = None,
    subtitle: str | None = None,
    keyframe_ratio: float = 0.6,
    with_pptx: bool = True,
    findings: list[dict[str, Any]] | None = None,
    srt: str | Path | None = None,
) -> dict[str, Any]:
    """Generate cover, keyframes, cards, pptx, transcript and manifest.json."""
    if not 0 <= keyframe_ratio <= 1:
        raise ValueError("keyframe_ratio 必须在 0 到 1 之间")
    work_path = Path(work)
    out_path = Path(out_dir) if out_dir else Path("dist") / f"{demo.name}-artifacts"
    ensure_tool("ffmpeg", "抽取关键帧需要")
    ensure_tool("ffprobe", "读取素材时长需要")
    _require_optional("PIL", "Pillow", "生成封面与图文卡片需要")
    if with_pptx:
        _require_optional("pptx", "python-pptx", "生成 PPTX 需要")

    report_file = Path(report_path) if report_path else work_path / "report.json"
    report = _load_report(report_file)
    findings_list = list(findings) if findings is not None else list(report.get("findings") or [])
    video_path = _resolve_video(demo, work_path, Path(video) if video else None, report)
    timeline = _timeline(demo, work_path, report)

    keyframes_dir = out_path / "keyframes"
    cards_dir = out_path / "cards"
    out_path.mkdir(parents=True, exist_ok=True)

    total_duration = sum(shot["duration"] for shot in timeline)
    display_title = (title or "").strip() or demo.name
    display_subtitle = (subtitle or "").strip()

    # 1) Keyframes.
    for shot in timeline:
        stem = f"{shot['index']:02d}-{shot['id']}"
        if video_path is not None:
            audio_window = shot["audio_duration"] if shot["audio_duration"] is not None else shot["duration"]
            offset = demo.lead + audio_window * keyframe_ratio
            at = shot["start"] + min(offset, max(shot["duration"] - 0.1, 0.0))
            _extract_frame(video_path, at, keyframes_dir / f"{stem}.png")
        elif shot["source"] is not None:
            _extract_frame(shot["source"], shot["duration"] * keyframe_ratio, keyframes_dir / f"{stem}.png")
        else:
            raise FileNotFoundError(
                f"镜头 {shot['id']} 没有可用的视频素材：请先运行 autodemo build 或传入 --video"
            )

    # 2) Cover.
    cover_path = out_path / "cover.png"
    footer = f"{demo.name} · {len(timeline)} 个镜头 · {_fmt_ts(total_duration)}"
    _make_cover(
        keyframes_dir / f"{timeline[0]['index']:02d}-{timeline[0]['id']}.png",
        cover_path,
        display_title,
        display_subtitle,
        footer,
    )

    # 3) Per-shot cards.
    shots_out: list[dict[str, Any]] = []
    for shot in timeline:
        stem = f"{shot['index']:02d}-{shot['id']}"
        keyframe = keyframes_dir / f"{stem}.png"
        card = cards_dir / f"{stem}.png"
        time_range = f"{_fmt_ts(shot['start'])} – {_fmt_ts(shot['end'])}"
        _make_card(
            keyframe,
            card,
            index=shot["index"],
            shot_id=shot["id"],
            title=shot["title"],
            narration=shot["narration"],
            time_range=time_range,
        )
        shots_out.append(
            {
                "index": shot["index"],
                "id": shot["id"],
                "title": shot["title"],
                "narration": shot["narration"],
                "start": shot["start"],
                "end": shot["end"],
                "duration": round(shot["duration"], 3),
                "keyframe": str(keyframe.resolve()),
                "card": str(card.resolve()),
            }
        )

    # 4) PPTX.
    pptx_path: Path | None = None
    if with_pptx:
        pptx_path = out_path / f"{demo.name}.pptx"
        _build_pptx(
            pptx_path,
            title=display_title,
            subtitle=display_subtitle,
            cover=cover_path,
            shots=shots_out,
            total_duration=total_duration,
        )

    # 5) Transcript.
    transcript_path = out_path / "transcript.md"
    _write_transcript(
        transcript_path,
        title=display_title,
        subtitle=display_subtitle,
        shots=shots_out,
        total_duration=total_duration,
    )

    media: dict[str, Any] | None = None
    if video_path is not None:
        try:
            media = {"path": str(video_path.resolve()), **probe_media(video_path)}
        except Exception as exc:
            media = {"path": str(video_path.resolve()), "probe_error": str(exc)}

    artifacts = {
        "cover": str(cover_path.resolve()),
        "pptx": str(pptx_path.resolve()) if pptx_path else None,
        "transcript": str(transcript_path.resolve()),
        "keyframes_dir": str(keyframes_dir.resolve()),
        "cards_dir": str(cards_dir.resolve()),
        "keyframes": [shot["keyframe"] for shot in shots_out],
        "cards": [shot["card"] for shot in shots_out],
    }
    chapters = [
        {
            "index": shot["index"],
            "id": shot["id"],
            "title": shot["title"],
            "start": shot["start"],
            "end": shot["end"],
            "duration": shot["duration"],
            "narration": shot["narration"],
            "keyframe": shot["keyframe"],
            "card": shot["card"],
        }
        for shot in shots_out
    ]

    manifest_path = out_path / "manifest.json"
    manifest = {
        "status": "ok",
        "demo": demo.name,
        "platform": demo.platform,
        "title": display_title,
        "subtitle": display_subtitle,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "manifest": str(manifest_path.resolve()),
        "video": media,
        "srt": str(Path(srt).resolve()) if srt else report.get("srt"),
        "artifacts": artifacts,
        "chapters": chapters,
        "shots": shots_out,
        "findings": findings_list,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "status": "ok",
        "demo": demo.name,
        "platform": demo.platform,
        "title": display_title,
        "subtitle": display_subtitle,
        "report": str(manifest_path.resolve()),
        "manifest": str(manifest_path.resolve()),
        "out_dir": str(out_path.resolve()),
        "artifacts": artifacts,
        "chapters": chapters,
        "shots": shots_out,
        "media": media,
        "findings": findings_list,
    }
