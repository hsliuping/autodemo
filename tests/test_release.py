import contextlib
import io
import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from autodemo import cli, mcp_server
from autodemo.release import (
    build_release,
    bump_version,
    collect_commits,
    normalize_version,
    read_project_version,
    render_release_notes,
    update_changelog,
    verify_release_archive,
    write_project_version,
)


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


def _make_project(root: Path, version: str = "1.2.3") -> None:
    (root / "src" / "autodemo").mkdir(parents=True, exist_ok=True)
    (root / "src" / "autodemo" / "__init__.py").write_text(
        f'"""demo package"""\n\n__version__ = "{version}"\n',
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        '[project]\nname = "autodemo"\n'
        f'version = "{version}"\n',
        encoding="utf-8",
    )
    (root / "extension").mkdir(parents=True, exist_ok=True)
    (root / "extension" / "package.json").write_text(
        '{\n  "name": "autodemo",\n'
        f'  "version": "{version}",\n'
        '  "main": "./src/extension.js"\n}\n',
        encoding="utf-8",
    )
    (root / "README.md").write_text("# autodemo\n", encoding="utf-8")
    (root / "LICENSE").write_text("MIT\n", encoding="utf-8")
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "requirements.md").write_text("# 需求\n", encoding="utf-8")
    (root / "docs" / "implementation-plan.md").write_text("# 计划\n", encoding="utf-8")
    (root / "skills" / "autodemo").mkdir(parents=True, exist_ok=True)
    (root / "skills" / "autodemo" / "SKILL.md").write_text("# Skill\n", encoding="utf-8")
    (root / "CHANGELOG.md").write_text(
        "# 更新日志\n\n## v1.0.0 - 2026-01-01\n\n- 初始版本\n",
        encoding="utf-8",
    )


def _sample_commits() -> list[dict]:
    return [
        {
            "hash": "a" * 40,
            "short": "aaaaaaa",
            "subject": "版本发布与文档归档",
            "raw_subject": "feat(release): 版本发布与文档归档",
            "type": "feat",
            "scope": "release",
            "breaking": False,
        },
        {
            "hash": "b" * 40,
            "short": "bbbbbbb",
            "subject": "修复归档路径",
            "raw_subject": "fix(archive): 修复归档路径",
            "type": "fix",
            "scope": "archive",
            "breaking": False,
        },
        {
            "hash": "c" * 40,
            "short": "ccccccc",
            "subject": "移除旧接口",
            "raw_subject": "feat(api)!: 移除旧接口",
            "type": "feat",
            "scope": "api",
            "breaking": True,
        },
        {
            "hash": "d" * 40,
            "short": "ddddddd",
            "subject": "更新文档",
            "raw_subject": "docs: 更新文档",
            "type": "docs",
            "scope": None,
            "breaking": False,
        },
    ]


class ReleaseHelperTests(unittest.TestCase):
    def test_version_helpers_read_and_update_project_version(self) -> None:
        self.assertEqual(normalize_version("v1.2.3"), "1.2.3")
        self.assertEqual(normalize_version("01.02.003-rc.1"), "1.2.3-rc.1")
        with self.assertRaises(ValueError):
            normalize_version("1.2")
        self.assertEqual(bump_version("1.2.3", "major"), "2.0.0")
        self.assertEqual(bump_version("1.2.3", "minor"), "1.3.0")
        self.assertEqual(bump_version("1.2.3-rc.1", "patch"), "1.2.4")
        with self.assertRaises(ValueError):
            bump_version("1.2.3", "build")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_project(root, "1.2.3")
            self.assertEqual(read_project_version(root), "1.2.3")
            changed = write_project_version(root, "v2.0.0")
            self.assertEqual(
                sorted(changed),
                ["extension/package.json", "pyproject.toml", "src/autodemo/__init__.py"],
            )
            extension_manifest = json.loads(
                (root / "extension" / "package.json").read_text(encoding="utf-8")
            )
            self.assertEqual(extension_manifest["version"], "2.0.0")
            self.assertEqual(read_project_version(root), "2.0.0")
            (root / "pyproject.toml").write_text('[project]\nversion = "9.9.9"\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                read_project_version(root)

    def test_collect_commits_and_render_release_notes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_project(root)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "ci@example.test"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "CI Bot"], cwd=root, check=True)
            messages = [
                "feat(release): 初始发布",
                "fix(ci): 修复中文提交",
                "feat!: 破坏性接口调整",
            ]
            for index, message in enumerate(messages):
                target = root / "notes.txt"
                target.write_text(f"entry {index}\n", encoding="utf-8")
                subprocess.run(["git", "add", "notes.txt"], cwd=root, check=True)
                subprocess.run(["git", "commit", "-q", "-m", message], cwd=root, check=True)
            commits = collect_commits(root)
            self.assertEqual(len(commits), 3)
            by_raw = {item["raw_subject"]: item for item in commits}
            self.assertEqual(by_raw["feat(release): 初始发布"]["type"], "feat")
            self.assertEqual(by_raw["feat(release): 初始发布"]["scope"], "release")
            self.assertEqual(by_raw["fix(ci): 修复中文提交"]["type"], "fix")
            self.assertTrue(by_raw["feat!: 破坏性接口调整"]["breaking"])
            self.assertEqual(by_raw["feat!: 破坏性接口调整"]["subject"], "破坏性接口调整")

        notes = render_release_notes("v0.1.0", _sample_commits(), date="2026-12-19")
        self.assertIn("# autodemo v0.1.0 发布说明", notes)
        self.assertIn("## 破坏性变更", notes)
        self.assertIn("## 新增", notes)
        self.assertIn("## 修复", notes)
        self.assertIn("## 其他", notes)
        self.assertIn("**release**: 版本发布与文档归档 (aaaaaaa)", notes)
        self.assertIn("[docs] 更新文档 (ddddddd)", notes)
        self.assertLess(notes.index("## 破坏性变更"), notes.index("## 新增"))
        empty = render_release_notes("0.1.0", [], date="2026-12-19")
        self.assertIn("- 无提交记录", empty)

    def test_update_changelog_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "CHANGELOG.md"
            notes = render_release_notes("1.2.3", _sample_commits(), date="2026-12-19")
            self.assertTrue(update_changelog(path, "v1.2.3", notes, date="2026-12-19"))
            first = path.read_text(encoding="utf-8")
            self.assertIn("## v1.2.3 - 2026-12-19", first)
            self.assertFalse(update_changelog(path, "1.2.3", notes, date="2026-12-19"))
            self.assertEqual(path.read_text(encoding="utf-8"), first)
            self.assertEqual(path.read_text(encoding="utf-8").count("## v1.2.3"), 1)


class ReleaseBuildTests(unittest.TestCase):
    def test_build_release_archives_docs_and_verifies_checksums(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_project(root)
            result = build_release(
                "v1.2.3",
                root=root,
                out_dir=root / "dist",
                commits=_sample_commits(),
                release_date="2026-12-19",
            )
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["kind"], "autodemo-release")
            self.assertEqual(result["version"], "1.2.3")
            self.assertEqual(result["tag"], "v1.2.3")
            self.assertTrue(result["verified"])
            self.assertTrue(result["changelog_updated"])
            self.assertFalse(result["version_updated"])
            self.assertEqual(result["commits"]["total"], 4)
            self.assertEqual(result["commits"]["features"], 2)
            self.assertEqual(result["commits"]["fixes"], 1)
            self.assertEqual(result["commits"]["breaking"], 1)
            self.assertEqual(result["exit_code"], 0)

            stage = Path(result["archive_dir"])
            self.assertEqual(stage.name, "autodemo-v1.2.3")
            expected_files = {
                "README.md",
                "LICENSE",
                "docs/requirements.md",
                "docs/implementation-plan.md",
                "skills/autodemo/SKILL.md",
                "VERSION",
                "CHANGELOG.md",
                "RELEASE_NOTES.md",
                "release-manifest.json",
                "checksums.sha256",
            }
            actual_files = {item.relative_to(stage).as_posix() for item in stage.rglob("*") if item.is_file()}
            self.assertEqual(actual_files, expected_files)
            self.assertEqual((stage / "VERSION").read_text(encoding="utf-8").strip(), "1.2.3")
            self.assertIn("## v1.2.3 - 2026-12-19", (stage / "CHANGELOG.md").read_text(encoding="utf-8"))
            self.assertTrue(Path(result["release_notes"]).is_file())

            manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
            self.assertEqual(manifest["kind"], "autodemo-release")
            self.assertEqual(manifest["version"], "1.2.3")
            self.assertEqual(manifest["tag"], "v1.2.3")
            self.assertEqual(manifest["date"], "2026-12-19")
            self.assertEqual(manifest["summary"]["commits"], 4)
            manifest_paths = {item["path"] for item in manifest["files"]}
            self.assertIn("README.md", manifest_paths)
            self.assertNotIn("release-manifest.json", manifest_paths)
            self.assertNotIn("checksums.sha256", manifest_paths)

            checksums = (stage / "checksums.sha256").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(checksums), result["file_count"] - 1)
            self.assertTrue(any(line.endswith("  release-manifest.json") for line in checksums))

            archive = Path(result["archive"])
            with zipfile.ZipFile(archive) as zf:
                names = set(zf.namelist())
            self.assertIn("autodemo-v1.2.3/README.md", names)
            self.assertIn("autodemo-v1.2.3/checksums.sha256", names)
            verified = verify_release_archive(archive)
            self.assertEqual(verified["status"], "ok")
            self.assertEqual(verified["version"], "1.2.3")
            self.assertEqual(verified["checked_files"], len(checksums))
            self.assertEqual(verify_release_archive(stage)["status"], "ok")

            root_changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
            self.assertEqual(root_changelog.count("## v1.2.3"), 1)
            self.assertLess(root_changelog.index("## v1.2.3"), root_changelog.index("## v1.0.0"))

            second = build_release(
                "1.2.3",
                root=root,
                out_dir=root / "dist",
                commits=_sample_commits(),
                release_date="2026-12-19",
            )
            self.assertFalse(second["changelog_updated"])
            self.assertEqual((root / "CHANGELOG.md").read_text(encoding="utf-8"), root_changelog)

    def test_build_release_version_mismatch_and_update_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_project(root)
            with self.assertRaises(ValueError):
                build_release(
                    "2.0.0",
                    root=root,
                    out_dir=root / "dist",
                    commits=[],
                )
            result = build_release(
                "v2.0.0",
                root=root,
                out_dir=root / "dist",
                commits=[],
                update_version=True,
                release_date="2026-12-19",
            )
            self.assertTrue(result["version_updated"])
            self.assertEqual(
                sorted(result["version_files"]),
                ["extension/package.json", "pyproject.toml", "src/autodemo/__init__.py"],
            )
            self.assertEqual(read_project_version(root), "2.0.0")
            self.assertIn("无提交记录", Path(result["release_notes"]).read_text(encoding="utf-8"))
            with self.assertRaises(ValueError):
                build_release(
                    "2.0.0",
                    root=root,
                    out_dir=root / "dist",
                    docs=["docs/missing.md"],
                    commits=[],
                )

    def test_verify_release_archive_detects_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_project(root)
            result = build_release(
                "1.2.3",
                root=root,
                out_dir=root / "dist",
                commits=_sample_commits(),
                write_changelog=False,
                release_date="2026-12-19",
            )
            stage = Path(result["archive_dir"])
            (stage / "README.md").write_text("# tampered\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                verify_release_archive(stage)
            (stage / "extra.txt").write_text("extra\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                verify_release_archive(stage)
            with self.assertRaises(FileNotFoundError):
                verify_release_archive(root / "dist" / "missing.zip")

            archive = Path(result["archive"])
            with zipfile.ZipFile(archive) as zf:
                contents = {name: zf.read(name) for name in zf.namelist()}
            contents["autodemo-v1.2.3/README.md"] = b"# tampered\n"
            tampered = root / "dist" / "tampered.zip"
            with zipfile.ZipFile(tampered, "w", zipfile.ZIP_DEFLATED) as zf:
                for name, data in contents.items():
                    zf.writestr(name, data)
            with self.assertRaises(ValueError):
                verify_release_archive(tampered)


class ReleaseCliTests(unittest.TestCase):
    def test_release_cli_validation_and_argument_wiring(self) -> None:
        code, payload, _raw, _err = _run_cli(["release", "--version", "bad", "--json"])
        self.assertEqual(code, 2)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["error"]["type"], "ValueError")

        mocked = {
            "status": "ok",
            "version": "1.0.0",
            "tag": "v1.0.0",
            "release_notes": "out/RELEASE_NOTES.md",
            "archive": "out/autodemo-v1.0.0-docs.zip",
            "exit_code": 0,
        }
        with mock.patch.object(cli, "_build_release", return_value=mocked) as runner:
            code, payload, _raw, _err = _run_cli(
                [
                    "release",
                    "--version",
                    "v1.0.0",
                    "--root",
                    "repo",
                    "--out-dir",
                    "out",
                    "--docs",
                    "README.md",
                    "docs/*.md",
                    "--since",
                    "v0.9.0",
                    "--changelog",
                    "CH.md",
                    "--notes",
                    "out/RELEASE_NOTES.md",
                    "--update-version",
                    "--no-write-changelog",
                    "--json",
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(payload, mocked)
        runner.assert_called_once()
        positional, kwargs = runner.call_args
        self.assertEqual(positional, ("v1.0.0",))
        self.assertEqual(kwargs["root"], "repo")
        self.assertEqual(kwargs["out_dir"], "out")
        self.assertEqual(kwargs["docs"], ["README.md", "docs/*.md"])
        self.assertEqual(kwargs["since"], "v0.9.0")
        self.assertEqual(kwargs["changelog"], "CH.md")
        self.assertEqual(kwargs["notes"], "out/RELEASE_NOTES.md")
        self.assertTrue(kwargs["update_version"])
        self.assertFalse(kwargs["write_changelog"])

    def test_prepare_release_mcp_tool_builds_argv(self) -> None:
        with mock.patch.object(mcp_server, "_run_cli", return_value={"status": "ok", "exit_code": 0}) as runner:
            result = mcp_server.prepare_release_tool(
                version="1.0.0",
                out_dir="dist",
                root="repo",
                docs=["README.md", "docs/*.md"],
                since="v0.9.0",
                changelog="CH.md",
                notes="dist/RELEASE_NOTES.md",
                update_version=True,
                write_changelog=False,
            )
        self.assertEqual(result["exit_code"], 0)
        argv = runner.call_args.args[0]
        self.assertEqual(argv[0], "release")
        self.assertEqual(argv[argv.index("--version") + 1], "1.0.0")
        self.assertEqual(argv[argv.index("--out-dir") + 1], "dist")
        self.assertEqual(argv[argv.index("--root") + 1], "repo")
        docs_index = argv.index("--docs")
        self.assertEqual(argv[docs_index + 1 : docs_index + 3], ["README.md", "docs/*.md"])
        self.assertEqual(argv[argv.index("--since") + 1], "v0.9.0")
        self.assertEqual(argv[argv.index("--changelog") + 1], "CH.md")
        self.assertEqual(argv[argv.index("--notes") + 1], "dist/RELEASE_NOTES.md")
        self.assertIn("--update-version", argv)
        self.assertIn("--no-write-changelog", argv)
