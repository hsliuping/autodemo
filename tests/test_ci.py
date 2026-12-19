from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import yaml

from autodemo import cli, mcp_server
from autodemo.ci import _render_summary, run_ci

ROOT = Path(__file__).resolve().parents[1]


def _run_cli(argv: list[str]) -> tuple[int, dict | None, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    raw = out.getvalue().strip()
    payload = None
    if raw:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = None
    return code, payload, raw, err.getvalue()


class RepoCiTests(unittest.TestCase):
    def test_ci_workflow_matrix_and_script_hook(self) -> None:
        workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
        triggers = workflow.get("on", workflow.get(True))
        self.assertIsInstance(triggers, dict)
        self.assertIn("push", triggers)
        self.assertIn("pull_request", triggers)
        test_job = workflow["jobs"]["test"]
        matrix = test_job["strategy"]["matrix"]
        self.assertEqual(matrix["os"], ["ubuntu-latest", "windows-latest"])
        self.assertEqual(matrix["python-version"], ["3.10", "3.11", "3.12"])
        steps = test_job["steps"]
        commands = [step.get("run", "") for step in steps]
        self.assertTrue(any("scripts/ci.py" in command for command in commands))
        self.assertTrue(any("pip install -e" in command for command in commands))
        upload = [step for step in steps if "actions/upload-artifact" in step.get("uses", "")]
        self.assertEqual(len(upload), 1)
        self.assertEqual(upload[0]["with"]["path"], "ci-report.json")
        self.assertEqual(upload[0].get("if"), "always()")

    def test_release_workflow_builds_wheel_and_releases_on_tag(self) -> None:
        workflow = yaml.safe_load(
            (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        )
        triggers = workflow.get("on", workflow.get(True))
        self.assertEqual(triggers["push"]["tags"], ["v*"])
        self.assertIn("workflow_dispatch", triggers)
        job = workflow["jobs"]["release"]
        steps = job["steps"]
        commands = [step.get("run", "") for step in steps]
        self.assertTrue(any("scripts/ci.py" in command for command in commands))
        self.assertTrue(any("pip wheel" in command for command in commands))
        self.assertTrue(
            any(
                "autodemo.cli release" in command
                and "--no-write-changelog" in command
                and "--version" in command
                for command in commands
            )
        )
        artifact_steps = [step for step in steps if "actions/upload-artifact" in step.get("uses", "")]
        self.assertEqual(len(artifact_steps), 1)
        self.assertIn("dist/autodemo-v*-docs.zip", artifact_steps[0]["with"]["path"])
        self.assertIn("dist/RELEASE_NOTES.md", artifact_steps[0]["with"]["path"])
        release_steps = [step for step in steps if "softprops/action-gh-release" in step.get("uses", "")]
        self.assertEqual(len(release_steps), 1)
        self.assertIn("dist/*.whl", release_steps[0]["with"]["files"])
        self.assertIn("dist/autodemo-v*-docs.zip", release_steps[0]["with"]["files"])
        self.assertIn("dist/RELEASE_NOTES.md", release_steps[0]["with"]["files"])
        self.assertIn("ci-report.json", release_steps[0]["with"]["files"])
        self.assertEqual(release_steps[0]["with"]["body_path"], "dist/RELEASE_NOTES.md")
        self.assertEqual(release_steps[0].get("if"), "github.event_name == 'push'")
        self.assertEqual(workflow["permissions"]["contents"], "write")

    def test_repo_ci_script_builds_report(self) -> None:
        spec = importlib.util.spec_from_file_location("autodemo_repo_ci", ROOT / "scripts" / "ci.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        ok_steps = [
            {"name": "python", "status": "ok", "duration_seconds": 0.2},
            {"name": "node", "status": "ok", "duration_seconds": 0.1},
        ]
        report = module.build_report(ok_steps, started_at="2026-01-01T00:00:00+08:00")
        self.assertEqual(report["kind"], "autodemo-repo-ci")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["duration_seconds"], 0.3)
        failed = module.build_report(
            [{"name": "python", "status": "failed", "duration_seconds": 1.0}]
        )
        self.assertEqual(failed["status"], "failed")
        self.assertIn("collect_steps", dir(module))


class CiPipelineTests(unittest.TestCase):
    def _make_fixture(self, root: Path) -> dict:
        ok_dir = root / "demos"
        ok_dir.mkdir(parents=True, exist_ok=True)
        ok_yaml = ok_dir / "demo-ok.yaml"
        ok_yaml.write_text(
            "demo:\n  name: demo-ok\n  platform: web\n  base_url: https://ok.example.test\n"
            "shots:\n  - id: intro\n    narration: 开场。\n    steps:\n      - wait: 0.1\n",
            encoding="utf-8",
        )
        bad_yaml = ok_dir / "demo-bad.yaml"
        bad_yaml.write_text(
            "demo:\n  name: demo-bad\n  platform: web\n  base_url: https://bad.example.test\n"
            "shots:\n  - id: intro\n    narration: 无法访问。\n    steps:\n      - wait: 0.1\n",
            encoding="utf-8",
        )
        dist = root / "dist"
        video = dist / "demo-ok.mp4"
        video.parent.mkdir(parents=True, exist_ok=True)
        video.write_bytes(b"fake-video")
        srt = video.with_suffix(".srt")
        srt.write_text("1\n00:00:00,000 --> 00:00:02,000\n开场\n", encoding="utf-8")
        work = root / "ci_work" / "demo-ok"
        work.mkdir(parents=True, exist_ok=True)
        artifacts = dist / "demo-ok-artifacts"
        key = artifacts / "keyframes" / "01-intro.png"
        key.parent.mkdir(parents=True, exist_ok=True)
        key.write_bytes(b"key")
        cover = artifacts / "cover.png"
        cover.write_bytes(b"cover")
        manifest_path = artifacts / "manifest.json"
        manifest_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "kind": "autodemo-artifacts",
                    "demo": "demo-ok",
                    "title": "CI 演示 <Demo>",
                    "subtitle": "自动化回归",
                    "video": {"duration": 4.0, "fps": 25, "width": 1280, "height": 720},
                    "chapters": [
                        {
                            "index": 1,
                            "id": "intro",
                            "title": "开场",
                            "narration": "开场。",
                            "start": 0.0,
                            "end": 4.0,
                            "duration": 4.0,
                            "keyframe": str(key),
                            "card": None,
                        }
                    ],
                    "artifacts": {"cover": str(cover)},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        findings = [
            {
                "code": "CONTRAST",
                "severity": "warning",
                "message": "对比度偏低",
                "shot_id": "intro",
            }
        ]
        ok_report = work / "report.json"
        ok_report.write_text(
            json.dumps(
                {
                    "status": "ok",
                    "demo": "demo-ok",
                    "platform": "web",
                    "output": str(video),
                    "srt": str(srt),
                    "burned": None,
                    "manifest": str(manifest_path),
                    "media": {"duration": 4.0},
                    "shots": [{"index": 1, "id": "intro", "status": "recorded"}],
                    "findings": findings,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        bad_work = root / "ci_work" / "demo-bad"
        evidence_dir = bad_work / "evidence"
        evidence_dir.mkdir(parents=True, exist_ok=True)
        (evidence_dir / "error.log").write_text("net::ERR_CONNECTION_REFUSED\n", encoding="utf-8")
        (evidence_dir / "screenshot.png").write_bytes(b"png")
        bad_report = bad_work / "report.json"
        bad_report.write_text(
            json.dumps(
                {
                    "status": "failed",
                    "demo": "demo-bad",
                    "platform": "web",
                    "output": None,
                    "evidence": str(evidence_dir),
                    "shots": [],
                    "findings": [],
                    "error": {
                        "code": "NETWORK",
                        "message": "页面无法访问",
                        "type": "RuntimeError",
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (bad_work / "failure-context.json").write_text(
            json.dumps(
                {
                    "demo": "demo-bad",
                    "error": {"code": "NETWORK", "message": "页面无法访问"},
                    "suggested_actions": ["检查 base_url 是否可访问", "补充等待条件"],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return {
            "ok_yaml": ok_yaml,
            "bad_yaml": bad_yaml,
            "ok_report": ok_report,
            "bad_report": bad_report,
            "video": video,
            "artifacts": artifacts,
            "evidence": evidence_dir,
        }

    def _aggregate(self, fixture: dict) -> dict:
        return {
            "status": "partial",
            "demo": "build-all",
            "total": 2,
            "items": [
                {
                    "demo": "demo-ok",
                    "yaml": str(fixture["ok_yaml"]),
                    "status": "ok",
                    "exit_code": 0,
                    "report": str(fixture["ok_report"]),
                    "output": str(fixture["video"]),
                    "duration": 4.0,
                    "shot_count": 1,
                    "reused_shots": 0,
                    "findings_count": 1,
                    "error": None,
                },
                {
                    "demo": "demo-bad",
                    "yaml": str(fixture["bad_yaml"]),
                    "status": "failed",
                    "exit_code": 1,
                    "report": str(fixture["bad_report"]),
                    "output": None,
                    "duration": 0.0,
                    "shot_count": 0,
                    "reused_shots": 0,
                    "findings_count": 0,
                    "error": {"code": "NETWORK", "message": "页面无法访问"},
                },
            ],
            "summary": {"total": 2, "processed": 2, "ok": 1, "failed": 1, "skipped": 0},
        }

    def test_ci_packages_ok_demo_and_collects_failure_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = self._make_fixture(root)
            builder = mock.Mock(side_effect=lambda args: self._aggregate(fixture))
            shared = root / "shared"
            result = run_ci(
                [str(fixture["ok_yaml"]), str(fixture["bad_yaml"])],
                work_root=str(root / "ci_work"),
                out_dir=str(root / "dist"),
                version="1.2.0-ci",
                fail_on_findings=False,
                distribution_dir=str(shared),
                base_url="https://cdn.example.test/ci",
                build_runner=builder,
            )
            builder.assert_called_once()
            build_args = builder.call_args.args[0]
            self.assertTrue(build_args.continue_on_error)
            self.assertTrue(build_args.artifacts)
            self.assertTrue(build_args.burn)

            self.assertEqual(result["kind"], "autodemo-ci")
            self.assertEqual(result["schema_version"], 1)
            self.assertEqual(result["version"], "1.2.0-ci")
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["exit_code"], 1)
            self.assertEqual(result["summary"]["total"], 2)
            self.assertEqual(result["summary"]["ok"], 1)
            self.assertEqual(result["summary"]["failed"], 1)
            self.assertEqual(result["summary"]["packages"], 1)
            self.assertEqual(result["summary"]["findings"], 1)
            self.assertEqual(result["summary"]["pending_review"], 1)
            self.assertTrue(result["summary"]["distribution"])
            self.assertTrue(result["summary"]["evidence"])

            archive = Path(result["packages"][0]["archive"])
            self.assertEqual(archive.name, "demo-ok-1.2.0-ci.zip")
            self.assertTrue(archive.is_file())
            self.assertEqual(result["packages"][0]["sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())
            self.assertTrue(Path(result["items"][0]["package"]["manifest"]).is_file())

            self.assertEqual(result["pending_review"][0]["demo"], "demo-ok")
            self.assertEqual(result["pending_review"][0]["code"], "CONTRAST")
            checklist = result["failure_checklist"]
            self.assertEqual(checklist["failed_demos"][0]["demo"], "demo-bad")
            self.assertEqual(checklist["failed_demos"][0]["error"], "页面无法访问")
            self.assertEqual(checklist["findings"], result["pending_review"])
            self.assertIn("检查 base_url 是否可访问", checklist["suggested_actions"])

            evidence = Path(result["evidence_archive"])
            self.assertTrue(evidence.is_file())
            self.assertEqual(result["evidence_sha256"], hashlib.sha256(evidence.read_bytes()).hexdigest())
            self.assertEqual(result["evidence_size"], evidence.stat().st_size)
            with zipfile.ZipFile(evidence) as zf:
                names = set(zf.namelist())
                self.assertEqual(
                    names,
                    {
                        "demo-bad/report.json",
                        "demo-bad/failure-context.json",
                        "demo-bad/evidence/error.log",
                        "demo-bad/evidence/screenshot.png",
                    },
                )

            report_path = Path(result["report"])
            summary_path = Path(result["summary_markdown"])
            self.assertEqual(report_path, (root / "ci_work" / "ci-report.json").resolve())
            self.assertTrue(report_path.is_file())
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "partial")
            self.assertEqual(saved["evidence_sha256"], result["evidence_sha256"])
            summary = summary_path.read_text(encoding="utf-8")
            self.assertIn("autodemo CI 报告", summary)
            self.assertIn("demo-ok", summary)
            self.assertIn("demo-bad", summary)
            self.assertIn("页面无法访问", summary)
            self.assertIn("检查 base_url 是否可访问", summary)
            self.assertIn("demo-ok-1.2.0-ci.zip", summary)
            self.assertIn("CI 演示 &lt;Demo&gt;", (root / "dist" / "packages" / "demo-ok-1.2.0-ci" / "index.html").read_text(encoding="utf-8"))

            distribution = result["distribution"]
            self.assertEqual(distribution["base_url"], "https://cdn.example.test/ci")
            self.assertEqual(distribution["packages"][0]["name"], "demo-ok")
            catalog = json.loads((shared / "distribution.json").read_text(encoding="utf-8"))
            self.assertEqual(catalog["latest"]["demo-ok"]["version"], "1.2.0-ci")
            self.assertTrue((shared / "distribution.html").is_file())

    def test_fail_on_findings_turns_warning_into_failure_and_renders_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = self._make_fixture(root)
            aggregate = self._aggregate(fixture)
            aggregate["status"] = "ok"
            aggregate["items"] = aggregate["items"][:1]
            result = run_ci(
                [str(fixture["ok_yaml"])],
                work_root=str(root / "ci-work-2"),
                out_dir=str(root / "dist-2"),
                version="2.0.0",
                fail_on_findings=True,
                build_runner=lambda args: aggregate,
            )
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["exit_code"], 1)
            self.assertTrue(result["summary"]["fail_on_findings"])
            self.assertFalse(result["summary"]["evidence"])
            self.assertIsNone(result["evidence_archive"])
            self.assertEqual(result["summary"]["packages"], 1)
            summary = Path(result["summary_markdown"]).read_text(encoding="utf-8")
            self.assertIn("## 待修复清单", summary)
            self.assertIn("[warning] CONTRAST：对比度偏低", summary)
            self.assertIn("pending_review", result)
            self.assertEqual(len(result["failure_checklist"]["findings"]), 1)

    def test_ci_cli_and_mcp_wiring_and_validation_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code, payload, raw, err = _run_cli(
                ["ci", str(root / "missing-demo.yaml"), "--work-root", str(root / "w"), "--json"]
            )
            self.assertEqual(code, 2, raw + err)
            self.assertEqual(payload["error"]["code"], "VALIDATION")
            self.assertIn("未找到 demo YAML", err)

            fake = {
                "status": "ok",
                "summary": {"total": 1, "ok": 1, "failed": 0, "packages": 1},
                "report": str(root / "ci-report.json"),
                "summary_markdown": str(root / "ci-summary.md"),
                "evidence_archive": None,
                "distribution": {"dist_dir": str(root / "shared"), "html": str(root / "shared" / "distribution.html")},
                "exit_code": 0,
            }
            with mock.patch.object(cli, "run_ci", return_value=fake) as runner:
                code, payload, raw, err = _run_cli(
                    [
                        "ci",
                        "demos/*.yaml",
                        "--work-root",
                        str(root / "w"),
                        "--out-dir",
                        str(root / "out"),
                        "--version",
                        "9.9.9",
                        "--no-burn",
                        "--no-artifacts",
                        "--fail-on-findings",
                        "--dist-dir",
                        str(root / "shared"),
                        "--base-url",
                        "https://cdn.example.test",
                        "--json",
                    ]
                )
            self.assertEqual(code, 0, raw + err)
            self.assertEqual(payload["status"], "ok")
            runner.assert_called_once()
            self.assertEqual(runner.call_args.args[0], ["demos/*.yaml"])
            kwargs = runner.call_args.kwargs
            self.assertEqual(kwargs["version"], "9.9.9")
            self.assertFalse(kwargs["burn"])
            self.assertFalse(kwargs["artifacts"])
            self.assertTrue(kwargs["fail_on_findings"])
            self.assertEqual(kwargs["distribution_dir"], str(root / "shared"))
            self.assertEqual(kwargs["base_url"], "https://cdn.example.test")

            mcp_fake = dict(fake)
            mcp_fake["exit_code"] = 0
            with mock.patch.object(mcp_server, "_run_cli", return_value=mcp_fake) as run_cli_mock:
                mcp_result = mcp_server.run_ci_tool(
                    ["demos/a.yaml"],
                    work_root="w",
                    out_dir="out",
                    version="1.0.0",
                    burn=False,
                    artifacts=False,
                    fail_on_findings=True,
                    dist_dir="shared",
                    base_url="https://cdn.example.test",
                )
            self.assertEqual(mcp_result["status"], "ok")
            argv = run_cli_mock.call_args.args[0]
            self.assertEqual(argv[0], "ci")
            self.assertIn("--no-burn", argv)
            self.assertIn("--no-artifacts", argv)
            self.assertIn("--fail-on-findings", argv)
            self.assertIn("--dist-dir", argv)

    def test_render_summary_escapes_markdown_html(self) -> None:
        report = {
            "status": "failed",
            "summary": {
                "total": 1,
                "ok": 0,
                "failed": 1,
                "packages": 0,
                "findings": 0,
            },
            "pending_review": [],
            "report": "ci-report.json",
            "summary_markdown": "ci-summary.md",
            "evidence_archive": None,
            "items": [
                {
                    "demo": "<script>alert(1)</script>",
                    "status": "failed",
                    "duration": 0,
                    "findings_count": 0,
                    "package": None,
                }
            ],
            "failure_checklist": {
                "failed_demos": [{"demo": "<demo>", "error": "a & b"}],
                "findings": [],
                "suggested_actions": [],
            },
        }
        text = _render_summary(report)
        self.assertNotIn("<script>", text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", text)
        self.assertIn("a &amp; b", text)


if __name__ == "__main__":
    unittest.main()
