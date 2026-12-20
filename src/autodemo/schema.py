"""从 YAML 加载的演示规格定义。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .components import expand_components, load_document
from .context import load_context, render_value
from .qc import QualityConfig

SHOT_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
PLATFORMS = {"web", "win32"}
WEB_ACTIONS = {
    "goto",
    "click",
    "fill",
    "press",
    "hover",
    "wait_for",
    "scroll",
    "eval",
    "ready",
    "wait_gone",
    "wait_function",
    "wait_text",
    "wait_enabled",
}
SHARED_ACTIONS = {"wait", "screenshot"}
WIN_ACTIONS = {
    "win_launch",
    "win_activate",
    "win_click",
    "win_settext",
    "win_type",
    "win_hotkey",
    "win_wait",
    "win_wait_text",
    "win_wait_image",
    "win_scroll",
    "win_screenshot",
}
SUPPORTED_ACTIONS = WEB_ACTIONS | SHARED_ACTIONS | WIN_ACTIONS
OPTION_KEYS = {"full_page", "wait_until", "timeout"}
VALID_WAIT_UNTIL = {"commit", "domcontentloaded", "load", "networkidle"}
WINDOW_KEYS = {"title", "title_re", "class_name", "control_type", "auto_id", "name", "index"}
TARGET_KEYS = {
    "name",
    "title",
    "title_re",
    "class_name",
    "control_type",
    "auto_id",
    "index",
    "text",
    "image",
    "x",
    "y",
    "threshold",
    "double",
    "window",
    "timeout",
}
SIZE_RE = re.compile(r"^\d+x\d+$")
QUALITY_KEYS = {
    "min_text_length",
    "blank_pixel_stddev",
    "allow_blank_selectors",
    "black_frame_ratio",
    "min_black_duration",
    "freeze_frame_ratio",
    "min_freeze_duration",
    "uniform_frame_fps",
    "uniform_frame_width",
    "uniform_frame_height",
    "uniform_std_threshold",
    "uniform_min_duration",
    "uniform_error_duration",
    "silence_ratio",
    "min_silence_duration",
    "audio_truncation_tolerance",
    "min_subtitle_coverage",
}
COMPOSE_KEYS = {"size", "fps", "crf", "preset", "audio_bitrate"}
X264_PRESETS = {
    "ultrafast",
    "superfast",
    "veryfast",
    "faster",
    "fast",
    "medium",
    "slow",
    "slower",
    "veryslow",
}
AUDIO_BITRATE_RE = re.compile(r"^[1-9]\d*[kKmM]$")
SUBTITLE_KEYS = {
    "font",
    "font_size",
    "color",
    "outline_color",
    "outline",
    "shadow",
    "margin_v",
    "margin_h",
    "bold",
    "align",
}
SUBTITLE_ALIGNS = (
    "bottom",
    "bottom_left",
    "bottom_right",
    "middle",
    "middle_left",
    "middle_right",
    "top",
    "top_left",
    "top_right",
)
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


@dataclass
class ComposeConfig:
    """成片规格：所有镜头统一缩放/补边到同一分辨率、帧率与编码参数。"""

    size: str = "1920x1080"
    fps: int = 30
    crf: int = 20
    preset: str = "veryfast"
    audio_bitrate: str = "192k"

    @property
    def width(self) -> int:
        return int(self.size.split("x")[0])

    @property
    def height(self) -> int:
        return int(self.size.split("x")[1])


@dataclass
class SubtitleStyle:
    """烧录字幕样式；font 为空时自动选择系统可用的中文字体。"""

    font: str = ""
    font_size: float = 14.0
    color: str = "#FFFFFF"
    outline_color: str = "#000000"
    outline: float = 1.0
    shadow: float = 0.0
    margin_v: float = 18.0
    margin_h: float = 40.0
    bold: bool = False
    align: str = "bottom"


@dataclass
class Viewport:
    width: int = 1920
    height: int = 1080


@dataclass
class PreflightConfig:
    """录制前环境前置检查（均由 demo.preflight 声明）。"""

    env: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    tcp: list[dict[str, Any]] = field(default_factory=list)
    http: list[dict[str, Any]] = field(default_factory=list)
    tools: bool = False  # true 时额外探测 ffmpeg/ffprobe

    @property
    def empty(self) -> bool:
        return not (self.env or self.files or self.tcp or self.http)


@dataclass
class DesktopConfig:
    size: str = "1920x1080"
    fps: int = 30
    monitor: int = 0
    start_delay: float = 0.5
    stop_delay: float = 0.4


@dataclass
class Shot:
    id: str
    narration: str
    steps: list[dict] = field(default_factory=list)
    fresh_context: bool = False
    continuation: bool = False
    tail: float | None = None       # 覆盖 demo.tail（秒）；None 表示继承全局
    allow_freeze: bool = False      # 图卡/读屏镜头：FREEZE_FRAME 降级为 info
    freeze_animations: bool | None = None  # 覆盖 demo.freeze_animations；None 表示继承全局
    record_after_ready: bool = False  # 裁剪首个 ready 完成前的导航/加载段，有效成片从就绪点开始


@dataclass
class Demo:
    name: str
    base_url: str = ""
    platform: str = "web"
    window: dict[str, Any] = field(default_factory=dict)
    desktop: DesktopConfig = field(default_factory=DesktopConfig)
    viewport: Viewport = field(default_factory=Viewport)
    voice: str = "zh-CN-YunxiNeural"
    rate: str = "+0%"
    headless: bool = False
    cursor_highlight: bool = True
    mask_selectors: list[str] = field(default_factory=list)
    page_background: str = ""      # 首屏底色（文档创建即注入，避免白屏闪光）
    browser_args: list[str] = field(default_factory=list)
    block_external: bool = False
    freeze_animations: bool = False  # 关闭 CSS 动画/过渡并透明化 loading mask
    cards_dir: str = ""              # 图卡素材目录（build 时自动拉起静态服务并 lint）
    pre_record: list[str] = field(default_factory=list)   # 录制前钩子（URL 或本地脚本）
    post_record: list[str] = field(default_factory=list)  # 录制后钩子（URL 或本地脚本）
    shared_setup: bool = False       # setup 与首镜共享同一浏览器上下文
    fingerprint: str = ""            # 录制环境指纹（服务版本/构建号），变化时提示全量重录
    login: dict[str, Any] = field(default_factory=dict)   # 录制前登录体检配置
    disk_min_gb: float = 0.0         # preflight 磁盘余量阈值（GB，0 表示不检查）
    lead: float = 0.5      # seconds of silence before narration in each shot
    tail: float = 1.0      # seconds held on last frame after narration
    subtitle_max_chars: int = 20
    setup: list[dict] = field(default_factory=list)   # run once, not exported
    shots: list[Shot] = field(default_factory=list)
    variables: dict[str, Any] = field(default_factory=dict)
    quality: QualityConfig = field(default_factory=QualityConfig)
    compose: ComposeConfig = field(default_factory=ComposeConfig)
    subtitle: SubtitleStyle = field(default_factory=SubtitleStyle)
    preflight: PreflightConfig = field(default_factory=PreflightConfig)


def _as_positive_int(value: Any, field_name: str, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} 必须是正整数")
    return value


def _as_positive_seconds(value: Any, field_name: str, default: float) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{field_name} 必须是正数秒")
    return float(value)


def _as_non_negative_number(value: Any, field_name: str, default: float) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError(f"{field_name} 必须是非负数字")
    return float(value)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _as_unit_ratio(value: Any, field_name: str, default: float) -> float:
    if value is None:
        return default
    if not _is_number(value) or not 0 < float(value) <= 1:
        raise ValueError(f"{field_name} 必须在 (0, 1] 之间")
    return float(value)


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_window_spec(raw: Any, location: str) -> dict[str, Any]:
    if raw is None:
        return {}
    if _non_empty_str(raw):
        return {"title": raw.strip()}
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{location} 必须是窗口标题字符串或包含 title/class_name 等条件的映射")
    unknown = [key for key in raw if key not in WINDOW_KEYS]
    if unknown:
        raise ValueError(f"{location} 包含未知字段：{', '.join(unknown)}")
    spec: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "index":
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{location} 的 index 必须是非负整数")
            spec[key] = value
        else:
            if not _non_empty_str(value):
                raise ValueError(f"{location} 的 {key} 必须是非空字符串")
            spec[key] = value.strip()
    if not spec:
        raise ValueError(f"{location} 至少需要一个窗口条件")
    return spec


def _validate_target(raw: Any, location: str) -> None:
    if _non_empty_str(raw):
        return
    if not isinstance(raw, dict) or not raw:
        raise ValueError(
            f"{location} 必须是定位字符串（如 name=登录）或映射（name/control_type/text/image/x+y 等）"
        )
    unknown = [key for key in raw if key not in TARGET_KEYS]
    if unknown:
        raise ValueError(f"{location} 包含未知字段：{', '.join(unknown)}")
    if "window" in raw:
        _validate_window_spec(raw["window"], f"{location}.window")
    has_xy = "x" in raw or "y" in raw
    if has_xy and not (_is_number(raw.get("x")) and _is_number(raw.get("y"))):
        raise ValueError(f"{location} 的坐标定位必须同时提供数字 x 和 y")
    image = raw.get("image")
    if image is not None and not _non_empty_str(image):
        raise ValueError(f"{location} 的 image 必须是非空路径字符串")
    if "threshold" in raw:
        threshold = raw["threshold"]
        if not _is_number(threshold) or not 0 < float(threshold) <= 1:
            raise ValueError(f"{location} 的 threshold 必须在 (0, 1] 之间")
    if "double" in raw and not isinstance(raw["double"], bool):
        raise ValueError(f"{location} 的 double 必须是布尔值")
    if "timeout" in raw and (
        isinstance(raw["timeout"], bool) or not _is_number(raw["timeout"]) or raw["timeout"] <= 0
    ):
        raise ValueError(f"{location} 的 timeout 必须是正数毫秒")
    criteria = {"name", "title", "title_re", "class_name", "control_type", "auto_id", "index"}
    known = has_xy or bool(image) or bool(raw.get("text")) or bool(criteria & set(raw))
    if not known:
        raise ValueError(
            f"{location} 至少需要一个定位条件：name/control_type/auto_id/text/image/x+y"
        )
    for key in ("name", "title", "title_re", "class_name", "control_type", "auto_id", "text"):
        if key in raw and not _non_empty_str(raw[key]):
            raise ValueError(f"{location} 的 {key} 必须是非空字符串")
    if "index" in raw and (
        isinstance(raw["index"], bool) or not isinstance(raw["index"], int) or raw["index"] < 0
    ):
        raise ValueError(f"{location} 的 index 必须是非负整数")


def _validate_win_action(action: str, value: Any, where: str) -> None:
    if action == "win_launch":
        if _non_empty_str(value):
            return
        if not isinstance(value, dict) or not _non_empty_str(value.get("path")):
            raise ValueError(f"{where} 的 win_launch 必须是程序路径字符串或包含 path 的映射")
        args = value.get("args", [])
        if not isinstance(args, list) or any(not isinstance(item, str) for item in args):
            raise ValueError(f"{where} 的 win_launch.args 必须是字符串列表")
        if "cwd" in value and not _non_empty_str(value["cwd"]):
            raise ValueError(f"{where} 的 win_launch.cwd 必须是非空字符串")
        if "wait" in value and (not _is_number(value["wait"]) or value["wait"] < 0):
            raise ValueError(f"{where} 的 win_launch.wait 必须是非负数字秒数")
    elif action == "win_activate":
        _validate_window_spec(value, f"{where} 的 win_activate")
    elif action == "win_click":
        _validate_target(value, f"{where} 的 win_click")
    elif action == "win_settext":
        if not isinstance(value, dict) or not str(value.get("text", "")).strip():
            raise ValueError(f"{where} 的 win_settext 必须包含非空 text")
        if "target" not in value:
            raise ValueError(f"{where} 的 win_settext 必须包含 target")
        _validate_target(value["target"], f"{where} 的 win_settext.target")
        if not isinstance(value.get("text"), str):
            raise ValueError(f"{where} 的 win_settext.text 必须是字符串")
    elif action == "win_type":
        if _non_empty_str(value):
            return
        if not isinstance(value, dict) or not isinstance(value.get("text"), str) or not value["text"]:
            raise ValueError(f"{where} 的 win_type 必须是字符串或包含非空 text 的映射")
        if "target" in value:
            _validate_target(value["target"], f"{where} 的 win_type.target")
    elif action == "win_hotkey":
        if not _non_empty_str(value):
            raise ValueError(f"{where} 的 win_hotkey 必须是非空按键组合字符串")
    elif action == "win_wait":
        if not _is_number(value) or value < 0:
            raise ValueError(f"{where} 的 win_wait 必须是非负数字秒数")
    elif action == "win_wait_text":
        if _non_empty_str(value):
            return
        if not isinstance(value, dict) or not _non_empty_str(value.get("text")):
            raise ValueError(f"{where} 的 win_wait_text 必须是文本字符串或包含 text 的映射")
        if "timeout" in value and (not _is_number(value["timeout"]) or value["timeout"] <= 0):
            raise ValueError(f"{where} 的 win_wait_text.timeout 必须是正数秒")
    elif action == "win_wait_image":
        if _non_empty_str(value):
            return
        if not isinstance(value, dict) or not _non_empty_str(value.get("image")):
            raise ValueError(f"{where} 的 win_wait_image 必须是图片路径字符串或包含 image 的映射")
        if "timeout" in value and (not _is_number(value["timeout"]) or value["timeout"] <= 0):
            raise ValueError(f"{where} 的 win_wait_image.timeout 必须是正数秒")
        if "threshold" in value:
            threshold = value["threshold"]
            if not _is_number(threshold) or not 0 < float(threshold) <= 1:
                raise ValueError(f"{where} 的 win_wait_image.threshold 必须在 (0, 1] 之间")
    elif action == "win_scroll":
        if not isinstance(value, dict) or not _is_number(value.get("dy")):
            raise ValueError(f"{where} 的 win_scroll 必须是包含数字 dy 的映射，例如 {{dy: -360}}")
        if "target" in value:
            _validate_target(value["target"], f"{where} 的 win_scroll.target")
    elif action == "win_screenshot":
        if _non_empty_str(value):
            return
        if not isinstance(value, dict) or not _non_empty_str(value.get("path")):
            raise ValueError(f"{where} 的 win_screenshot 必须是路径字符串或包含 path 的映射")


def _validate_steps(steps_raw: Any, location: str, platform: str = "web") -> list[dict]:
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
        if platform == "web" and action in WIN_ACTIONS:
            raise ValueError(f"{where} 的动作 {action} 仅适用于 platform: win32")
        if platform == "win32" and action in WEB_ACTIONS:
            raise ValueError(f"{where} 的动作 {action} 仅适用于 platform: web")
        if action == "ready":
            spec = step[action]
            if not isinstance(spec, dict):
                raise ValueError(
                    f"{where} 的 ready 必须是映射，例如 {{selector: '.app-ready', timeout: 10}}"
                )
            unknown_ready = [key for key in spec if key not in {"selector", "fn", "timeout", "mask"}]
            if unknown_ready:
                raise ValueError(f"{where} 的 ready 包含未知字段：{', '.join(unknown_ready)}")
            has_selector = isinstance(spec.get("selector"), str) and bool(spec["selector"].strip())
            has_fn = isinstance(spec.get("fn"), str) and bool(spec["fn"].strip())
            if has_selector == has_fn:
                raise ValueError(f"{where} 的 ready 必须且只能包含 selector 或 fn 之一")
            if "timeout" in spec and (not _is_number(spec["timeout"]) or spec["timeout"] <= 0):
                raise ValueError(f"{where} 的 ready.timeout 必须是正数秒")
            if "mask" in spec and not isinstance(spec["mask"], str):
                raise ValueError(f"{where} 的 ready.mask 必须是字符串")
        elif action in {"wait_gone", "wait_enabled", "wait_function", "wait_text"}:
            if not isinstance(step[action], str) or not step[action].strip():
                raise ValueError(f"{where} 的 {action} 必须是非空字符串")
            if action == "wait_function" and "timeout" not in step:
                raise ValueError(f"{where} 的 wait_function 必须显式指定 timeout（秒）")
            if "timeout" in step and (not _is_number(step["timeout"]) or step["timeout"] <= 0):
                raise ValueError(f"{where} 的 {action} timeout 必须是正数秒")
        elif action in {"click", "press", "hover", "wait_for", "eval", "screenshot"}:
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
        if action in WIN_ACTIONS:
            _validate_win_action(action, step[action], where)

        steps.append(step)
    return steps


PREFLIGHT_KEYS = {"env", "files", "tcp", "http", "tools"}


def _parse_port(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise ValueError(f"{field_name} 必须是 1-65535 的整数端口")
    return value


def _parse_status_codes(value: Any, field_name: str) -> list[int]:
    items = value if isinstance(value, list) else [value]
    if not items:
        raise ValueError(f"{field_name} 不能为空")
    codes: list[int] = []
    for item in items:
        if isinstance(item, bool) or not isinstance(item, int) or not 100 <= item <= 599:
            raise ValueError(f"{field_name} 必须是 100-599 的 HTTP 状态码或状态码列表")
        codes.append(item)
    return sorted(set(codes))


def _parse_preflight(raw: Any, base_dir: Path) -> PreflightConfig:
    if raw is None:
        return PreflightConfig()
    if not isinstance(raw, dict):
        raise ValueError("preflight 必须是映射")
    unknown = [key for key in raw if key not in PREFLIGHT_KEYS]
    if unknown:
        raise ValueError(f"preflight 包含未知字段：{', '.join(unknown)}")

    tools = raw.get("tools", False)
    if not isinstance(tools, bool):
        raise ValueError("preflight.tools 必须是布尔值 true/false")

    env_raw = raw.get("env", [])
    if env_raw is None:
        env_raw = []
    if not isinstance(env_raw, list) or any(
        not isinstance(item, str) or not item.strip() for item in env_raw
    ):
        raise ValueError("preflight.env 必须是非空环境变量名列表")
    env = [item.strip() for item in env_raw]

    files_raw = raw.get("files", [])
    if files_raw is None:
        files_raw = []
    if not isinstance(files_raw, list) or any(
        not isinstance(item, str) or not item.strip() for item in files_raw
    ):
        raise ValueError("preflight.files 必须是非空文件路径字符串列表")
    files: list[str] = []
    for item in files_raw:
        item = item.strip()
        candidate = Path(item)
        if "{{" not in item and not candidate.is_absolute():
            item = str((base_dir / candidate).resolve())
        files.append(item)

    tcp_raw = raw.get("tcp", [])
    if tcp_raw is None:
        tcp_raw = []
    if not isinstance(tcp_raw, list):
        raise ValueError("preflight.tcp 必须是列表")
    tcp: list[dict[str, Any]] = []
    for index, item in enumerate(tcp_raw, 1):
        location = f"preflight.tcp 第 {index} 项"
        if isinstance(item, str) and item.strip():
            text = item.strip()
            if ":" not in text:
                raise ValueError(f"{location} 必须是 host:port 字符串或包含 host/port 的映射")
            host, port_text = text.rsplit(":", 1)
            if not host.strip() or not port_text.strip().isdigit():
                raise ValueError(f"{location} 必须是 host:port 字符串或包含 host/port 的映射")
            tcp.append({"host": host.strip(), "port": _parse_port(int(port_text), f"{location} port"), "timeout": 3.0})
            continue
        if not isinstance(item, dict):
            raise ValueError(f"{location} 必须是 host:port 字符串或包含 host/port 的映射")
        unknown_tcp = [key for key in item if key not in {"host", "port", "timeout"}]
        if unknown_tcp:
            raise ValueError(f"{location} 包含未知字段：{', '.join(unknown_tcp)}")
        host = item.get("host")
        if not isinstance(host, str) or not host.strip():
            raise ValueError(f"{location} 的 host 必须是非空字符串")
        if "port" not in item:
            raise ValueError(f"{location} 缺少 port")
        timeout = _as_positive_seconds(item.get("timeout"), f"{location} timeout", 3.0)
        tcp.append(
            {
                "host": host.strip(),
                "port": _parse_port(item["port"], f"{location} port"),
                "timeout": timeout,
            }
        )

    http_raw = raw.get("http", [])
    if http_raw is None:
        http_raw = []
    if not isinstance(http_raw, list):
        raise ValueError("preflight.http 必须是列表")
    http: list[dict[str, Any]] = []
    for index, item in enumerate(http_raw, 1):
        location = f"preflight.http 第 {index} 项"
        if isinstance(item, str) and item.strip():
            http.append(
                {"url": item.strip(), "expect_status": None, "contains": None, "timeout": 5.0}
            )
            continue
        if not isinstance(item, dict):
            raise ValueError(f"{location} 必须是 URL 字符串或包含 url 的映射")
        unknown_http = [key for key in item if key not in {"url", "expect_status", "contains", "timeout"}]
        if unknown_http:
            raise ValueError(f"{location} 包含未知字段：{', '.join(unknown_http)}")
        url = item.get("url")
        if not isinstance(url, str) or not url.strip():
            raise ValueError(f"{location} 的 url 必须是非空字符串")
        expect_status = None
        if "expect_status" in item and item["expect_status"] is not None:
            expect_status = _parse_status_codes(item["expect_status"], f"{location} 的 expect_status")
        contains = item.get("contains")
        if contains is not None and (not isinstance(contains, str) or not contains):
            raise ValueError(f"{location} 的 contains 必须是非空字符串")
        timeout = _as_positive_seconds(item.get("timeout"), f"{location} timeout", 5.0)
        http.append(
            {
                "url": url.strip(),
                "expect_status": expect_status,
                "contains": contains,
                "timeout": timeout,
            }
        )

    return PreflightConfig(env=env, files=files, tcp=tcp, http=http, tools=tools)


def load_demo(
    path: str | Path,
    context_path: str | Path | None = None,
    *,
    allow_unresolved_env: bool = False,
) -> Demo:
    demo_path = Path(path)
    data = expand_components(load_document(demo_path))

    context = load_context(context_path)
    d = data.get("demo")
    if d is None:
        d = {}
        data["demo"] = d
    if not isinstance(d, dict):
        raise ValueError("demo 段必须是 YAML 映射")

    # 生成的 context 代表当前已准备好的环境，优先于 YAML 内可复用的默认值。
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

    platform = d.get("platform", "web")
    if platform not in PLATFORMS:
        raise ValueError(f"demo.platform 必须是：{', '.join(sorted(PLATFORMS))}")

    base_url = d.get("base_url")
    if platform == "web" and (not base_url or not isinstance(base_url, str)):
        raise ValueError("缺少 demo.base_url（可在 YAML 或 --context JSON 中提供）")
    if base_url is not None and not isinstance(base_url, str):
        raise ValueError("demo.base_url 必须是字符串")
    if base_url is None:
        base_url = ""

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

    window = _validate_window_spec(d.get("window"), "demo.window")

    desktop_raw = d.get("desktop") or {}
    if not isinstance(desktop_raw, dict):
        raise ValueError("demo.desktop 必须是映射")
    size = desktop_raw.get("size", DesktopConfig.size)
    if not isinstance(size, str) or not SIZE_RE.fullmatch(size) or any(
        int(part) <= 0 for part in size.split("x")
    ):
        raise ValueError("demo.desktop.size 必须是 WxH，例如 1920x1080")
    monitor = desktop_raw.get("monitor", DesktopConfig.monitor)
    if isinstance(monitor, bool) or not isinstance(monitor, int) or monitor < 0:
        raise ValueError("demo.desktop.monitor 必须是非负整数")
    desktop = DesktopConfig(
        size=size,
        fps=_as_positive_int(desktop_raw.get("fps"), "demo.desktop.fps", DesktopConfig.fps),
        monitor=monitor,
        start_delay=_as_non_negative_number(
            desktop_raw.get("start_delay"), "demo.desktop.start_delay", DesktopConfig.start_delay
        ),
        stop_delay=_as_non_negative_number(
            desktop_raw.get("stop_delay"), "demo.desktop.stop_delay", DesktopConfig.stop_delay
        ),
    )

    setup = _validate_steps(data.get("setup") or [], "setup", platform)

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

        continuation = raw.get("continuation", False)
        if not isinstance(continuation, bool):
            raise ValueError(f"镜头 {shot_id}.continuation 必须是布尔值 true/false")
        if continuation and fresh_context:
            raise ValueError(f"镜头 {shot_id}.continuation 与 fresh_context 互斥")
        if continuation and i == 1:
            raise ValueError(f"镜头 {shot_id}.continuation 不能用于第一个镜头")
        if continuation and platform != "web":
            raise ValueError(f"镜头 {shot_id}.continuation 仅支持 web 平台")

        tail_raw = raw.get("tail", raw.get("hold"))
        if tail_raw is not None and (not _is_number(tail_raw) or tail_raw < 0):
            raise ValueError(f"镜头 {shot_id}.tail 必须是非负数字秒")
        allow_freeze = raw.get("allow_freeze", False)
        if not isinstance(allow_freeze, bool):
            raise ValueError(f"镜头 {shot_id}.allow_freeze 必须是布尔值 true/false")
        freeze_raw = raw.get("freeze_animations")
        if freeze_raw is not None and not isinstance(freeze_raw, bool):
            raise ValueError(f"镜头 {shot_id}.freeze_animations 必须是布尔值 true/false 或省略")
        record_after_ready = raw.get("record_after_ready", False)
        if not isinstance(record_after_ready, bool):
            raise ValueError(f"镜头 {shot_id}.record_after_ready 必须是布尔值 true/false")

        shots.append(
            Shot(
                id=shot_id,
                narration=narration.strip(),
                steps=_validate_steps(raw.get("steps") or [], f"镜头 {shot_id}.steps", platform),
                fresh_context=fresh_context,
                continuation=continuation,
                tail=float(tail_raw) if tail_raw is not None else None,
                allow_freeze=allow_freeze,
                freeze_animations=freeze_raw,
                record_after_ready=record_after_ready,
            )
        )

    voice = d.get("voice", Demo.voice)
    rate = d.get("rate", Demo.rate)
    if not isinstance(voice, str) or not voice.strip():
        raise ValueError("demo.voice 必须是非空字符串")
    from .voices import validate_voice

    voice = validate_voice(voice)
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

    page_background_raw = d.get("page_background", Demo.page_background)
    if not isinstance(page_background_raw, str):
        raise ValueError("demo.page_background 必须是颜色字符串")
    page_background = page_background_raw.strip()

    browser_args_raw = d.get("browser_args", [])
    if not isinstance(browser_args_raw, list) or any(
        not isinstance(item, str) or not item.strip() for item in browser_args_raw
    ):
        raise ValueError("demo.browser_args 必须是非空字符串列表")
    browser_args = [item.strip() for item in browser_args_raw]

    block_external = d.get("block_external", Demo.block_external)
    if not isinstance(block_external, bool):
        raise ValueError("demo.block_external 必须是布尔值 true/false")

    freeze_animations = d.get("freeze_animations", Demo.freeze_animations)
    if not isinstance(freeze_animations, bool):
        raise ValueError("demo.freeze_animations 必须是布尔值 true/false")

    cards_dir_raw = d.get("cards_dir", Demo.cards_dir)
    if not isinstance(cards_dir_raw, str):
        raise ValueError("demo.cards_dir 必须是字符串")
    cards_dir = cards_dir_raw.strip()

    def _parse_str_list(key: str) -> list[str]:
        raw_list = d.get(key, [])
        if not isinstance(raw_list, list) or any(
            not isinstance(item, str) or not item.strip() for item in raw_list
        ):
            raise ValueError(f"demo.{key} 必须是非空字符串列表")
        return [item.strip() for item in raw_list]

    pre_record = _parse_str_list("pre_record")
    post_record = _parse_str_list("post_record")

    shared_setup = d.get("shared_setup", Demo.shared_setup)
    if not isinstance(shared_setup, bool):
        raise ValueError("demo.shared_setup 必须是布尔值 true/false")

    fingerprint_raw = d.get("fingerprint", Demo.fingerprint)
    if not isinstance(fingerprint_raw, str):
        raise ValueError("demo.fingerprint 必须是字符串")
    fingerprint = fingerprint_raw.strip()

    login_raw = d.get("login")
    if login_raw is not None and not isinstance(login_raw, dict):
        raise ValueError("demo.login 必须是映射")
    unknown_login = [
        key
        for key in (login_raw or {})
        if key
        not in {
            "path",
            "user_env",
            "pass_env",
            "user_selector",
            "pass_selector",
            "submit",
            "ready",
            "timeout",
        }
    ]
    if unknown_login:
        raise ValueError(f"demo.login 包含未知字段：{', '.join(unknown_login)}")
    login: dict[str, Any] = {}
    if login_raw is not None:
        login = {
            "path": str(login_raw.get("path") or "/login"),
            "user_env": str(login_raw.get("user_env") or "AUTODEMO_USER"),
            "pass_env": str(login_raw.get("pass_env") or "AUTODEMO_PASS"),
            "user_selector": str(
                login_raw.get("user_selector") or "input[name='username'], input[type='text']"
            ),
            "pass_selector": str(login_raw.get("pass_selector") or "input[type='password']"),
            "submit": str(login_raw.get("submit") or "button[type='submit']"),
            "ready": str(login_raw.get("ready") or ""),
            "timeout": _as_positive_seconds(login_raw.get("timeout"), "demo.login.timeout", 15.0),
        }

    disk_min_gb = d.get("disk_min_gb", Demo.disk_min_gb)
    if not isinstance(disk_min_gb, (int, float)) or isinstance(disk_min_gb, bool) or disk_min_gb < 0:
        raise ValueError("demo.disk_min_gb 必须是非负数字")

    quality_raw = d.get("quality") or {}
    if not isinstance(quality_raw, dict):
        raise ValueError("demo.quality 必须是映射")
    unknown_quality = [key for key in quality_raw if key not in QUALITY_KEYS]
    if unknown_quality:
        raise ValueError(f"demo.quality 包含未知字段：{', '.join(unknown_quality)}")
    allow_blank_raw = quality_raw.get("allow_blank_selectors", [])
    if not isinstance(allow_blank_raw, list) or any(
        not isinstance(item, str) or not item.strip() for item in allow_blank_raw
    ):
        raise ValueError("demo.quality.allow_blank_selectors 必须是非空 CSS 选择器字符串列表")
    quality = QualityConfig(
        min_text_length=_as_positive_int(
            quality_raw.get("min_text_length"),
            "demo.quality.min_text_length",
            QualityConfig.min_text_length,
        ),
        blank_pixel_stddev=_as_non_negative_number(
            quality_raw.get("blank_pixel_stddev"),
            "demo.quality.blank_pixel_stddev",
            QualityConfig.blank_pixel_stddev,
        ),
        allow_blank_selectors=[item.strip() for item in allow_blank_raw],
        black_frame_ratio=_as_unit_ratio(
            quality_raw.get("black_frame_ratio"),
            "demo.quality.black_frame_ratio",
            QualityConfig.black_frame_ratio,
        ),
        min_black_duration=_as_non_negative_number(
            quality_raw.get("min_black_duration"),
            "demo.quality.min_black_duration",
            QualityConfig.min_black_duration,
        ),
        freeze_frame_ratio=_as_unit_ratio(
            quality_raw.get("freeze_frame_ratio"),
            "demo.quality.freeze_frame_ratio",
            QualityConfig.freeze_frame_ratio,
        ),
        min_freeze_duration=_as_non_negative_number(
            quality_raw.get("min_freeze_duration"),
            "demo.quality.min_freeze_duration",
            QualityConfig.min_freeze_duration,
        ),
        uniform_frame_fps=_as_positive_int(
            quality_raw.get("uniform_frame_fps"),
            "demo.quality.uniform_frame_fps",
            QualityConfig.uniform_frame_fps,
        ),
        uniform_frame_width=_as_positive_int(
            quality_raw.get("uniform_frame_width"),
            "demo.quality.uniform_frame_width",
            QualityConfig.uniform_frame_width,
        ),
        uniform_frame_height=_as_positive_int(
            quality_raw.get("uniform_frame_height"),
            "demo.quality.uniform_frame_height",
            QualityConfig.uniform_frame_height,
        ),
        uniform_std_threshold=_as_non_negative_number(
            quality_raw.get("uniform_std_threshold"),
            "demo.quality.uniform_std_threshold",
            QualityConfig.uniform_std_threshold,
        ),
        uniform_min_duration=_as_non_negative_number(
            quality_raw.get("uniform_min_duration"),
            "demo.quality.uniform_min_duration",
            QualityConfig.uniform_min_duration,
        ),
        uniform_error_duration=_as_non_negative_number(
            quality_raw.get("uniform_error_duration"),
            "demo.quality.uniform_error_duration",
            QualityConfig.uniform_error_duration,
        ),
        silence_ratio=_as_unit_ratio(
            quality_raw.get("silence_ratio"),
            "demo.quality.silence_ratio",
            QualityConfig.silence_ratio,
        ),
        min_silence_duration=_as_non_negative_number(
            quality_raw.get("min_silence_duration"),
            "demo.quality.min_silence_duration",
            QualityConfig.min_silence_duration,
        ),
        audio_truncation_tolerance=_as_non_negative_number(
            quality_raw.get("audio_truncation_tolerance"),
            "demo.quality.audio_truncation_tolerance",
            QualityConfig.audio_truncation_tolerance,
        ),
        min_subtitle_coverage=_as_unit_ratio(
            quality_raw.get("min_subtitle_coverage"),
            "demo.quality.min_subtitle_coverage",
            QualityConfig.min_subtitle_coverage,
        ),
    )

    compose_raw = d.get("compose") or {}
    if not isinstance(compose_raw, dict):
        raise ValueError("demo.compose 必须是映射")
    unknown_compose = [key for key in compose_raw if key not in COMPOSE_KEYS]
    if unknown_compose:
        raise ValueError(f"demo.compose 包含未知字段：{', '.join(unknown_compose)}")
    compose_size = compose_raw.get("size", ComposeConfig.size)
    if (
        not isinstance(compose_size, str)
        or not SIZE_RE.fullmatch(compose_size)
        or any(int(part) <= 0 for part in compose_size.split("x"))
    ):
        raise ValueError("demo.compose.size 必须是 WxH，例如 1920x1080")
    compose_crf = compose_raw.get("crf", ComposeConfig.crf)
    if isinstance(compose_crf, bool) or not isinstance(compose_crf, int) or not 0 <= compose_crf <= 51:
        raise ValueError("demo.compose.crf 必须是 0-51 的整数")
    compose_preset = compose_raw.get("preset", ComposeConfig.preset)
    if compose_preset not in X264_PRESETS:
        raise ValueError(f"demo.compose.preset 必须是：{', '.join(sorted(X264_PRESETS))}")
    compose_bitrate = compose_raw.get("audio_bitrate", ComposeConfig.audio_bitrate)
    if not isinstance(compose_bitrate, str) or not AUDIO_BITRATE_RE.fullmatch(compose_bitrate):
        raise ValueError("demo.compose.audio_bitrate 必须是比特率字符串，例如 192k")
    compose = ComposeConfig(
        size=compose_size,
        fps=_as_positive_int(compose_raw.get("fps"), "demo.compose.fps", ComposeConfig.fps),
        crf=compose_crf,
        preset=compose_preset,
        audio_bitrate=compose_bitrate,
    )

    subtitle_raw = d.get("subtitle") or {}
    if not isinstance(subtitle_raw, dict):
        raise ValueError("demo.subtitle 必须是映射")
    unknown_subtitle = [key for key in subtitle_raw if key not in SUBTITLE_KEYS]
    if unknown_subtitle:
        raise ValueError(f"demo.subtitle 包含未知字段：{', '.join(unknown_subtitle)}")
    subtitle_font = subtitle_raw.get("font", SubtitleStyle.font)
    if not isinstance(subtitle_font, str):
        raise ValueError("demo.subtitle.font 必须是字符串")
    subtitle_size = subtitle_raw.get("font_size", SubtitleStyle.font_size)
    if not _is_number(subtitle_size) or float(subtitle_size) <= 0:
        raise ValueError("demo.subtitle.font_size 必须是正数")
    subtitle_color = subtitle_raw.get("color", SubtitleStyle.color)
    if not isinstance(subtitle_color, str) or not HEX_COLOR_RE.fullmatch(subtitle_color):
        raise ValueError("demo.subtitle.color 必须是 #RRGGBB 颜色")
    subtitle_outline_color = subtitle_raw.get("outline_color", SubtitleStyle.outline_color)
    if not isinstance(subtitle_outline_color, str) or not HEX_COLOR_RE.fullmatch(subtitle_outline_color):
        raise ValueError("demo.subtitle.outline_color 必须是 #RRGGBB 颜色")
    subtitle_bold = subtitle_raw.get("bold", SubtitleStyle.bold)
    if not isinstance(subtitle_bold, bool):
        raise ValueError("demo.subtitle.bold 必须是布尔值 true/false")
    subtitle_align = subtitle_raw.get("align", SubtitleStyle.align)
    if not isinstance(subtitle_align, str) or subtitle_align not in SUBTITLE_ALIGNS:
        raise ValueError(f"demo.subtitle.align 必须是：{', '.join(SUBTITLE_ALIGNS)}")
    subtitle = SubtitleStyle(
        font=subtitle_font.strip(),
        font_size=float(subtitle_size),
        color=subtitle_color,
        outline_color=subtitle_outline_color,
        outline=_as_non_negative_number(
            subtitle_raw.get("outline"), "demo.subtitle.outline", SubtitleStyle.outline
        ),
        shadow=_as_non_negative_number(
            subtitle_raw.get("shadow"), "demo.subtitle.shadow", SubtitleStyle.shadow
        ),
        margin_v=_as_non_negative_number(
            subtitle_raw.get("margin_v"), "demo.subtitle.margin_v", SubtitleStyle.margin_v
        ),
        margin_h=_as_non_negative_number(
            subtitle_raw.get("margin_h"), "demo.subtitle.margin_h", SubtitleStyle.margin_h
        ),
        bold=subtitle_bold,
        align=subtitle_align,
    )

    preflight = _parse_preflight(data.get("preflight"), demo_path.resolve().parent)

    return Demo(
        name=str(name),
        base_url=base_url.rstrip("/"),
        platform=platform,
        window=window,
        desktop=desktop,
        viewport=viewport,
        voice=voice,
        rate=rate,
        headless=bool(d.get("headless", Demo.headless)),
        cursor_highlight=cursor_highlight,
        mask_selectors=mask_selectors,
        page_background=page_background,
        browser_args=browser_args,
        block_external=block_external,
        freeze_animations=freeze_animations,
        cards_dir=cards_dir,
        pre_record=pre_record,
        post_record=post_record,
        shared_setup=shared_setup,
        fingerprint=fingerprint,
        login=login,
        disk_min_gb=float(disk_min_gb),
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
        quality=quality,
        compose=compose,
        subtitle=subtitle,
        preflight=preflight,
    )
