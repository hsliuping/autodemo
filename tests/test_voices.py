"""音色目录与切换测试：目录查询、schema 校验、CLI/MCP 暴露。"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from autodemo import cli, mcp_server, schema, voices


DEMO_YAML = """\
demo:
  name: demo
  base_url: http://127.0.0.1:9
  voice: {voice}
shots:
  - id: open
    narration: 第一镜旁白。
    steps:
      - goto: /open
"""


class VoiceCatalogTests(unittest.TestCase):
    def test_catalog_filters_and_validates(self) -> None:
        all_voices = voices.list_voices()
        self.assertTrue(all_voices)
        self.assertEqual(all_voices[0]["id"], voices.DEFAULT_VOICE)
        female = voices.list_voices(gender="female")
        self.assertTrue(female)
        self.assertTrue({v["id"] for v in female} >= {"zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural"})
        zh = voices.list_voices(locale="zh-CN")
        self.assertTrue({v["id"] for v in zh} >= {"zh-CN-YunxiNeural"})
        self.assertEqual(voices.validate_voice("zh-CN-XiaoxiaoNeural"), "zh-CN-XiaoxiaoNeural")
        with self.assertRaises(ValueError) as ctx:
            voices.validate_voice("no-such-voice")
        self.assertIn("demo.voice 不支持", str(ctx.exception))

    def test_schema_rejects_unknown_and_accepts_female(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad = root / "bad.yaml"
            bad.write_text(DEMO_YAML.format(voice="no-such-voice"), encoding="utf-8")
            with self.assertRaises(ValueError):
                schema.load_demo(bad)
            good = root / "good.yaml"
            good.write_text(DEMO_YAML.format(voice="zh-CN-XiaoxiaoNeural"), encoding="utf-8")
            demo = schema.load_demo(good)
            self.assertEqual(demo.voice, "zh-CN-XiaoxiaoNeural")

    def test_cli_voices_json(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.main(["voices", "--json"])
        payload = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(payload["default"], voices.DEFAULT_VOICE)
        self.assertIn("zh-CN-XiaoxiaoNeural", {v["id"] for v in payload["voices"]})

        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.main(["voices", "--gender", "female", "--json"])
        payload = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertTrue(payload["voices"])
        self.assertTrue(all(v["gender"] == "female" for v in payload["voices"]))

    def test_mcp_list_voices_tool(self) -> None:
        result = mcp_server.list_voices_tool()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["default"], voices.DEFAULT_VOICE)
        female = mcp_server.list_voices_tool(gender="female")
        self.assertTrue({v["id"] for v in female["voices"]} >= {"zh-CN-XiaoxiaoNeural"})


if __name__ == "__main__":
    unittest.main()
