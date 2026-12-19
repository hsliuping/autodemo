from __future__ import annotations

import http.server
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from autodemo import compose
from autodemo.cli import _srt
from autodemo.context import ContextError, render_value
from autodemo.schema import Demo, Shot, load_demo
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


if __name__ == "__main__":
    unittest.main()
