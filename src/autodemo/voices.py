"""内置音色表：把 edge-tts 常用音色整理为可查询目录，供 CLI/MCP/校验复用。

`demo.voice` 写这里列出的任意 id 即可切换男女声/风格；同一系列建议统一音色与语速。
"""

from __future__ import annotations

DEFAULT_VOICE = "zh-CN-YunxiNeural"

# id -> (语言, 性别, 风格说明)
_RAW: dict[str, tuple[str, str, str]] = {
    "zh-CN-YunxiNeural": ("zh-CN", "male", "云希：阳光自然，默认男声，通用讲解"),
    "zh-CN-YunyangNeural": ("zh-CN", "male", "云扬：专业播报，适合偏正式的介绍"),
    "zh-CN-YunjianNeural": ("zh-CN", "male", "云健：沉稳有力，适合功能总览"),
    "zh-CN-YunxiaNeural": ("zh-CN", "male", "云夏：少年感，轻松演示"),
    "zh-CN-XiaoxiaoNeural": ("zh-CN", "female", "晓晓：温暖自然，通用女声首选"),
    "zh-CN-XiaoyiNeural": ("zh-CN", "female", "晓伊：活泼亲切，适合新手引导"),
    "zh-CN-liaoning-XiaobeiNeural": ("zh-CN", "female", "晓北：东北口音，口语化"),
    "zh-CN-shaanxi-XiaoniNeural": ("zh-CN", "female", "晓妮：陕西口音，口语化"),
    "zh-HK-HiuMaanNeural": ("zh-HK", "female", "晓曼：粤语女声"),
    "zh-HK-WanLungNeural": ("zh-HK", "male", "云龙：粤语男声"),
    "zh-TW-HsiaoChenNeural": ("zh-TW", "female", "晓臻：台湾国语女声"),
    "zh-TW-YunJheNeural": ("zh-TW", "male", "云哲：台湾国语男声"),
    "en-US-AriaNeural": ("en-US", "female", "Aria：自然英文女声"),
    "en-US-GuyNeural": ("en-US", "male", "Guy：稳重英文男声"),
    "en-US-JennyNeural": ("en-US", "female", "Jenny：清晰英文女声"),
}


def list_voices(locale: str | None = None, gender: str | None = None) -> list[dict]:
    """按语言/性别筛选音色；参数为空表示不过滤。"""
    result: list[dict] = []
    for voice_id, (loc, sex, desc) in _RAW.items():
        if locale and loc != locale:
            continue
        if gender and sex != gender:
            continue
        result.append(
            {
                "id": voice_id,
                "locale": loc,
                "gender": sex,
                "description": desc,
                "default": voice_id == DEFAULT_VOICE,
            }
        )
    return result


def validate_voice(voice: str) -> str:
    """校验音色 id；不在内置目录时抛出带可用列表的 ValueError。"""
    key = (voice or "").strip()
    if key not in _RAW:
        available = ", ".join(_RAW)
        raise ValueError(
            f"demo.voice 不支持：{voice}；可用音色：{available}（见 autodemo voices）"
        )
    return key
