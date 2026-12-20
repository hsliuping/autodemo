from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from autodemo import compose
from autodemo.cli import _srt, main as cli_main
from autodemo.context import ContextError, render_value
from autodemo.schema import ComposeConfig, Demo, Shot, SubtitleStyle, load_demo
from autodemo.subtitles import build_srt, split_chunks


class ContextSchemaTests(unittest.TestCase):
    def test_context_variables_and_environment_rendering(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            context = root / "context.json"
            context.write_text(
                json.dumps(
                    {
                        "base_url": "http://context.example",
                        "variables": {"query": "订单"},
                    }
                ),
                encoding="utf-8",
            )
            demo_yaml = root / "demo.yaml"
            demo_yaml.write_text(
                """
demo:
  name: sample
  base_url: "http://yaml.example"
shots:
  - id: one
    narration: 旁白
    steps:
      - goto: "/items/{{ env.TEST_ITEM }}"
      - fill: {selector: "#q", text: "{{ query }}"}
""",
                encoding="utf-8",
            )

            with mock.patch.dict(os.environ, {"TEST_ITEM": "42"}):
                demo = load_demo(demo_yaml, context)

            self.assertEqual(demo.base_url, "http://context.example")
            self.assertEqual(demo.shots[0].steps[0]["goto"], "/items/42")
            self.assertEqual(demo.shots[0].steps[1]["fill"]["text"], "订单")
            self.assertEqual(demo.variables["query"], "订单")

    def test_missing_variable_is_explicit(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            demo_yaml = Path(tmp) / "demo.yaml"
            demo_yaml.write_text(
                """
demo: {name: sample, base_url: "http://example.test"}
shots:
  - id: one
    narration: 旁白
    steps:
      - goto: "/{{ missing }}"
""",
                encoding="utf-8",
            )
            with self.assertRaises(ContextError):
                load_demo(demo_yaml)

    def test_unresolved_environment_placeholders_can_be_kept_for_compose(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            demo_yaml = Path(tmp) / "demo.yaml"
            demo_yaml.write_text(
                """
demo: {name: sample, base_url: "http://example.test"}
setup:
  - fill: {selector: "#user", text: "{{ env.AUTODEMO_TEST_MISSING_USER }}"}
shots:
  - {id: one, narration: 旁白}
""",
                encoding="utf-8",
            )
            demo = load_demo(demo_yaml, allow_unresolved_env=True)
            self.assertEqual(
                demo.setup[0]["fill"]["text"],
                "{{ env.AUTODEMO_TEST_MISSING_USER }}",
            )

    def test_javascript_braces_are_not_treated_as_templates(self) -> None:
        javascript = "const f = () => { if (x) { return {a: 1}; } };"
        self.assertEqual(render_value(javascript, {}), javascript)

    def test_invalid_and_duplicate_shot_ids_are_rejected(self) -> None:
        for shot_id in ("bad id", "bad/slash"):
            with self.subTest(shot_id=shot_id), tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
                demo_yaml = Path(tmp) / "demo.yaml"
                demo_yaml.write_text(
                    f"""
demo: {{name: sample, base_url: "http://example.test"}}
shots:
  - id: "{shot_id}"
    narration: 旁白
""",
                    encoding="utf-8",
                )
                with self.assertRaises(ValueError):
                    load_demo(demo_yaml)

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            demo_yaml = Path(tmp) / "demo.yaml"
            demo_yaml.write_text(
                """
demo: {name: sample, base_url: "http://example.test"}
shots:
  - {id: same, narration: 甲}
  - {id: same, narration: 乙}
""",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_demo(demo_yaml)

    def test_cursor_highlight_defaults_and_rejects_non_boolean(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            demo_yaml = root / "demo.yaml"
            demo_yaml.write_text(
                """
demo: {name: sample, base_url: "http://example.test"}
shots:
  - {id: one, narration: 旁白}
""",
                encoding="utf-8",
            )
            self.assertTrue(load_demo(demo_yaml).cursor_highlight)

            demo_yaml.write_text(
                """
demo: {name: sample, base_url: "http://example.test", cursor_highlight: false}
shots:
  - {id: one, narration: 旁白}
""",
                encoding="utf-8",
            )
            self.assertFalse(load_demo(demo_yaml).cursor_highlight)

            demo_yaml.write_text(
                """
demo: {name: sample, base_url: "http://example.test", cursor_highlight: "on"}
shots:
  - {id: one, narration: 旁白}
""",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_demo(demo_yaml)

    def test_mask_selectors_default_and_validation(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            demo_yaml = Path(tmp) / "demo.yaml"
            demo_yaml.write_text(
                """
demo:
  name: sample
  base_url: "http://example.test"
  mask_selectors: [".secret", "  [data-private]  "]
shots:
  - {id: one, narration: 旁白}
""",
                encoding="utf-8",
            )
            demo = load_demo(demo_yaml)
            self.assertEqual(demo.mask_selectors, [".secret", "[data-private]"])

            demo_yaml.write_text(
                """
demo:
  name: sample
  base_url: "http://example.test"
  mask_selectors: [""]
shots:
  - {id: one, narration: 旁白}
""",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_demo(demo_yaml)


class SubtitleTests(unittest.TestCase):
    def test_hard_cut_terminates_and_respects_limit(self) -> None:
        chunks = split_chunks("abcdefghij", 1)
        self.assertTrue(chunks)
        self.assertEqual("".join(chunks), "abcdefghij")
        self.assertTrue(all(len(chunk) <= 1 for chunk in chunks))

    def test_keeps_version_and_latin_tokens_intact(self) -> None:
        text = "欢迎参加 TradingAgents v4.0 小范围试用。"
        chunks = split_chunks(text, 22)
        joined = "".join(chunks)
        self.assertIn("v4.0", joined)
        self.assertTrue(any("v4.0" in chunk for chunk in chunks))
        self.assertFalse(any(chunk.endswith("v4.") or chunk.startswith("0") for chunk in chunks))
        self.assertLessEqual(max(map(len, chunks)), 23)

    def test_keeps_long_version_build_token_intact(self) -> None:
        chunks = split_chunks("页面应显示 v4.1.0-beta.1 这样的构建号。", 22)
        self.assertTrue(any("v4.1.0-beta.1" in chunk for chunk in chunks))

    def test_srt_timeline_includes_lead_and_tail(self) -> None:
        srt = build_srt(
            [
                {"audio": 2.0, "chunks": ["第一句。"]},
                {"audio": 4.0, "chunks": ["第二句。"]},
            ],
            lead=0.5,
            tail=1.0,
        )
        self.assertIn("00:00:00,500 --> 00:00:02,500", srt)
        self.assertIn("00:00:04,000 --> 00:00:08,000", srt)

    def test_srt_writer_creates_parent_directory(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            srt_path = Path(tmp) / "nested" / "demo.srt"
            demo = Demo(name="demo", base_url="http://example.test")
            _srt(demo, [{"audio": 1.0, "chunks": ["测试"]}], srt_path)
            self.assertTrue(srt_path.exists())


class ComposeCommandTests(unittest.TestCase):
    def test_shot_filter_adds_lead_delay_audio_pad_and_exact_duration(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            out = Path(tmp) / "clip.mp4"
            calls: list[list[str]] = []

            def fake_ffmpeg(args: list[str], cwd=None) -> None:
                calls.append(args)

            with (
                mock.patch.object(compose, "ffprobe_duration", return_value=2.0),
                mock.patch.object(compose, "ffmpeg", side_effect=fake_ffmpeg),
            ):
                compose.build_shot_clip(
                    Path("video.webm"),
                    Path("audio.mp3"),
                    target=3.5,
                    out=out,
                    lead=0.5,
                )

            args = calls[0]
            filter_complex = args[args.index("-filter_complex") + 1]
            self.assertIn("tpad=stop_mode=clone:stop_duration=1.500", filter_complex)
            self.assertIn("adelay=500:all=1", filter_complex)
            self.assertIn("apad", filter_complex)
            self.assertEqual(args[args.index("-t") + 1], "3.500")
            self.assertEqual(Path(args[-1]), out.resolve())

    def test_concat_uses_absolute_output_path(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            clips_dir = root / "work" / "clips"
            clips_dir.mkdir(parents=True)
            clip = clips_dir / "01-one.mp4"
            clip.write_bytes(b"fake")
            out = root / "dist" / "final.mp4"
            calls: list[list[str]] = []

            with mock.patch.object(compose, "ffmpeg", side_effect=lambda args, cwd=None: calls.append(args)):
                compose.concat_clips([clip], out, clips_dir)

            args = calls[0]
            self.assertEqual(Path(args[-1]), out.resolve())
            self.assertTrue((clips_dir / "concat.txt").exists())

    def test_burn_subtitles_runs_next_to_video_with_absolute_output(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            clips_dir = root / "work" / "clips"
            clips_dir.mkdir(parents=True)
            video = clips_dir / "01-one.mp4"
            video.write_bytes(b"fake")
            srt = root / "dist" / "demo.srt"
            srt.parent.mkdir(parents=True)
            srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n测试\n", encoding="utf-8")
            out = root / "dist" / "burned.mp4"
            captured: dict = {}

            def fake_ffmpeg(args: list[str], cwd=None) -> None:
                captured["args"] = args
                captured["cwd"] = Path(cwd)

            with mock.patch.object(compose, "ffmpeg", side_effect=fake_ffmpeg):
                compose.burn_subtitles(video, srt, out)

            self.assertEqual(captured["cwd"], clips_dir)
            self.assertEqual(Path(captured["args"][-1]), out.resolve())
            self.assertIn("subtitles=.01-one.burn.srt", " ".join(captured["args"]))


class _DemoHandler(http.server.BaseHTTPRequestHandler):
    requests: list[tuple[str, str]] = []

    def do_GET(self) -> None:  # noqa: N802 - stdlib API
        type(self).requests.append((self.path, self.headers.get("Cookie", "")))
        if self.path.startswith("/setup"):
            body = b"<html><body><script>document.cookie='session=ok; path=/'</script>setup</body></html>"
        else:
            body = b"<html><body><div class='ready'>ready</div></body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


class PlaywrightRecordingTests(unittest.TestCase):
    def test_per_shot_recording_cookie_persistence_and_reuse(self) -> None:
        if not _ffmpeg_available():
            self.skipTest("ffmpeg 不可用：单镜自动裁掉片头遮罩需要 ffmpeg")
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright 未安装")

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                browser.close()
        except Exception as exc:
            self.skipTest(f"Chromium 不可用：{exc}")

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DemoHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        _DemoHandler.requests = []

        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
                from autodemo.record import record_shots

                demo = Demo(
                    name="probe",
                    base_url=base_url,
                    headless=True,
                    setup=[{"goto": "/setup"}, {"wait": 0.2}],
                    shots=[
                        Shot(
                            id="one",
                            narration="旁白一",
                            steps=[{"goto": "/one"}, {"wait_for": ".ready"}, {"wait": 0.2}],
                        ),
                        Shot(
                            id="two",
                            narration="旁白二",
                            steps=[{"goto": "/two"}, {"wait_for": ".ready"}, {"wait": 0.2}],
                        ),
                    ],
                )
                shots_dir = Path(tmp) / "shots"
                artifacts = record_shots(demo, shots_dir)
                self.assertEqual(len(artifacts), 2)
                self.assertTrue(all(item.path.exists() and item.path.stat().st_size > 0 for item in artifacts))
                self.assertTrue(
                    all(
                        "session=ok" in cookie
                        for path, cookie in _DemoHandler.requests
                        if path in ("/one", "/two")
                    )
                )

                reused = record_shots(demo, shots_dir)
                self.assertTrue(all(item.reused for item in reused))

                # 缓存键失效（步骤变化 / meta 不匹配）时必须重新录制
                from autodemo.cache import meta_path, read_meta, write_meta

                meta_file = meta_path(artifacts[0].path)
                self.assertTrue(meta_file.exists())
                self.assertEqual(read_meta(artifacts[0].path)["inputs"]["shot_id"], "one")
                write_meta(artifacts[0].path, {"key": "stale"})
                re_recorded = record_shots(demo, shots_dir)
                self.assertFalse(re_recorded[0].reused)
                self.assertTrue(re_recorded[1].reused)
                self.assertNotEqual(read_meta(artifacts[0].path)["key"], "stale")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_cursor_highlight_tracks_pointer_and_creates_click_ripple(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright 未安装")

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                browser.close()
        except Exception as exc:
            self.skipTest(f"Chromium 不可用：{exc}")

        from autodemo.record import CURSOR_HOST_ID, install_cursor_highlight

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DemoHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context()
                install_cursor_highlight(context)
                page = context.new_page()
                page.goto(f"{base_url}/cursor")
                page.wait_for_selector(".ready")
                page.mouse.move(12, 18)
                page.mouse.click(30, 40)
                state = page.evaluate(
                    """(hostId) => {
                      const host = document.getElementById(hostId);
                      const root = host && host.shadowRoot;
                      const cursor = root && root.getElementById('cursor');
                      const ripple = root && root.querySelector('.ripple');
                      return {
                        host: Boolean(host),
                        cursorLeft: cursor && cursor.style.left,
                        cursorTop: cursor && cursor.style.top,
                        cursorOpacity: cursor && cursor.style.opacity,
                        ripple: Boolean(ripple),
                      };
                    }""",
                    CURSOR_HOST_ID,
                )
                page.evaluate(
                    """() => {
                      const button = document.createElement('button');
                      button.id = 'real-click-target';
                      button.textContent = 'OK';
                      button.style.position = 'fixed';
                      button.style.left = '24px';
                      button.style.top = '24px';
                      button.style.zIndex = '1';
                      button.addEventListener('click', () => {
                        window.__autodemoRealClick = true;
                      });
                      document.body.appendChild(button);
                    }"""
                )
                page.locator("#real-click-target").click()
                real_click = page.evaluate("() => Boolean(window.__autodemoRealClick)")
                context.close()
                browser.close()

            self.assertTrue(real_click, "光标覆盖层不能拦截 Playwright 的真实点击")
            self.assertEqual(
                state,
                {
                    "host": True,
                    "cursorLeft": "30px",
                    "cursorTop": "40px",
                    "cursorOpacity": "1",
                    "ripple": True,
                },
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_mask_selectors_hide_dynamic_content(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright 未安装")

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                browser.close()
        except Exception as exc:
            self.skipTest(f"Chromium 不可用：{exc}")

        from autodemo.record import install_mask_selectors

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DemoHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context()
                install_mask_selectors(context, [".secret"])
                page = context.new_page()
                page.goto(f"{base_url}/mask")
                page.wait_for_selector(".ready")
                page.evaluate(
                    "() => { const el = document.createElement('div'); el.className = 'secret'; el.textContent = 'hidden'; document.body.appendChild(el); }"
                )
                display = page.locator(".secret").evaluate(
                    "el => getComputedStyle(el).display"
                )
                context.close()
                browser.close()
            self.assertEqual(display, "none")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class DesktopSchemaTests(unittest.TestCase):
    def _load(self, yaml_text: str):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            demo_yaml = Path(tmp) / "demo.yaml"
            demo_yaml.write_text(yaml_text, encoding="utf-8")
            return load_demo(demo_yaml)

    def test_win32_demo_loads_without_base_url(self) -> None:
        demo = self._load(
            """
demo:
  name: notepad-demo
  platform: win32
  window: "无标题 - 记事本"
  desktop: {size: "1280x720", fps: 24, monitor: 0, start_delay: 0.2}
shots:
  - id: type
    narration: 在记事本里输入文字。
    steps:
      - win_launch: notepad.exe
      - win_activate: {title: "无标题 - 记事本", class_name: Notepad}
      - win_settext: {target: {control_type: Edit, auto_id: "15"}, text: "hello"}
      - win_type: {text: " - demo"}
      - win_hotkey: ctrl+s
      - win_wait: 0.5
""",
        )
        self.assertEqual(demo.platform, "win32")
        self.assertEqual(demo.base_url, "")
        self.assertEqual(demo.window, {"title": "无标题 - 记事本"})
        self.assertEqual(demo.desktop.size, "1280x720")
        self.assertEqual(demo.desktop.fps, 24)
        self.assertEqual(demo.desktop.start_delay, 0.2)
        self.assertEqual(len(demo.shots[0].steps), 6)

    def test_web_demo_still_requires_base_url(self) -> None:
        with self.assertRaises(ValueError):
            self._load(
                """
demo: {name: sample}
shots:
  - {id: one, narration: 旁白}
"""
            )

    def test_platform_action_sets_are_enforced(self) -> None:
        with self.assertRaises(ValueError):
            self._load(
                """
demo: {name: sample, base_url: "http://example.test"}
shots:
  - id: one
    narration: 旁白
    steps:
      - win_click: {name: 登录, control_type: Button}
"""
            )
        with self.assertRaises(ValueError):
            self._load(
                """
demo: {name: sample, platform: win32}
shots:
  - id: one
    narration: 旁白
    steps:
      - goto: /dashboard
"""
            )

    def test_invalid_win_actions_are_rejected(self) -> None:
        cases = [
            "- win_click: {double: true}",
            "- win_click: {x: 10}",
            "- win_click: {name: 登录, threshold: 2}",
            "- win_scroll: {dy: fast}",
            "- win_hotkey: ''",
            "- win_wait_text: {text: ''}",
            "- win_wait_image: {image: a.png, timeout: 0}",
            "- win_launch: {args: []}",
            "- win_screenshot: {path: ''}",
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                self._load(
                    f"""
demo: {{name: sample, platform: win32}}
shots:
  - id: one
    narration: 旁白
    steps:
      {case}
"""
                )

    def test_desktop_options_are_validated(self) -> None:
        for bad in ("1920", "abcx1080", "0x1080"):
            with self.subTest(size=bad), self.assertRaises(ValueError):
                self._load(
                    f"""
demo: {{name: sample, platform: win32, desktop: {{size: "{bad}"}}}}
shots:
  - {{id: one, narration: 旁白}}
"""
                )

    def test_unknown_platform_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self._load(
                """
demo: {name: sample, platform: linux, base_url: "http://example.test"}
shots:
  - {id: one, narration: 旁白}
"""
            )


class _FakeElement:
    def __init__(self, name: str) -> None:
        self.name = name
        self.focused = False
        rect = mock.Mock()
        rect.left, rect.top, rect.right, rect.bottom = 100, 200, 140, 220
        self._rect = rect

    def rectangle(self):
        return self._rect

    def set_focus(self) -> None:
        self.focused = True


class _FakeDriver:
    def __init__(self) -> None:
        self.calls: list = []
        self.element = _FakeElement("button")

    def window(self, spec, timeout_ms):
        self.calls.append(("window", spec, timeout_ms))
        return mock.Mock(rectangle=lambda: self.element.rectangle())

    def activate_window(self, spec, timeout_ms):
        self.calls.append(("activate", spec, timeout_ms))

    def find_element(self, window_spec, target, timeout_ms):
        self.calls.append(("find", window_spec, {k: v for k, v in target.items() if k != "timeout"}))
        return self.element

    def click_element(self, element):
        self.calls.append(("click_element", element.name))

    def set_text(self, element, text):
        self.calls.append(("set_text", element.name, text))

    def type_text(self, text):
        self.calls.append(("type_text", text))

    def send_hotkey(self, sequence):
        self.calls.append(("hotkey", sequence))

    def scroll(self, dy, x, y):
        self.calls.append(("scroll", dy, x, y))


class _FakeOverlay:
    def __init__(self) -> None:
        self.clicks: list[tuple[int, int]] = []
        self.started = self.stopped = False
        self.hidden = self.shown = 0

    def start(self):
        self.started = True
        return True

    def stop(self):
        self.stopped = True

    def move_to(self, x, y):
        pass

    def click(self, x, y):
        self.clicks.append((x, y))

    def hide(self):
        self.hidden += 1

    def show(self):
        self.shown += 1


class _FakeImage:
    size = (1920, 1080)

    def __init__(self, saved: list | None = None) -> None:
        self.saved = saved if saved is not None else []

    def save(self, path: str) -> None:
        self.saved.append(path)
        Path(path).write_bytes(b"png")


class DesktopEngineTests(unittest.TestCase):
    def _session(self, ocr_items=None, match_point=None):
        from autodemo.desktop import DesktopSession

        demo = Demo(name="d", platform="win32", window={"title": "记事本"}, cursor_highlight=False)
        driver = _FakeDriver()
        overlay = _FakeOverlay()
        clicks: list[tuple[int, int]] = []
        saved: list[str] = []
        session = DesktopSession(
            demo,
            driver=driver,
            overlay=overlay,
            capture=lambda: _FakeImage(saved),
            recognize=lambda _image: ocr_items or [],
            match=lambda _image, _path, _threshold: match_point,
            mouse_click=lambda x, y: clicks.append((x, y)),
            log=lambda _msg: None,
        )
        return session, driver, overlay, clicks, saved

    def test_hotkey_and_target_normalization(self) -> None:
        from autodemo.desktop import normalize_hotkey, parse_target

        self.assertEqual(normalize_hotkey("ctrl+s"), "^s")
        self.assertEqual(normalize_hotkey("Ctrl+Shift+S"), "^+s")
        self.assertEqual(normalize_hotkey("alt+f4"), "%f4")
        self.assertEqual(normalize_hotkey("win+e"), "{WIN}e")
        with self.assertRaises(ValueError):
            normalize_hotkey("ctrl+")
        self.assertEqual(
            parse_target("name=登录,control_type=Button"),
            {"name": "登录", "control_type": "Button"},
        )
        self.assertEqual(parse_target({"window": "主窗口", "auto_id": "btn"})["window"], {"title": "主窗口"})

    def test_uia_steps_execute_with_criteria_and_cursor_overlay(self) -> None:
        session, driver, overlay, clicks, _saved = self._session()
        with session:
            session.execute(
                [
                    {"win_activate": {"title": "记事本"}},
                    {"win_click": {"name": "开始", "control_type": "Button"}},
                    {"win_settext": {"target": {"control_type": "Edit"}, "text": "hello"}},
                    {"win_type": {"target": {"name": "编辑区"}, "text": "!"}},
                    {"win_hotkey": "ctrl+s"},
                    {"win_scroll": {"dy": -360}},
                    {"win_wait": 0},
                ],
                "shot1",
            )
        self.assertTrue(overlay.started and overlay.stopped)
        self.assertIn(("activate", {"title": "记事本"}, 10000.0), driver.calls)
        self.assertIn(("find", {"title": "记事本"}, {"name": "开始", "control_type": "Button"}), driver.calls)
        self.assertIn(("click_element", "button"), driver.calls)
        self.assertIn(("set_text", "button", "hello"), driver.calls)
        self.assertIn(("type_text", "!"), driver.calls)
        self.assertIn(("hotkey", "^s"), driver.calls)
        self.assertEqual(overlay.clicks[0], (120, 210))
        self.assertTrue(any(call[0] == "scroll" and call[1] == -360 for call in driver.calls))
        self.assertEqual(clicks, [])

    def test_ocr_text_anchor_click_and_wait(self) -> None:
        session, _driver, overlay, clicks, _saved = self._session(
            ocr_items=[("保存(S)", (300, 400, 380, 440))]
        )
        with session:
            session.execute(
                [
                    {"win_click": {"text": "保存", "timeout": 500}},
                    {"win_wait_text": {"text": "保存", "timeout": 1}},
                ],
                "ocr",
            )
        self.assertEqual(clicks, [(340, 420)])
        self.assertEqual(overlay.clicks[-1], (340, 420))

        session, _driver, _overlay, clicks, _saved = self._session(ocr_items=[("文件", (0, 0, 40, 20))])
        with session, self.assertRaises(RuntimeError) as ctx:
            session.execute([{"win_wait_text": {"text": "不存在", "timeout": 0.05}}], "ocr2")
        self.assertIn("镜头 ocr2 第 1 步失败", str(ctx.exception))
        self.assertIn("win_wait_text", str(ctx.exception))

    def test_image_anchor_and_timeout_error(self) -> None:
        session, _driver, _overlay, clicks, _saved = self._session(match_point=(500, 600))
        with session:
            session.execute(
                [
                    {"win_wait_image": {"image": "logo.png", "timeout": 0.5}},
                    {"win_click": {"image": "logo.png", "threshold": 0.8, "timeout": 500}},
                ],
                "img",
            )
        self.assertEqual(clicks, [(500, 600)])

        session, *_ = self._session(match_point=None)
        with session, self.assertRaises(RuntimeError) as ctx:
            session.execute([{"win_wait_image": {"image": "none.png", "timeout": 0.05}}], "img2")
        self.assertIn("模板图片超时", str(ctx.exception))

    def test_point_click_screenshot_and_settext_requires_uia(self) -> None:
        session, driver, overlay, clicks, saved = self._session()
        with session:
            session.execute(
                [
                    {"win_click": {"x": 10, "y": 20}},
                    {"win_screenshot": "out/sub/step.png"},
                ],
                "misc",
            )
        self.assertEqual(clicks, [(10, 20)])
        self.assertEqual(len(saved), 1)
        self.assertTrue(saved[0].endswith("step.png"))
        self.assertEqual((overlay.hidden, overlay.shown), (1, 1))
        with self.assertRaises(RuntimeError):
            session.execute([{"win_settext": {"target": {"text": "输入框"}, "text": "a"}}], "bad")

    def test_desktop_reuse_skips_recording_when_files_exist(self) -> None:
        from autodemo.desktop import record_desktop_shots

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            shots_dir = Path(tmp)
            (shots_dir / "01-one.mp4").write_bytes(b"video")
            demo = Demo(
                name="d",
                platform="win32",
                headless=True,
                shots=[Shot(id="one", narration="旁白", steps=[{"wait": 0}])],
            )
            artifacts = record_desktop_shots(demo, shots_dir)
            self.assertEqual(len(artifacts), 1)
            self.assertTrue(artifacts[0].reused)
            self.assertEqual(artifacts[0].path.name, "01-one.mp4")


class DesktopCaptureCommandTests(unittest.TestCase):
    def test_ddagrab_command_is_ffmpeg60_compatible_and_fullscreen(self) -> None:
        from autodemo.desktop import _capture_command

        args = _capture_command(Path("out.mp4"), "1280x720", 24, 1)
        graph = args[args.index("-filter_complex") + 1]
        self.assertIn("ddagrab=output_idx=1:framerate=24", graph)
        self.assertNotIn("output_size", graph)  # ffmpeg 6.0 的 ddagrab 无此选项
        self.assertIn("scale=1280:720:force_original_aspect_ratio=decrease", graph)
        self.assertIn("pad=1280:720:(ow-iw)/2:(oh-ih)/2", graph)
        self.assertIn("-y", args)

    def test_gdigrab_fallback_captures_full_screen_without_cropping(self) -> None:
        from autodemo.desktop import _gdigrab_command

        args = _gdigrab_command(Path("out.mp4"), "1280x720", 24)
        self.assertNotIn("-video_size", args)
        self.assertEqual(args[args.index("-i") + 1], "desktop")
        vf = args[args.index("-vf") + 1]
        self.assertIn("scale=1280:720:force_original_aspect_ratio=decrease", vf)
        self.assertIn("pad=1280:720:(ow-iw)/2:(oh-ih)/2", vf)
        self.assertIn("-y", args)


class ReportingTests(unittest.TestCase):
    def test_classify_error_maps_common_failures(self) -> None:
        from autodemo.reporting import classify_error

        self.assertEqual(classify_error(TimeoutError("Timeout 30000ms exceeded")), "TIMEOUT")
        self.assertEqual(classify_error(RuntimeError("net::ERR_CONNECTION_REFUSED")), "NAVIGATION")
        self.assertEqual(classify_error(RuntimeError("locator.wait_for: not found")), "SELECTOR")
        self.assertEqual(classify_error(ValueError("bad yaml")), "VALIDATION")
        self.assertEqual(classify_error(RuntimeError("录屏失败：未产生视频")), "DESKTOP")
        self.assertEqual(classify_error(RuntimeError("未找到 ffmpeg")), "TOOL")
        self.assertEqual(classify_error(RuntimeError("boom")), "UNKNOWN")

    def test_write_failure_context_creates_agent_readable_files(self) -> None:
        from autodemo.reporting import write_failure_context

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = {
                "status": "failed",
                "demo": "sample",
                "platform": "web",
                "report": str(root / "report.json"),
                "error": {"code": "SELECTOR", "message": "locator not found"},
                "findings": [],
                "evidence": {"03-detail": str(root / "evidence" / "03-detail")},
                "shots": [{"id": "03-detail", "status": "failed", "error": "step 2 failed"}],
            }
            paths = write_failure_context(root, report)
            context = json.loads((root / "failure-context.json").read_text(encoding="utf-8"))
            self.assertEqual(context["error_codes"], ["SELECTOR"])
            self.assertIn("检查选择器", context["suggested_actions"][0])
            self.assertEqual(context["failed_shots"][0]["id"], "03-detail")
            md = (root / "failure-context.md").read_text(encoding="utf-8")
            self.assertIn("SELECTOR", md)
            self.assertIn("03-detail", md)
            self.assertEqual(Path(paths["json"]), (root / "failure-context.json").resolve())

    def test_cli_validate_json_outputs_shots_and_quality(self) -> None:
        import contextlib
        import io

        from autodemo import cli

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            demo_yaml = root / "demo.yaml"
            demo_yaml.write_text(
                "demo:\n  name: validate-demo\n  base_url: http://example.test\n"
                "  quality:\n    min_text_length: 30\n"
                "shots:\n  - id: open\n    narration: 讲解。\n    steps:\n      - goto: /dashboard\n      - wait: 1\n"
                "  - id: detail\n    narration: 详情。\n    fresh_context: true\n    steps:\n      - click: '.row'\n",
                encoding="utf-8",
            )
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = cli.main(["validate", str(demo_yaml), "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["status"], "ok")
            self.assertEqual(payload["platform"], "web")
            self.assertEqual([shot["id"] for shot in payload["shots"]], ["open", "detail"])
            self.assertEqual(payload["shots"][0]["actions"], ["goto", "wait"])
            self.assertEqual(payload["shots"][1]["fresh_context"], True)
            self.assertEqual(payload["quality"]["min_text_length"], 30)
            self.assertIn("silence_ratio", payload["quality"])

            bad_yaml = root / "bad.yaml"
            bad_yaml.write_text("demo:\n  name: bad\nshots: []\n", encoding="utf-8")
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
                code = cli.main(["validate", str(bad_yaml), "--json"])
            self.assertEqual(code, 2)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["status"], "failed")
            self.assertEqual(payload["error"]["code"], "VALIDATION")

    def test_continuation_validation_rules(self) -> None:
        from autodemo.schema import load_demo

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)

            def write(name: str, body: str) -> Path:
                path = root / name
                path.write_text(body, encoding="utf-8")
                return path

            first = write(
                "first.yaml",
                "demo:\n  name: c\n  base_url: http://t\nshots:\n"
                "  - id: a\n    narration: a\n    continuation: true\n    steps:\n      - wait: 1\n",
            )
            with self.assertRaisesRegex(ValueError, "不能用于第一个镜头"):
                load_demo(first, None)

            both = write(
                "both.yaml",
                "demo:\n  name: c\n  base_url: http://t\nshots:\n"
                "  - id: a\n    narration: a\n    steps:\n      - wait: 1\n"
                "  - id: b\n    narration: b\n    fresh_context: true\n    continuation: true\n    steps:\n      - wait: 1\n",
            )
            with self.assertRaisesRegex(ValueError, "互斥"):
                load_demo(both, None)

            ok = write(
                "ok.yaml",
                "demo:\n  name: c\n  base_url: http://t\nshots:\n"
                "  - id: a\n    narration: a\n    steps:\n      - wait: 1\n"
                "  - id: b\n    narration: b\n    continuation: true\n    steps:\n      - wait: 1\n",
            )
            demo = load_demo(ok, None)
            self.assertFalse(demo.shots[0].continuation)
            self.assertTrue(demo.shots[1].continuation)

            desktop = write(
                "desktop.yaml",
                "demo:\n  name: c\n  platform: win32\n  window: Notepad\nshots:\n"
                "  - id: a\n    narration: a\n    steps:\n      - win_wait: 1\n"
                "  - id: b\n    narration: b\n    continuation: true\n    steps:\n      - win_wait: 1\n",
            )
            with self.assertRaisesRegex(ValueError, "仅支持 web 平台"):
                load_demo(desktop, None)

    def test_cli_record_json_success_and_validation_exit_code(self) -> None:
        import contextlib
        import io

        from autodemo import cli
        from autodemo.record import RecordedShot

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            demo_yaml = root / "demo.yaml"
            demo_yaml.write_text(
                "demo:\n  name: json-demo\n  base_url: http://example.test\n"
                "shots:\n  - id: one\n    narration: 讲解。\n    steps:\n      - wait: 0\n",
                encoding="utf-8",
            )
            out = root / "shots"
            fake = [RecordedShot(index=1, id="one", path=out / "01-one.webm", reused=False)]
            buffer = io.StringIO()
            with mock.patch("autodemo.record.record_shots", return_value=fake):
                with contextlib.redirect_stdout(buffer):
                    code = cli.main(["record", str(demo_yaml), "--out", str(out), "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["status"], "ok")
            self.assertEqual(payload["platform"], "web")
            self.assertEqual(payload["shots"][0]["id"], "one")
            self.assertEqual(payload["findings"], [])

            bad_yaml = root / "bad.yaml"
            bad_yaml.write_text("demo:\n  name: bad\nshots: []\n", encoding="utf-8")
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
                code = cli.main(["record", str(bad_yaml), "--json"])
            self.assertEqual(code, 2)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["status"], "failed")
            self.assertEqual(payload["error"]["code"], "VALIDATION")

    def test_cli_build_failure_writes_unified_report_and_failure_context(self) -> None:
        import contextlib
        import io

        from autodemo import cli

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            demo_yaml = root / "demo.yaml"
            demo_yaml.write_text(
                "demo:\n  name: fail-demo\n  base_url: http://example.test\n"
                "shots:\n  - id: one\n    narration: 讲解。\n    steps:\n      - wait: 0\n",
                encoding="utf-8",
            )
            work = root / "work"
            buffer = io.StringIO()
            with mock.patch(
                "autodemo.record.record_shots",
                side_effect=TimeoutError("Timeout 30000ms exceeded"),
            ):
                with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
                    code = cli.main(["build", str(demo_yaml), "--work", str(work), "--json"])
            self.assertEqual(code, 1)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["status"], "failed")
            self.assertEqual(payload["platform"], "web")
            self.assertEqual(payload["error"]["code"], "TIMEOUT")
            self.assertEqual(payload["findings"], [])
            on_disk = json.loads((work / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(on_disk["error"]["code"], "TIMEOUT")
            self.assertTrue((work / "failure-context.json").exists())
            self.assertTrue((work / "failure-context.md").exists())


class _FakeQCPage:
    """Minimal page stub driving the blank-page checker."""

    def __init__(self, text: str = "", selector_text: dict[str, str] | None = None) -> None:
        self.text = text
        self.selector_text = selector_text or {}

    def evaluate(self, _script: str) -> str:
        return self.text

    def eval_on_selector(self, selector: str, _script: str) -> str:
        return self.selector_text.get(selector, "")

    def screenshot(self, **_kwargs) -> bytes:
        # 1x1 white PNG: zero grayscale variance.
        import base64

        return base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )


class QualityCheckTests(unittest.TestCase):
    def test_blank_page_detected_with_evidence(self) -> None:
        from autodemo.qc import QualityConfig, check_blank_page

        with tempfile.TemporaryDirectory() as tmp:
            page = _FakeQCPage(text="")
            findings = check_blank_page(
                page, "one", QualityConfig(), evidence_dir=Path(tmp) / "evidence" / "one"
            )
            self.assertEqual(len(findings), 1)
            finding = findings[0]
            self.assertEqual(finding["code"], "BLANK_PAGE")
            self.assertEqual(finding["shot_id"], "one")
            self.assertEqual(finding["severity"], "error")
            self.assertTrue(finding["retryable"])
            self.assertIn("allow_blank_selectors", finding["suggested_action"])
            self.assertTrue((Path(tmp) / "evidence" / "one" / "one.blank.png").exists())

    def test_blank_page_not_reported_when_content_exists(self) -> None:
        from autodemo.qc import QualityConfig, check_blank_page

        page = _FakeQCPage(text="订单列表：共 12 条记录，已按时间倒序排列，可筛选与导出。")
        self.assertEqual(check_blank_page(page, "one", QualityConfig()), [])

    def test_blank_page_exempted_by_allow_selector(self) -> None:
        from autodemo.qc import QualityConfig, check_blank_page

        config = QualityConfig(allow_blank_selectors=["#data"])
        page = _FakeQCPage(text="", selector_text={"#data": "当前没有待处理订单，这是合法的空数据状态。"})
        self.assertEqual(check_blank_page(page, "one", config), [])

    def test_quality_section_parsed_and_validated(self) -> None:
        from autodemo.schema import load_demo

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.yaml"
            path.write_text(
                "demo:\n  name: qc-demo\n  base_url: http://example.test\n"
                "  quality:\n    min_text_length: 5\n    allow_blank_selectors: ['#data']\n"
                "    black_frame_ratio: 0.1\n    silence_ratio: 0.8\n"
                "    freeze_frame_ratio: 0.6\n    min_freeze_duration: 3\n"
                "    audio_truncation_tolerance: 0.8\n    min_subtitle_coverage: 0.95\n"
                "shots:\n  - id: one\n    narration: 讲解。\n    steps:\n      - wait: 0\n",
                encoding="utf-8",
            )
            demo = load_demo(path)
            self.assertEqual(demo.quality.min_text_length, 5)
            self.assertEqual(demo.quality.allow_blank_selectors, ["#data"])
            self.assertEqual(demo.quality.black_frame_ratio, 0.1)
            self.assertEqual(demo.quality.silence_ratio, 0.8)
            self.assertEqual(demo.quality.freeze_frame_ratio, 0.6)
            self.assertEqual(demo.quality.min_freeze_duration, 3)
            self.assertEqual(demo.quality.audio_truncation_tolerance, 0.8)
            self.assertEqual(demo.quality.min_subtitle_coverage, 0.95)

            bad = Path(tmp) / "bad.yaml"
            bad.write_text(
                "demo:\n  name: bad\n  base_url: http://example.test\n"
                "  quality:\n    silence_ratio: 2\n"
                "shots:\n  - id: one\n    narration: 讲解。\n    steps:\n      - wait: 0\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_demo(bad)

            unknown = Path(tmp) / "unknown.yaml"
            unknown.write_text(
                "demo:\n  name: bad\n  base_url: http://example.test\n"
                "  quality:\n    foo: 1\n"
                "shots:\n  - id: one\n    narration: 讲解。\n    steps:\n      - wait: 0\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_demo(unknown)

    def _fake_ffmpeg(self, stderr: str):
        return mock.patch(
            "autodemo.qc.subprocess.run",
            return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr=stderr),
        )

    def test_black_frame_detected_from_ffmpeg_output(self) -> None:
        from autodemo.qc import QualityConfig, check_video_quality

        stderr = (
            "[blackdetect @ 0x1] black_start:1 black_end:4 black_duration:3\n"
        )
        with mock.patch("autodemo.qc.ffprobe_duration", return_value=10.0), \
                mock.patch("autodemo.qc.probe_media", return_value={"has_audio": False}), \
                self._fake_ffmpeg(stderr):
            findings = check_video_quality(Path("clip.mp4"), "one", QualityConfig())
        self.assertEqual([f["code"] for f in findings], ["BLACK_FRAME"])
        self.assertIn("30%", findings[0]["message"])
        self.assertIn("1.0-4.0s", findings[0]["message"])

    def test_short_black_blip_ignored_below_ratio(self) -> None:
        from autodemo.qc import QualityConfig, check_video_quality

        stderr = "[blackdetect @ 0x1] black_start:1 black_end:1.1 black_duration:0.1\n"
        with mock.patch("autodemo.qc.ffprobe_duration", return_value=10.0), \
                mock.patch("autodemo.qc.probe_media", return_value={"has_audio": False}), \
                self._fake_ffmpeg(stderr):
            findings = check_video_quality(Path("clip.mp4"), "one", QualityConfig())
        self.assertEqual(findings, [])

    def test_silence_detected_within_narration_window(self) -> None:
        from autodemo.qc import QualityConfig, check_video_quality

        stderr = (
            "[silencedetect @ 0x1] silence_start: 1\n"
            "[silencedetect @ 0x1] silence_end: 2.5 | silence_duration: 1.5\n"
        )
        with mock.patch("autodemo.qc.ffprobe_duration", return_value=10.0), \
                mock.patch("autodemo.qc.probe_media", return_value={"has_audio": True}), \
                self._fake_ffmpeg(stderr):
            findings = check_video_quality(
                Path("clip.mp4"),
                "one",
                QualityConfig(),
                narration_window=(0.5, 2.8),
            )
        self.assertEqual([f["code"] for f in findings], ["SILENCE"])
        self.assertIn("静音占比", findings[0]["message"])

    def test_silence_padding_outside_window_is_ignored(self) -> None:
        from autodemo.qc import QualityConfig, check_video_quality

        stderr = (
            "[silencedetect @ 0x1] silence_start: 8\n"
            "[silencedetect @ 0x1] silence_end: 9 | silence_duration: 1\n"
        )
        with mock.patch("autodemo.qc.ffprobe_duration", return_value=10.0), \
                mock.patch("autodemo.qc.probe_media", return_value={"has_audio": True}), \
                self._fake_ffmpeg(stderr):
            findings = check_video_quality(
                Path("clip.mp4"),
                "one",
                QualityConfig(),
                narration_window=(0.5, 7.0),
            )
        self.assertEqual(findings, [])

    def test_blank_page_with_visual_content_is_exempt(self) -> None:
        import io as _io

        from PIL import Image, ImageDraw

        from autodemo.qc import QualityConfig, check_blank_page

        image = Image.new("L", (40, 40), 255)
        ImageDraw.Draw(image).rectangle((0, 0, 20, 40), fill=0)
        buffer = _io.BytesIO()
        image.save(buffer, format="PNG")
        page = _FakeQCPage(text="")
        page.screenshot = lambda **_kwargs: buffer.getvalue()  # type: ignore[method-assign]

        self.assertEqual(check_blank_page(page, "one", QualityConfig()), [])

    def test_freeze_frame_detected_as_warning(self) -> None:
        from autodemo.qc import QualityConfig, check_video_quality

        stderr = (
            "[freezedetect @ 0x1] freeze_start: 1\n"
            "[freezedetect @ 0x1] freeze_end: 7 | freeze_duration: 6\n"
        )
        with mock.patch("autodemo.qc.ffprobe_duration", return_value=10.0), \
                mock.patch("autodemo.qc.probe_media", return_value={"has_audio": False}), \
                self._fake_ffmpeg(stderr):
            findings = check_video_quality(Path("clip.mp4"), "one", QualityConfig())
        self.assertEqual([f["code"] for f in findings], ["FREEZE_FRAME"])
        self.assertEqual(findings[0]["severity"], "warning")

    def test_missing_audio_detected_in_narration_window(self) -> None:
        from autodemo.qc import QualityConfig, check_video_quality

        with mock.patch("autodemo.qc.ffprobe_duration", return_value=10.0), \
                mock.patch("autodemo.qc.probe_media", return_value={"has_audio": False}), \
                self._fake_ffmpeg(""):
            findings = check_video_quality(
                Path("clip.mp4"), "one", QualityConfig(), narration_window=(0.5, 2.5)
            )
        self.assertEqual([f["code"] for f in findings], ["AUDIO_MISSING"])

    def test_audio_truncated_when_clip_shorter_than_narration_window(self) -> None:
        from autodemo.qc import QualityConfig, check_video_quality

        with mock.patch("autodemo.qc.ffprobe_duration", return_value=1.0), \
                mock.patch("autodemo.qc.probe_media", return_value={"has_audio": True}), \
                self._fake_ffmpeg(""):
            findings = check_video_quality(
                Path("clip.mp4"), "one", QualityConfig(), narration_window=(0.5, 3.0)
            )
        self.assertEqual([f["code"] for f in findings], ["AUDIO_TRUNCATED"])

    def test_subtitle_missing_and_coverage(self) -> None:
        from autodemo.qc import QualityConfig, check_subtitles

        with tempfile.TemporaryDirectory() as tmp:
            srt = Path(tmp) / "demo.srt"
            missing = check_subtitles(srt, "one", "第一句话。第二句话。", QualityConfig())
            self.assertEqual([f["code"] for f in missing], ["SUBTITLE_MISSING"])

            partial = Path(tmp) / "partial.srt"
            partial.write_text(
                "1\n00:00:00,000 --> 00:00:02,000\n第一句话。\n", encoding="utf-8"
            )
            findings = check_subtitles(partial, "one", "第一句话。第二句话。", QualityConfig())
            self.assertEqual([f["code"] for f in findings], ["SUBTITLE_COVERAGE"])

            full = Path(tmp) / "full.srt"
            full.write_text(
                "1\n00:00:00,000 --> 00:00:02,000\n第一句话。\n\n"
                "2\n00:00:02,000 --> 00:00:04,000\n第二句话。\n",
                encoding="utf-8",
            )
            self.assertEqual(
                check_subtitles(full, "one", "第一句话。第二句话。", QualityConfig()), []
            )

    def test_page_diagnostics_turned_into_findings(self) -> None:
        from autodemo.qc import check_page_diagnostics

        diag = {
            "console": [{"type": "error", "text": "TypeError: x is undefined"}],
            "pageerror": [],
            "failed_requests": [{"url": "http://example.test/api/a", "status": 500}],
            "request_failed": [{"url": "http://example.test/api/b", "failure": "net::ERR_FAILED"}],
        }
        findings = check_page_diagnostics(diag, "one", evidence=["e/console.log"])
        self.assertEqual([f["code"] for f in findings], ["CONSOLE_ERROR", "NETWORK_ERROR"])
        self.assertEqual(findings[0]["severity"], "warning")
        self.assertIn("TypeError", findings[0]["message"])
        self.assertIn("500", findings[1]["message"])
        self.assertIn("ERR_FAILED", findings[1]["message"])
        self.assertEqual(findings[0]["evidence"], ["e/console.log"])

    def test_record_output_aggregates_findings_from_shots(self) -> None:
        import contextlib
        import io

        from autodemo import cli
        from autodemo.record import RecordedShot

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            demo_yaml = root / "demo.yaml"
            demo_yaml.write_text(
                "demo:\n  name: qc-demo\n  base_url: http://example.test\n"
                "shots:\n  - id: one\n    narration: 讲解。\n    steps:\n      - wait: 0\n",
                encoding="utf-8",
            )
            out = root / "shots"
            finding = {
                "severity": "error",
                "code": "BLANK_PAGE",
                "shot_id": "one",
                "step_index": None,
                "message": "页面可见文本长度 0 低于阈值 20",
                "evidence": [],
                "retryable": True,
                "suggested_action": "检查页面是否加载完成",
            }
            fake = [
                RecordedShot(
                    index=1,
                    id="one",
                    path=out / "01-one.webm",
                    reused=False,
                    findings=[finding],
                )
            ]
            buffer = io.StringIO()
            with mock.patch("autodemo.record.record_shots", return_value=fake):
                with contextlib.redirect_stdout(buffer):
                    code = cli.main(["record", str(demo_yaml), "--out", str(out), "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["findings"], [finding])


class CacheAndRetryTests(unittest.TestCase):
    def _demo(self, narration: str = "旁白一") -> Demo:
        return Demo(
            name="cache-demo",
            base_url="http://example.test",
            shots=[Shot(id="one", narration=narration, steps=[{"wait": 0}])],
        )

    def test_artifact_key_changes_with_inputs(self) -> None:
        from autodemo.cache import artifact_key

        demo = self._demo()
        shot = demo.shots[0]
        base = artifact_key(demo, shot, browser_version="pw-1")

        self.assertEqual(base["key"], artifact_key(demo, shot, browser_version="pw-1")["key"])
        self.assertNotEqual(base["key"], artifact_key(demo, shot, browser_version="pw-2")["key"])
        self.assertNotEqual(
            base["key"],
            artifact_key(demo, self._demo("旁白二").shots[0], browser_version="pw-1")["key"],
        )
        changed_steps = Demo(
            name="cache-demo",
            base_url="http://example.test",
            shots=[Shot(id="one", narration="旁白一", steps=[{"wait": 1}])],
        )
        self.assertNotEqual(
            base["key"],
            artifact_key(changed_steps, changed_steps.shots[0], browser_version="pw-1")["key"],
        )
        # 音频键随 voice 变化，而视频键不受影响
        demo_voice = self._demo()
        demo_voice.voice = "zh-CN-XiaoxiaoNeural"
        self.assertNotEqual(
            artifact_key(demo, shot, audio=True)["key"],
            artifact_key(demo_voice, demo_voice.shots[0], audio=True)["key"],
        )
        self.assertEqual(
            artifact_key(demo, shot)["key"],
            artifact_key(demo_voice, demo_voice.shots[0])["key"],
        )

    def test_meta_roundtrip_and_legacy_backfill(self) -> None:
        from autodemo.cache import is_reusable, mark_reused, read_meta, write_meta

        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "clip.webm"
            self.assertFalse(is_reusable(artifact, {"key": "k1"}))

            artifact.write_bytes(b"video")
            # 旧素材无 meta：信任一次并可回填
            self.assertTrue(is_reusable(artifact, {"key": "k1"}))
            mark_reused(artifact, {"key": "k1"})
            self.assertEqual(read_meta(artifact)["key"], "k1")

            write_meta(artifact, {"key": "k2", "inputs": {"shot_id": "one"}})
            self.assertEqual(read_meta(artifact)["inputs"]["shot_id"], "one")
            self.assertTrue(is_reusable(artifact, {"key": "k2"}))
            self.assertFalse(is_reusable(artifact, {"key": "k1"}))

            # 损坏的 meta 不信任，触发重新生成
            (Path(tmp) / "clip.meta.json").write_text("{broken", encoding="utf-8")
            self.assertFalse(is_reusable(artifact, {"key": "k2"}))
            self.assertIsNone(read_meta(artifact))

    def test_produce_voice_reuses_by_cache_key(self) -> None:
        import sys
        import types

        from autodemo import cli

        with tempfile.TemporaryDirectory() as tmp:
            audio_dir = Path(tmp) / "audio"
            demo = self._demo()
            demo.voice = "zh-CN-YunxiNeural"

            calls: list[Path] = []

            def fake_synth(text: str, voice: str, rate: str, out: Path) -> None:
                calls.append(Path(out))
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                Path(out).write_bytes(b"mp3")

            fake_tts = types.ModuleType("autodemo.tts")
            fake_tts.synth = fake_synth
            with mock.patch("autodemo.cli.ensure_tool"), \
                    mock.patch("autodemo.cli.ffprobe_duration", return_value=1.5), \
                    mock.patch.dict(sys.modules, {"autodemo.tts": fake_tts}):
                first = cli._produce_voice(demo, audio_dir)
                self.assertFalse(first[0]["reused"])
                self.assertEqual(len(calls), 1)
                self.assertTrue((audio_dir / "01-one.meta.json").exists())

                second = cli._produce_voice(demo, audio_dir)
                self.assertTrue(second[0]["reused"])
                self.assertEqual(len(calls), 1)

                # 旁白变化 → 缓存键失效 → 重新合成
                changed = self._demo("旁白改写了")
                changed.voice = "zh-CN-YunxiNeural"
                third = cli._produce_voice(changed, audio_dir)
                self.assertFalse(third[0]["reused"])
                self.assertEqual(len(calls), 2)

    def test_retry_failed_replays_only_failed_shots(self) -> None:
        import contextlib
        import io

        from autodemo import cli

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            demo_yaml = root / "demo.yaml"
            demo_yaml.write_text(
                "demo:\n  name: retry-demo\n  base_url: http://example.test\n"
                "shots:\n"
                "  - id: one\n    narration: 一。\n    steps:\n      - wait: 0\n"
                "  - id: two\n    narration: 二。\n    steps:\n      - wait: 0\n",
                encoding="utf-8",
            )
            work = root / "work"
            work.mkdir()
            (work / "report.json").write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "shots": [
                            {"id": "one", "status": "ok"},
                            {"id": "two", "status": "failed", "error": "step failed"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            captured: dict = {}

            def fake_record(demo, out_dir, only=None, force=False, evidence_dir=None):
                captured["only"] = only
                raise RuntimeError("stop-after-record")

            buffer = io.StringIO()
            with mock.patch("autodemo.record.record_shots", side_effect=fake_record):
                with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
                    code = cli.main(
                        ["build", str(demo_yaml), "--work", str(work), "--retry-failed"]
                    )
            self.assertEqual(code, 1)
            self.assertEqual(captured["only"], ["two"])

            # 上次报告失败里带“镜头 <id>”也能定位，无报告则校验失败退出码 2
            empty_work = root / "empty"
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
                code = cli.main(
                    ["build", str(demo_yaml), "--work", str(empty_work), "--retry-failed", "--json"]
                )
            self.assertEqual(code, 2)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["error"]["code"], "VALIDATION")

    def test_cli_build_failure_report_includes_failed_shot(self) -> None:
        import contextlib
        import io

        from autodemo import cli

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            demo_yaml = root / "demo.yaml"
            demo_yaml.write_text(
                "demo:\n  name: fail-demo\n  base_url: http://example.test\n"
                "shots:\n  - id: one\n    narration: 讲解。\n    steps:\n      - wait: 0\n",
                encoding="utf-8",
            )
            work = root / "work"
            with mock.patch(
                "autodemo.record.record_shots",
                side_effect=RuntimeError("镜头 one 第 2 步失败：动作=click；原因：timeout"),
            ):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    code = cli.main(["build", str(demo_yaml), "--work", str(work)])
            self.assertEqual(code, 1)
            on_disk = json.loads((work / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(on_disk["shots"][0]["id"], "one")
            self.assertEqual(on_disk["shots"][0]["status"], "failed")


class McpServerTests(unittest.TestCase):
    def _write_demo(self, root: Path) -> Path:
        path = root / "demo.yaml"
        path.write_text(
            "demo:\n  name: mcp-demo\n  base_url: http://example.test\n"
            "shots:\n  - id: one\n    narration: 一。\n    steps:\n      - wait: 0\n"
            "  - id: two\n    narration: 二。\n    steps:\n      - wait: 0\n",
            encoding="utf-8",
        )
        return path

    def test_tools_registered(self) -> None:
        import asyncio

        from autodemo import mcp_server

        tools = asyncio.run(mcp_server.mcp.list_tools())
        names = {tool.name for tool in tools}
        self.assertEqual(
            names,
            {
                "validate_demo",
                "list_shots",
                "run_shot",
                "run_build",
                "get_run_report",
                "get_failure_evidence",
                "diagnose_quality_findings",
                "rerun_failed_shots",
                "export_artifacts",
                "run_build_all",
                "package_deliverables",
                "distribute_deliverables",
                "run_ci",
                "prepare_release",
                "get_knowledge",
                "list_voices",
            },
        )

    def test_export_and_build_all_tools(self) -> None:
        from autodemo import mcp_server

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo = self._write_demo(root)
            result = mcp_server.export_artifacts(str(demo), work=str(root / "missing"))
            self.assertEqual(result["exit_code"], 1)
            self.assertEqual(result["status"], "failed")
        missing = mcp_server.run_build_all(["no-such-demo.yaml"])
        self.assertEqual(missing["exit_code"], 2)
        self.assertEqual(missing["error"]["code"], "VALIDATION")

    def test_validate_demo_and_list_shots(self) -> None:
        from autodemo import mcp_server

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo = self._write_demo(root)
            result = mcp_server.validate_demo(str(demo))
            self.assertTrue(result["valid"])
            self.assertEqual(result["shot_ids"], ["one", "two"])
            self.assertEqual(result["quality"]["min_text_length"], 20)

            listing = mcp_server.list_shots(str(demo))
            self.assertEqual([item["id"] for item in listing["shots"]], ["one", "two"])
            self.assertEqual(listing["shots"][0]["actions"], ["wait"])

            bad = root / "bad.yaml"
            bad.write_text("demo:\n  name: bad\nshots: []\n", encoding="utf-8")
            invalid = mcp_server.validate_demo(str(bad))
            self.assertFalse(invalid["valid"])
            self.assertEqual(invalid["error"]["code"], "VALIDATION")

    def test_report_evidence_and_diagnosis(self) -> None:
        from autodemo import mcp_server

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            self.assertFalse(mcp_server.get_run_report(work=str(work))["found"])

            evidence = work / "evidence" / "one"
            evidence.mkdir(parents=True)
            (evidence / "error.png").write_bytes(b"\x89PNG")
            (evidence / "console.log").write_text("boom", encoding="utf-8")
            (work / "report.json").write_text(
                json.dumps(
                    {
                        "status": "failed",
                        "evidence": str(work / "evidence"),
                        "shots": [{"id": "one", "status": "failed", "error": "x"}],
                        "failed_shots": [{"id": "one", "status": "failed", "error": "x"}],
                        "error": {"code": "SELECTOR", "message": "boom", "type": "TimeoutError"},
                        "findings": [
                            {
                                "severity": "error",
                                "code": "BLANK_PAGE",
                                "shot_id": "one",
                                "step_index": None,
                                "message": "空白",
                                "evidence": [str(evidence / "missing.png")],
                                "retryable": True,
                                "suggested_action": "",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            report = mcp_server.get_run_report(work=str(work))
            self.assertTrue(report["found"])
            self.assertEqual(report["report"]["error"]["code"], "SELECTOR")

            ev = mcp_server.get_failure_evidence(work=str(work), shot_id="one")
            kinds = {item["name"]: item["kind"] for item in ev["evidence_files"]}
            self.assertEqual(kinds, {"error.png": "screenshot", "console.log": "log"})
            self.assertEqual(ev["error"]["code"], "SELECTOR")
            self.assertEqual(len(ev["findings"]), 1)

            diagnosis = mcp_server.diagnose_quality_findings(work=str(work))
            self.assertTrue(diagnosis["has_errors"])
            self.assertEqual(diagnosis["total"], 1)
            self.assertIn("BLANK_PAGE", diagnosis["by_code"])
            item = diagnosis["by_code"]["BLANK_PAGE"][0]
            self.assertTrue(item["suggested_action"])
            self.assertEqual(item["evidence_missing"], [str(evidence / "missing.png")])

    def test_run_build_and_rerun_failed_shots(self) -> None:
        from autodemo import mcp_server

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo = self._write_demo(root)
            work = root / "work"
            captured: dict = {}

            def fake_run_cli(argv: list[str]) -> dict:
                captured["argv"] = argv
                return {"status": "ok", "exit_code": 0}

            with mock.patch("autodemo.mcp_server._run_cli", side_effect=fake_run_cli):
                result = mcp_server.run_build(
                    str(demo), work=str(work), burn=True, only=["two"]
                )
                self.assertEqual(result["exit_code"], 0)
                argv = captured["argv"]
                self.assertEqual(argv[0], "build")
                self.assertIn("--burn", argv)
                self.assertIn("two", argv)
                self.assertIn("--report", argv)

                work.mkdir(exist_ok=True)
                report_path = work / "report.json"
                report_path.write_text(
                    json.dumps({"shots": [{"id": "one", "status": "failed"}, {"id": "two", "status": "ok"}]}),
                    encoding="utf-8",
                )
                rerun = mcp_server.rerun_failed_shots(str(demo), work=str(work))
                self.assertEqual(rerun["failed_shot_ids"], ["one"])
                self.assertIn("--retry-failed", captured["argv"])

                report_path.write_text(json.dumps({"shots": [{"id": "one", "status": "ok"}]}), encoding="utf-8")
                noop = mcp_server.rerun_failed_shots(str(demo), work=str(work))
                self.assertEqual(noop["failed_shot_ids"], [])
                self.assertIn("无需重跑", noop["message"])

    def test_run_shot_falls_back_to_record_and_voice(self) -> None:
        from autodemo import mcp_server

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo = self._write_demo(root)
            calls: list[list[str]] = []

            def fake_run_cli(argv: list[str]) -> dict:
                calls.append(argv)
                return {"status": "ok", "exit_code": 0, "findings": []}

            with mock.patch("autodemo.mcp_server._run_cli", side_effect=fake_run_cli):
                result = mcp_server.run_shot(str(demo), "one", work=str(root / "work"))
                self.assertEqual(result["mode"], "record+voice")
                self.assertFalse(result["composed"])
                self.assertEqual([argv[0] for argv in calls], ["record", "voice"])
                self.assertIn("--only", calls[0])
                with self.assertRaises(ValueError):
                    mcp_server.run_shot(str(demo), "missing", work=str(root / "work"))


class ExplainerTemplateTests(unittest.TestCase):
    """模板层最小版本：舞台资源、场景数据与 demo.yaml / 口播稿保持一致。"""

    ROOT = Path(__file__).resolve().parent.parent / "templates" / "explainer"
    EPISODE = ROOT / "episodes" / "value-investing-01"

    def test_stage_assets_exist_and_are_linked(self) -> None:
        html = (self.ROOT / "stage.html").read_text(encoding="utf-8")
        self.assertIn("./theme.css", html)
        self.assertIn("./stage.js", html)
        stage_js = (self.ROOT / "stage.js").read_text(encoding="utf-8")
        self.assertIn("window.EXPLAINER_SCENES", stage_js)
        self.assertIn("is-active", stage_js)
        theme = (self.ROOT / "theme.css").read_text(encoding="utf-8")
        self.assertIn("1920px", theme)
        self.assertIn("1080px", theme)
        # 持续氛围动画：避免静态讲解页被 freezedetect 判成冻结帧
        self.assertIn("stage-breathe", theme)
        self.assertIn("ambient-breathe", theme)

    def test_episode_scenes_match_demo_shots_and_script(self) -> None:
        import re

        scenes_js = (self.EPISODE / "scenes.js").read_text(encoding="utf-8")
        self.assertTrue(scenes_js.lstrip().startswith("window.EXPLAINER_SCENES"))
        scene_ids = re.findall(r'^\s{6}id: "([^"]+)"', scenes_js, flags=re.M)
        layouts = re.findall(r'^\s{6}layout: "([^"]+)"', scenes_js, flags=re.M)
        self.assertEqual(len(scene_ids), 9)
        self.assertEqual(len(layouts), 9)
        self.assertEqual(len(set(scene_ids)), 9)

        stage_js = (self.ROOT / "stage.js").read_text(encoding="utf-8")
        for layout in layouts:
            self.assertIn(f'case "{layout}":', stage_js, f"stage.js 缺少布局 {layout}")

        demo = load_demo(self.EPISODE / "demo.yaml")
        self.assertEqual([shot.id for shot in demo.shots], scene_ids)
        self.assertEqual((demo.viewport.width, demo.viewport.height), (1920, 1080))
        script = (self.EPISODE / "script.md").read_text(encoding="utf-8")
        for shot in demo.shots:
            hash_steps = [
                step["goto"]
                for step in shot.steps
                if isinstance(step, dict) and "goto" in step
            ]
            self.assertTrue(hash_steps, f"{shot.id} 缺少 goto 步骤")
            self.assertTrue(
                hash_steps[0].endswith(f"#episode=value-investing-01#{shot.id}")
                or (
                    "episode=value-investing-01" in hash_steps[0]
                    and hash_steps[0].endswith(f"#{shot.id}")
                ),
                f"{shot.id} 的 goto 未指向对应场景：{hash_steps[0]}",
            )
            self.assertIn(
                " ".join(shot.narration.split()),
                " ".join(script.split()),
                f"script.md 缺少镜头 {shot.id} 的口播稿",
            )


class ArtifactExportTests(unittest.TestCase):
    """M6 多格式产物：封面、关键帧、图文卡片、PPTX、文字稿与 manifest.json。"""

    def _write_demo(self, tmp: Path) -> Path:
        demo_yaml = tmp / "demo.yaml"
        demo_yaml.write_text(
            "demo:\n"
            "  name: sample-demo\n"
            "  base_url: http://127.0.0.1:9\n"
            "shots:\n"
            "  - id: open\n"
            "    narration: 第一镜旁白，介绍产品。\n"
            "    steps:\n"
            "      - wait: 1\n"
            "  - id: detail\n"
            "    narration: 第二镜旁白，展示功能细节。\n"
            "    steps:\n"
            "      - wait: 1\n",
            encoding="utf-8",
        )
        return demo_yaml

    def test_export_generates_all_artifacts(self) -> None:
        from PIL import Image
        from pptx import Presentation

        from autodemo import artifacts

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            demo = load_demo(self._write_demo(tmp))
            work = tmp / "work"
            (work / "clips").mkdir(parents=True)
            video = tmp / "out" / "sample-demo.mp4"
            video.parent.mkdir()
            video.write_bytes(b"fake-video")
            report = {
                "status": "ok",
                "demo": "sample-demo",
                "output": str(video),
                "srt": str(tmp / "out" / "sample-demo.srt"),
                "shots": [
                    {"id": "open", "audio_duration": 2.0, "target_duration": 3.5},
                    {"id": "detail", "audio_duration": 2.5, "target_duration": 4.0},
                ],
                "findings": [
                    {"severity": "info", "code": "SMOKE", "shot_id": "open", "message": "demo"}
                ],
            }
            (work / "report.json").write_text(
                json.dumps(report, ensure_ascii=False), encoding="utf-8"
            )
            frame_calls: list[tuple[str, float, str]] = []

            def fake_extract(v, at, out):
                frame_calls.append((Path(v).name, round(at, 3), Path(out).name))
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (1920, 1080), (20, 40, 80)).save(out)

            with (
                mock.patch.object(artifacts, "ensure_tool", return_value="ffmpeg"),
                mock.patch.object(artifacts, "_extract_frame", side_effect=fake_extract),
                mock.patch.object(
                    artifacts,
                    "probe_media",
                    return_value={"duration": 7.5, "has_video": True, "has_audio": True},
                ),
            ):
                result = artifacts.export_artifacts(
                    demo,
                    work=work,
                    out_dir=tmp / "art",
                    title="样例标题",
                    subtitle="样例副标题",
                )

            self.assertEqual(result["status"], "ok")
            root = tmp / "art"
            manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["title"], "样例标题")
            self.assertEqual(manifest["subtitle"], "样例副标题")
            self.assertEqual(len(manifest["chapters"]), 2)
            self.assertEqual(manifest["chapters"][0]["title"], "第一镜旁白")
            self.assertEqual(manifest["chapters"][1]["start"], 3.5)
            self.assertEqual(manifest["chapters"][1]["end"], 7.5)
            self.assertEqual(manifest["findings"][0]["code"], "SMOKE")
            self.assertEqual(manifest["video"]["has_video"], True)
            for shot in manifest["shots"]:
                self.assertTrue(Path(shot["keyframe"]).is_file())
                self.assertTrue(Path(shot["card"]).is_file())
            with Image.open(root / "cover.png") as cover:
                self.assertEqual(cover.size, (1920, 1080))
            with Image.open(root / "cards" / "02-detail.png") as card:
                self.assertEqual(card.size, (1920, 1080))
            transcript = (root / "transcript.md").read_text(encoding="utf-8")
            self.assertIn("第一镜旁白", transcript)
            self.assertIn("第二镜旁白", transcript)

            prs = Presentation(str(root / "sample-demo.pptx"))
            self.assertEqual(len(prs.slides), 4)  # 封面 + 目录 + 2 镜头
            notes = [slide.notes_slide.notes_text_frame.text for slide in prs.slides]
            self.assertIn("样例标题", notes[0])
            self.assertIn("第二镜旁白", notes[3])
            # 关键帧时间：第二镜 start 3.5 + lead 0.5 + audio 2.5 * 0.6 = 5.5
            self.assertEqual(frame_calls[0], ("sample-demo.mp4", 1.7, "01-open.png"))
            self.assertEqual(frame_calls[1], ("sample-demo.mp4", 5.5, "02-detail.png"))

    def test_export_falls_back_to_shot_videos_without_report(self) -> None:
        from PIL import Image

        from autodemo import artifacts

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            demo = load_demo(self._write_demo(tmp))
            work = tmp / "work"
            shots_dir = work / "shots"
            shots_dir.mkdir(parents=True)
            first = shots_dir / "01-open.webm"
            second = shots_dir / "02-detail.mp4"
            first.write_bytes(b"a")
            second.write_bytes(b"b")
            calls: list[tuple[Path, float]] = []

            def fake_extract(v, at, out):
                calls.append((Path(v), round(at, 3)))
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (640, 360), (10, 20, 30)).save(out)

            with (
                mock.patch.object(artifacts, "ensure_tool", return_value="ffmpeg"),
                mock.patch.object(artifacts, "ffprobe_duration", side_effect=[4.0, 3.0]),
                mock.patch.object(artifacts, "_extract_frame", side_effect=fake_extract),
            ):
                result = artifacts.export_artifacts(demo, work=work, out_dir=tmp / "art")

            self.assertIsNone(result["media"])
            self.assertEqual(result["chapters"][0]["duration"], 4.0)
            self.assertEqual(result["chapters"][1]["start"], 4.0)
            self.assertEqual(result["chapters"][1]["duration"], 3.0)
            self.assertEqual(calls[0], (first, 2.4))
            self.assertEqual(calls[1], (second, 1.8))

    def test_export_without_any_media_is_file_error(self) -> None:
        from autodemo import artifacts

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            demo = load_demo(self._write_demo(tmp))
            with mock.patch.object(artifacts, "ensure_tool", return_value="ffmpeg"):
                with self.assertRaises(FileNotFoundError) as ctx:
                    artifacts.export_artifacts(demo, work=tmp / "missing", out_dir=tmp / "art")
            self.assertIn("autodemo build", str(ctx.exception))

    def test_missing_optional_dependency_is_tool_error(self) -> None:
        from autodemo import artifacts
        from autodemo.reporting import classify_error

        with mock.patch.object(artifacts.importlib.util, "find_spec", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                artifacts._require_optional("pptx", "python-pptx", "生成 PPTX 需要")
        self.assertIn("pip install -e", str(ctx.exception))
        self.assertEqual(classify_error(ctx.exception), "TOOL")

    def test_export_cli_json_is_clean(self) -> None:
        from PIL import Image

        from autodemo import artifacts, cli

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            demo_yaml = self._write_demo(tmp)
            work = tmp / "work"
            work.mkdir()
            video = tmp / "sample-demo.mp4"
            video.write_bytes(b"fake")
            (work / "report.json").write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "output": str(video),
                        "shots": [
                            {"id": "open", "audio_duration": 1.0, "target_duration": 2.0},
                            {"id": "detail", "audio_duration": 1.0, "target_duration": 2.0},
                        ],
                    }
                ),
                encoding="utf-8",
            )

            def fake_extract(v, at, out):
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (320, 180), (10, 20, 30)).save(out)

            out = io.StringIO()
            with (
                mock.patch.object(artifacts, "ensure_tool", return_value="ffmpeg"),
                mock.patch.object(artifacts, "_extract_frame", side_effect=fake_extract),
                mock.patch.object(
                    artifacts,
                    "probe_media",
                    return_value={"duration": 4.0, "has_video": True, "has_audio": True},
                ),
                contextlib.redirect_stdout(out),
            ):
                code = cli.main(
                    [
                        "export",
                        str(demo_yaml),
                        "--work",
                        str(work),
                        "--out",
                        str(tmp / "art"),
                        "--json",
                    ]
                )
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["status"], "ok")
            self.assertEqual(payload["demo"], "sample-demo")
            self.assertTrue(Path(payload["manifest"]).is_file())
            self.assertEqual(len(payload["chapters"]), 2)


class BuildAllTests(unittest.TestCase):
    """M6 批量构建：多 demo 聚合报告、--continue-on-error 与退出码。"""

    def _fake_build(self, cli, *, fail_stems: set[str]):
        def fake_main(argv):
            demo_path = Path(argv[1])
            work = Path(argv[argv.index("--work") + 1])
            report_path = Path(argv[argv.index("--report") + 1])
            stem = demo_path.stem
            if stem in fail_stems:
                cli._write_report(
                    report_path,
                    {
                        "status": "failed",
                        "demo": stem,
                        "error": {"code": "TIMEOUT", "message": "boom"},
                        "shots": [{"id": "open", "status": "failed"}],
                    },
                )
                return 1
            cli._write_report(
                report_path,
                {
                    "status": "ok",
                    "demo": stem,
                    "output": f"dist/{stem}.mp4",
                    "shots": [
                        {"id": "open", "video_reused": True, "audio_reused": True},
                        {"id": "detail", "video_reused": False, "audio_reused": False},
                    ],
                    "findings": [
                        {
                            "severity": "warn",
                            "code": "FREEZE_FRAME",
                            "shot_id": "open",
                            "message": "frozen",
                        }
                    ],
                    "media": {"duration": 12.5, "has_video": True, "has_audio": True},
                    "artifacts": {"pptx": f"dist/{stem}-artifacts/{stem}.pptx"},
                },
            )
            return 0

        return fake_main

    def _write_demos(self, tmp: Path) -> None:
        for name in ("alpha", "beta", "gamma"):
            (tmp / f"{name}.yaml").write_text(
                f"demo:\n  name: {name}\n  base_url: http://127.0.0.1:9\nshots: []\n",
                encoding="utf-8",
            )

    def test_build_all_continue_on_error_aggregates(self) -> None:
        from autodemo import cli

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            demos = tmp / "demos"
            demos.mkdir()
            self._write_demos(demos)
            real_main = cli.main
            argv_seen: list[list[str]] = []

            def fake_main(argv):
                argv_seen.append(list(argv))
                return self._fake_build(cli, fail_stems={"beta"})(argv)

            out = io.StringIO()
            with (
                mock.patch.object(cli, "main", side_effect=fake_main),
                contextlib.redirect_stdout(out),
            ):
                code = real_main(
                    [
                        "build-all",
                        str(demos),
                        "--work-root",
                        str(tmp / "work"),
                        "--out-dir",
                        str(tmp / "dist"),
                        "--artifacts",
                        "--continue-on-error",
                        "--json",
                    ]
                )
            self.assertEqual(code, 1)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["status"], "partial")
            self.assertEqual(payload["summary"]["total"], 3)
            self.assertEqual(payload["summary"]["ok"], 2)
            self.assertEqual(payload["summary"]["failed"], 1)
            self.assertEqual(payload["summary"]["findings"], 2)
            self.assertEqual(payload["summary"]["reused_shots"], 2)
            self.assertEqual(payload["summary"]["total_duration"], 25.0)
            self.assertEqual(len(payload["summary"]["pending_review"]), 2)
            self.assertEqual(payload["summary"]["pending_review"][0]["code"], "FREEZE_FRAME")
            names = [item["demo"] for item in payload["items"]]
            self.assertEqual(names, ["alpha", "beta", "gamma"])
            self.assertEqual(payload["items"][0]["artifacts"]["pptx"], "dist/alpha-artifacts/alpha.pptx")
            self.assertEqual(payload["items"][1]["error"]["code"], "TIMEOUT")
            self.assertTrue(all("--artifacts" in argv for argv in argv_seen))
            self.assertTrue((tmp / "work" / "build-all-report.json").is_file())

    def test_build_all_stops_without_continue_on_error(self) -> None:
        from autodemo import cli

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            demos = tmp / "demos"
            demos.mkdir()
            self._write_demos(demos)
            real_main = cli.main
            argv_seen: list[list[str]] = []

            def fake_main(argv):
                argv_seen.append(list(argv))
                return self._fake_build(cli, fail_stems={"alpha"})(argv)

            out = io.StringIO()
            with (
                mock.patch.object(cli, "main", side_effect=fake_main),
                contextlib.redirect_stdout(out),
            ):
                code = real_main(
                    [
                        "build-all",
                        str(demos),
                        "--work-root",
                        str(tmp / "work"),
                        "--out-dir",
                        str(tmp / "dist"),
                        "--burn",
                        "--json",
                    ]
                )
            self.assertEqual(code, 1)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["status"], "failed")
            self.assertEqual(payload["summary"]["processed"], 1)
            self.assertEqual(payload["summary"]["skipped"], 2)
            self.assertEqual(len(argv_seen), 1)
            self.assertIn("--burn", argv_seen[0])
            self.assertNotIn("--artifacts", argv_seen[0])

    def test_build_all_missing_demo_is_validation_error(self) -> None:
        from autodemo import cli

        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["build-all", "no-such-demo.yaml", "--json"])
        self.assertEqual(code, 2)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["error"]["code"], "VALIDATION")


def _ffmpeg_available() -> bool:
    from autodemo.av import resolve_tool

    return bool(resolve_tool("ffmpeg")) and bool(resolve_tool("ffprobe"))


def _probe_stream_size(path: Path) -> tuple[int, int]:
    from autodemo.av import resolve_tool

    out = subprocess.run(
        [
            resolve_tool("ffprobe"), "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    stream = json.loads(out.stdout)["streams"][0]
    return int(stream["width"]), int(stream["height"])


class ComposeSpecAndBurnTests(unittest.TestCase):
    """M7 视频合成与烧录字幕：统一规格、片段缓存、样式烧录与 compose --burn。"""

    def _write_demo(self, tmp: Path) -> Path:
        demo_yaml = tmp / "demo.yaml"
        demo_yaml.write_text(
            "demo:\n"
            "  name: compose-demo\n"
            "  base_url: http://127.0.0.1:9\n"
            "  compose:\n"
            "    size: 1280x720\n"
            "    fps: 25\n"
            "    crf: 18\n"
            "    preset: fast\n"
            "    audio_bitrate: 128k\n"
            "  subtitle:\n"
            "    color: \"#FFE866\"\n"
            "    align: bottom_right\n"
            "    bold: true\n"
            "    font_size: 16\n"
            "shots:\n"
            "  - id: open\n"
            "    narration: 第一镜旁白。\n"
            "    steps:\n"
            "      - wait: 1\n"
            "  - id: detail\n"
            "    narration: 第二镜旁白，展示细节。\n"
            "    steps:\n"
            "      - wait: 1\n",
            encoding="utf-8",
        )
        return demo_yaml

    def test_load_demo_defaults_compose_and_subtitle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "demo.yaml"
            path.write_text(
                "demo:\n"
                "  name: defaults\n"
                "  base_url: http://127.0.0.1:9\n"
                "shots:\n"
                "  - id: open\n"
                "    narration: 旁白。\n"
                "    steps:\n"
                "      - wait: 1\n",
                encoding="utf-8",
            )
            demo = load_demo(path)
        self.assertEqual(demo.compose.size, "1920x1080")
        self.assertEqual(demo.compose.width, 1920)
        self.assertEqual(demo.compose.height, 1080)
        self.assertEqual(demo.compose.fps, 30)
        self.assertEqual(demo.compose.crf, 20)
        self.assertEqual(demo.compose.preset, "veryfast")
        self.assertEqual(demo.compose.audio_bitrate, "192k")
        self.assertEqual(demo.subtitle.font, "")
        self.assertEqual(demo.subtitle.color, "#FFFFFF")
        self.assertEqual(demo.subtitle.align, "bottom")

    def test_load_demo_rejects_invalid_compose_and_subtitle(self) -> None:
        base = (
            "demo:\n"
            "  name: bad\n"
            "  base_url: http://127.0.0.1:9\n"
            "{demo_extra}shots:\n"
            "  - id: open\n"
            "    narration: 旁白。\n"
            "    steps:\n"
            "      - wait: 1\n"
        )
        cases = {
            "  compose:\n    size: 1080p\n": "demo.compose.size",
            "  compose:\n    fps: 0\n": "demo.compose.fps",
            "  compose:\n    crf: 99\n": "demo.compose.crf",
            "  compose:\n    preset: magic\n": "demo.compose.preset",
            "  compose:\n    audio_bitrate: 192\n": "demo.compose.audio_bitrate",
            "  subtitle:\n    color: red\n": "demo.subtitle.color",
            "  subtitle:\n    align: bottom_center\n": "demo.subtitle.align",
            "  subtitle:\n    font_size: -2\n": "demo.subtitle.font_size",
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "demo.yaml"
            for demo_extra, message in cases.items():
                with self.subTest(message=message):
                    path.write_text(base.format(demo_extra=demo_extra), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, message):
                        load_demo(path)

    def test_load_demo_parses_compose_and_subtitle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            demo = load_demo(self._write_demo(Path(td)))
        self.assertEqual(demo.compose, ComposeConfig(size="1280x720", fps=25, crf=18, preset="fast", audio_bitrate="128k"))
        self.assertEqual(demo.subtitle.color, "#FFE866")
        self.assertEqual(demo.subtitle.align, "bottom_right")
        self.assertTrue(demo.subtitle.bold)
        self.assertEqual(demo.subtitle.font_size, 16)

    def test_shot_filter_normalizes_to_compose_spec(self) -> None:
        from autodemo import compose
        from autodemo.schema import ComposeConfig

        captured: dict[str, object] = {}

        def fake_ffmpeg(args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs

        spec = ComposeConfig(size="1280x720", fps=25, crf=18, preset="fast", audio_bitrate="128k")
        with (
            mock.patch.object(compose, "ffmpeg", side_effect=fake_ffmpeg),
            mock.patch.object(compose, "ffprobe_duration", return_value=2.0),
        ):
            compose.build_shot_clip(
                Path("v.webm"), Path("a.mp3"), target=3.5, out=Path("clips/01-x.mp4"),
                lead=0.5, spec=spec,
            )

        args = captured["args"]
        joined = " ".join(args)
        self.assertIn("tpad=stop_mode=clone:stop_duration=1.500", joined)
        self.assertIn("fps=25", joined)
        self.assertIn("scale=1280:720:force_original_aspect_ratio=decrease", joined)
        self.assertIn("pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=black", joined)
        self.assertIn("setsar=1,format=yuv420p[v]", joined)
        self.assertIn("adelay=500:all=1,apad[a]", joined)
        self.assertIn("-crf 18", joined)
        self.assertIn("-preset fast", joined)
        self.assertIn("-b:a 128k", joined)
        self.assertIn("-ar 48000", joined)
        self.assertIn("-t 3.500", joined)
        self.assertIn("v.webm", joined)
        self.assertIn("a.mp3", joined)
        self.assertEqual(args[-1], str(Path("clips/01-x.mp4").resolve()))

    def test_concat_clips_adds_faststart(self) -> None:
        from autodemo import compose

        captured: dict[str, object] = {}

        def fake_ffmpeg(args, **kwargs):
            captured["args"] = args

        with mock.patch.object(compose, "ffmpeg", side_effect=fake_ffmpeg):
            compose.concat_clips(
                [Path("clips/01-a.mp4"), Path("clips/02-b.mp4")],
                Path("dist/final.mp4"),
                Path("work/clips"),
            )

        args = captured["args"]
        self.assertIn("-movflags", args)
        self.assertIn("+faststart", args)
        self.assertEqual(args[-1], str(Path("dist/final.mp4").resolve()))

    def test_force_style_colors_alignment_and_font_detection(self) -> None:
        from autodemo import subtitles
        from autodemo.schema import ComposeConfig, SubtitleStyle

        default = subtitles.build_force_style()
        self.assertIn("FontName=Microsoft YaHei", default)
        self.assertIn("FontSize=14", default)
        self.assertIn("PrimaryColour=&H00FFFFFF", default)
        self.assertIn("OutlineColour=&H00000000", default)
        self.assertIn("Alignment=2", default)
        self.assertIn("MarginV=18", default)
        self.assertIn("MarginL=40,MarginR=40", default)

        custom = subtitles.build_force_style(
            SubtitleStyle(color="#FFE866", align="bottom_right", bold=True, font_size=16)
        )
        self.assertIn("PrimaryColour=&H0066E8FF", custom)
        self.assertIn("Alignment=3", custom)
        self.assertIn("Bold=-1", custom)
        self.assertIn("FontSize=16", custom)

        self.assertEqual(subtitles.resolve_subtitle_font("Noto Sans CJK SC"), "Noto Sans CJK SC")
        with mock.patch.object(subtitles, "_font_exists", side_effect=lambda p: "PingFang" in p):
            self.assertEqual(subtitles.resolve_subtitle_font(), "PingFang SC")

    def test_clip_cache_key_reuse_and_invalidation(self) -> None:
        from autodemo import compose
        from autodemo.cache import is_reusable, mark_reused
        from autodemo.schema import ComposeConfig

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            video = root / "v.webm"
            audio = root / "a.mp3"
            audio.write_bytes(b"audio")
            video.write_bytes(b"video")
            clip = root / "clips" / "01-x.mp4"
            spec = ComposeConfig()
            key = compose.clip_cache_key(video, audio, target=3.5, lead=0.5, spec=spec)
            self.assertFalse(is_reusable(clip, key))
            clip.parent.mkdir(parents=True)
            clip.write_bytes(b"clip")
            self.assertTrue(is_reusable(clip, key))  # legacy clip trusted once
            mark_reused(clip, key)
            self.assertTrue(is_reusable(clip, key))  # meta backfilled

            audio.write_bytes(b"audio2")
            stale_key = compose.clip_cache_key(video, audio, target=3.5, lead=0.5, spec=spec)
            self.assertNotEqual(stale_key["key"], key["key"])
            self.assertFalse(is_reusable(clip, stale_key))

            other = ComposeConfig(size="1280x720")
            size_key = compose.clip_cache_key(video, audio, target=3.5, lead=0.5, spec=other)
            self.assertNotEqual(size_key["key"], key["key"])

    def test_compose_cli_burns_and_reuses_clips(self) -> None:
        from autodemo import cli

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            demo_yaml = self._write_demo(tmp)
            work = tmp / "work"
            shots = work / "shots"
            audio_dir = work / "audio"
            clips = work / "clips"
            shots.mkdir(parents=True)
            audio_dir.mkdir()
            clips.mkdir()
            for idx, shot_id in enumerate(("open", "detail"), 1):
                (shots / f"{idx:02d}-{shot_id}.webm").write_bytes(b"v")
                (audio_dir / f"{idx:02d}-{shot_id}.mp3").write_bytes(b"a")
                (clips / f"{idx:02d}-{shot_id}.mp4").write_bytes(b"clip")
            out = tmp / "dist" / "compose-demo.mp4"
            out.parent.mkdir()

            build_calls: list[Path] = []
            burn_calls: list[tuple[Path, Path, Path, object]] = []
            concat_calls: list[Path] = []

            def fake_build(video, audio, target, clip, lead=0.0, spec=None):
                build_calls.append(Path(clip))
                Path(clip).write_bytes(b"rebuilt")

            def fake_concat(clips, out_path, workdir):
                concat_calls.append(Path(out_path))
                Path(out_path).parent.mkdir(parents=True, exist_ok=True)
                Path(out_path).write_bytes(b"final")

            def fake_burn(video, srt, out_path, style=None):
                burn_calls.append((Path(video), Path(srt), Path(out_path), style))

            out_text = io.StringIO()
            with (
                mock.patch.object(cli, "ensure_tool"),
                mock.patch.object(cli, "build_shot_clip", side_effect=fake_build),
                mock.patch.object(cli, "concat_clips", side_effect=fake_concat),
                mock.patch.object(cli, "burn_subtitles", side_effect=fake_burn),
                mock.patch.object(cli, "ffprobe_duration", side_effect=[1.2, 1.3]),
                contextlib.redirect_stdout(out_text),
            ):
                code = cli.main(
                    [
                        "compose", str(demo_yaml),
                        "--work", str(work),
                        "-o", str(out),
                        "--burn",
                        "--json",
                    ]
                )
            self.assertEqual(code, 0)
            payload = json.loads(out_text.getvalue())
            self.assertEqual(payload["status"], "ok")
            self.assertEqual(payload["srt"], str(out.with_suffix(".srt").resolve()))
            self.assertEqual(payload["burned"], str(out.with_name("compose-demo-burned.mp4").resolve()))
            self.assertEqual(payload["shots"][0]["clip_reused"], True)
            self.assertEqual(len(build_calls), 0)  # clips reused
            self.assertTrue(out.is_file())
            srt = out.with_suffix(".srt").read_text(encoding="utf-8")
            self.assertIn("第一镜旁白", srt)
            self.assertIn("第二镜旁白，展示细节", srt)
            self.assertEqual(len(burn_calls), 1)
            video, srt_path, burned_path, style = burn_calls[0]
            self.assertEqual(video, out)
            self.assertEqual(srt_path, out.with_suffix(".srt"))
            self.assertEqual(burned_path, out.with_name("compose-demo-burned.mp4"))
            self.assertIsInstance(style, SubtitleStyle)
            self.assertEqual(style.color, "#FFE866")
            self.assertEqual(len(concat_calls), 1)

            # 素材变化后片段失效重建；未指定 --burn 时不烧录
            (audio_dir / "01-open.mp3").write_bytes(b"changed")
            out_text2 = io.StringIO()
            with (
                mock.patch.object(cli, "ensure_tool"),
                mock.patch.object(cli, "build_shot_clip", side_effect=fake_build),
                mock.patch.object(cli, "concat_clips", side_effect=fake_concat),
                mock.patch.object(cli, "burn_subtitles", side_effect=fake_burn),
                mock.patch.object(cli, "ffprobe_duration", side_effect=[1.2, 1.3]),
                contextlib.redirect_stdout(out_text2),
            ):
                code = cli.main(
                    [
                        "compose", str(demo_yaml),
                        "--work", str(work),
                        "-o", str(out),
                        "--json",
                    ]
                )
            self.assertEqual(code, 0)
            payload2 = json.loads(out_text2.getvalue())
            self.assertIsNone(payload2["burned"])
            self.assertEqual(len(build_calls), 1)
            self.assertEqual(len(burn_calls), 1)

    @unittest.skipUnless(_ffmpeg_available(), "ffmpeg 不可用，跳过真实合成验证")
    def test_shot_clip_normalizes_real_media(self) -> None:
        from autodemo import compose
        from autodemo.av import ffmpeg, probe_media
        from autodemo.schema import ComposeConfig

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "source.mp4"
            ffmpeg([
                "-f", "lavfi", "-i", "testsrc=duration=1:size=640x360:rate=25",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", str(source),
            ])
            clip = root / "clips" / "01-x.mp4"
            compose.build_shot_clip(
                source, source, target=2.5, out=clip, lead=0.5,
                spec=ComposeConfig(size="1280x720", fps=25),
            )
            self.assertEqual(probe_media(clip)["has_video"], True)
            width, height = _probe_stream_size(clip)
            self.assertEqual((width, height), (1280, 720))
            self.assertAlmostEqual(probe_media(clip)["duration"], 2.5, delta=0.15)


class _PreflightHandler(http.server.BaseHTTPRequestHandler):
    ROUTES = {
        "/ok": (200, '{"status":"ok"}', "application/json; charset=utf-8"),
        "/plain": (200, "hello", "text/plain; charset=utf-8"),
        "/down": (503, "maintenance", "text/plain; charset=utf-8"),
    }

    def do_GET(self) -> None:  # noqa: N802
        status, body, content_type = self.ROUTES.get(
            self.path.split("?", 1)[0], (404, "not found", "text/plain; charset=utf-8")
        )
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args) -> None:  # 静默测试输出
        return


class ComponentAndPreflightTests(unittest.TestCase):
    """M8 脚本复用（include/components）与环境前置检查（preflight）。"""

    @staticmethod
    def _write(root: Path, name: str, text: str) -> Path:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    @staticmethod
    def _component_demo(components: str, steps: str, setup: str = "") -> str:
        return (
            "components:\n"
            + components
            + "demo:\n  name: comp\n  base_url: http://127.0.0.1:9\n"
            + setup
            + "shots:\n  - id: open\n    narration: 旁白。\n    steps:\n"
            + steps
        )

    @staticmethod
    def _preflight_demo(block: str, base_url: str = "http://127.0.0.1:9") -> str:
        return (
            "demo:\n"
            "  name: pf\n"
            f"  base_url: {base_url}\n"
            + block
            + "shots:\n  - id: open\n    narration: 旁白。\n    steps:\n      - wait: 0.1\n"
        )

    def test_components_expand_args_defaults_and_nested_use(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo_yaml = self._write(
                root,
                "demo.yaml",
                self._component_demo(
                    "  goto_page:\n"
                    "    steps:\n"
                    "      - goto: \"{{ args.path }}\"\n"
                    "  login:\n"
                    "    params:\n"
                    "      path: /login\n"
                    "      account: guest\n"
                    "      password: null\n"
                    "    steps:\n"
                    "      - use: {name: goto_page, args: {path: \"{{ args.path }}\"}}\n"
                    "      - fill: {selector: \"#user\", text: \"{{ args.account }}\"}\n"
                    "      - fill: {selector: \"#pwd\", text: \"{{ args.password }}\"}\n"
                    "      - click: \"text=登录\"\n"
                    "      - wait: 0.1\n",
                    "      - use: {name: login, args: {account: 李四, password: p2}}\n"
                    "      - wait: 0.2\n",
                    setup="setup:\n  - use: {name: login, args: {password: \"{{ env.DEMO_PASSWORD }}\"}}\n",
                ),
            )
            with mock.patch.dict(os.environ, {"DEMO_PASSWORD": "s3cret"}):
                demo = load_demo(demo_yaml)
            setup_actions = [next(key for key in step if key not in ("timeout", "wait_until")) for step in demo.setup]
            self.assertEqual(setup_actions, ["goto", "fill", "fill", "click", "wait"])
            self.assertEqual(demo.setup[0]["goto"], "/login")
            self.assertEqual(demo.setup[1]["fill"]["selector"], "#user")
            self.assertEqual(demo.setup[1]["fill"]["text"], "guest")
            self.assertEqual(demo.setup[2]["fill"]["text"], "s3cret")
            shot_steps = demo.shots[0].steps
            self.assertEqual(shot_steps[0]["goto"], "/login")
            self.assertEqual(shot_steps[1]["fill"]["text"], "李四")
            self.assertEqual(shot_steps[2]["fill"]["text"], "p2")
            self.assertEqual(shot_steps[-1]["wait"], 0.2)

    def test_include_merges_components_setup_preflight_and_detects_cycles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(root, "sub/assets/marker.txt", "ok")
            self._write(
                root,
                "sub/common.yaml",
                "components:\n"
                "  tap_ok:\n"
                "    steps:\n"
                "      - wait: 0.3\n"
                "setup:\n"
                "  - wait: 0.1\n"
                "preflight:\n"
                "  env: [COMP_SHARED_ENV]\n"
                "  files: [assets/marker.txt]\n",
            )
            demo_yaml = self._write(
                root,
                "demo.yaml",
                "include: [sub/common.yaml]\n"
                "demo:\n  name: inc\n  base_url: http://127.0.0.1:9\n"
                "setup:\n  - wait: 0.2\n"
                "preflight:\n  env: [COMP_ROOT_ENV]\n"
                "shots:\n  - id: open\n    narration: 旁白。\n    steps:\n"
                "      - use: tap_ok\n",
            )
            demo = load_demo(demo_yaml)
            self.assertEqual([step["wait"] for step in demo.setup], [0.1, 0.2])
            self.assertEqual(demo.shots[0].steps, [{"wait": 0.3}])
            self.assertEqual(demo.preflight.env, ["COMP_SHARED_ENV", "COMP_ROOT_ENV"])
            self.assertEqual(
                demo.preflight.files,
                [str((root / "sub" / "assets" / "marker.txt").resolve())],
            )

            # 循环 include
            self._write(root, "cyc-a.yaml", "include: [cyc-b.yaml]\n")
            self._write(root, "cyc-b.yaml", "include: [cyc-a.yaml]\n")
            with self.assertRaisesRegex(ValueError, "循环引用"):
                load_demo(root / "cyc-a.yaml")

            # include 文件只允许 components/setup/preflight/include
            self._write(root, "bad-inc.yaml", "shots: []\n")
            bad_use = self._write(
                root,
                "bad-root.yaml",
                "include: [bad-inc.yaml]\n"
                "demo:\n  name: bad\n  base_url: http://127.0.0.1:9\n"
                "shots:\n  - id: open\n    narration: 旁白。\n    steps:\n      - wait: 0.1\n",
            )
            with self.assertRaisesRegex(ValueError, "不支持的顶层键：shots"):
                load_demo(bad_use)

            # 组件跨文件重复定义
            self._write(
                root,
                "dup.yaml",
                "components:\n  tap_ok:\n    steps:\n      - wait: 0.4\n",
            )
            dup_root = self._write(
                root,
                "dup-root.yaml",
                "include: [sub/common.yaml, dup.yaml]\n"
                "demo:\n  name: dup\n  base_url: http://127.0.0.1:9\n"
                "shots:\n  - id: open\n    narration: 旁白。\n    steps:\n      - wait: 0.1\n",
            )
            with self.assertRaisesRegex(ValueError, "组件重复定义：tap_ok"):
                load_demo(dup_root)

    def test_component_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = [
                (
                    "unknown_use",
                    self._component_demo(
                        "  ok:\n    steps:\n      - wait: 0.1\n",
                        "      - use: missing\n",
                    ),
                    "未定义的组件：missing",
                ),
                (
                    "missing_arg",
                    self._component_demo(
                        "  login:\n    params: [password]\n    steps:\n"
                        "      - fill: {selector: \"#pwd\", text: \"{{ args.password }}\"}\n",
                        "      - use: login\n",
                    ),
                    "缺少必填参数：password",
                ),
                (
                    "unknown_arg",
                    self._component_demo(
                        "  login:\n    params: [password]\n    steps:\n"
                        "      - fill: {selector: \"#pwd\", text: \"{{ args.password }}\"}\n",
                        "      - use: {name: login, args: {password: p, extra: 1}}\n",
                    ),
                    "未声明的参数：extra",
                ),
                (
                    "cycle",
                    self._component_demo(
                        "  a:\n    steps:\n      - use: b\n"
                        "  b:\n    steps:\n      - use: a\n",
                        "      - use: a\n",
                    ),
                    "循环引用：a → b → a",
                ),
                (
                    "use_extra_key",
                    self._component_demo(
                        "  ok:\n    steps:\n      - wait: 0.1\n",
                        "      - use: ok\n        wait: 1\n",
                    ),
                    "只能包含 use 字段",
                ),
                (
                    "unknown_component_field",
                    self._component_demo(
                        "  ok:\n    steps:\n      - wait: 0.1\n    extra: 1\n",
                        "      - wait: 0.1\n",
                    ),
                    "未知字段：extra",
                ),
                (
                    "empty_component_steps",
                    self._component_demo(
                        "  ok:\n    steps: []\n",
                        "      - wait: 0.1\n",
                    ),
                    "steps 必须是非空步骤列表",
                ),
            ]
            for name, text, message in cases:
                with self.subTest(case=name):
                    path = self._write(root, f"{name}.yaml", text)
                    with self.assertRaisesRegex(ValueError, message):
                        load_demo(path)

    def test_preflight_config_parsing_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid = self._write(
                root,
                "valid.yaml",
                self._preflight_demo(
                    "preflight:\n"
                    "  env: [COMP_A]\n"
                    "  files: [assets/x.txt]\n"
                    "  tcp:\n"
                    "    - 127.0.0.1:8791\n"
                    "    - {host: localhost, port: 80, timeout: 1.5}\n"
                    "  http:\n"
                    "    - /health\n"
                    "    - {url: /api/status, expect_status: [204, 200], contains: ok, timeout: 2}\n"
                ),
            )
            demo = load_demo(valid)
            self.assertEqual(demo.preflight.env, ["COMP_A"])
            self.assertEqual(
                demo.preflight.files, [str((root / "assets" / "x.txt").resolve())]
            )
            self.assertEqual(
                demo.preflight.tcp,
                [
                    {"host": "127.0.0.1", "port": 8791, "timeout": 3.0},
                    {"host": "localhost", "port": 80, "timeout": 1.5},
                ],
            )
            self.assertEqual(demo.preflight.http[0]["expect_status"], None)
            self.assertEqual(demo.preflight.http[0]["timeout"], 5.0)
            self.assertEqual(demo.preflight.http[1]["expect_status"], [200, 204])
            self.assertEqual(demo.preflight.http[1]["contains"], "ok")
            self.assertEqual(demo.preflight.http[1]["timeout"], 2.0)

            invalid_cases = [
                ("preflight: {unknown: []}", "preflight 包含未知字段：unknown"),
                ("preflight: {env: ['']}", "preflight.env"),
                ("preflight: {files: ['']}", "preflight.files"),
                ("preflight: {tcp: [nohost]}", "host:port"),
                ("preflight: {tcp: [{host: h, port: 0}]}", "port 必须是 1-65535"),
                ("preflight: {tcp: [{host: h, port: 80, timeout: 0}]}", "timeout 必须是正数秒"),
                ("preflight: {tcp: [{host: h, port: 80, x: 1}]}", "未知字段：x"),
                ("preflight: {http: ['' ]}", "preflight.http"),
                ("preflight: {http: [{url: /a, expect_status: 99}]}", "100-599"),
                ("preflight: {http: [{url: /a, contains: ''}]}", "contains 必须是非空字符串"),
                ("preflight: {http: [{url: /a, timeout: -1}]}", "timeout 必须是正数秒"),
                ("preflight: {http: [{url: /a, foo: 1}]}", "未知字段：foo"),
            ]
            for index, (block, message) in enumerate(invalid_cases):
                with self.subTest(block=block):
                    path = self._write(
                        root, f"invalid-{index}.yaml", self._preflight_demo(block + "\n")
                    )
                    with self.assertRaisesRegex(ValueError, message):
                        load_demo(path)

    def test_preflight_runner_checks_real_http_tcp_env_files(self) -> None:
        import socket

        from autodemo.preflight import PreflightError, require_preflight, run_preflight
        from autodemo.reporting import SUGGESTED_ACTIONS, classify_error

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _PreflightHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        open_port = listener.getsockname()[1]
        closed = socket.socket()
        closed.bind(("127.0.0.1", 0))
        closed_port = closed.getsockname()[1]
        closed.close()
        http_port = server.server_address[1]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "exists.txt").write_text("ok", encoding="utf-8")
                path = self._write(
                    root,
                    "demo.yaml",
                    self._preflight_demo(
                        "preflight:\n"
                        "  env: [COMP_PRE_READY, COMP_PRE_MISSING]\n"
                        "  files: [exists.txt, missing.txt]\n"
                        "  tcp:\n"
                        f"    - 127.0.0.1:{open_port}\n"
                        f"    - 127.0.0.1:{closed_port}\n"
                        "  http:\n"
                        "    - /ok\n"
                        "    - {url: /ok, contains: ok}\n"
                        "    - {url: /plain, contains: ok}\n"
                        "    - {url: /down}\n"
                        "    - {url: /missing, expect_status: 404}\n",
                        base_url=f"http://127.0.0.1:{http_port}",
                    ),
                )
                with mock.patch.dict(os.environ, {"COMP_PRE_READY": "1"}, clear=False):
                    os.environ.pop("COMP_PRE_MISSING", None)
                    demo = load_demo(path)
                    logs: list[str] = []
                    result = run_preflight(demo, log=logs.append)
                    self.assertFalse(result["ok"])
                    self.assertEqual(len(result["checks"]), 11)
                    failed = {(check["kind"], check["target"]): check for check in result["failed"]}
                    self.assertEqual(len(failed), 5)
                    self.assertEqual(failed[("env", "COMP_PRE_MISSING")]["detail"], "未设置或为空")
                    self.assertEqual(failed[("file", str((root / "missing.txt").resolve()))]["detail"], "文件不存在")
                    self.assertIn("连接失败", failed[("tcp", f"127.0.0.1:{closed_port}")]["detail"])
                    self.assertIn(
                        "未包含 'ok'",
                        failed[("http", f"http://127.0.0.1:{http_port}/plain")]["detail"],
                    )
                    self.assertIn(
                        "HTTP 503",
                        failed[("http", f"http://127.0.0.1:{http_port}/down")]["detail"],
                    )
                    ok_checks = [check for check in result["checks"] if check["ok"]]
                    self.assertEqual(len(ok_checks), 6)
                    self.assertTrue(any("HTTP 404" in check["detail"] for check in ok_checks))
                    self.assertTrue(any(line.startswith("[前置检查] ") for line in logs))
                    with self.assertRaises(PreflightError) as ctx:
                        require_preflight(demo)
                    exc = ctx.exception
                    self.assertEqual(getattr(exc, "code", None), "ENVIRONMENT")
                    self.assertEqual(classify_error(exc), "ENVIRONMENT")
                    self.assertEqual(len(getattr(exc, "checks", [])), 11)
                    self.assertIn("5 项", str(exc))
                    self.assertIn("ENVIRONMENT", SUGGESTED_ACTIONS)

                    passing = self._write(
                        root,
                        "passing.yaml",
                        self._preflight_demo(
                            "preflight:\n"
                            "  env: [COMP_PRE_READY]\n"
                            "  files: [exists.txt]\n"
                            "  tcp:\n"
                            f"    - 127.0.0.1:{open_port}\n"
                            "  http:\n"
                            "    - /ok\n",
                            base_url=f"http://127.0.0.1:{http_port}",
                        ),
                    )
                    ok_demo = load_demo(passing)
                    ok_result = require_preflight(ok_demo)
                    self.assertTrue(ok_result["ok"])
                    self.assertEqual(ok_result["failed"], [])
        finally:
            listener.close()
            server.shutdown()
            server.server_close()

    def test_preflight_cli_command_json_and_exit_codes(self) -> None:
        from autodemo import cli

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _PreflightHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        http_port = server.server_address[1]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                base_url = f"http://127.0.0.1:{http_port}"

                passing = self._write(
                    root,
                    "pass.yaml",
                    self._preflight_demo("preflight:\n  http: [/ok]\n", base_url=base_url),
                )
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = cli.main(["preflight", str(passing), "--json"])
                self.assertEqual(code, 0)
                payload = json.loads(out.getvalue())
                self.assertEqual(payload["status"], "ok")
                self.assertEqual(len(payload["checks"]), 1)
                self.assertTrue(payload["checks"][0]["ok"])
                self.assertEqual(payload["checks"][0]["kind"], "http")
                self.assertIn("[前置检查] http", err.getvalue())

                failing = self._write(
                    root,
                    "fail.yaml",
                    self._preflight_demo("preflight:\n  env: [COMP_PRE_CLI_MISSING]\n"),
                )
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("COMP_PRE_CLI_MISSING", None)
                    out, err = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = cli.main(["preflight", str(failing), "--json"])
                self.assertEqual(code, 1)
                payload = json.loads(out.getvalue())
                self.assertEqual(payload["status"], "failed")
                self.assertEqual(payload["error"]["code"], "ENVIRONMENT")
                self.assertEqual(payload["error"]["type"], "PreflightError")
                self.assertEqual(payload["checks"][0]["kind"], "env")
                self.assertFalse(payload["checks"][0]["ok"])

                empty = self._write(
                    root,
                    "empty.yaml",
                    "demo:\n  name: e\n  base_url: http://127.0.0.1:9\n"
                    "shots:\n  - id: open\n    narration: 旁白。\n    steps:\n      - wait: 0.1\n",
                )
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = cli.main(["preflight", str(empty), "--json"])
                self.assertEqual(code, 0)
                payload = json.loads(out.getvalue())
                self.assertEqual(payload["status"], "ok")
                self.assertEqual(payload["checks"], [])
                self.assertIn("未配置", err.getvalue())
        finally:
            server.shutdown()
            server.server_close()

    def test_build_stops_before_recording_when_env_not_ready(self) -> None:
        from autodemo import cli

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo_yaml = self._write(
                root,
                "demo.yaml",
                "demo:\n  name: preflight-fail\n  base_url: http://127.0.0.1:9\n"
                "preflight:\n  env: [COMP_BUILD_NOT_READY_XYZ]\n"
                "shots:\n  - id: one\n    narration: 旁白。\n    steps:\n      - wait: 0.1\n",
            )
            work = root / "work"
            out = root / "dist"
            buffer = io.StringIO()
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("COMP_BUILD_NOT_READY_XYZ", None)
                with mock.patch(
                    "autodemo.record.record_shots",
                    side_effect=AssertionError("环境未就绪时不应开始录制"),
                ):
                    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
                        code = cli.main(
                            ["build", str(demo_yaml), "--out", str(out), "--work", str(work), "--json"]
                        )
            self.assertEqual(code, 1)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["status"], "failed")
            self.assertEqual(payload["error"]["code"], "ENVIRONMENT")
            self.assertTrue(payload["preflight"])
            self.assertEqual(payload["preflight"][0]["kind"], "env")
            self.assertFalse(payload["preflight"][0]["ok"])
            on_disk = json.loads((work / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(on_disk["error"]["code"], "ENVIRONMENT")
            self.assertEqual(len(on_disk["preflight"]), 1)
            failure_context = json.loads((work / "failure-context.json").read_text(encoding="utf-8"))
            self.assertTrue(
                any("preflight" in action for action in failure_context["suggested_actions"])
            )
            self.assertFalse(out.exists())


class PackageAndDistributionTests(unittest.TestCase):
    def _write(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def _write_bytes(self, path: Path, data: bytes) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def _make_fixture(self, root: Path, *, name: str = "sample", status: str = "ok") -> dict:
        demo_yaml = self._write(
            root / "demo.yaml",
            f"demo:\n  name: {name}\n  platform: web\n  base_url: https://demo.example.test\n"
            "shots:\n"
            "  - id: intro\n    narration: 开场介绍产品价值。\n    steps:\n      - wait: 0.1\n"
            "  - id: detail\n    narration: 展示核心功能：登录、搜索与导出。\n    steps:\n      - wait: 0.1\n",
        )
        work = root / "work"
        work.mkdir(parents=True, exist_ok=True)
        video = self._write_bytes(root / "render" / f"{name}.mp4", b"fake-mp4")
        burned = self._write_bytes(root / "render" / f"{name}-burned.mp4", b"fake-burned")
        srt = self._write(root / "render" / f"{name}.srt", "1\n00:00:00,000 --> 00:00:03,000\n开场\n")
        artifacts_dir = root / "render" / f"{name}-artifacts"
        key_dir = artifacts_dir / "keyframes"
        card_dir = artifacts_dir / "cards"
        key1 = self._write_bytes(key_dir / "01-intro.png", b"key1")
        key2 = self._write_bytes(key_dir / "02-detail.png", b"key2")
        card1 = self._write_bytes(card_dir / "01-intro.png", b"card1")
        card2 = self._write_bytes(card_dir / "02-detail.png", b"card2")
        cover = self._write_bytes(artifacts_dir / "cover.png", b"png-cover")
        pptx = self._write_bytes(artifacts_dir / f"{name}.pptx", b"pptx-bytes")
        transcript = self._write(
            artifacts_dir / "transcript.md", "开场介绍产品价值。\n展示核心功能：登录、搜索与导出。\n"
        )
        manifest_path = self._write(
            artifacts_dir / "manifest.json",
            json.dumps(
                {
                    "schema_version": 1,
                    "kind": "autodemo-artifacts",
                    "demo": name,
                    "title": "<Auto & Demo>",
                    "subtitle": "自动演示交付示例 <b>v1</b>",
                    "video": {"duration": 12.5, "fps": 25, "width": 1280, "height": 720},
                    "chapters": [
                        {
                            "index": 1,
                            "id": "intro",
                            "title": "开场：产品价值",
                            "narration": "开场介绍产品价值。",
                            "start": 0,
                            "end": 6,
                            "duration": 6,
                            "keyframe": str(key1),
                            "card": str(card1),
                        },
                        {
                            "index": 2,
                            "id": "detail",
                            "title": "核心功能",
                            "narration": "展示核心功能：登录、搜索与导出。",
                            "start": 6,
                            "end": 12.5,
                            "duration": 6.5,
                            "keyframe": str(key2),
                            "card": str(card2),
                        },
                    ],
                    "artifacts": {
                        "cover": str(cover),
                        "pptx": str(pptx),
                        "transcript": str(transcript),
                        "keyframes_dir": str(key_dir),
                        "cards_dir": str(card_dir),
                        "keyframes": [str(key1), str(key2)],
                        "cards": [str(card1), str(card2)],
                    },
                },
                ensure_ascii=False,
            ),
        )
        report = self._write(
            work / "report.json",
            json.dumps(
                {
                    "status": status,
                    "demo": name,
                    "platform": "web",
                    "base_url": "https://demo.example.test",
                    "output": str(video),
                    "srt": str(srt),
                    "burned": str(burned),
                    "media": {"duration": 12.5},
                    "shots": [
                        {"index": 1, "id": "intro", "shot_id": "intro", "target_duration": 6.0, "status": "recorded"},
                        {"index": 2, "id": "detail", "shot_id": "detail", "target_duration": 6.5, "status": "recorded"},
                    ],
                    "findings": [
                        {
                            "code": "TIMEOUT",
                            "severity": "info",
                            "message": "等待时间偏长",
                            "shot_id": "detail",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
        )
        return {
            "demo": demo_yaml,
            "work": work,
            "report": report,
            "video": video,
            "burned": burned,
            "srt": srt,
            "artifacts": artifacts_dir,
            "manifest": manifest_path,
            "root": root,
        }

    def _run_cli(self, argv: list[str]) -> tuple[int, dict | None, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_main(argv)
        payload = None
        raw = out.getvalue().strip()
        if raw:
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = None
        return code, payload, err.getvalue(), raw

    def test_package_cli_produces_staged_dir_archive_manifest_and_checksums(self) -> None:
        import hashlib
        import zipfile

        with tempfile.TemporaryDirectory() as tmp:
            fixture = self._make_fixture(Path(tmp))
            out_dir = fixture["root"] / "bundle-out"
            code, payload, err, raw = self._run_cli(
                [
                    "package",
                    str(fixture["demo"]),
                    "--work",
                    str(fixture["work"]),
                    "--version",
                    "1.2.3",
                    "--out-dir",
                    str(out_dir),
                    "--json",
                ]
            )
            self.assertEqual(code, 0, raw + err)
            self.assertEqual(payload["status"], "ok")
            self.assertEqual(payload["demo"], "sample")
            self.assertEqual(payload["version"], "1.2.3")
            self.assertEqual(payload["platform"], "web")
            self.assertEqual(payload["title"], "<Auto & Demo>")
            self.assertEqual(payload["subtitle"], "自动演示交付示例 <b>v1</b>")

            archive = Path(payload["archive"])
            stage = Path(payload["package_dir"])
            self.assertEqual(archive, (out_dir / "sample-1.2.3.zip").resolve())
            self.assertEqual(stage, (out_dir / "sample-1.2.3").resolve())
            self.assertEqual(payload["sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())
            self.assertEqual(payload["size"], archive.stat().st_size)
            self.assertEqual(payload["entrypoints"]["landing"], "index.html")
            self.assertEqual(payload["entrypoints"]["video"], "video/sample.mp4")
            self.assertEqual(payload["entrypoints"]["burned"], "video/sample-burned.mp4")
            self.assertEqual(payload["entrypoints"]["srt"], "subtitles/sample.srt")
            self.assertEqual(payload["entrypoints"]["report"], "report/report.json")
            self.assertEqual(payload["entrypoints"]["cover"], "artifacts/cover.png")
            self.assertEqual(payload["entrypoints"]["pptx"], "artifacts/sample.pptx")
            self.assertEqual(payload["entrypoints"]["transcript"], "artifacts/transcript.md")
            self.assertEqual(payload["entrypoints"]["artifacts_manifest"], "artifacts/manifest.json")

            self.assertEqual(len(payload["chapters"]), 2)
            self.assertEqual(payload["chapters"][0]["title"], "开场：产品价值")
            self.assertEqual(payload["chapters"][0]["keyframe"], "artifacts/keyframes/01-intro.png")
            self.assertEqual(payload["chapters"][0]["card"], "artifacts/cards/01-intro.png")
            self.assertEqual(payload["chapters"][1]["card"], "artifacts/cards/02-detail.png")
            self.assertEqual(payload["findings"][0]["code"], "TIMEOUT")

            self.assertTrue((stage / "video" / "sample.mp4").is_file())
            self.assertTrue((stage / "video" / "sample-burned.mp4").is_file())
            self.assertTrue((stage / "subtitles" / "sample.srt").is_file())
            self.assertTrue((stage / "report" / "report.json").is_file())
            self.assertTrue((stage / "artifacts" / "cover.png").is_file())
            self.assertTrue((stage / "artifacts" / "keyframes" / "01-intro.png").is_file())

            landing = (stage / "index.html").read_text(encoding="utf-8")
            self.assertIn("&lt;Auto &amp; Demo&gt;", landing)
            self.assertNotIn("<Auto & Demo>", landing)
            self.assertIn("开场：产品价值", landing)
            self.assertIn("video/sample.mp4", landing)
            self.assertIn("package-manifest.json", landing)
            self.assertIn("TIMEOUT", landing)

            readme = (stage / "README.md").read_text(encoding="utf-8")
            self.assertIn("1.2.3", readme)
            self.assertIn("开场：产品价值", readme)
            self.assertIn("sha256sum -c checksums.sha256", readme)

            prefix = "sample-1.2.3/"
            with zipfile.ZipFile(archive) as zf:
                names = zf.namelist()
                self.assertEqual(len(names), len(payload["files"]) + 2)
                self.assertTrue(all(name.startswith(prefix) for name in names))
                self.assertIn(prefix + "package-manifest.json", names)
                self.assertIn(prefix + "index.html", names)
                manifest = json.loads(zf.read(prefix + "package-manifest.json"))
                self.assertEqual(manifest["kind"], "autodemo-package")
                self.assertEqual(manifest["schema_version"], 1)
                self.assertEqual(manifest["version"], "1.2.3")
                self.assertEqual(manifest["demo"]["title"], "<Auto & Demo>")
                self.assertEqual(manifest["demo"]["findings_count"], 1)
                self.assertEqual(manifest["totals"]["payload_files"], len(payload["files"]))
                self.assertEqual(manifest["entrypoints"]["video"], "video/sample.mp4")
                file_paths = [item["path"] for item in manifest["files"]]
                self.assertEqual(file_paths, sorted(file_paths))
                self.assertNotIn("package-manifest.json", file_paths)
                roles = {item["role"] for item in manifest["files"]}
                self.assertTrue(
                    {"video", "burned_video", "subtitles", "report", "cover", "pptx", "transcript",
                     "artifacts_manifest", "card", "keyframe", "landing", "readme"} <= roles
                )
                for item in manifest["files"]:
                    self.assertEqual(len(item["sha256"]), 64)
                    self.assertEqual(item["size"], len(zf.read(prefix + item["path"])))
                    self.assertEqual(hashlib.sha256(zf.read(prefix + item["path"])).hexdigest(), item["sha256"])

                checksum_lines = zf.read(prefix + "checksums.sha256").decode("utf-8").splitlines()
                self.assertEqual(len(checksum_lines), len(payload["files"]) + 1)
                seen = set()
                for line in checksum_lines:
                    digest, rel = line.split("  ", 1)
                    seen.add(rel)
                    self.assertEqual(hashlib.sha256(zf.read(prefix + rel)).hexdigest(), digest)
                self.assertEqual(seen, set(file_paths) | {"package-manifest.json"})

    def test_package_without_artifacts_and_missing_artifacts_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = self._make_fixture(root)
            out_dir = root / "out"
            code, payload, err, raw = self._run_cli(
                [
                    "package",
                    str(fixture["demo"]),
                    "--work",
                    str(fixture["work"]),
                    "--out-dir",
                    str(out_dir),
                    "--no-artifacts",
                    "--json",
                ]
            )
            self.assertEqual(code, 0, raw + err)
            self.assertEqual(payload["version"], "1.0.0")
            self.assertEqual(payload["entrypoints"]["pptx"], None)
            self.assertEqual(payload["entrypoints"]["cover"], None)
            self.assertEqual(payload["entrypoints"]["artifacts_manifest"], None)
            self.assertEqual(payload["title"], "sample")
            self.assertEqual(payload["subtitle"], "")
            self.assertEqual(len(payload["chapters"]), 2)
            self.assertEqual(payload["chapters"][0]["start"], 0.0)
            self.assertEqual(payload["chapters"][0]["end"], 6.0)
            self.assertEqual(payload["chapters"][0]["title"], "开场介绍产品价值。")
            self.assertEqual(payload["chapters"][1]["start"], 6.0)
            self.assertEqual(payload["chapters"][1]["end"], 12.5)
            stage = Path(payload["package_dir"])
            self.assertFalse((stage / "artifacts").exists())
            self.assertTrue((stage / "video" / "sample.mp4").is_file())
            self.assertIn("开场介绍产品价值。", (stage / "index.html").read_text(encoding="utf-8"))

            import shutil

            shutil.rmtree(fixture["artifacts"])
            missing_code, missing_payload, missing_err, _ = self._run_cli(
                [
                    "package",
                    str(fixture["demo"]),
                    "--work",
                    str(fixture["work"]),
                    "--out-dir",
                    str(root / "missing-out"),
                    "--json",
                ]
            )
            self.assertEqual(missing_code, 2)
            self.assertEqual(missing_payload["error"]["code"], "VALIDATION")
            self.assertIn("manifest.json", missing_err)
            self.assertIn("--no-artifacts", missing_err)

    def test_package_rejects_bad_report_version_and_missing_files(self) -> None:
        from autodemo.bundle import package_demo
        from autodemo.schema import load_demo

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = self._make_fixture(root)
            demo = load_demo(str(fixture["demo"]), allow_unresolved_env=True)
            with self.assertRaisesRegex(ValueError, "version 只能包含"):
                package_demo(demo, version="../bad", work=str(fixture["work"]), out_dir=str(root / "o1"))
            with self.assertRaisesRegex(ValueError, "报告状态为 failed"):
                package_demo(
                    demo,
                    work=str(self._make_fixture(root / "failed", status="failed")["work"]),
                    out_dir=str(root / "o2"),
                )
            with self.assertRaisesRegex(FileNotFoundError, "找不到构建报告"):
                package_demo(demo, work=str(root / "no-work"), out_dir=str(root / "o3"))

            work2 = root / "work2"
            work2.mkdir()
            bad_report = self._write(
                work2 / "report.json",
                json.dumps({"status": "ok", "demo": "sample", "output": str(root / "missing.mp4")}),
            )
            self.assertTrue(bad_report.is_file())
            with self.assertRaisesRegex(FileNotFoundError, "成片不存在"):
                package_demo(demo, work=str(work2), out_dir=str(root / "o4"), with_artifacts=False)

            code, payload, err, raw = self._run_cli(
                [
                    "package",
                    str(fixture["demo"]),
                    "--work",
                    str(fixture["work"]),
                    "--version",
                    "../bad",
                    "--out-dir",
                    str(root / "o5"),
                    "--json",
                ]
            )
            self.assertEqual(code, 2, raw + err)
            self.assertEqual(payload["error"]["code"], "VALIDATION")
            self.assertEqual(payload["error"]["type"], "ValueError")

    def test_distribute_catalog_is_idempotent_and_package_can_auto_publish(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = self._make_fixture(root)
            pkg_out = root / "pkgs"
            code1, p1, err1, raw1 = self._run_cli(
                [
                    "package", str(fixture["demo"]), "--work", str(fixture["work"]),
                    "--version", "1.0.0", "--out-dir", str(pkg_out), "--json",
                ]
            )
            self.assertEqual(code1, 0, raw1 + err1)
            code2, p2, err2, raw2 = self._run_cli(
                [
                    "package", str(fixture["demo"]), "--work", str(fixture["work"]),
                    "--version", "1.1.0", "--out-dir", str(pkg_out), "--json",
                ]
            )
            self.assertEqual(code2, 0, raw2 + err2)

            shared = root / "shared"
            dist_code, dist_payload, dist_err, dist_raw = self._run_cli(
                [
                    "distribute", p1["archive"], p2["archive"], "--to", str(shared),
                    "--base-url", "https://cdn.example.test/demos/", "--json",
                ]
            )
            self.assertEqual(dist_code, 0, dist_raw + dist_err)
            self.assertEqual(len(dist_payload["packages"]), 2)
            catalog_path = shared / "distribution.json"
            html_path = shared / "distribution.html"
            self.assertEqual(dist_payload["catalog"], str(catalog_path.resolve()))
            self.assertEqual(dist_payload["html"], str(html_path.resolve()))
            self.assertEqual(dist_payload["base_url"], "https://cdn.example.test/demos")
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            self.assertEqual(catalog["kind"], "autodemo-distribution")
            self.assertEqual(catalog["schema_version"], 1)
            self.assertEqual(catalog["base_url"], "https://cdn.example.test/demos")
            self.assertEqual([item["version"] for item in catalog["packages"]], ["1.0.0", "1.1.0"])
            self.assertEqual(catalog["latest"]["sample"]["version"], "1.1.0")
            entry = catalog["packages"][1]
            self.assertEqual(entry["name"], "sample")
            self.assertEqual(entry["title"], "<Auto & Demo>")
            self.assertEqual(entry["url"], "https://cdn.example.test/demos/sample-1.1.0.zip")
            self.assertEqual(entry["sha256"], p2["sha256"])
            self.assertEqual(entry["size"], p2["size"])
            self.assertEqual(entry["landing"], "index.html")
            self.assertEqual(entry["readme"], "README.md")
            copied = shared / "sample-1.1.0.zip"
            self.assertTrue(copied.is_file())
            self.assertEqual(copied.stat().st_size, p2["size"])
            html = html_path.read_text(encoding="utf-8")
            self.assertIn("sample-1.1.0.zip", html)
            self.assertIn("sample-1.0.0.zip", html)
            self.assertIn("https://cdn.example.test/demos/sample-1.1.0.zip", html)
            self.assertIn("&lt;Auto &amp; Demo&gt;", html)
            self.assertNotIn("<Auto & Demo>", html)

            auto_code, auto_payload, auto_err, auto_raw = self._run_cli(
                [
                    "package", str(fixture["demo"]), "--work", str(fixture["work"]),
                    "--version", "2.0.0", "--out-dir", str(pkg_out),
                    "--dist-dir", str(shared), "--base-url", "https://cdn.example.test/demos",
                    "--json",
                ]
            )
            self.assertEqual(auto_code, 0, auto_raw + auto_err)
            self.assertEqual(auto_payload["distribution"]["entry"]["version"], "2.0.0")
            self.assertEqual(
                auto_payload["distribution"]["entry"]["url"],
                "https://cdn.example.test/demos/sample-2.0.0.zip",
            )
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            self.assertEqual([item["version"] for item in catalog["packages"]], ["1.0.0", "1.1.0", "2.0.0"])
            self.assertEqual(catalog["latest"]["sample"]["version"], "2.0.0")

            again_code, again_payload, again_err, again_raw = self._run_cli(
                ["distribute", p1["archive"], "--to", str(shared), "--json"]
            )
            self.assertEqual(again_code, 0, again_raw + again_err)
            self.assertEqual(len(again_payload["packages"]), 3)
            html_again = html_path.read_text(encoding="utf-8")
            self.assertEqual(html_again.count("sample-1.0.0.zip"), html.count("sample-1.0.0.zip"))

            bad_dist = root / "bad-dist"
            bad_dist.mkdir()
            (bad_dist / "distribution.json").write_text("not-json", encoding="utf-8")
            bad_code, bad_payload, bad_err, _ = self._run_cli(
                ["distribute", p1["archive"], "--to", str(bad_dist), "--json"]
            )
            self.assertEqual(bad_code, 2)
            self.assertEqual(bad_payload["error"]["code"], "VALIDATION")
            self.assertIn("无法读取 JSON 文件", bad_err)

            missing_code, missing_payload, _, _ = self._run_cli(
                ["distribute", str(root / "nope.zip"), "--to", str(shared), "--json"]
            )
            self.assertEqual(missing_code, 1)
            self.assertEqual(missing_payload["status"], "failed")

    def test_mcp_package_and_distribute_tools(self) -> None:
        from autodemo import mcp_server

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = self._make_fixture(root, name="mcp-sample")
            pkg = mcp_server.package_deliverables(
                str(fixture["demo"]),
                work=str(fixture["work"]),
                out_dir=str(root / "mcp-pkgs"),
                version="3.0.0",
                no_artifacts=True,
            )
            self.assertEqual(pkg["exit_code"], 0)
            self.assertEqual(pkg["version"], "3.0.0")
            dist = mcp_server.distribute_deliverables(
                [pkg["archive"]], str(root / "mcp-shared"), base_url="https://cdn.example.test/m"
            )
            self.assertEqual(dist["exit_code"], 0)
            self.assertEqual(dist["packages"][0]["name"], "mcp-sample")
            self.assertTrue((root / "mcp-shared" / "distribution.html").is_file())
            failed = mcp_server.package_deliverables(
                str(fixture["demo"]), work=str(root / "missing-work"), out_dir=str(root / "x")
            )
            self.assertEqual(failed["exit_code"], 1)
            self.assertEqual(failed["status"], "failed")


if __name__ == "__main__":
    unittest.main()
