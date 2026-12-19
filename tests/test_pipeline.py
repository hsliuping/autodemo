from __future__ import annotations

import http.server
import json
import os
import subprocess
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

            with mock.patch("autodemo.cli.ensure_tool"), \
                    mock.patch("autodemo.cli.ffprobe_duration", return_value=1.5), \
                    mock.patch("autodemo.tts.synth", side_effect=fake_synth):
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
            },
        )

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


if __name__ == "__main__":
    unittest.main()
