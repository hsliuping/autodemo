"""审片台（studio）测试：索引汇总、单集详情、媒体白名单与 CLI 入口。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

import yaml

from autodemo import studio
from autodemo.cli import main


def _write_demo(root: Path, name: str, shots: list[dict]) -> None:
    demo_path = root / f"{name}.yaml"
    demo_path.write_text(
        yaml.safe_dump({"demo": {"name": name, "base_url": "http://demo.test"}, "shots": shots}),
        encoding="utf-8",
    )


def _write_report(
    root: Path, name: str, shots: list[dict], status: str = "ok", mtime: float | None = None, subdir: str = ""
) -> Path:
    report_dir = root / "build_demo" / name / subdir
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / "report.json"
    report_path.write_text(
        json.dumps(
            {
                "status": status,
                "demo": name,
                "platform": "web",
                "base_url": "http://demo.test",
                "output": str(report_dir / "dist" / f"{name}.mp4"),
                "srt": str(report_dir / "dist" / f"{name}.srt"),
                "media": {"duration": 30.0, "has_video": True, "has_audio": True},
                "shots": shots,
                "findings": [{"code": "BLANK_PAGE", "severity": "error", "shot_id": shots[0]["id"], "message": "空白"}],
            }
        ),
        encoding="utf-8",
    )
    (report_dir / "dist").mkdir(exist_ok=True)
    (report_dir / "dist" / f"{name}.mp4").write_bytes(b"\x00" * 64)
    if mtime is not None:
        os.utime(report_path, (mtime, mtime))
    return report_path


class StudioCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_catalog_ok_failed_and_unbuilt(self) -> None:
        _write_demo(self.root, "ep-01", [{"id": "open", "narration": "开场", "steps": [{"goto": "/"}]}])
        _write_report(self.root, "ep-01", [{"index": 1, "id": "open", "video": "x.webm", "status": "ok"}])
        _write_report(
            self.root,
            "ep-02",
            [{"index": 1, "id": "open", "video": "x.webm", "status": "ok"}],
            status="failed",
        )
        catalog = studio.build_catalog(self.root)
        by_id = {item["id"]: item for item in catalog["episodes"]}
        self.assertEqual(by_id["ep-01"]["status"], "ok")
        self.assertEqual(by_id["ep-01"]["findings"]["error"], 1)
        self.assertEqual(by_id["ep-01"]["has_video"], True)
        self.assertEqual(by_id["ep-02"]["status"], "failed")
        # 未构建：只有 YAML，没有 report.json
        _write_demo(self.root, "ep-03", [{"id": "open", "narration": "纯脚本", "steps": [{"goto": "/"}]}])
        catalog = studio.build_catalog(self.root)
        by_id = {item["id"]: item for item in catalog["episodes"]}
        self.assertEqual(by_id["ep-03"]["status"], "unbuilt")
        self.assertEqual(by_id["ep-03"]["shot_count"], 1)
        self.assertIsNone(by_id["ep-03"]["report_path"])
        self.assertEqual(len(catalog["series"]), 1)
        self.assertEqual(catalog["series"][0]["id"], "ep")
        self.assertEqual(catalog["series"][0]["episode_count"], 3)

    def test_series_grouping_by_prefix_and_explicit(self) -> None:
        shots = [{"id": "open", "narration": "开场", "steps": [{"goto": "/"}]}]
        _write_demo(self.root, "v4-trial-01-first", shots)
        _write_demo(self.root, "v4-trial-02-second", shots)
        (self.root / "value-investing-01.yaml").write_text(
            yaml.safe_dump({"demo": {"name": "value-investing-01", "series": "价值投资"}, "shots": shots}),
            encoding="utf-8",
        )
        _write_demo(self.root, "loose-demo", shots)
        catalog = studio.build_catalog(self.root)
        series = {item["id"]: item for item in catalog["series"]}
        self.assertEqual(set(series), {"v4-trial", "价值投资", "未分组"})
        self.assertEqual(series["v4-trial"]["episode_count"], 2)
        # 「未分组」始终排在最后
        self.assertEqual(catalog["series"][-1]["id"], "未分组")
        by_id = {item["id"]: item for item in catalog["episodes"]}
        self.assertEqual(by_id["v4-trial-02-second"]["series"], "v4-trial")
        self.assertEqual(by_id["value-investing-01"]["series"], "价值投资")
        self.assertEqual(by_id["loose-demo"]["series"], "未分组")

    def test_latest_report_wins(self) -> None:
        _write_demo(self.root, "ep-01", [{"id": "open", "narration": "开场", "steps": []}])
        old = _write_report(self.root, "ep-01", [{"index": 1, "id": "open", "status": "ok"}], mtime=1000.0)
        new = _write_report(
            self.root, "ep-01", [{"index": 1, "id": "open", "status": "failed"}], mtime=2000.0, subdir="rerun"
        )
        catalog = studio.build_catalog(self.root)
        by_id = {item["id"]: item for item in catalog["episodes"]}
        self.assertEqual(by_id["ep-01"]["report_path"], str(new.resolve()))
        self.assertNotIn(str(old.resolve()), [by_id["ep-01"]["report_path"]])

    def test_episode_detail_merges_yaml_and_report(self) -> None:
        _write_demo(
            self.root,
            "ep-01",
            [
                {"id": "open", "narration": "开场旁白", "steps": [{"goto": "/"}, {"click": "#go"}]},
            ],
        )
        report_dir = self.root / "build_demo" / "ep-01"
        report_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "status": "ok",
            "demo": "ep-01",
            "shots": [{"index": 1, "id": "open", "audio_duration": 5.5, "target_duration": 6.5, "video_duration": 9.0, "cut_seconds": 2.5, "video": "x.webm"}],
            "findings": [{"code": "FREEZE_FRAME", "severity": "info", "shot_id": "open", "message": "冻结"}],
            "evidence": str(report_dir / "evidence"),
        }
        report_path = report_dir / "report.json"
        report_path.write_text(json.dumps(report), encoding="utf-8")
        (report_dir / "evidence" / "open").mkdir(parents=True)
        (report_dir / "evidence" / "open" / "console.log").write_text("console error", encoding="utf-8")
        catalog = studio.build_catalog(self.root)
        detail = studio.episode_detail(catalog, "ep-01")
        shot = detail["shots"][0]
        self.assertEqual(shot["narration"], "开场旁白")
        self.assertEqual(len(shot["actions"]), 2)
        self.assertEqual(shot["audio_duration"], 5.5)
        self.assertEqual(shot["cut_seconds"], 2.5)
        self.assertEqual(detail["findings_total"], 1)
        self.assertEqual(detail["evidence"][0]["label"], "open/console.log")
        with self.assertRaises(ValueError):
            studio.episode_detail(catalog, "no-such-episode")


class StudioMediaTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        secret = self.root.parent / "autodemo-secret-dir"
        secret.mkdir(exist_ok=True)
        self.secret_file = secret / "secret.txt"
        self.secret_file.write_text("secret", encoding="utf-8")
        handler = studio._make_handler({self.root.resolve()})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.studio_root = self.root
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_media_allowlist_and_range(self) -> None:
        inside = self.root / "clip.mp4"
        inside.write_bytes(b"0123456789abcdef")
        url = f"http://127.0.0.1:{self.port}/media?path={quote(str(inside))}"
        req = urllib.request.Request(url, headers={"Range": "bytes=2-5"})
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual(resp.headers["Content-Range"], "bytes 2-5/16")
            self.assertEqual(resp.read(), b"2345")
        outside = f"http://127.0.0.1:{self.port}/media?path={quote(str(self.secret_file))}"
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(outside)
        self.assertEqual(ctx.exception.code, 403)
        missing = f"http://127.0.0.1:{self.port}/media?path={quote(str(self.root / 'nope.mp4'))}"
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(missing)
        self.assertEqual(ctx.exception.code, 403)

    def test_catalog_api(self) -> None:
        _write_demo(self.root, "ep-01", [{"id": "open", "narration": "开场", "steps": [{"goto": "/"}]}])
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/catalog") as resp:
            catalog = json.loads(resp.read())
        self.assertEqual(catalog["status"], "ok")
        self.assertEqual(catalog["episodes"][0]["id"], "ep-01")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/episode?id=nope")
        self.assertEqual(ctx.exception.code, 404)


class StudioCliTests(unittest.TestCase):
    def test_studio_json_outputs_catalog_without_serving(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_demo(root, "ep-01", [{"id": "open", "narration": "开场", "steps": [{"goto": "/"}]}])
            _write_report(root, "ep-01", [{"index": 1, "id": "open", "status": "ok"}])
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["studio", "--root", str(root), "--json"])
            payload = json.loads(buffer.getvalue())
            self.assertEqual(code, 0)
            self.assertEqual(payload["status"], "ok")
            self.assertEqual(payload["episodes"][0]["id"], "ep-01")


if __name__ == "__main__":
    import unittest

    unittest.main()
