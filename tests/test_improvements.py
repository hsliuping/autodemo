"""改进清单 P0/P1 能力回归：verify / cards / 白屏质检 / 自动定位 / 登录体检 / CUT-PAD。"""

from __future__ import annotations

import io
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


if __name__ == "__main__":
    unittest.main()
