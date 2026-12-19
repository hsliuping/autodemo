"""SRT subtitle generation aligned to per-shot narration audio."""

from __future__ import annotations

import re
from pathlib import Path

from .schema import SubtitleStyle

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[._:/+\-][A-Za-z0-9]+)*|\s+|.", re.UNICODE)
_CLOSING_PUNCTUATION = set("。！？!?；;，,、：:）)】」’”\"'")


def _split_long_sentence(text: str, max_chars: int) -> list[str]:
    tokens = _TOKEN_RE.findall(text)
    chunks: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        value = current.strip()
        if value:
            chunks.append(value)
        current = ""

    for token in tokens:
        if token.isspace():
            if current and len(current) < max_chars:
                current += " "
            continue

        if len(token) > max_chars:
            flush()
            for start in range(0, len(token), max_chars):
                chunks.append(token[start : start + max_chars])
            continue

        candidate = current + token
        if len(candidate) <= max_chars or (
            token in _CLOSING_PUNCTUATION and current and len(current) <= max_chars
        ):
            current = candidate
            continue

        flush()
        current = token

    flush()
    return chunks


def split_chunks(text: str, max_chars: int = 20) -> list[str]:
    text = re.sub(r"\s+", " ", text.strip())
    sentences = re.split(r"(?<=[。！？!?；;])", text)
    chunks: list[str] = []
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) <= max_chars:
            chunks.append(sentence)
        else:
            chunks.extend(_split_long_sentence(sentence, max_chars))
    return chunks


def _ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(
    items: list[dict],
    lead: float,
    tail: float,
    tails: list[float] | None = None,
) -> str:
    """items: [{chunks: [str], audio: float}] in shot order.

    Shot i occupies [lead + audio + tail] seconds on the global timeline;
    subtitles sit inside its narration window, spread proportionally.

    ``tails`` 允许按镜头覆盖全局 tail（Shot.tail），用于读屏/图卡镜头加长停留。
    """
    lines: list[str] = []
    idx = 0
    cursor = 0.0
    for index, item in enumerate(items):
        audio = float(item["audio"])
        start = cursor + lead
        shot_tail = float(tails[index]) if tails is not None and index < len(tails) else float(tail)
        total_chars = sum(len(c) for c in item["chunks"]) or 1
        pos = start
        for c in item["chunks"]:
            dur = audio * len(c) / total_chars
            idx += 1
            lines.append(str(idx))
            lines.append(f"{_ts(pos)} --> {_ts(min(pos + dur, start + audio))}")
            lines.append(c)
            lines.append("")
            pos += dur
        cursor += lead + audio + shot_tail
    return "\n".join(lines)


# 按优先级探测系统中文字体；libass 的 FontName 用字体族名。
_FONT_FILES = (
    ("Microsoft YaHei", ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyh.ttf")),
    ("PingFang SC", ("/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/PingFangSC-Regular.ttc")),
    (
        "Noto Sans CJK SC",
        (
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        ),
    ),
    ("WenQuanYi Micro Hei", ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",)),
    ("SimHei", ("C:/Windows/Fonts/simhei.ttf",)),
    ("SimSun", ("C:/Windows/Fonts/simsun.ttc",)),
)
DEFAULT_SUBTITLE_FONT = "Microsoft YaHei"
# ASS 的 Alignment 使用小键盘编号：1-3 底部，4-6 中部，7-9 顶部。
_ALIGNMENT_NUMBERS = {
    "bottom_left": 1,
    "bottom": 2,
    "bottom_right": 3,
    "middle_left": 4,
    "middle": 5,
    "middle_right": 6,
    "top_left": 7,
    "top": 8,
    "top_right": 9,
}


def _font_exists(path: str) -> bool:
    return Path(path).is_file()


def resolve_subtitle_font(explicit: str = "") -> str:
    """显式指定优先；否则按平台探测已安装的中文字体，最后回退默认字体名。"""
    if explicit and explicit.strip():
        return explicit.strip()
    for name, paths in _FONT_FILES:
        if any(_font_exists(path) for path in paths):
            return name
    return DEFAULT_SUBTITLE_FONT


def ass_color(hex_color: str) -> str:
    """把 #RRGGBB 转为 ASS 样式颜色 &HAABBGGRR（不透明）。"""
    value = hex_color.lstrip("#")
    r, g, b = value[0:2], value[2:4], value[4:6]
    return f"&H00{b}{g}{r}".upper()


def build_force_style(style: SubtitleStyle | None = None, *, font: str | None = None) -> str:
    """生成 ffmpeg subtitles 滤镜的 force_style 值（按 288 脚本高度随分辨率等比缩放）。"""
    style = style or SubtitleStyle()
    font_name = font or resolve_subtitle_font(style.font)
    fields = [
        f"FontName={font_name}",
        f"FontSize={style.font_size:g}",
        f"PrimaryColour={ass_color(style.color)}",
        f"OutlineColour={ass_color(style.outline_color)}",
        f"Outline={style.outline:g}",
        f"Shadow={style.shadow:g}",
        f"Bold={-1 if style.bold else 0}",
        f"Alignment={_ALIGNMENT_NUMBERS[style.align]}",
        f"MarginL={style.margin_h:g}",
        f"MarginR={style.margin_h:g}",
        f"MarginV={style.margin_v:g}",
    ]
    return ",".join(fields)
