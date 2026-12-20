"""改进清单 P0/P1 能力回归：verify / cards / 白屏质检 / 自动定位 / 登录体检 / CUT-PAD。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from autodemo import cli, cards, verify
from autodemo.av import resolve_tool
from autodemo.cache import artifact_key
from autodemo.preflight import run_preflight
from autodemo.schema import load_demo
from autodemo.verify import _norm, parse_srt, verify_demo


DEMO_YAML = """\
demo:
  name: demo
  base_url: http://127.0.0.1:9
  lead: 0.5
  tail: 1.0
shots:
  - id: open
    narration: 第一镜旁白。
    steps:
      - goto: /open
      - wait: 0.1
"""


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.write_text(text, encoding="utf-8")
    return path


def _load_shot(shot_yaml: str) -> "Shot":
    yaml_text = DEMO_YAML + shot_yaml
    demo = load_demo(_write(Path(tempfile.mkdtemp()), "demo.yaml", yaml_text))
    return demo.shots[-1]


class VerifyTests(unittest.TestCase):
    def test_subtitle_cue_match_and_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            demo_path = _write(root, "demo.yaml", DEMO_YAML)
            demo = load_demo(demo_path)
            srt = _write(
                root,
                "demo.srt",
                "1\n00:00:00,000 --> 00:00:00,500\n第一镜旁白。\n",
            )
            self.assertEqual(verify_demo(demo, yaml_path=demo_path, srt_path=srt)["status"], "ok")

            broken = _write(
                root,
                "broken.srt",
                "1\n00:00:00,000 --> 00:00:00,500\n第一镜旁白改动了。\n",
            )
            result = verify_demo(demo, yaml_path=demo_path, srt_path=broken)
            self.assertEqual(result["status"], "failed")
            codes = {finding["code"] for finding in result["findings"]}
            self.assertIn("SUBTITLE_MISMATCH", codes)

    def test_ascii_space_stripping_is_acceptable(self) -> None:
        self.assertEqual(_norm("属于 Bug"), "属于Bug")
        self.assertEqual(_norm("属于 修复"), "属于 修复")  # 汉字间空格保留

    def test_placeholder_and_structure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            demo_path = _write(
                root, "demo.yaml", DEMO_YAML.replace("第一镜旁白。", '"{{ missing_key }}"')
            )
            result = verify.verify_file(demo_path)
            codes = {finding["code"] for finding in result["findings"]}
            self.assertIn("PLACEHOLDER_UNRESOLVED", codes)
            self.assertEqual(result["status"], "failed")

    def test_continuation_last_shot_warning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            demo_path = _write(
                root,
                "demo.yaml",
                DEMO_YAML
                + "  - id: next\n    narration: 承接旁白。\n    steps:\n      - wait: 0.1\n    continuation: true\n",
            )
            demo = load_demo(demo_path)
            result = verify_demo(demo, yaml_path=demo_path)
            codes = {finding["code"] for finding in result["findings"]}
            self.assertIn("STRUCTURE_WARN", codes)

    def test_context_variables_resolve_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            demo_path = _write(
                root,
                "demo.yaml",
                DEMO_YAML.replace("第一镜旁白。", '"{{ cards_base_url }}"'),
            )
            ctx = _write(
                root,
                "demo-context.json",
                json.dumps({"variables": {"cards_base_url": "http://127.0.0.1:9999"}}),
            )
            result = verify.verify_file(demo_path, context=ctx)
            codes = {finding["code"] for finding in result["findings"]}
            self.assertNotIn("PLACEHOLDER_UNRESOLVED", codes)

    def test_wait_budget_scales_with_shots(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            extra = "".join(
                f"  - id: s{i}\n    narration: 旁白{i}。\n    steps:\n      - wait: 20\n"
                for i in range(4)
            )
            demo_path = _write(root, "demo.yaml", DEMO_YAML + extra)
            result = verify_demo(load_demo(demo_path), yaml_path=demo_path)
            codes = {finding["code"] for finding in result["findings"]}
            # 5 镜 × 20s = 100s，预算 = max(60, 25×5) = 125s，不应误报
            self.assertNotIn("STRUCTURE_WARN", codes)

            tiny = _write(root, "tiny.yaml", DEMO_YAML.replace("wait: 0.1", "wait: 70"))
            result = verify_demo(load_demo(tiny), yaml_path=tiny)
            codes = {finding["code"] for finding in result["findings"]}
            self.assertIn("STRUCTURE_WARN", codes)


class CardsTests(unittest.TestCase):
    def test_lint_requires_styles_css(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cards_dir = root / "cards"
            cards_dir.mkdir()
            (cards_dir / "card.html").write_text('<div class="card-title">x</div>', encoding="utf-8")
            issues = cards.lint_cards(cards_dir)
            self.assertTrue(any(i["severity"] == "error" for i in issues))

            style = cards_dir / "styles.css"
            style.write_text(".card-title { color: #fff; background: #111; }", encoding="utf-8")
            issues = cards.lint_cards(cards_dir)
            self.assertEqual([i for i in issues if i["severity"] == "error"], [])

    def test_lint_flags_undefined_class(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cards_dir = root / "cards"
            cards_dir.mkdir()
            (cards_dir / "styles.css").write_text(".known { }", encoding="utf-8")
            (cards_dir / "card.html").write_text('<div class="unknown">x</div>', encoding="utf-8")
            issues = cards.lint_cards(cards_dir)
            self.assertTrue(any("未知" in i["message"] or "未在" in i["message"] for i in issues))

    def test_serve_cards_serves_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "hello.txt").write_text("hi", encoding="utf-8")
            with cards.serve_cards(root, port=18765) as server:
                self.assertEqual(server["port"], 18765)
                import urllib.request

                with urllib.request.urlopen(server["url"] + "/hello.txt", timeout=5) as resp:
                    self.assertEqual(resp.read().decode(), "hi")


class AvToolTests(unittest.TestCase):
    def test_resolve_tool_prefers_configured_env(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = _write(Path(td), "ffmpeg-stub.exe", "# stub\n")
            os.environ["AUTODEMO_FFMPEG_BIN"] = str(path)
            try:
                self.assertEqual(resolve_tool("ffmpeg"), str(path))
            finally:
                os.environ.pop("AUTODEMO_FFMPEG_BIN", None)


class PreflightLoginTests(unittest.TestCase):
    def test_login_checks_skip_without_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            demo_path = _write(root, "demo.yaml", DEMO_YAML)
            demo = load_demo(demo_path)
            os.environ.pop("AUTODEMO_USER", None)
            os.environ.pop("AUTODEMO_PASS", None)
            result = run_preflight(demo, work_dir=root)
            self.assertEqual([c for c in result["checks"] if c["kind"] == "login"], [])

    def test_login_checks_run_when_configured(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            demo_path = _write(
                root,
                "demo.yaml",
                DEMO_YAML.replace(
                    "shots:",
                    "  login:\n    path: /login\n    ready: ok\nshots:",
                ),
            )
            demo = load_demo(demo_path)
            result = run_preflight(demo, work_dir=root)
            kinds = {c["kind"] for c in result["checks"]}
            self.assertIn("login", kinds)
            creds = [c for c in result["checks"] if c["kind"] == "login" and c.get("role")]
            self.assertTrue(any(not c["ok"] for c in creds))


class WhiteScreenTests(unittest.TestCase):
    def test_frame_is_white(self) -> None:
        from autodemo.qc import _frame_is_white

        from PIL import Image

        white = Image.new("RGB", (64, 36), (245, 246, 248))
        self.assertTrue(_frame_is_white(white))
        dark = Image.new("RGB", (64, 36), (15, 23, 42))
        self.assertFalse(_frame_is_white(dark))


class CutPadTests(unittest.TestCase):
    def test_cut_pad_findings_are_explicit(self) -> None:
        metas = [
            {
                "id": "one",
                "video_duration": 6.0,
                "target_duration": 5.0,
                "cut_seconds": 1.0,
                "pad_seconds": 0.0,
            },
            {
                "id": "two",
                "video_duration": 4.0,
                "target_duration": 5.0,
                "cut_seconds": 0.0,
                "pad_seconds": 1.0,
            },
        ]
        findings = cli._cut_pad_findings(metas)
        codes = {finding["code"] for finding in findings}
        self.assertEqual(codes, {"CUT", "PAD"})


class SrtTests(unittest.TestCase):
    def test_parse_srt(self) -> None:
        text = "1\n00:00:00,000 --> 00:00:01,500\n第一镜旁白。\n\n2\n00:00:01,500 --> 00:00:02,000\n细节。\n"
        with tempfile.TemporaryDirectory() as td:
            path = _write(Path(td), "x.srt", text)
            cues = parse_srt(path)
            self.assertEqual(len(cues), 2)
            self.assertEqual(cues[0][2], "第一镜旁白。")


class FreezeAnimationsTests(unittest.TestCase):
    def test_init_script_is_immediately_invoked(self) -> None:
        from autodemo.record import install_freeze_animations

        scripts: list[str] = []

        class _Ctx:
            def add_init_script(self, script: str) -> None:
                scripts.append(script)

        install_freeze_animations(_Ctx(), True)
        self.assertEqual(len(scripts), 1)
        body = scripts[0].strip()
        # Playwright 只执行脚本不会调用裸箭头函数，必须写成 IIFE，否则禁动画 CSS 永不生效
        self.assertTrue(body.startswith("(() => {"), body[:20])
        self.assertTrue(body.endswith("})();"), body[-20:])
        # 图卡页曾在 documentElement 未建立时裸 appendChild 报 null 错误：必须有空根守卫
        self.assertIn("if (!root", body)
        self.assertIn("DOMContentLoaded", body)

    def test_shot_level_override_parsing_and_cache_key(self) -> None:
        yaml_text = DEMO_YAML + (
            "  - id: second\n"
            "    narration: 第二镜旁白。\n"
            "    freeze_animations: true\n"
            "    steps:\n"
            "      - wait: 0.1\n"
        )
        with tempfile.TemporaryDirectory() as td:
            demo = load_demo(_write(Path(td), "demo.yaml", yaml_text))
        self.assertIsNone(demo.shots[0].freeze_animations)
        self.assertTrue(demo.shots[1].freeze_animations)
        key_inherit = artifact_key(demo, demo.shots[0])
        demo.shots[1].freeze_animations = False
        key_disabled = artifact_key(demo, demo.shots[1])
        demo.shots[1].freeze_animations = True
        key_enabled = artifact_key(demo, demo.shots[1])
        self.assertEqual(key_inherit["inputs"]["freeze_animations"], False)
        self.assertNotEqual(key_disabled["key"], key_enabled["key"])

    def test_shot_level_override_rejects_non_bool(self) -> None:
        yaml_text = DEMO_YAML + (
            "  - id: second\n"
            "    narration: 第二镜旁白。\n"
            "    freeze_animations: \"yes\"\n"
            "    steps:\n"
            "      - wait: 0.1\n"
        )
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                load_demo(_write(Path(td), "demo.yaml", yaml_text))


class NavigationMaskAndGateTests(unittest.TestCase):
    def test_nav_overlay_init_script_covers_document_start(self) -> None:
        from autodemo.record import install_nav_overlay

        scripts: list[str] = []

        class _Context:
            def add_init_script(self, script: str) -> None:
                scripts.append(script)

        install_nav_overlay(_Context(), "正在进入授权页")
        self.assertEqual(len(scripts), 1)
        body = scripts[0]
        self.assertIn("document.documentElement", body)
        self.assertIn("__autodemo_nav_loading", body)
        self.assertIn("DOMContentLoaded", body)
        self.assertIn("__autodemoShowNavOverlay", body)
        self.assertIn("__autodemoHideNavOverlay", body)
        self.assertIn("正在进入授权页", body)
        self.assertIn("background: #e6ebf4", body)

    def test_ready_release_hides_nav_overlay(self) -> None:
        from autodemo.record import _ready_release_js

        js = _ready_release_js()
        self.assertIn("__autodemoHideNavOverlay", js)

    def test_run_steps_returns_ready_gate_and_skips_auto_hide(self) -> None:
        from autodemo.record import run_steps

        class _Page:
            def __init__(self) -> None:
                self.evaluated: list[str] = []
                self.waited_load = False

            def goto(self, url: str, timeout: int, wait_until: str) -> None:
                self.url = url

            def wait_for_load_state(self, state: str, timeout: int) -> None:
                self.waited_load = True

            def evaluate(self, js: str, arg=None) -> None:
                self.evaluated.append(js)

            def wait_for_selector(self, selector: str, timeout: int) -> None:
                self.selector = selector

        page = _Page()
        ready_at = run_steps(
            page,
            [
                {"goto": "/settings/license"},
                {"ready": {"selector": ".license-page", "timeout": 1}},
            ],
            "http://127.0.0.1:9156",
            shot_id="license",
        )
        self.assertIsNotNone(ready_at)
        self.assertFalse(page.waited_load)
        self.assertTrue(any("__autodemoShowNavOverlay" in js for js in page.evaluated))
        self.assertTrue(any("__autodemoHideNavOverlay" in js for js in page.evaluated))

    def test_run_steps_without_ready_auto_hides(self) -> None:
        from autodemo.record import run_steps

        class _Page:
            def __init__(self) -> None:
                self.evaluated: list[str] = []

            def goto(self, url: str, timeout: int, wait_until: str) -> None:
                pass

            def wait_for_load_state(self, state: str, timeout: int) -> None:
                pass

            def evaluate(self, js: str) -> None:
                self.evaluated.append(js)

        page = _Page()
        timings: dict = {}
        self.assertIsNone(
            run_steps(
                page,
                [{"goto": "/card.html"}],
                "http://127.0.0.1:8765",
                shot_id="card",
                timings=timings,
            )
        )
        self.assertTrue(any("__autodemoHideNavOverlay" in js for js in page.evaluated))
        # 自动收起遮罩后写入隐藏时间戳，供片头遮罩自动裁剪使用
        self.assertIsNotNone(timings.get("nav_hidden_at"))

    def test_leading_mask_gate_auto_trims_goto_shot(self) -> None:
        from autodemo.record import NAV_MASK_TRIM_SAFETY_SECONDS, leading_mask_gate_seconds

        shot = _load_shot("  - id: intro\n    narration: 开场。\n    steps:\n      - goto: /intro\n      - wait: 0.5\n")
        # 片头以 goto 开场且未显式 record_after_ready：默认裁到遮罩隐藏点（含安全余量）
        gate, auto = leading_mask_gate_seconds(shot, 100.0, None, {"nav_hidden_at": 100.24})
        self.assertTrue(auto)
        self.assertAlmostEqual(gate, 0.24 + NAV_MASK_TRIM_SAFETY_SECONDS, places=3)
        # 遮罩未隐藏（如 ready 超时）时不裁，避免误删内容
        gate, auto = leading_mask_gate_seconds(shot, 100.0, None, {"nav_hidden_at": None})
        self.assertEqual((gate, auto), (0.0, False))

    def test_leading_mask_gate_skips_non_goto_and_keeps_explicit_gate(self) -> None:
        from autodemo.record import leading_mask_gate_seconds

        # 非 goto 开场（续镜/点击）：不自动裁，保留画面
        cont = _load_shot(
            "  - id: tab\n    narration: 切换页签。\n    continuation: true\n"
            "    steps:\n      - click: .tab\n"
        )
        self.assertEqual(
            leading_mask_gate_seconds(cont, 100.0, 101.0, {"nav_hidden_at": 101.0}),
            (0.0, False),
        )
        # 显式 record_after_ready 仍按首个 ready 时间点裁
        gated = _load_shot(
            "  - id: gated\n    narration: 就绪。\n    record_after_ready: true\n"
            "    steps:\n      - goto: /open\n"
            "      - ready:\n          selector: body\n"
        )
        gate, auto = leading_mask_gate_seconds(gated, 100.0, 100.8, {"nav_hidden_at": 100.8})
        self.assertAlmostEqual(gate, 0.8, places=3)
        self.assertFalse(auto)

    def test_old_goto_shots_invalidate_video_cache_not_audio(self) -> None:
        yaml_text = DEMO_YAML + (
            "  - id: cont\n"
            "    narration: 续镜。\n"
            "    continuation: true\n"
            "    steps:\n"
            "      - click: .tab\n"
        )
        with tempfile.TemporaryDirectory() as td:
            demo = load_demo(_write(Path(td), "demo.yaml", yaml_text))
        video_key = artifact_key(demo, demo.shots[0])
        audio_key = artifact_key(demo, demo.shots[0], audio=True)
        self.assertEqual(video_key["inputs"].get("trim_leading_nav_mask"), 2)
        self.assertNotIn("trim_leading_nav_mask", audio_key["inputs"])
        cont_key = artifact_key(demo, demo.shots[1])
        self.assertNotIn("trim_leading_nav_mask", cont_key["inputs"])

    def test_record_after_ready_parsing_and_cache_key(self) -> None:
        yaml_text = DEMO_YAML + (
            "  - id: gated\n"
            "    narration: 就绪后开始。\n"
            "    record_after_ready: true\n"
            "    steps:\n"
            "      - goto: /open\n"
            "      - ready:\n"
            "          selector: body\n"
        )
        with tempfile.TemporaryDirectory() as td:
            demo = load_demo(_write(Path(td), "demo.yaml", yaml_text))
        self.assertFalse(demo.shots[0].record_after_ready)
        self.assertTrue(demo.shots[1].record_after_ready)
        key = artifact_key(demo, demo.shots[1])
        self.assertTrue(key["inputs"]["record_after_ready"])


class CacheSecretRedactionTests(unittest.TestCase):
    def test_artifact_metadata_never_contains_env_secret_values(self) -> None:
        from unittest.mock import patch

        yaml_text = DEMO_YAML + (
            "  - id: secret-fill\n"
            "    narration: 密钥输入。\n"
            "    steps:\n"
            "      - fill:\n"
            "          selector: 'input[type=password]'\n"
            "          text: 'super-secret-token-value'\n"
        )
        with tempfile.TemporaryDirectory() as td:
            demo = load_demo(_write(Path(td), "demo.yaml", yaml_text))
        with patch.dict(
            os.environ,
            {"AUTODEMO_APP_TOKEN": "super-secret-token-value"},
            clear=False,
        ):
            key = artifact_key(demo, demo.shots[1])
        raw = json.dumps(key, ensure_ascii=False)
        self.assertNotIn("super-secret-token-value", raw)
        self.assertIn("***redacted***", raw)
        self.assertTrue(key["inputs"]["secret_fingerprints"])


class UniformFrameTests(unittest.TestCase):
    def test_solid_background_is_flat_but_text_card_is_not(self) -> None:
        from PIL import Image, ImageDraw

        from autodemo.qc import _classify_uniform_color, _uniform_frame_metrics

        flat = Image.new("RGB", (320, 180), (230, 235, 244))
        flat_std, flat_mean = _uniform_frame_metrics(flat)
        self.assertLess(flat_std, 6.0)
        self.assertEqual(_classify_uniform_color(flat_mean), "bg-bluegray")

        card = Image.new("RGB", (320, 180), (230, 235, 244))
        draw = ImageDraw.Draw(card)
        draw.rounded_rectangle((42, 46, 278, 134), radius=16, fill=(255, 255, 255))
        draw.text((70, 78), "TradingAgents 试用开场卡", fill=(30, 41, 59))
        card_std, _ = _uniform_frame_metrics(card)
        self.assertGreater(card_std, 6.0)

    def test_uniform_quality_defaults_and_yaml_override(self) -> None:
        yaml_text = (
            "demo:\n"
            "  name: uniform-qc\n"
            "  base_url: http://127.0.0.1:9\n"
            "  quality:\n"
            "    uniform_min_duration: 0.8\n"
            "    uniform_error_duration: 2.5\n"
            "shots:\n"
            "  - id: open\n"
            "    narration: 旁白。\n"
            "    steps:\n"
            "      - wait: 0.1\n"
        )
        with tempfile.TemporaryDirectory() as td:
            demo = load_demo(_write(Path(td), "demo.yaml", yaml_text))
        self.assertEqual(demo.quality.uniform_min_duration, 0.8)
        self.assertEqual(demo.quality.uniform_error_duration, 2.5)


if __name__ == "__main__":
    unittest.main()
