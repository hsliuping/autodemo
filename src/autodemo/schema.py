"""Demo specification loaded from YAML."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .context import load_context, render_value

SHOT_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
SUPPORTED_ACTIONS = {
    "goto",
    "click",
    "fill",
    "press",
    "hover",
    "wait",
    "wait_for",
    "scroll",
    "eval",
    "screenshot",
}
OPTION_KEYS = {"full_page", "wait_until", "timeout"}
VALID_WAIT_UNTIL = {"commit", "domcontentloaded", "load", "networkidle"}


@dataclass
class Viewport:
    width: int = 1920
    height: int = 1080


@dataclass
class Shot:
    id: str
    narration: str
    steps: list[dict] = field(default_factory=list)
    fresh_context: bool = False


@dataclass
class Demo:
    name: str
    base_url: str
    viewport: Viewport = field(default_factory=Viewport)
    voice: str = "zh-CN-YunxiNeural"
    rate: str = "+0%"
    headless: bool = False
    cursor_highlight: bool = True
    mask_selectors: list[str] = field(default_factory=list)
    browser_args: list[str] = field(default_factory=list)
    block_external: bool = False
    lead: float = 0.5      # seconds of silence before narration in each shot
    tail: float = 1.0      # seconds held on last frame after narration
    subtitle_max_chars: int = 20
    setup: list[dict] = field(default_factory=list)   # run once, not exported
    shots: list[Shot] = field(default_factory=list)
    variables: dict[str, Any] = field(default_factory=dict)


def _as_positive_int(value: Any, field_name: str, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} 必须是正整数")
    return value


def _as_non_negative_number(value: Any, field_name: str, default: float) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError(f"{field_name} 必须是非负数字")
    return float(value)


def _validate_steps(steps_raw: Any, location: str) -> list[dict]:
    if steps_raw is None:
        return []
    if not isinstance(steps_raw, list):
        raise ValueError(f"{location} 必须是步骤列表")

    steps: list[dict] = []
    for index, step in enumerate(steps_raw, 1):
        where = f"{location} 第 {index} 步"
        if not isinstance(step, dict) or not step:
            raise ValueError(f"{where} 必须是非空映射")

        actions = [key for key in step if key in SUPPORTED_ACTIONS]
        if not actions:
            raise ValueError(
                f"{where} 缺少受支持动作；支持：{', '.join(sorted(SUPPORTED_ACTIONS))}"
            )
        if len(actions) > 1:
            raise ValueError(f"{where} 只能包含一个动作，当前包含：{', '.join(actions)}")

        unknown = [key for key in step if key not in SUPPORTED_ACTIONS and key not in OPTION_KEYS]
        if unknown:
            raise ValueError(f"{where} 包含未知字段：{', '.join(unknown)}")

        wait_until = step.get("wait_until")
        if wait_until is not None and wait_until not in VALID_WAIT_UNTIL:
            raise ValueError(
                f"{where} 的 wait_until 必须是：{', '.join(sorted(VALID_WAIT_UNTIL))}"
            )

        step_timeout = step.get("timeout")
        if step_timeout is not None and (
            isinstance(step_timeout, bool) or not isinstance(step_timeout, (int, float)) or step_timeout <= 0
        ):
            raise ValueError(f"{where} 的 timeout 必须是正数毫秒")

        action = actions[0]
        if action in {"click", "press", "hover", "wait_for", "eval", "screenshot"}:
            if not isinstance(step[action], str) or not step[action].strip():
                raise ValueError(f"{where} 的 {action} 必须是非空字符串")
        elif action == "goto":
            spec = step[action]
            if not (isinstance(spec, str) and spec.strip()) and not (
                isinstance(spec, dict) and isinstance(spec.get("path"), str) and spec["path"].strip()
            ):
                raise ValueError(f"{where} 的 goto 必须是路径字符串或包含 path 的映射")
        elif action == "fill":
            spec = step[action]
            if not isinstance(spec, dict) or not spec.get("selector"):
                raise ValueError(f"{where} 的 fill 必须包含 selector")
        elif action == "wait":
            if not isinstance(step[action], (int, float)) or isinstance(step[action], bool):
                raise ValueError(f"{where} 的 wait 必须是数字秒数")
        elif action == "scroll":
            if not isinstance(step[action], dict):
                raise ValueError(f"{where} 的 scroll 必须是映射，例如 {{dy: 400}}")

        steps.append(step)
    return steps


def load_demo(
    path: str | Path,
    context_path: str | Path | None = None,
    *,
    allow_unresolved_env: bool = False,
) -> Demo:
    demo_path = Path(path)
    try:
        data = yaml.safe_load(demo_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"demo 文件不存在: {demo_path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"demo 文件不是合法 YAML: {demo_path}\n{exc}") from exc

    if not isinstance(data, dict):
        raise ValueError("demo 文件必须是 YAML 映射")

    context = load_context(context_path)
    d = data.get("demo")
    if d is None:
        d = {}
        data["demo"] = d
    if not isinstance(d, dict):
        raise ValueError("demo 段必须是 YAML 映射")

    # A generated context represents the current prepared environment and wins
    # over the reusable YAML default.
    if context.get("base_url"):
        d["base_url"] = context["base_url"]

    variables = dict(context["variables"])
    data = render_value(
        data,
        variables,
        missing_env="keep" if allow_unresolved_env else "error",
    )

    name = d.get("name")
    if not name or not isinstance(name, str):
        raise ValueError("缺少 demo.name")

    base_url = d.get("base_url")
    if not base_url or not isinstance(base_url, str):
        raise ValueError("缺少 demo.base_url（可在 YAML 或 --context JSON 中提供）")

    shots_raw = data.get("shots") or []
    if not isinstance(shots_raw, list) or not shots_raw:
        raise ValueError("至少需要一个 shots 条目")

    vp_raw = d.get("viewport") or {}
    if not isinstance(vp_raw, dict):
        raise ValueError("demo.viewport 必须是映射")
    viewport = Viewport(
        width=_as_positive_int(vp_raw.get("width"), "viewport.width", Viewport.width),
        height=_as_positive_int(vp_raw.get("height"), "viewport.height", Viewport.height),
    )

    setup = _validate_steps(data.get("setup") or [], "setup")

    shots: list[Shot] = []
    seen_ids: set[str] = set()
    for i, raw in enumerate(shots_raw, 1):
        location = f"shots 第 {i} 项"
        if not isinstance(raw, dict):
            raise ValueError(f"{location} 必须是映射")

        shot_id = raw.get("id")
        if not shot_id or not isinstance(shot_id, str):
            raise ValueError(f"{location} 缺少 id")
        if not SHOT_ID_RE.fullmatch(shot_id):
            raise ValueError(f"{location} 的 id 只能包含字母、数字、下划线和连字符：{shot_id}")
        if shot_id in seen_ids:
            raise ValueError(f"shot id 重复：{shot_id}")
        seen_ids.add(shot_id)

        narration = raw.get("narration") or ""
        if not isinstance(narration, str) or not narration.strip():
            raise ValueError(f"镜头 {shot_id} 缺少 narration 旁白文本")

        fresh_context = raw.get("fresh_context", False)
        if not isinstance(fresh_context, bool):
            raise ValueError(f"镜头 {shot_id}.fresh_context 必须是布尔值 true/false")

        shots.append(
            Shot(
                id=shot_id,
                narration=narration.strip(),
                steps=_validate_steps(raw.get("steps") or [], f"镜头 {shot_id}.steps"),
                fresh_context=fresh_context,
            )
        )

    voice = d.get("voice", Demo.voice)
    rate = d.get("rate", Demo.rate)
    if not isinstance(voice, str) or not voice.strip():
        raise ValueError("demo.voice 必须是非空字符串")
    if not isinstance(rate, str) or not rate.strip():
        raise ValueError("demo.rate 必须是非空字符串")

    cursor_highlight = d.get("cursor_highlight", Demo.cursor_highlight)
    if not isinstance(cursor_highlight, bool):
        raise ValueError("demo.cursor_highlight 必须是布尔值 true/false")

    mask_selectors_raw = d.get("mask_selectors", [])
    if not isinstance(mask_selectors_raw, list) or any(
        not isinstance(item, str) or not item.strip() for item in mask_selectors_raw
    ):
        raise ValueError("demo.mask_selectors 必须是非空 CSS 选择器字符串列表")
    mask_selectors = [item.strip() for item in mask_selectors_raw]

    browser_args_raw = d.get("browser_args", [])
    if not isinstance(browser_args_raw, list) or any(
        not isinstance(item, str) or not item.strip() for item in browser_args_raw
    ):
        raise ValueError("demo.browser_args 必须是非空字符串列表")
    browser_args = [item.strip() for item in browser_args_raw]

    block_external = d.get("block_external", Demo.block_external)
    if not isinstance(block_external, bool):
        raise ValueError("demo.block_external 必须是布尔值 true/false")

    return Demo(
        name=str(name),
        base_url=base_url.rstrip("/"),
        viewport=viewport,
        voice=voice,
        rate=rate,
        headless=bool(d.get("headless", Demo.headless)),
        cursor_highlight=cursor_highlight,
        mask_selectors=mask_selectors,
        browser_args=browser_args,
        block_external=block_external,
        lead=_as_non_negative_number(d.get("lead"), "demo.lead", Demo.lead),
        tail=_as_non_negative_number(d.get("tail"), "demo.tail", Demo.tail),
        subtitle_max_chars=_as_positive_int(
            d.get("subtitle_max_chars"),
            "demo.subtitle_max_chars",
            Demo.subtitle_max_chars,
        ),
        setup=setup,
        shots=shots,
        variables=variables,
    )
