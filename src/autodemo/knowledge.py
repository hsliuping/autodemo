"""产品内置知识包：把演示设计经验固化为可查询、可随包分发的知识。

分镜设计、连续性等「上层决策」由写 YAML 的 Agent/人做出；这里把踩过的坑
沉淀为知识文档，通过 CLI `autodemo knowledge` 与 MCP `get_knowledge` 暴露，
避免换一个 Agent 就重新踩一遍。
"""

from __future__ import annotations

import re
from pathlib import Path

KNOWLEDGE_DIR = Path(__file__).with_name("knowledge")
DEFAULT_TOPIC = "shot-design"
TOPICS: dict[str, dict] = {
    DEFAULT_TOPIC: {
        "id": DEFAULT_TOPIC,
        "title": "分镜设计：拆镜 vs 一镜到底",
        "summary": "演示镜头如何拆分/合并、连续性规则与常见反例。",
        "file": "shot-design.md",
    },
    "narration": {
        "id": "narration",
        "title": "旁白写作与叙事规范",
        "summary": "开场、功能前说明、三拍叙事、收尾与口播稿写法。",
        "file": "narration.md",
    },
    "series": {
        "id": "series",
        "title": "系列级规划：视频清单、观看顺序与命名",
        "summary": "一次做整套演示时的视频清单、观看顺序与文件/镜头命名规范。",
        "file": "series.md",
    },
    "data-prep": {
        "id": "data-prep",
        "title": "演示数据准备清单",
        "summary": "开录前必须重置/准备的数据、旁白数字对齐与常见数据踩坑。",
        "file": "data-prep.md",
    },
    "env-setup": {
        "id": "env-setup",
        "title": "录制环境准备与环境检查",
        "summary": "演示配置文件集中管理参数与密钥（不写明文）、开录前环境体检"
        "（check/preflight/verify）、环境变化与重录纪律。",
        "file": "env-setup.md",
    },
    "nav-pitfalls": {
        "id": "nav-pitfalls",
        "title": "界面交互与等待条件踩坑（Element Plus 等）",
        "summary": "菜单/页签怎么点不踩坑（不重复点已展开 sub-menu、容器限定、text-is）、"
        "等待条件要等结构而不是空态文案。",
        "file": "nav-pitfalls.md",
    },
    "release-checklist": {
        "id": "release-checklist",
        "title": "发布前验收清单与流水线纪律",
        "summary": "逐镜缓存与重录纪律、环境交代与脱敏、发布前四件套（导航扫描/质检/"
        "导航抽帧接触表/首帧封面接触表）、系列口径与本地安装版口径。",
        "file": "release-checklist.md",
    },
}
_HEADING_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)


def list_topics() -> list[dict]:
    """列出可用知识主题（按注册顺序）。"""
    return [dict(item) for item in TOPICS.values()]


def get_guide(topic: str = DEFAULT_TOPIC) -> dict:
    """读取知识包；未知主题抛 ValueError（CLI 退出码 2）。"""
    key = (topic or DEFAULT_TOPIC).strip()
    meta = TOPICS.get(key)
    if meta is None:
        raise ValueError(
            f"未知知识主题：{topic}；可用主题：{', '.join(TOPICS)}"
        )
    path = KNOWLEDGE_DIR / meta["file"]
    content = path.read_text(encoding="utf-8")
    title = meta["title"]
    match = _HEADING_RE.search(content)
    if match:
        title = match.group(1).strip()
    return {
        "topic": key,
        "title": title,
        "summary": meta["summary"],
        "path": str(path),
        "content": content,
    }
