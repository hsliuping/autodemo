"""SRT subtitle generation aligned to per-shot narration audio."""

from __future__ import annotations

import re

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
) -> str:
    """items: [{chunks: [str], audio: float}] in shot order.

    Shot i occupies [lead + audio + tail] seconds on the global timeline;
    subtitles sit inside its narration window, spread proportionally.
    """
    lines: list[str] = []
    idx = 0
    cursor = 0.0
    for item in items:
        audio = float(item["audio"])
        start = cursor + lead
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
        cursor += lead + audio + tail
    return "\n".join(lines)
