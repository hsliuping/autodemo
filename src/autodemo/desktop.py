"""Windows desktop automation engine (UIA primary, OCR / template fallback).

Used when ``demo.platform: win32``. Recording is physical-screen capture via
ffmpeg (ddagrab with gdigrab fallback), so the rest of the pipeline
(voice / subtitles / compose) is unchanged. Determinism is preserved: every
step is driven from the YAML, no vision model runs at record time.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import importlib.util
import queue
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .av import ffmpeg_version
from .cache import artifact_key, is_reusable, mark_reused, write_meta
from .record import RecordedShot
from .schema import Demo, Shot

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

CRITERIA_KEYS = {"name", "title", "title_re", "class_name", "control_type", "auto_id", "index"}


def _missing_dependency(module: str, package: str) -> None:
    raise RuntimeError(
        f"缺少依赖 {module}，请先安装：pip install -e \".{package}\""
    )


def _safe_describe(target: Any) -> str:
    try:
        if isinstance(target, dict):
            return _describe_target(target)
    except Exception:
        pass
    return str(target)


def normalize_hotkey(spec: str) -> str:
    """Convert ``ctrl+shift+s`` style hotkeys to pywinauto send_keys syntax."""
    tokens = [part.strip().lower() for part in spec.split("+") if part.strip()]
    if not tokens:
        raise ValueError("hotkey 为空")
    modifiers = ""
    final = ""
    for token in tokens:
        if token in {"ctrl", "control"}:
            modifiers += "^"
        elif token in {"alt", "option"}:
            modifiers += "%"
        elif token in {"shift"}:
            modifiers += "+"
        elif token in {"win", "super"}:
            modifiers += "{WIN}"
        else:
            final = token
    if not final:
        raise ValueError(f"hotkey 缺少主键：{spec}")
    return modifiers + final


def parse_target(spec: Any) -> dict[str, Any]:
    """Normalize a win_* target into criteria / anchor / point fields."""
    if isinstance(spec, dict):
        target = dict(spec)
    elif isinstance(spec, str) and spec.strip():
        target = {}
        for part in spec.split(","):
            part = part.strip()
            if not part:
                continue
            if "=" not in part:
                raise ValueError(f"目标片段无法解析：{part!r}")
            key, value = part.split("=", 1)
            target[key.strip()] = value.strip()
    else:
        raise ValueError("目标必须是非空字符串或映射")
    if "window" in target and isinstance(target["window"], str):
        target["window"] = {"title": target["window"]}
    return target


def _target_kind(target: dict[str, Any]) -> str:
    if "text" in target:
        return "text"
    if "image" in target:
        return "image"
    if "x" in target and "y" in target:
        return "point"
    if target.keys() & CRITERIA_KEYS:
        return "uia"
    raise ValueError("目标至少需要 name/control_type/auto_id/text/image/x+y 之一")


@dataclass
class WindowInfo:
    title: str
    class_name: str
    left: int
    top: int
    right: int
    bottom: int


class UiaDriver:
    """Thin wrapper over pywinauto's UIA backend. Injectable for tests."""

    def __init__(self) -> None:
        try:
            from pywinauto import Desktop
        except ImportError as exc:
            raise RuntimeError("缺少 pywinauto，请先安装 pip install -e \".[desktop]\"") from exc

        self._desktop = Desktop(backend="uia")
        from pywinauto.keyboard import send_keys

        self._send_keys = send_keys

    @staticmethod
    def _is_visible(wrapper: Any) -> bool:
        try:
            return bool(wrapper.is_visible())
        except Exception:
            return True

    def _select_window(self, spec: dict[str, Any], timeout_ms: float) -> Any:
        kwargs = {key: value for key, value in spec.items() if key not in {"timeout", "index"}}
        index = int(spec.get("index", 0))
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            try:
                matches = self._desktop.windows(**kwargs)
            except Exception:
                matches = []
            if matches:
                visible = [item for item in matches if self._is_visible(item)]
                pool = visible or matches
                if index >= len(pool):
                    raise TimeoutError(
                        f"匹配到 {len(pool)} 个窗口，index={index} 越界：{spec}"
                    )
                return pool[index]
            if time.monotonic() >= deadline:
                raise TimeoutError(f"找不到窗口：{spec}")
            time.sleep(0.2)

    def window(self, spec: dict[str, Any], timeout_ms: float) -> Any:
        return self._select_window(spec, timeout_ms)

    def activate_window(self, spec: dict[str, Any], timeout_ms: float) -> Any:
        window = self._select_window(spec, timeout_ms)
        window.set_focus()
        try:
            if not window.is_active():
                window.set_focus()
        except Exception:
            pass
        return window

    def find_element(self, window_spec: dict[str, Any], target: dict[str, Any], timeout_ms: float) -> Any:
        criteria = {
            key: value
            for key, value in target.items()
            if key not in {"window", "timeout"}
        }
        index = int(criteria.pop("index", 0))
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            window = self._select_window(window_spec, timeout_ms) if window_spec else self._desktop.window()
            try:
                matches = window.descendants(**criteria) if criteria else [window]
            except Exception:
                matches = []
            if len(matches) > index:
                return matches[index]
            if time.monotonic() >= deadline:
                raise TimeoutError(f"找不到控件：{target}")
            time.sleep(0.2)

    def click_element(self, element: Any) -> None:
        element.click_input()

    def set_text(self, element: Any, text: str) -> None:
        try:
            element.set_edit_text(text)
        except Exception:
            element.set_value(text)

    def type_text(self, text: str) -> None:
        # pywinauto 默认不发送空格，必须显式开启 with_spaces。
        self._send_keys(text, with_spaces=True)

    def send_hotkey(self, sequence: str) -> None:
        self._send_keys(sequence)

    def scroll(self, dy: int, x: int, y: int) -> None:
        user32 = ctypes.windll.user32
        user32.SetCursorPos(int(x), int(y))
        user32.mouse_event(0x0800, 0, 0, dy, 0)


class CursorOverlay:
    """Transparent, click-through topmost window drawing the cursor ring.

    Mirrors the web page highlight on the physical screen. Failures disable
    the overlay silently; the highlight must never break an action.
    """

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._commands: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: Any = None
        self._running = False

    def start(self) -> bool:
        if not self.enabled:
            return False
        try:
            import tkinter as tk  # noqa: F401
        except ImportError:
            return False

        def _run() -> None:
            try:
                root = tk.Tk()
                root.overrideredirect(True)
                root.attributes("-topmost", True)
                root.attributes("-transparentcolor", "#010101")
                width = root.winfo_screenwidth()
                height = root.winfo_screenheight()
                root.geometry(f"{width}x{height}+0+0")
                canvas = tk.Canvas(root, bg="#010101", highlightthickness=0)
                canvas.pack(fill="both", expand=True)
                self._last: tuple[int, int] | None = None
                _apply_click_through(root)
                ring = canvas.create_oval(0, 0, 24, 24, outline="#FFD54A", width=3, state="hidden")
                canvas.create_text(0, 0, text="", state="hidden")
                ripples: list[Any] = []

                def drain() -> None:
                    stop_requested = False
                    while True:
                        try:
                            cmd, payload = self._commands.get_nowait()
                        except queue.Empty:
                            break
                        if cmd == "stop":
                            stop_requested = True
                            break
                        if cmd == "move":
                            x, y = payload
                            self._last = (x, y)
                            canvas.coords(ring, x - 12, y - 12, x + 12, y + 12)
                            canvas.itemconfig(ring, state="normal")
                        elif cmd == "click":
                            x, y = payload
                            self._last = (x, y)
                            ripple = canvas.create_oval(
                                x - 6, y - 6, x + 6, y + 6, outline="#FFD54A", width=2
                            )
                            ripples.append((ripple, time.monotonic()))
                            canvas.coords(ring, x - 12, y - 12, x + 12, y + 12)
                            canvas.itemconfig(ring, state="normal")
                        elif cmd == "hide":
                            canvas.itemconfig(ring, state="hidden")
                        elif cmd == "show":
                            if self._last is not None:
                                x, y = self._last
                                canvas.coords(ring, x - 12, y - 12, x + 12, y + 12)
                                canvas.itemconfig(ring, state="normal")

                    now = time.monotonic()
                    ripples[:] = [
                        (item, started)
                        for item, started in ripples
                        if now - started < 0.6
                    ]
                    for item, started in ripples:
                        progress = min((now - started) / 0.6, 1.0)
                        cx, cy = canvas.coords(item)[:4]
                        canvas.coords(item, cx - 6 - 30 * progress, cy - 6 - 30 * progress,
                                      cx + 6 + 30 * progress, cy + 6 + 30 * progress)
                        canvas.itemconfig(item, state="hidden" if progress >= 1 else "normal")
                    if not stop_requested:
                        root.after(16, drain)

                self._running = True
                root.after(16, drain)
                root.mainloop()
                root.destroy()
                self._running = False
            except Exception:
                self._running = False
            finally:
                root = canvas = ring = None  # type: ignore[assignment]

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        if self._thread is None:
            return
        self._commands.put(("stop", None))
        if self._thread.is_alive():
            self._thread.join(timeout=2)
        self._thread = None
        self._running = False

    def move_to(self, x: int, y: int) -> None:
        self._commands.put(("move", (x, y)))

    def click(self, x: int, y: int) -> None:
        self._commands.put(("click", (x, y)))

    def hide(self) -> None:
        self._commands.put(("hide", None))

    def show(self) -> None:
        self._commands.put(("show", None))


def _apply_click_through(root: Any) -> None:
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if not hwnd:
            hwnd = root.winfo_id()
        ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        style = (
            0x00080000  # WS_EX_LAYERED
            | 0x00000020  # WS_EX_TRANSPARENT
            | 0x08000000  # WS_EX_NOACTIVATE
        )
        ctypes.windll.user32.SetWindowLongW(hwnd, -20, ex_style | style)
    except Exception:
        pass


def list_visible_windows() -> list[WindowInfo]:
    """Enumerate visible top-level windows (ctypes, no extra dependency)."""
    user32 = ctypes.windll.user32
    results: list[WindowInfo] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p)
    def _callback(hwnd: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(max(length + 1, 1))
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        rect = ctypes.wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if buffer.value.strip():
            results.append(
                WindowInfo(
                    title=buffer.value,
                    class_name=cls.value,
                    left=rect.left,
                    top=rect.top,
                    right=rect.right,
                    bottom=rect.bottom,
                )
            )
        return True

    user32.EnumWindows(_callback, 0)
    return results


def capture_screen() -> Any:
    try:
        from PIL import ImageGrab
    except ImportError as exc:
        raise RuntimeError("缺少 pillow，请先安装 pip install -e \".[desktop]\"") from exc
    return ImageGrab.grab()


def detect_ocr_backend() -> str | None:
    if importlib.util.find_spec("rapidocr_onnxruntime") is not None:
        return "rapidocr"
    if importlib.util.find_spec("pytesseract") is not None:
        return "pytesseract"
    return None


def recognize_text(image: Any) -> list[tuple[str, tuple[int, int, int, int]]]:
    """OCR a screen image; returns (text, (x0, y0, x1, y1)) items."""
    backend = detect_ocr_backend()
    if backend is None:
        raise RuntimeError(
            "OCR 不可用：请安装 pip install rapidocr-onnxruntime 或 "
            "pip install pytesseract（需另装 Tesseract）"
        )
    if backend == "rapidocr":
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise RuntimeError("缺少 rapidocr_onnxruntime，请先安装") from exc
        engine = RapidOCR()
        import numpy as np

        array = np.asarray(image.convert("RGB"))[:, :, ::-1]
        result, _ = engine(array)
        items: list[tuple[str, tuple[int, int, int, int]]] = []
        for box, text, _score in result or []:
            xs = [point[0] for point in box]
            ys = [point[1] for point in box]
            items.append((text, (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys)))))
        return items

    import pytesseract

    data = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT)
    items = []
    for index, text in enumerate(data.get("text", [])):
        if not text.strip():
            continue
        x, y, w, h = data["left"][index], data["top"][index], data["width"][index], data["height"][index]
        items.append((text, (x, y, x + w, y + h)))
    return items


def match_template(screen: Any, image_path: str | Path, threshold: float) -> tuple[int, int] | None:
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError("缺少 opencv-python，请先安装 pip install -e \".[desktop]\"") from exc
    import numpy as np

    template = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if template is None:
        raise FileNotFoundError(f"模板图片不存在：{image_path}")
    screen_array = np.asarray(screen.convert("RGB"))[:, :, ::-1]
    if screen_array.shape[0] < template.shape[0] or screen_array.shape[1] < template.shape[1]:
        raise ValueError(
            f"模板比屏幕大：模板 {template.shape[:2]}，屏幕 {screen_array.shape[:2]}"
        )
    result = cv2.matchTemplate(screen_array, template, cv2.TM_CCOEFF_NORMED)
    _min, max_val, _max_loc, max_loc = cv2.minMaxLoc(result)
    if max_val < threshold:
        return None
    h, w = template.shape[:2]
    return (int(max_loc[0] + w / 2), int(max_loc[1] + h / 2))


def find_text_point(
    items: list[tuple[str, tuple[int, int, int, int]]], needle: str,
) -> tuple[int, int] | None:
    for text, (x0, y0, x1, y1) in items:
        if needle.lower() in text.lower():
            return ((x0 + x1) // 2, (y0 + y1) // 2)
    return None


def click_screen(x: int, y: int) -> None:
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP


def _fit_filter(size: str) -> str:
    """整屏捕获 → 等比缩放适配画布 → 居中加黑边（不裁剪）。"""
    w, h = size.split("x")
    return (
        f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    )


def _capture_command(out: Path, size: str, fps: int, monitor: int) -> list[str]:
    # 注意：ffmpeg 6.0 的 ddagrab 没有 output_size 选项（6.1+ 才有），
    # 因此全屏捕获后在 CPU 侧用 scale/pad 适配 desktop.size。
    return [
        "-y", "-hide_banner",
        "-filter_complex",
        f"ddagrab=output_idx={monitor}:framerate={fps},"
        f"hwdownload,format=bgra,{_fit_filter(size)},format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-tune", "zerolatency",
        str(out),
    ]


def _gdigrab_command(out: Path, size: str, fps: int) -> list[str]:
    # 回退路径同样整屏捕获（不使用 -video_size 裁剪），缩放适配后输出。
    return [
        "-y", "-hide_banner",
        "-f", "gdigrab", "-framerate", str(fps),
        "-i", "desktop",
        "-vf", f"{_fit_filter(size)},format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-tune", "zerolatency",
        str(out),
    ]


def _describe_target(target: dict[str, Any]) -> str:
    kind = _target_kind(target)
    if kind == "text":
        return f"text={target['text']}"
    if kind == "image":
        return f"image={target['image']}"
    if kind == "point":
        return f"({target['x']},{target['y']})"
    return ",".join(f"{key}={value}" for key, value in target.items() if key in CRITERIA_KEYS)


class DesktopSession:
    """Runs win32 steps against the live desktop, optionally while recording."""

    def __init__(
        self,
        demo: Demo,
        *,
        driver: Any = None,
        overlay: CursorOverlay | None = None,
        capture: Callable[[], Any] | None = None,
        recognize: Callable[[Any], list] | None = None,
        match: Callable[[Any, str, float], tuple[int, int] | None] | None = None,
        mouse_click: Callable[[int, int], None] | None = None,
        launched: list = None,
        log: Callable[[str], None] = print,
    ) -> None:
        self.demo = demo
        self.driver = driver or UiaDriver()
        self.overlay = overlay if overlay is not None else CursorOverlay(demo.cursor_highlight)
        self.capture = capture or capture_screen
        self.recognize = recognize or recognize_text
        self.match = match or match_template
        self.mouse_click = mouse_click or click_screen
        self.launched: list = launched if launched is not None else []
        self.log = log
        self._overlay_started = False

    def __enter__(self) -> "DesktopSession":
        self._overlay_started = self.overlay.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.overlay.stop()
        for proc in self.launched:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except Exception:
                        proc.kill()
            except Exception:
                pass

    # -- step execution ----------------------------------------------------

    def execute(self, steps: list[dict], shot_id: str) -> None:
        for index, step in enumerate(steps, 1):
            action = next(
                key for key in step if key in WIN_ACTIONS or key in {"wait", "screenshot"}
            )
            try:
                self._run_step(action, step[action], step)
            except Exception as exc:
                raise RuntimeError(
                    f"镜头 {shot_id} 第 {index} 步失败：动作={action}，"
                    f"目标={_safe_describe(step[action])!r}；原因：{exc}"
                ) from exc

    def _run_step(self, action: str, value: Any, step: dict) -> None:
        if action == "win_launch":
            self._win_launch(value)
        elif action == "win_activate":
            self._win_activate(value)
        elif action == "win_click":
            self._win_click(parse_target(value))
        elif action == "win_settext":
            target = parse_target(value["target"])
            if _target_kind(target) != "uia":
                raise ValueError("win_settext 需要 UIA 控件定位（name/control_type/auto_id）")
            element = self._resolve_uia(target)
            self.driver.set_text(element, value["text"])
        elif action == "win_type":
            text = value if isinstance(value, str) else value["text"]
            target_spec = value.get("target") if isinstance(value, dict) else None
            if target_spec:
                target = parse_target(target_spec)
                if _target_kind(target) == "uia":
                    self._resolve_uia(target).set_focus()
                elif _target_kind(target) == "point":
                    x, y = int(target["x"]), int(target["y"])
                    self.mouse_click(x, y)
                    self.overlay.click(x, y)
                else:
                    self._click_anchor(target, float(target.get("timeout", 10000)))
            self.driver.type_text(text)
        elif action == "win_hotkey":
            self.driver.send_hotkey(normalize_hotkey(value))
        elif action in {"wait", "win_wait"}:
            time.sleep(float(step[action] if action == "wait" else value))
        elif action == "win_wait_text":
            self._wait_for_text(parse_target(value) if isinstance(value, dict) else {"text": value}, step)
        elif action == "win_wait_image":
            spec = parse_target(value) if isinstance(value, dict) else {"image": value}
            self._wait_for_image(spec, step)
        elif action == "win_scroll":
            target = parse_target(value["target"]) if isinstance(value, dict) and "target" in value else {}
            point = self._resolve_point(target, value.get("timeout", 10000))
            self.driver.scroll(int(value["dy"]), point[0], point[1])
        elif action == "win_screenshot":
            self._win_screenshot(value)

    def _window_spec(self, spec: Any) -> dict[str, Any]:
        if isinstance(spec, dict) and spec:
            return {key: value for key, value in spec.items() if key != "timeout"}
        if isinstance(spec, str) and spec.strip():
            return {"title": spec.strip()}
        return self.demo.window

    def _resolve_uia(self, target: dict[str, Any]) -> Any:
        timeout_ms = float(target.get("timeout", 10000))
        return self.driver.find_element(self._window_spec(target.get("window")), target, timeout_ms)

    def _resolve_point(self, target: dict[str, Any], timeout_ms: float) -> tuple[int, int]:
        kind = _target_kind(target) if target else "window"
        if kind in {"text", "image"}:
            return self._wait_for_anchor(target, timeout_ms / 1000)
        if kind == "point":
            return (int(target["x"]), int(target["y"]))
        window = self._window_spec(target.get("window"))
        try:
            wrapper = self.driver.window(window, timeout_ms)
            rect = wrapper.rectangle()
            return ((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        except Exception:
            image = self.capture()
            return (image.size[0] // 2, image.size[1] // 2)

    def _win_launch(self, value: Any) -> None:
        if isinstance(value, str):
            command, argv, cwd = value, [], None
        else:
            command = value["path"]
            argv = list(value.get("args", []))
            cwd = value.get("cwd")
        try:
            proc = subprocess.Popen([command, *argv], cwd=cwd, shell=False)
        except OSError as exc:
            raise RuntimeError(f"无法启动程序：{command}（{exc}）") from exc
        self.launched.append(proc)
        self.log(f"[桌面] 已启动 {command}（pid={proc.pid}）")
        if isinstance(value, dict) and value.get("wait"):
            time.sleep(float(value["wait"]))

    def _win_activate(self, value: Any) -> None:
        spec = self._window_spec(value)
        try:
            self.driver.activate_window(spec, float(spec.get("timeout", 10000)))
        except Exception as exc:
            raise RuntimeError(f"无法激活窗口：{spec}（{exc}）") from exc

    def _click_anchor(self, target: dict[str, Any], timeout_ms: float) -> None:
        x, y = self._wait_for_anchor(target, timeout_ms / 1000)
        self.mouse_click(x, y)
        self.overlay.click(x, y)

    def _win_click(self, target: dict[str, Any]) -> None:
        kind = _target_kind(target)
        if kind == "uia":
            element = self._resolve_uia(target)
            try:
                rect = element.rectangle()
                self.overlay.click(
                    (rect.left + rect.right) // 2,
                    (rect.top + rect.bottom) // 2,
                )
            except Exception:
                pass
            self.driver.click_element(element)
            return
        if kind == "point":
            x, y = int(target["x"]), int(target["y"])
            self.mouse_click(x, y)
            self.overlay.click(x, y)
            return
        self._click_anchor(target, float(target.get("timeout", 10000)))

    def _wait_for_anchor(self, target: dict[str, Any], timeout_s: float) -> tuple[int, int]:
        deadline = time.monotonic() + timeout_s
        image = self.capture()
        while time.monotonic() < deadline:
            items = self.recognize(image) if "text" in target else []
            if "text" in target:
                point = find_text_point(items, str(target["text"]))
                if point is not None:
                    self.overlay.click(point[0], point[1])
                    return point
            else:
                point = self.match(image, target["image"], float(target.get("threshold", 0.9)))
                if point is not None:
                    self.overlay.click(point[0], point[1])
                    return point
            time.sleep(0.3)
            image = self.capture()
        kind = "文本" if "text" in target else "图片"
        raise TimeoutError(
            f"等待 {kind} 锚点超时（{timeout_s:.0f}s）：{target.get('text') or target.get('image')}"
        )

    @staticmethod
    def _timeout_seconds(spec: dict[str, Any], step: dict) -> float:
        if spec.get("timeout") is not None:
            return float(spec["timeout"])
        if step.get("timeout") is not None:
            return float(step["timeout"]) / 1000.0
        return 10.0

    def _wait_for_text(self, target: dict[str, Any], step: dict) -> None:
        timeout = self._timeout_seconds(target, step)
        deadline = time.monotonic() + timeout
        image = self.capture()
        while time.monotonic() < deadline:
            for text, _box in self.recognize(image):
                if str(target["text"]).lower() in text.lower():
                    return
            time.sleep(0.3)
            image = self.capture()
        raise TimeoutError(f"OCR 等待文本超时（{timeout:.0f}s）：{target['text']}")

    def _wait_for_image(self, spec: dict[str, Any], step: dict) -> None:
        timeout = self._timeout_seconds(spec, step)
        deadline = time.monotonic() + timeout
        image = self.capture()
        while time.monotonic() < deadline:
            if self.match(image, spec["image"], float(spec.get("threshold", 0.9))) is not None:
                return
            time.sleep(0.3)
            image = self.capture()
        raise TimeoutError(f"等待模板图片超时（{timeout:.0f}s）：{spec['image']}")

    def _win_screenshot(self, value: Any) -> None:
        path = value if isinstance(value, str) else value["path"]
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.overlay.hide()
        try:
            image = self.capture()
            image.save(str(path))
        finally:
            self.overlay.show()

    # -- recording ---------------------------------------------------------

    def capture_failure(
        self, out_dir: Path, stem: str, evidence_root: Path | None = None
    ) -> None:
        evidence = (evidence_root or out_dir / "evidence") / stem
        try:
            image = self.capture()
            png = out_dir / f"{stem}.error.png"
            image.save(str(png))
            evidence.mkdir(parents=True, exist_ok=True)
            if png.exists():
                shutil.copy2(png, evidence / "error.png")
        except Exception:
            pass
        try:
            lines = ["可见窗口："]
            for info in list_visible_windows():
                lines.append(
                    f"  {info.title}  class={info.class_name}  "
                    f"rect=({info.left},{info.top},{info.right},{info.bottom})"
                )
            text = "\n".join(lines)
            (out_dir / f"{stem}.error.txt").write_text(text, encoding="utf-8")
            evidence.mkdir(parents=True, exist_ok=True)
            (evidence / "windows.txt").write_text(text, encoding="utf-8")
        except Exception:
            pass
        ffmpeg_log = out_dir / f"{stem}.log"
        if ffmpeg_log.exists():
            try:
                evidence.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ffmpeg_log, evidence / "ffmpeg.log")
            except Exception:
                pass

    def record_shot(
        self,
        shot: Shot,
        dest: Path,
        log: Callable[[str], None] = print,
    ) -> None:
        cfg = self.demo.desktop
        log(f"[桌面] ffmpeg 启动（{cfg.size} @ {cfg.fps}fps）")
        dest.unlink(missing_ok=True)
        proc = self._start_capture(dest, cfg, log)
        log_path = dest.with_suffix(".log")
        failed = False
        try:
            time.sleep(cfg.start_delay)
            self.execute(shot.steps, shot.id)
            time.sleep(cfg.stop_delay)
        except Exception:
            failed = True
            raise
        finally:
            self._stop_capture(proc, dest)
            if not failed:
                try:
                    log_path.unlink()
                except FileNotFoundError:
                    pass

    def _start_capture(self, dest: Path, cfg, log: Callable[[str], None] = print) -> subprocess.Popen:
        from .av import resolve_tool

        ffmpeg = resolve_tool("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("未找到 ffmpeg，请先安装或设置 AUTODEMO_FFMPEG_BIN")
        log_path = dest.with_suffix(".log")
        try:
            proc = subprocess.Popen(
                [ffmpeg] + _capture_command(dest, cfg.size, cfg.fps, cfg.monitor),
                stdin=subprocess.PIPE,
                stdout=log_path.open("wb"),
                stderr=subprocess.STDOUT,
            )
            time.sleep(0.5)
            if proc.poll() is not None:
                raise OSError("ddagrab 启动失败，回退 gdigrab")
            return proc
        except OSError:
            # ddagrab 需要 ffmpeg 6+ 且桌面复制可用；旧版本回退 gdigrab（仅主屏）。
            log("[桌面] ddagrab 不可用，回退 gdigrab 整屏捕获")
            return subprocess.Popen(
                [ffmpeg] + _gdigrab_command(dest, cfg.size, cfg.fps),
                stdin=subprocess.PIPE,
                stdout=log_path.open("wb"),
                stderr=subprocess.STDOUT,
            )

    def _stop_capture(self, proc: subprocess.Popen, dest: Path) -> None:
        try:
            proc.stdin.write(b"q\n")
            proc.stdin.flush()
            proc.wait(timeout=10)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
        if not dest.exists() or dest.stat().st_size == 0:
            raise RuntimeError(f"录屏失败：{dest} 未产生视频，请检查 ffmpeg 版本与桌面捕获能力")


def record_desktop_shots(
    demo: Demo,
    out_dir: str | Path,
    only: list[str] | None = None,
    force: bool = False,
    evidence_dir: str | Path | None = None,
) -> list[RecordedShot]:
    """Record one desktop mp4 per shot, mirroring the web pipeline contract."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    evidence_root = Path(evidence_dir) if evidence_dir else out / "evidence"

    only_set = set(only) if only is not None else None
    if only_set is not None:
        known = {shot.id for shot in demo.shots}
        unknown = sorted(only_set - known)
        if unknown:
            raise ValueError(f"--only 包含 YAML 中不存在的镜头 id: {', '.join(unknown)}")

    artifacts: list[RecordedShot] = []
    pending: list[tuple[int, Shot, Path, dict]] = []
    ff_version = ffmpeg_version()
    for idx, shot in enumerate(demo.shots, 1):
        dest = out / f"{idx:02d}-{shot.id}.mp4"
        key = artifact_key(demo, shot, ffmpeg_version=ff_version)
        selected = only_set is not None and shot.id in only_set
        if selected or (only_set is None and force):
            should_record = True
        else:
            should_record = not is_reusable(dest, key)
            if not should_record:
                mark_reused(dest, key)
        artifacts.append(RecordedShot(index=idx, id=shot.id, path=dest, reused=not should_record))
        if should_record:
            pending.append((idx, shot, dest, key))

    if not pending:
        print("[录制] 所有镜头素材均已存在，跳过桌面录制")
        return artifacts

    with DesktopSession(demo) as session:
        if demo.setup:
            print(f"[录制] setup（不导出，{len(demo.setup)} 步）")
            try:
                session.execute(demo.setup, "setup")
            except Exception:
                session.capture_failure(out, "setup", evidence_root=evidence_root)
                raise
        for idx, shot, dest, key in pending:
            print(f"[录制] {idx}/{len(demo.shots)} {shot.id}")
            stem = f"{idx:02d}-{shot.id}"
            try:
                session.record_shot(shot, dest)
            except Exception:
                session.capture_failure(out, stem, evidence_root=evidence_root)
                raise
            if not dest.exists():
                raise RuntimeError(f"镜头 {shot.id} 录制完成但未生成视频文件：{dest}")
            write_meta(dest, key)
            for suffix in (".error.png", ".error.txt"):
                (out / f"{stem}{suffix}").unlink(missing_ok=True)

    return artifacts
