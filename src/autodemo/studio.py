"""本地审片台：汇总分散在各目录的构建产物（报告/镜头/证据），提供只读 Web 界面。

设计约束：
- 只读：界面只展示报告与产物，不允许通过界面修改 YAML 或触发构建；
  需要重跑时由界面给出可复制的命令，由人/Agent 执行。
- 单源：所有数据来自磁盘上的 report.json 与 demo.yaml，界面不落库。
- 安全：媒体文件只允许访问扫描根目录与报告引用目录内的文件。
"""

from __future__ import annotations

import json
import mimetypes
import re
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yaml

DEFAULT_STUDIO_PORT = 8899
# 扫描时跳过的目录（构建产物目录除外：build_demo/work 里的报告也要收进来）
_IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "out",
    "dist",
    ".trae-html-share-packages",
    ".idea",
    ".ruff_cache",
    ".mypy_cache",
    "build",
}

_VIDEO_EXT = {".mp4", ".webm", ".mov", ".mkv"}
_AUDIO_EXT = {".mp3", ".wav", ".m4a"}
_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".svg"}

# 系列归属推断：优先 demo.series 显式字段，其次文件名前缀 <系列>-<两位序号>-<主题>
_SERIES_RE = re.compile(r"^(.+?)[-_](\d{2}[a-z]?)(?:[-_].+)?$")
UNGROUPED_SERIES = "未分组"


def _series_of(name: str, demo: dict | None = None) -> str:
    """推断单集所属系列名；无法推断时归入「未分组」。"""
    if isinstance(demo, dict):
        explicit = demo.get("series")
        if isinstance(explicit, str) and explicit.strip():
            return explicit.strip()
    match = _SERIES_RE.match(name)
    if match:
        return match.group(1)
    return UNGROUPED_SERIES


def _series_sort_key(name: str):
    """系列排序：自然序，「未分组」始终排最后。"""
    parts = [(1, part) if isinstance(part, str) else (0, part) for part in _natural_key(name)]
    return (name == UNGROUPED_SERIES, parts)


def _natural_key(name: str):
    """自然排序键：03 < 06a < 06b < 10，而非字典序的 03 < 06a < 10 < 6b。"""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _is_report(data: dict | None) -> bool:
    return bool(data) and isinstance(data.get("demo"), str) and isinstance(data.get("shots"), list)


def _scan_files(root: Path, pattern: str, max_depth: int = 6) -> list[Path]:
    """递归收集文件，跳过忽略目录与过深层级。"""
    found: list[Path] = []
    base_depth = len(root.parts)

    def walk(directory: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = sorted(directory.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.is_dir():
                if entry.name in _IGNORED_DIRS:
                    continue
                walk(entry, depth + 1)
            elif entry.is_file() and entry.match(pattern):
                found.append(entry)

    walk(root, 0)
    return found


def _parse_yaml(path: Path) -> dict | None:
    """解析 demo.yaml；只需要镜头清单与 demo 元信息，容忍占位符未解析的情况。"""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    demo = data.get("demo")
    shots = data.get("shots")
    if not isinstance(demo, dict) or not isinstance(shots, list) or not shots:
        return None
    return {"demo": demo, "shots": shots}


def _yaml_shots(data: dict) -> list[dict]:
    """把 YAML 镜头整理成界面需要的字段（旁白 + 动作文本）。"""
    shots: list[dict] = []
    for index, raw in enumerate(data["shots"], start=1):
        if not isinstance(raw, dict):
            continue
        actions = raw.get("steps") or []
        action_texts = []
        for step in actions:
            if isinstance(step, dict):
                action_texts.append(" · ".join(f"{key}: {value}" for key, value in step.items()))
        shots.append(
            {
                "index": index,
                "id": str(raw.get("id") or f"shot-{index}"),
                "narration": str(raw.get("narration") or ""),
                "actions": action_texts,
                "continuation": bool(raw.get("continuation")),
                "fresh_context": bool(raw.get("fresh_context")),
            }
        )
    return shots


def _latest_reports(reports: list[tuple[Path, dict]]) -> dict[str, tuple[Path, dict]]:
    """同一 demo 取最新一份报告（按文件修改时间）。"""
    latest: dict[str, tuple[Path, dict]] = {}
    for path, data in reports:
        name = data.get("demo") or path.stem
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        current = latest.get(name)
        if current is None or mtime >= current[0].stat().st_mtime:
            latest[name] = (path, data)
    return latest


def build_catalog(root: Path | str) -> dict:
    """扫描根目录，汇总出系列级总览：哪些集已构建、状态/时长/发现数。"""
    root = Path(root).resolve()
    yaml_files = _scan_files(root, "*.y*ml")
    report_files = _scan_files(root, "report.json")

    yamls: dict[str, dict] = {}
    for path in yaml_files:
        data = _parse_yaml(path)
        if not data:
            continue
        name = str(data["demo"].get("name") or path.stem)
        yamls[name] = {"path": path, "data": data}

    reports: list[tuple[Path, dict]] = []
    for path in report_files:
        data = _read_json(path)
        if _is_report(data):
            reports.append((path, data))
    latest = _latest_reports(reports)

    episodes = []
    for name in sorted(set(yamls) | set(latest), key=_natural_key):
        yaml_info = yamls.get(name)
        report = latest.get(name, (None, None))[1]
        shots = _yaml_shots(yaml_info["data"]) if yaml_info else []
        if report is not None:
            report_shots = report.get("shots") or []
            shot_count = len(report_shots) or len(shots)
            status = "failed" if report.get("status") == "failed" else "ok"
            media = report.get("media") or {}
            built_at = _mtime_iso(latest[name][0])
            findings = report.get("findings") or []
        else:
            shot_count = len(shots)
            status = "unbuilt"
            media = {}
            built_at = None
            findings = []
        severity_counts = {"error": 0, "warning": 0, "info": 0}
        for finding in findings:
            severity = str(finding.get("severity") or "info")
            severity_counts[severity] = severity_counts.get(severity, 0) + 1
        output = report.get("output") if report else None
        report = report or {}
        yaml_demo = (yaml_info["data"]["demo"] if yaml_info else {}) or {}
        episodes.append(
            {
                "id": name,
                "series": _series_of(name, yaml_demo),
                "status": status,
                "yaml_path": str(yaml_info["path"]) if yaml_info else None,
                "report_path": str(latest[name][0]) if name in latest else None,
                "yaml_name": yaml_info["path"].name if yaml_info else None,
                "built_at": built_at,
                "duration": round(float(media.get("duration") or 0), 2),
                "has_video": bool(output) and Path(str(output)).is_file(),
                "shot_count": shot_count,
                "findings": severity_counts,
                "findings_total": len(findings),
                "base_url": (report.get("base_url") or yaml_demo.get("base_url") or ""),
                "platform": (report.get("platform") or yaml_demo.get("platform") or ""),
            }
        )
    return {"root": str(root), "episodes": episodes, "series": _group_series(episodes)}


def _group_series(episodes: list[dict]) -> list[dict]:
    """按系列名归并：每个系列显示集数、状态分布与总时长，便于先看系列再进单集。"""
    groups: dict[str, list[dict]] = {}
    for episode in episodes:
        groups.setdefault(str(episode.get("series") or UNGROUPED_SERIES), []).append(episode)

    series = []
    for name in sorted(groups, key=_series_sort_key):
        members = groups[name]
        series.append(
            {
                "id": name,
                "title": name,
                "episode_count": len(members),
                "ok": sum(1 for item in members if item["status"] == "ok"),
                "failed": sum(1 for item in members if item["status"] == "failed"),
                "unbuilt": sum(1 for item in members if item["status"] == "unbuilt"),
                "findings_total": sum(int(item.get("findings_total") or 0) for item in members),
                "duration": round(sum(float(item.get("duration") or 0) for item in members), 2),
                "updated_at": max((item.get("built_at") or "") for item in members),
            }
        )
    return series


def _mtime_iso(path: Path) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
    except OSError:
        return ""


def _allowlisted_dirs(catalog: dict) -> set[Path]:
    """媒体可访问目录白名单：扫描根 + YAML 目录 + 报告引用的产物目录。"""
    dirs = {Path(catalog["root"])}
    for path in _scan_files(Path(catalog["root"]), "report.json"):
        dirs.add(path.parent)
    # 报告内引用的产物路径全部加入（输出/字幕/证据/镜头/音频/片段目录）
    for report_path in _scan_files(Path(catalog["root"]), "report.json"):
        data = _read_json(report_path)
        if not _is_report(data):
            continue
        for key in ("output", "srt", "evidence", "report"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                dirs.add(Path(value).parent)
        for shot in data.get("shots") or []:
            if not isinstance(shot, dict):
                continue
            for key in ("video", "audio", "clip"):
                value = shot.get(key)
                if isinstance(value, str) and value.strip():
                    dirs.add(Path(value).parent)
    for episode in catalog["episodes"]:
        if episode.get("yaml_path"):
            dirs.add(Path(episode["yaml_path"]).parent)
    return {p.resolve() for p in dirs if p.is_dir()}


def _evidence_files(evidence_dir: Path, shots: list[dict]) -> list[dict]:
    """按镜头目录分组证据文件（截图/日志/网络/视频）。"""
    if not evidence_dir.is_dir():
        return []
    files: list[dict] = []
    try:
        entries = sorted(evidence_dir.iterdir())
    except OSError:
        return []
    shot_ids = {shot["id"] for shot in shots}
    for entry in entries:
        if not entry.is_dir():
            continue
        if entry.name not in shot_ids:
            continue
        try:
            inner = sorted(entry.rglob("*"))
        except OSError:
            continue
        for file in inner:
            if not file.is_file():
                continue
            ext = file.suffix.lower()
            if ext in _IMAGE_EXT:
                kind = "screenshot"
            elif ext in _VIDEO_EXT:
                kind = "video"
            elif ext in _AUDIO_EXT:
                kind = "audio"
            elif ext == ".srt":
                kind = "subtitle"
            elif ext == ".json":
                kind = "json"
            elif ext in {".txt", ".log", ".md"}:
                kind = "log"
            else:
                kind = "other"
            files.append(
                {
                    "kind": kind,
                    "label": file.relative_to(evidence_dir).as_posix(),
                    "path": str(file),
                }
            )
    return files


def episode_detail(catalog: dict, episode_id: str) -> dict:
    """单集详情：镜头看板（与 YAML 旁白合并）、findings、证据清单。"""
    episode = next((item for item in catalog["episodes"] if item["id"] == episode_id), None)
    if episode is None:
        raise ValueError(f"找不到 demo：{episode_id}")

    yaml_shots: list[dict] = []
    report: dict | None = None
    report_path = Path(episode["report_path"]) if episode.get("report_path") else None
    if report_path is not None:
        report = _read_json(report_path)
    if episode.get("yaml_path"):
        yaml_data = _parse_yaml(Path(episode["yaml_path"]))
        if yaml_data:
            yaml_shots = _yaml_shots(yaml_data)

    report_shots = {str(shot.get("id")): shot for shot in (report.get("shots") or [] if isinstance(report, dict) else []) if isinstance(shot, dict)}
    merged: list[dict] = []
    for yaml_shot in yaml_shots:
        info = dict(yaml_shot)
        info.update({k: v for k, v in (report_shots.get(yaml_shot["id"]) or {}).items() if v is not None})
        info["status"] = "not_built" if not report else str((report_shots.get(yaml_shot["id"]) or {}).get("status") or report.get("status") or "ok")
        merged.append(info)
    for shot in report_shots.values():
        if shot.get("id") in {item["id"] for item in merged}:
            continue
        merged.append({"index": shot.get("index"), "id": str(shot.get("id")), "narration": "", "actions": [], "status": str(shot.get("status") or "ok")})

    findings = []
    if isinstance(report, dict):
        for finding in report.get("findings") or []:
            findings.append(
                {
                    "code": str(finding.get("code") or "FINDING"),
                    "severity": str(finding.get("severity") or "info"),
                    "shot_id": str(finding.get("shot_id") or ""),
                    "message": str(finding.get("message") or ""),
                    "suggested_action": str(finding.get("suggested_action") or ""),
                    "evidence": [str(item) for item in (finding.get("evidence") or []) if isinstance(item, str)],
                }
            )

    evidence_dir = Path(report["evidence"]) if isinstance(report, dict) and report.get("evidence") else None
    evidence = _evidence_files(evidence_dir, merged) if evidence_dir else []

    return {
        "id": episode["id"],
        "series": episode.get("series") or UNGROUPED_SERIES,
        "status": episode["status"],
        "yaml_path": episode.get("yaml_path"),
        "report_path": episode.get("report_path"),
        "built_at": episode.get("built_at"),
        "duration": episode["duration"],
        "shot_count": episode["shot_count"],
        "findings_total": len(findings),
        "findings": findings,
        "media": (report or {}).get("media") or {},
        "output": (report or {}).get("output"),
        "srt": (report or {}).get("srt"),
        "base_url": episode.get("base_url") or "",
        "shots": merged,
        "evidence": evidence,
        "evidence_dir": str(evidence_dir) if evidence_dir else None,
    }


def _content_type(path: Path) -> str:
    guessed, _ = mimetypes.guess_type(str(path))
    if guessed:
        return guessed
    # 文本类证据（日志/字幕/JSON）按纯文本返回，便于浏览器直接查看
    if path.suffix.lower() in {".log", ".srt", ".txt", ".md"}:
        return "text/plain; charset=utf-8"
    if path.suffix.lower() == ".json":
        return "application/json; charset=utf-8"
    return "application/octet-stream"


def _make_handler(allowlist: set[Path]) -> type[BaseHTTPRequestHandler]:
    """构造请求处理器：页面 + JSON API + 媒体（支持 Range 拖动进度）。"""

    class StudioHandler(BaseHTTPRequestHandler):
        server_version = "autodemo-studio"

        def log_message(self, fmt: str, *args) -> None:  # noqa: A002
            return  # 本地审片台不打访问日志

        def _send_json(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_text(self, body: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            self.wfile.write(body)

        def _serve_media(self, raw_path: str, head_only: bool) -> None:
            path = Path(raw_path).resolve()
            allowed = any(path.is_relative_to(base) for base in allowlist if base.is_dir())
            if not allowed or not path.is_file():
                self._send_json({"status": "failed", "error": {"message": f"拒绝访问：{raw_path}"}}, 403)
                return
            size = path.stat().st_size
            start, end = 0, size - 1
            match = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
            if match:
                start = int(match.group(1) or 0)
                end = min(int(match.group(2) or size - 1), size - 1)
            length = end - start + 1
            self.send_response(206 if match else 200)
            self.send_header("Content-Type", _content_type(path))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if match:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if head_only:
                return
            try:
                with path.open("rb") as handle:
                    handle.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = handle.read(min(1024 * 256, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                        self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # 视频拖动/关闭标签页会主动断开连接，属正常现象
                return

        def do_HEAD(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/media":
                raw = parse_qs(parsed.query).get("path", [""])[0]
                self._serve_media(raw, head_only=True)
                return
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/":
                html = _page_html()
                self._send_text(html.encode("utf-8"), "text/html; charset=utf-8")
                return
            if parsed.path == "/api/catalog":
                self._send_json({"status": "ok", **build_catalog(Path(self.server.studio_root))})
                return
            if parsed.path == "/api/episode":
                episode_id = parse_qs(parsed.query).get("id", [""])[0]
                try:
                    self._send_json({"status": "ok", **episode_detail(build_catalog(Path(self.server.studio_root)), episode_id)})
                except ValueError as exc:
                    self._send_json({"status": "failed", "error": {"message": str(exc)}}, 404)
                return
            if parsed.path == "/media":
                raw = parse_qs(parsed.query).get("path", [""])[0]
                self._serve_media(raw, head_only=False)
                return
            self._send_json({"status": "failed", "error": {"message": f"未知路径：{parsed.path}"}}, 404)

    return StudioHandler


def _page_html() -> str:
    """读取随包分发的审片台页面（studio.html）。"""
    try:
        from importlib.resources import files

        return (files(__package__) / "studio.html").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return "<h1>studio.html 缺失</h1><p>请重新安装 autodemo。</p>"


def serve_studio(root: Path | str, port: int = DEFAULT_STUDIO_PORT, open_browser: bool = True) -> dict:
    """启动本地审片台；阻塞直至进程退出。"""
    root = Path(root).resolve()
    catalog = build_catalog(root)
    allowlist = _allowlisted_dirs(catalog)
    handler = _make_handler(allowlist)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.studio_root = root
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
    return {"url": url, "port": port, "root": str(root), "episodes": len(catalog["episodes"])}
