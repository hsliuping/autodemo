"""Final deliverable packaging and static distribution."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import shutil
import zipfile
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote

SCHEMA_VERSION = 1
DISTRIBUTION_SCHEMA_VERSION = 1
DEFAULT_VERSION = "1.0.0"
PACKAGE_KIND = "autodemo-package"
DISTRIBUTION_KIND = "autodemo-distribution"
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fmt_ts(value: Any) -> str:
    try:
        seconds = max(float(value or 0), 0.0)
    except (TypeError, ValueError):
        seconds = 0.0
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _fmt_size(size: Any) -> str:
    try:
        value = float(size or 0)
    except (TypeError, ValueError):
        value = 0.0
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


def _safe_name(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _SAFE_NAME_RE.match(value) or value in {".", ".."}:
        raise ValueError(f"{label} 只能包含字母、数字、点、下划线和连字符")
    return value


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取 JSON 文件 {path}：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"JSON 文件必须是对象：{path}")
    return data


def _artifact_role(relative: Path) -> str:
    if relative.as_posix() == "manifest.json":
        return "artifacts_manifest"
    if relative.name == "cover.png":
        return "cover"
    if relative.suffix.lower() == ".pptx":
        return "pptx"
    if relative.name == "transcript.md":
        return "transcript"
    if relative.parts and relative.parts[0] == "cards":
        return "card"
    if relative.parts and relative.parts[0] == "keyframes":
        return "keyframe"
    return "artifact"


def _shot_title(narration: str) -> str:
    text = str(narration or "").strip()
    for line in text.splitlines():
        line = line.strip()
        if line:
            text = line
            break
    text = text.lstrip("# ").strip()
    return text[:28] + ("…" if len(text) > 28 else "")


def _derive_chapters(demo: Any, report: dict[str, Any]) -> list[dict[str, Any]]:
    shots_by_id = {
        str(shot.get("id")): shot
        for shot in report.get("shots") or []
        if isinstance(shot, dict)
    }
    cursor = 0.0
    chapters: list[dict[str, Any]] = []
    for index, shot in enumerate(demo.shots, 1):
        meta = shots_by_id.get(shot.id, {})
        target = meta.get("target_duration")
        if isinstance(target, (int, float)) and not isinstance(target, bool) and target > 0:
            duration = float(target)
        else:
            audio = meta.get("audio_duration")
            duration = demo.lead + float(audio) + demo.tail if isinstance(audio, (int, float)) else 0.0
        chapters.append(
            {
                "index": index,
                "id": shot.id,
                "title": _shot_title(shot.narration),
                "narration": shot.narration,
                "start": round(cursor, 3),
                "end": round(cursor + duration, 3),
                "duration": round(duration, 3),
                "keyframe": None,
                "card": None,
            }
        )
        cursor += duration
    return chapters


def _remap_artifact_chapters(
    chapters: list[dict[str, Any]],
    artifacts_dir: Path,
) -> list[dict[str, Any]]:
    remapped: list[dict[str, Any]] = []
    for chapter in chapters:
        item = dict(chapter)
        for key in ("keyframe", "card"):
            source = item.get(key)
            if not source:
                continue
            try:
                relative = Path(str(source)).resolve().relative_to(artifacts_dir.resolve())
            except (OSError, ValueError):
                continue
            if (artifacts_dir / relative).is_file():
                item[key] = f"artifacts/{relative.as_posix()}"
        remapped.append(item)
    return remapped


_CSS = """
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body { margin: 0; font-family: "Microsoft YaHei", "Segoe UI", sans-serif; background: #0b1624; color: #e8eef7; }
main { max-width: 1120px; margin: 0 auto; padding: 32px 20px 64px; }
h1 { font-size: 34px; margin: 0 0 8px; }
h2 { font-size: 22px; margin: 36px 0 14px; color: #f5c76a; }
.subtitle { color: #9fb1c7; font-size: 16px; margin-bottom: 18px; }
.meta { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 24px; }
.badge { border: 1px solid #29405e; border-radius: 999px; padding: 5px 12px; color: #c9d8ea; background: #111d2e; font-size: 13px; }
.card { background: #111d2e; border: 1px solid #203650; border-radius: 14px; padding: 18px; margin-bottom: 16px; }
video { width: 100%; border-radius: 12px; background: #000; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; }
.chapter { overflow: hidden; }
.chapter img { width: 100%; aspect-ratio: 16 / 9; object-fit: cover; display: block; }
.chapter h3 { margin: 12px 14px 6px; font-size: 17px; }
.chapter p { margin: 0 14px 12px; color: #9fb1c7; font-size: 14px; line-height: 1.6; }
.time { margin: 0 14px 14px; color: #f5c76a; font-size: 13px; }
a { color: #f5c76a; text-decoration: none; }
a:hover { text-decoration: underline; }
.actions { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 12px; }
button, .download { border: 1px solid #3b5675; background: #172844; color: #e8eef7; border-radius: 8px; padding: 8px 12px; font-size: 14px; }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid #203650; }
th { color: #f5c76a; }
code { color: #9fb1c7; }
.note { color: #9fb1c7; font-size: 13px; }
"""


def _render_landing_html(
    *,
    title: str,
    subtitle: str,
    version: str,
    platform: str,
    duration: Any,
    shot_count: int,
    findings_count: int,
    entrypoints: dict[str, str | None],
    chapters: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    created_at: str,
) -> str:
    video = entrypoints.get("video")
    cover = entrypoints.get("cover")
    payload_files = [
        item
        for item in entrypoints.items()
        if item[1] and item[0] not in {"landing", "readme", "manifest", "checksums"}
    ]
    chapter_html: list[str] = []
    for chapter in chapters:
        image = chapter.get("card") or chapter.get("keyframe")
        chapter_title = escape(str(chapter.get("title", "")))
        image_html = f'<img src="{escape(str(image))}" alt="{chapter_title}">' if image else ""
        start_text = escape(_fmt_ts(chapter.get("start")))
        end_text = escape(_fmt_ts(chapter.get("end")))
        chapter_html.append(
            f'<article class="card chapter">{image_html}<h3>{chapter_title}</h3>'
            f'<p>{escape(str(chapter.get("narration", "")))}</p>'
            f'<p class="time">镜头 {escape(str(chapter.get("id", "")))} · {start_text} – {end_text}</p></article>'
        )
    findings_html = "".join(
        f'<li><strong>{escape(str(item.get("code", "UNKNOWN")))}</strong>：{escape(str(item.get("message", "")))}</li>'
        for item in findings
    )
    files_rows = "".join(
        f"<tr><td>{escape(str(path))}</td><td>{escape(str(role))}</td></tr>"
        for role, path in sorted(payload_files, key=lambda item: str(item[1]))
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · autodemo 交付包</title>
<style>{_CSS}</style>
</head>
<body>
<main>
<h1>{escape(title)}</h1>
{('<p class="subtitle">' + escape(subtitle) + '</p>') if subtitle else ''}
<div class="meta">
<span class="badge">版本 {escape(version)}</span>
<span class="badge">平台 {escape(platform)}</span>
<span class="badge">镜头 {escape(str(shot_count))}</span>
<span class="badge">时长 {escape(_fmt_ts(duration))}</span>
<span class="badge">质检 {escape(str(findings_count))} 项</span>
<span class="badge">打包时间 {escape(created_at)}</span>
</div>
<div class="card">
{('<video controls src="' + escape(str(video)) + '"' + (f' poster="{escape(str(cover))}"' if cover else '') + '></video>') if video else '<p>未包含视频</p>'}
<div class="actions">
{('<a class="download" download href="' + escape(str(video)) + '">下载视频</a>') if video else ''}
{('<a class="download" download href="' + escape(str(entrypoints.get("srt") or "")) + '">下载字幕</a>') if entrypoints.get("srt") else ''}
{('<a class="download" download href="' + escape(str(entrypoints.get("pptx") or "")) + '">下载 PPTX</a>') if entrypoints.get("pptx") else ''}
{('<a class="download" download href="' + escape(str(entrypoints.get("transcript") or "")) + '">下载文字稿</a>') if entrypoints.get("transcript") else ''}
{('<a class="download" download href="' + escape(str(entrypoints.get("cover") or "")) + '">下载封面</a>') if entrypoints.get("cover") else ''}
</div>
</div>
<h2>章节</h2>
<div class="grid">{''.join(chapter_html) or '<p class="note">无章节信息</p>'}</div>
<h2>交付文件</h2>
<div class="card"><table><thead><tr><th>文件</th><th>类型</th></tr></thead><tbody>{files_rows}</tbody></table></div>
{'<h2>质检发现</h2><div class="card"><ul>' + findings_html + '</ul></div>' if findings_html else ''}
<p class="note">机器可读清单见 <a href="package-manifest.json">package-manifest.json</a>，文件校验和见 <a href="checksums.sha256">checksums.sha256</a>。</p>
</main>
</body>
</html>
"""


def _render_readme(
    *,
    title: str,
    subtitle: str,
    version: str,
    platform: str,
    duration: Any,
    shot_count: int,
    findings_count: int,
    entrypoints: dict[str, str | None],
    chapters: list[dict[str, Any]],
    created_at: str,
) -> str:
    payload_files = [
        (role, path)
        for role, path in entrypoints.items()
        if path and role not in {"landing", "readme", "manifest", "checksums"}
    ]
    file_lines = "\n".join(f"- [{path}]({path}) · {role}" for role, path in sorted(payload_files, key=lambda item: str(item[1])))
    chapter_rows: list[str] = []
    for chapter in chapters:
        safe_title = str(chapter.get("title", "")).replace("|", "\\|")
        chapter_rows.append(
            f"| {chapter.get('index', '')} | `{chapter.get('id', '')}` | {safe_title} | "
            f"{_fmt_ts(chapter.get('start'))} | {_fmt_ts(chapter.get('duration'))} |"
        )
    chapter_lines = "\n".join(chapter_rows)
    return f"""# {title}

> {subtitle}

- 版本：{version} ｜ 平台：{platform} ｜ 镜头：{shot_count} ｜ 总时长：{_fmt_ts(duration)} ｜ 质检：{findings_count} 项
- 打包时间：{created_at}
- 演示页：[index.html](index.html) ｜ 机器可读清单：[package-manifest.json](package-manifest.json) ｜ 校验和：[checksums.sha256](checksums.sha256)

## 交付文件

{file_lines or '无'}

## 章节

| # | 镜头 id | 章节 | 起始 | 时长 |
| --- | --- | --- | --- | --- |
{chapter_lines or '|  |  |  |  |  |'}

## 校验

解压交付包后，在交付包根目录执行：

```bash
sha256sum -c checksums.sha256
```

Windows PowerShell 可逐文件校验：

```powershell
Get-FileHash -Algorithm SHA256 .\\video\\*.mp4
```
"""


def package_demo(
    demo: Any,
    *,
    version: str = DEFAULT_VERSION,
    work: str | Path = "build_demo",
    out_dir: str | Path = "dist",
    report: str | Path | None = None,
    artifacts: str | Path | None = None,
    video: str | Path | None = None,
    burned: str | Path | None = None,
    srt: str | Path | None = None,
    title: str | None = None,
    subtitle: str | None = None,
    with_artifacts: bool = True,
) -> dict[str, Any]:
    """Package a successfully built demo into a self-contained delivery bundle."""
    name = _safe_name(demo.name, "demo.name")
    version = _safe_name(version, "version")
    report_path = Path(report) if report else Path(work) / "report.json"
    if not report_path.is_file():
        raise FileNotFoundError(f"找不到构建报告：{report_path}；请先运行 autodemo build 或通过 --report 指定报告")
    report = _read_json(report_path)
    if report.get("status") != "ok":
        raise ValueError(f"构建报告状态为 {report.get('status')}，不能打包；请先修复失败项并重新构建")

    if video:
        video_path = Path(video)
        if not video_path.is_file():
            raise FileNotFoundError(f"成片视频不存在：{video_path}")
    else:
        raw_video = report.get("output")
        if not raw_video or not Path(raw_video).is_file():
            raise FileNotFoundError(f"构建报告中的成片不存在：{raw_video}；请先运行 build 或通过 --video 指定成片")
        video_path = Path(raw_video)

    burned_path: Path | None = None
    if burned:
        burned_path = Path(burned)
        if not burned_path.is_file():
            raise FileNotFoundError(f"硬字幕视频不存在：{burned_path}")
    else:
        raw_burned = report.get("burned")
        if raw_burned:
            burned_path = Path(raw_burned)
            if not burned_path.is_file():
                raise FileNotFoundError(f"构建报告中的硬字幕视频不存在：{burned_path}")

    if srt:
        srt_path = Path(srt)
        if not srt_path.is_file():
            raise FileNotFoundError(f"字幕文件不存在：{srt_path}")
    else:
        raw_srt = report.get("srt")
        srt_path = Path(raw_srt) if raw_srt and Path(raw_srt).is_file() else video_path.with_suffix(".srt")
        if not srt_path.is_file():
            srt_path = None

    art_manifest: dict[str, Any] | None = None
    artifacts_dir: Path | None = None
    chapters: list[dict[str, Any]] = []
    if with_artifacts:
        candidates: list[Path] = []
        if artifacts:
            candidates.append(Path(artifacts))
        if report.get("manifest"):
            candidates.append(Path(str(report["manifest"])).parent)
        candidates.append(video_path.parent / f"{video_path.stem}-artifacts")
        candidates.append(Path("dist") / f"{name}-artifacts")
        for candidate in candidates:
            manifest_file = candidate / "manifest.json"
            if manifest_file.is_file():
                artifacts_dir = candidate
                art_manifest = _read_json(manifest_file)
                break
        if art_manifest is None:
            raise ValueError(
                "未找到多格式产物 manifest.json：请先运行 autodemo export 或 autodemo build --artifacts，"
                "或使用 --no-artifacts 只打包视频"
            )
        chapters = list(art_manifest.get("chapters") or [])

    display_title = (title or "").strip() or (art_manifest or {}).get("title") or name
    display_subtitle = subtitle if subtitle is not None else (art_manifest or {}).get("subtitle") or ""
    if not chapters:
        chapters = _derive_chapters(demo, report)
    if artifacts_dir and art_manifest:
        chapters = _remap_artifact_chapters(chapters, artifacts_dir)

    findings = list(report.get("findings") or [])
    duration = (art_manifest or {}).get("video", {}).get("duration")
    if not isinstance(duration, (int, float)):
        duration = (report.get("media") or {}).get("duration")
    if not isinstance(duration, (int, float)):
        duration = sum(float(chapter.get("duration") or 0) for chapter in chapters)

    out_root = Path(out_dir)
    bundle_name = f"{name}-{version}"
    stage = out_root / bundle_name
    archive_path = out_root / f"{bundle_name}.zip"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    if archive_path.exists():
        archive_path.unlink()

    entries: list[dict[str, Any]] = []

    def stage_source(source: Path, relative: Path, *, role: str) -> None:
        target = stage / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        entries.append(
            {
                "path": relative.as_posix(),
                "role": role,
                "size": target.stat().st_size,
                "sha256": _sha256(target),
                "media_type": mimetypes.guess_type(relative.as_posix())[0],
            }
        )

    stage_source(video_path, Path("video") / video_path.name, role="video")
    if burned_path:
        stage_source(burned_path, Path("video") / burned_path.name, role="burned_video")
    if srt_path:
        stage_source(srt_path, Path("subtitles") / srt_path.name, role="subtitles")
    stage_source(report_path, Path("report") / "report.json", role="report")

    if artifacts_dir and art_manifest:
        for source in sorted(artifacts_dir.rglob("*")):
            if not source.is_file():
                continue
            relative = source.relative_to(artifacts_dir)
            stage_source(source, Path("artifacts") / relative, role=_artifact_role(relative))

    entrypoints: dict[str, str | None] = {
        "landing": "index.html",
        "readme": "README.md",
        "manifest": "package-manifest.json",
        "checksums": "checksums.sha256",
        "video": "video/" + video_path.name,
        "burned": "video/" + burned_path.name if burned_path else None,
        "srt": "subtitles/" + srt_path.name if srt_path else None,
        "report": "report/report.json",
        "cover": next((item["path"] for item in entries if item["role"] == "cover"), None),
        "pptx": next((item["path"] for item in entries if item["role"] == "pptx"), None),
        "transcript": next((item["path"] for item in entries if item["role"] == "transcript"), None),
        "artifacts_manifest": next((item["path"] for item in entries if item["role"] == "artifacts_manifest"), None),
    }

    readme_path = stage / "README.md"
    readme_path.write_bytes(
        _render_readme(
            title=display_title,
            subtitle=display_subtitle,
            version=version,
            platform=demo.platform,
            duration=duration,
            shot_count=len(chapters),
            findings_count=len(findings),
            entrypoints=entrypoints,
            chapters=chapters,
            created_at=_now(),
        ).encode("utf-8")
    )
    landing_path = stage / "index.html"
    landing_path.write_bytes(
        _render_landing_html(
            title=display_title,
            subtitle=display_subtitle,
            version=version,
            platform=demo.platform,
            duration=duration,
            shot_count=len(chapters),
            findings_count=len(findings),
            entrypoints=entrypoints,
            chapters=chapters,
            findings=findings,
            created_at=_now(),
        ).encode("utf-8")
    )
    entries.append(
        {
            "path": "README.md",
            "role": "readme",
            "size": readme_path.stat().st_size,
            "sha256": _sha256(readme_path),
            "media_type": "text/markdown",
        }
    )
    entries.append(
        {
            "path": "index.html",
            "role": "landing",
            "size": landing_path.stat().st_size,
            "sha256": _sha256(landing_path),
            "media_type": "text/html",
        }
    )

    files = sorted(entries, key=lambda item: item["path"])
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "kind": PACKAGE_KIND,
        "status": "ok",
        "name": name,
        "version": version,
        "platform": demo.platform,
        "created_at": _now(),
        "demo": {
            "name": name,
            "platform": demo.platform,
            "title": display_title,
            "subtitle": display_subtitle,
            "duration": duration,
            "shot_count": len(chapters),
            "findings_count": len(findings),
        },
        "entrypoints": entrypoints,
        "files": files,
        "chapters": chapters,
        "findings": findings,
        "totals": {
            "payload_files": len(files),
            "payload_bytes": sum(item["size"] for item in files),
        },
    }
    manifest_path = stage / "package-manifest.json"
    manifest_path.write_bytes(json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))

    checksum_hashes = {item["path"]: item["sha256"] for item in files}
    checksum_hashes["package-manifest.json"] = _sha256(manifest_path)
    checksum_lines = "\n".join(
        f"{digest}  {path}" for path, digest in sorted(checksum_hashes.items())
    )
    checksums_path = stage / "checksums.sha256"
    checksums_path.write_bytes((checksum_lines + "\n").encode("utf-8"))

    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for source in sorted(stage.rglob("*")):
            if not source.is_file():
                continue
            archive.write(source, f"{bundle_name}/{source.relative_to(stage).as_posix()}")

    archive_sha = _sha256(archive_path)
    return {
        "status": "ok",
        "demo": name,
        "platform": demo.platform,
        "title": display_title,
        "subtitle": display_subtitle,
        "version": version,
        "package_dir": str(stage.resolve()),
        "archive": str(archive_path.resolve()),
        "manifest": str(manifest_path.resolve()),
        "checksums": str(checksums_path.resolve()),
        "entrypoints": entrypoints,
        "files": files,
        "chapters": chapters,
        "findings": findings,
        "sha256": archive_sha,
        "size": archive_path.stat().st_size,
        "exit_code": 0,
    }


def read_package_manifest(archive: str | Path) -> dict[str, Any]:
    archive_path = Path(archive)
    if not archive_path.is_file():
        raise FileNotFoundError(f"找不到交付包：{archive_path}")
    with zipfile.ZipFile(archive_path) as archive_file:
        names = [info.filename for info in archive_file.infolist()]
        candidates = [name for name in names if name.endswith("/package-manifest.json") and name.count("/") == 1]
        if not candidates:
            raise ValueError(f"交付包 {archive_path.name} 缺少 package-manifest.json")
        data = json.loads(archive_file.read(candidates[0]).decode("utf-8"))
    if not isinstance(data, dict) or not data.get("name") or not data.get("version"):
        raise ValueError(f"交付包 {archive_path.name} 的 package-manifest.json 缺少 name/version")
    return data


def _load_catalog(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"schema_version": DISTRIBUTION_SCHEMA_VERSION, "kind": DISTRIBUTION_KIND, "packages": []}
    data = _read_json(path)
    if not isinstance(data.get("packages"), list):
        raise ValueError(f"{path.name} 格式不正确：packages 必须是列表")
    return data


def _catalog_entry(manifest: dict[str, Any], archive: Path, url: str, sha256: str, size: int) -> dict[str, Any]:
    demo_info = manifest.get("demo") or {}
    return {
        "name": str(manifest["name"]),
        "version": str(manifest["version"]),
        "title": str(demo_info.get("title") or manifest["name"]),
        "platform": str(demo_info.get("platform") or manifest.get("platform") or "web"),
        "duration": demo_info.get("duration"),
        "shot_count": demo_info.get("shot_count"),
        "findings_count": demo_info.get("findings_count", len(manifest.get("findings") or [])),
        "archive": archive.name,
        "url": url,
        "sha256": sha256,
        "size": size,
        "landing": "index.html",
        "readme": "README.md",
        "published_at": _now(),
    }


def _render_catalog_html(catalog: dict[str, Any], base_url: str) -> str:
    entries = catalog.get("packages") or []
    latest = catalog.get("latest") or {}
    rows = []
    for entry in entries:
        latest_badge = '<span class="badge">最新</span> ' if latest.get(str(entry.get("name"))) is entry else ""
        link_label = f'<a class="download" href="{escape(str(entry.get("url")))}">在线地址</a>' if base_url else ""
        rows.append(
            f'<div class="card"><h3>{latest_badge}{escape(str(entry.get("title") or entry.get("name")))} '
            f'<span class="badge">{escape(str(entry.get("version")))}</span></h3>'
            f'<p>{escape(str(entry.get("platform")))} · 镜头 {escape(str(entry.get("shot_count") or "-"))} · '
            f'时长 {escape(_fmt_ts(entry.get("duration")))} · 大小 {escape(_fmt_size(entry.get("size")))}</p>'
            f'<p class="note">SHA-256：<code>{escape(str(entry.get("sha256")))}</code></p>'
            f'<div class="actions"><a class="download" download href="{escape(str(entry.get("archive")))}">'
            f"下载交付包</a>{link_label}</div></div>"
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>autodemo 分发目录</title>
<style>{_CSS}</style>
</head>
<body>
<main>
<h1>autodemo 分发目录</h1>
{('<p class="subtitle">基础地址：' + escape(base_url) + '</p>') if base_url else ''}
<p class="note">共 {len(entries)} 个交付包；JSON 目录见 <a href="distribution.json">distribution.json</a>。</p>
<div class="grid">{''.join(rows) or '<p class="note">暂无交付包</p>'}</div>
</main>
</body>
</html>
"""


def publish_package(
    archive: str | Path,
    dist_dir: str | Path,
    *,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Copy a package archive into a distribution folder and update its catalog."""
    archive_path = Path(archive)
    manifest = read_package_manifest(archive_path)
    dist_root = Path(dist_dir)
    dist_root.mkdir(parents=True, exist_ok=True)
    destination = dist_root / archive_path.name
    if archive_path.resolve() != destination.resolve():
        if destination.exists():
            destination.unlink()
        shutil.copy2(archive_path, destination)
    sha256 = _sha256(destination)
    size = destination.stat().st_size

    catalog = _load_catalog(dist_root / "distribution.json")
    if base_url is not None:
        catalog["base_url"] = base_url.rstrip("/")
    catalog["schema_version"] = DISTRIBUTION_SCHEMA_VERSION
    catalog["kind"] = DISTRIBUTION_KIND
    catalog["generated_at"] = _now()
    base = str(catalog.get("base_url") or "").rstrip("/")
    url = f"{base}/{quote(destination.name)}" if base else destination.name
    entry = _catalog_entry(manifest, destination, url, sha256, size)
    by_key = {
        (str(item.get("name")), str(item.get("version"))): item
        for item in catalog["packages"]
        if isinstance(item, dict)
    }
    by_key[(entry["name"], entry["version"])] = entry
    catalog["packages"] = sorted(by_key.values(), key=lambda item: (str(item.get("name", "")), str(item.get("version", ""))))
    latest: dict[str, dict[str, Any]] = {}
    for item in catalog["packages"]:
        item_name = str(item.get("name"))
        current = latest.get(item_name)
        if current is None or str(item.get("published_at", "")) > str(current.get("published_at", "")):
            latest[item_name] = item
    catalog["latest"] = latest
    catalog_path = dist_root / "distribution.json"
    catalog_path.write_bytes(json.dumps(catalog, ensure_ascii=False, indent=2).encode("utf-8"))
    html_path = dist_root / "distribution.html"
    html_path.write_bytes(_render_catalog_html(catalog, base).encode("utf-8"))
    return {
        "status": "ok",
        "dist_dir": str(dist_root.resolve()),
        "catalog": str(catalog_path.resolve()),
        "html": str(html_path.resolve()),
        "base_url": base,
        "archive": str(destination.resolve()),
        "entry": entry,
        "packages": catalog["packages"],
        "sha256": sha256,
        "size": size,
        "exit_code": 0,
    }


def distribute_packages(
    archives: list[str | Path],
    dist_dir: str | Path,
    *,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Publish multiple package archives into one distribution catalog."""
    paths = [Path(archive) for archive in archives]
    if not paths:
        raise ValueError("至少指定一个交付包 .zip")
    entries: list[dict[str, Any]] = []
    for path in paths:
        result = publish_package(path, dist_dir, base_url=base_url)
        entries.append(result["entry"])
    catalog_path = Path(dist_dir) / "distribution.json"
    catalog = _load_catalog(catalog_path)
    return {
        "status": "ok",
        "dist_dir": str(Path(dist_dir).resolve()),
        "catalog": str(catalog_path.resolve()),
        "html": str(Path(dist_dir).resolve() / "distribution.html"),
        "packages": catalog.get("packages") or entries,
        "published": entries,
        "base_url": str(result["base_url"] or ""),
        "exit_code": 0,
    }
