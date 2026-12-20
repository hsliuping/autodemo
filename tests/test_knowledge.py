"""知识包测试：内容可读、CLI/MCP 暴露、wheel 打包数据。"""

from __future__ import annotations

import contextlib
import io
import json
import unittest

from autodemo import cli, knowledge, mcp_server


class KnowledgePackTests(unittest.TestCase):
    def test_topics_and_guide(self) -> None:
        topics = knowledge.list_topics()
        self.assertTrue(topics)
        self.assertEqual(topics[0]["id"], knowledge.DEFAULT_TOPIC)
        guide = knowledge.get_guide()
        self.assertIn("拆镜", guide["content"])
        self.assertIn("continuation", guide["content"])
        self.assertIn("知识", guide["content"])
        narration = knowledge.get_guide("narration")
        self.assertIn("功能前说明", narration["content"])
        self.assertIn("开场", narration["content"])
        series = knowledge.get_guide("series")
        self.assertIn("观看顺序", series["content"])
        self.assertIn("命名", series["content"])
        data_prep = knowledge.get_guide("data-prep")
        self.assertIn("开录前数据清单", data_prep["content"])
        self.assertIn("pre_record", data_prep["content"])
        env_setup = knowledge.get_guide("env-setup")
        self.assertIn("演示配置文件", env_setup["content"])
        self.assertIn("preflight", env_setup["content"])
        self.assertIn("明文", env_setup["content"])
        nav = knowledge.get_guide("nav-pitfalls")
        self.assertIn("el-sub-menu", nav["content"])
        self.assertIn("空态", nav["content"])
        release = knowledge.get_guide("release-checklist")
        self.assertIn("首帧封面", release["content"])
        self.assertIn("逐镜头缓存", release["content"])
        self.assertIn("云端", release["content"])
        with self.assertRaises(ValueError):
            knowledge.get_guide("no-such-topic")

    def test_cli_knowledge_json(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.main(["knowledge", "shot-design", "--json"])
        payload = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(payload["topic"], "shot-design")
        self.assertIn("一镜到底", payload["content"])

        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.main(["knowledge", "--json"])
        payload = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        topic_ids = [item["id"] for item in payload["topics"]]
        self.assertEqual(topic_ids[0], "shot-design")
        self.assertIn("narration", topic_ids)
        self.assertIn("series", topic_ids)
        self.assertIn("data-prep", topic_ids)
        self.assertIn("env-setup", topic_ids)
        self.assertIn("nav-pitfalls", topic_ids)
        self.assertIn("release-checklist", topic_ids)

        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.main(["knowledge", "no-such", "--json"])
        payload = json.loads(out.getvalue())
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "failed")
        self.assertIn("未知知识主题", payload["error"]["message"])

    def test_mcp_get_knowledge(self) -> None:
        result = mcp_server.get_knowledge()
        self.assertEqual(result["status"], "ok")
        self.assertIn("拆镜", result["content"])
        listed = mcp_server.get_knowledge("list")
        self.assertIn("shot-design", {item["id"] for item in listed["topics"]})
        missing = mcp_server.get_knowledge("no-such")
        self.assertEqual(missing["error"]["code"], "VALIDATION")

    def test_packaged_in_wheel(self) -> None:
        import pathlib

        repo_root = pathlib.Path(__file__).resolve().parents[1]
        kdir = pathlib.Path(knowledge.__file__).parent / "knowledge"
        self.assertTrue((kdir / "shot-design.md").is_file())
        self.assertTrue((kdir / "narration.md").is_file())
        self.assertTrue((kdir / "series.md").is_file())
        self.assertTrue((kdir / "data-prep.md").is_file())
        self.assertTrue((kdir / "env-setup.md").is_file())
        self.assertTrue((kdir / "nav-pitfalls.md").is_file())
        self.assertTrue((kdir / "release-checklist.md").is_file())
        pyproject = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("[tool.setuptools.package-data]", pyproject)
        self.assertIn("knowledge/*.md", pyproject)


if __name__ == "__main__":
    unittest.main()
