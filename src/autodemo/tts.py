"""edge-tts narration synthesis."""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

import edge_tts

# 4 位及以上连续数字按字符逐字念（股票代码等金融编号读成「六零零零零一」而非「六十万」）
_DIGIT_RUN_RE = re.compile(r"\d{4,}")


def split_digit_runs(text: str) -> str:
    """TTS 专用读法：长数字串拆成逐字念；只影响配音，不影响 SRT 字幕。"""
    return _DIGIT_RUN_RE.sub(lambda m: " ".join(m.group(0)), text)


def synth(
    text: str,
    voice: str,
    rate: str,
    out_path: str | Path,
    retries: int = 3,
) -> None:
    text = split_digit_runs(text.strip())
    if not text:
        raise ValueError("旁白文本为空")

    async def _run() -> None:
        await edge_tts.Communicate(text, voice, rate=rate).save(str(out_path))

    last_error: Exception | None = None
    for attempt in range(1, max(retries, 1) + 1):
        try:
            asyncio.run(_run())
            return
        except Exception as exc:  # edge-tts/network errors are broad in the dependency
            last_error = exc
            if attempt >= max(retries, 1):
                break
            time.sleep(min(2 ** (attempt - 1), 8))

    raise RuntimeError(f"edge-tts 配音失败，已重试 {retries} 次：{last_error}") from last_error
