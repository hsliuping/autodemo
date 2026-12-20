"""版本发布与文档归档。

根据 git 提交生成发布说明与 CHANGELOG，将 README、docs、SKILL 等文档归档为
自校验的 docs 交付包（目录 + zip + release-manifest.json + checksums.sha256），
并支持校验归档完整性。CLI ``release`` 与 MCP ``prepare_release`` 复用本模块。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import zipfile
from datetime import date as _date, datetime
from pathlib import Path
from typing import Sequence

SCHEMA_VERSION = 1
RELEASE_KIND = "autodemo-release"
DEFAULT_VERSION_FILE = "src/autodemo/__init__.py"
DEFAULT_PYPROJECT = "pyproject.toml"
DEFAULT_CHANGELOG = "CHANGELOG.md"
DEFAULT_EXTENSION_PACKAGE = "extension/package.json"
DEFAULT_DOC_PATTERNS = (
    "README.md",
    "LICENSE",
    "requirements.txt",
    "docs/**/*.md",
    "skills/**/*.md",
    "extension/README.md",
    "src/autodemo/knowledge/*.md",
)
_RESERVED_PATHS = {
    "VERSION",
    "CHANGELOG.md",
    "RELEASE_NOTES.md",
    "release-manifest.json",
    "checksums.sha256",
}
_SEMVER_RE = re.compile(
    r"^v?(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
    r"(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)
_CONVENTIONAL_RE = re.compile(
    r"^(?P<type>[A-Za-z]+)(?:\((?P<scope>[^)]+)\))?(?P<breaking>!)?:\s*(?P<subject>.+)$"
)
_CHECKSUM_RE = re.compile(r"^(?P<digest>[0-9a-f]{64})  (?P<path>.+)$")
_VERSION_HEADING_RE = re.compile(r"^## \[?v?(?P<version>[^\s\]]+)(?:\]|\s|-)", re.MULTILINE)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_version(value: str | None, *, allow_empty: bool = False) -> str:
    """校验并规范化版本号（支持 v1.2.3 / 1.2.3 / 1.2.3-rc.1）。"""
    if value is None or not str(value).strip():
        if allow_empty:
            return ""
        raise ValueError("版本号不能为空，格式应为 vX.Y.Z 或 X.Y.Z")
    text = str(value).strip()
    match = _SEMVER_RE.match(text)
    if not match:
        raise ValueError(f"版本号不合法：{text}（需为 vX.Y.Z 或 X.Y.Z）")
    version = f"{int(match.group('major'))}.{int(match.group('minor'))}.{int(match.group('patch'))}"
    pre = match.group("pre")
    if pre:
        version = f"{version}-{pre}"
    return version


def bump_version(current: str, part: str = "patch") -> str:
    """按 major/minor/patch 递增版本号；预发布后缀在递增后移除。"""
    version = normalize_version(current)
    base = version.split("-", 1)[0]
    major, minor, patch = (int(item) for item in base.split("."))
    if part == "major":
        major, minor, patch = major + 1, 0, 0
    elif part == "minor":
        minor, patch = minor + 1, 0
    elif part == "patch":
        patch += 1
    else:
        raise ValueError(f"不支持的版本递增类型：{part}（可选 major/minor/patch）")
    return f"{major}.{minor}.{patch}"


def read_project_version(root: str | Path = ".") -> str:
    """读取并校验 __init__.py 与 pyproject.toml 中声明的版本。"""
    root_path = Path(root).resolve()
    versions: list[tuple[str, str]] = []
    init_path = root_path / DEFAULT_VERSION_FILE
    if init_path.is_file():
        match = re.search(
            r'__version__\s*=\s*["\']([^"\']+)["\']',
            init_path.read_text(encoding="utf-8"),
        )
        if match:
            versions.append((DEFAULT_VERSION_FILE, normalize_version(match.group(1))))
    pyproject = root_path / DEFAULT_PYPROJECT
    if pyproject.is_file():
        match = re.search(
            r'(?m)^version\s*=\s*["\']([^"\']+)["\']',
            pyproject.read_text(encoding="utf-8"),
        )
        if match:
            versions.append((DEFAULT_PYPROJECT, normalize_version(match.group(1))))
    if not versions:
        raise ValueError(f"未找到项目版本声明：{root_path}")
    distinct = {version for _, version in versions}
    if len(distinct) > 1:
        detail = "、".join(f"{name}={version}" for name, version in versions)
        raise ValueError(f"项目版本声明不一致：{detail}")
    return versions[0][1]


def write_project_version(root: str | Path, version: str) -> list[str]:
    """同步更新 __init__.py、pyproject.toml 与扩展 manifest 中的版本号，返回实际修改的文件。"""
    root_path = Path(root).resolve()
    normalized = normalize_version(version)
    targets = [
        (
            root_path / DEFAULT_VERSION_FILE,
            r'(__version__\s*=\s*["\'])[^"\']+(["\'])',
            rf"\g<1>{normalized}\g<2>",
        ),
        (
            root_path / DEFAULT_PYPROJECT,
            r'(?m)^(version\s*=\s*["\'])[^"\']+(["\'])',
            rf"\g<1>{normalized}\g<2>",
        ),
        (
            root_path / DEFAULT_EXTENSION_PACKAGE,
            r'(?m)^(\s*"version"\s*:\s*")[^"]+(")',
            rf"\g<1>{normalized}\g<2>",
        ),
    ]
    changed: list[str] = []
    seen = False
    for path, pattern, replacement in targets:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        updated, count = re.subn(pattern, replacement, text, count=1)
        if count == 0:
            continue
        seen = True
        if updated != text:
            path.write_text(updated, encoding="utf-8", newline="\n")
            changed.append(str(path.relative_to(root_path).as_posix()))
    if not seen:
        raise ValueError(f"未找到可更新的版本声明：{root_path}")
    return changed


def _run_git(root: Path, args: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", "-c", "i18n.logOutputEncoding=UTF-8", *args],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        raise ValueError(f"无法执行 git：{exc}") from exc


def _latest_tag(root: Path) -> str | None:
    proc = _run_git(root, ["describe", "--tags", "--abbrev=0", "--match", "v*"])
    if proc.returncode != 0:
        return None
    tag = proc.stdout.strip()
    return tag or None


def _head_commit(root: Path) -> str | None:
    proc = _run_git(root, ["rev-parse", "HEAD"])
    if proc.returncode != 0:
        return None
    commit = proc.stdout.strip()
    return commit or None


def _parse_commit(full_hash: str, subject: str, body: str) -> dict:
    match = _CONVENTIONAL_RE.match(subject)
    if match:
        commit_type = match.group("type").lower()
        scope = match.group("scope")
        breaking = bool(match.group("breaking"))
        summary = match.group("subject").strip()
    else:
        commit_type = "other"
        scope = None
        breaking = False
        summary = subject.strip()
    if "BREAKING CHANGE" in body or "BREAKING-CHANGE" in body:
        breaking = True
    return {
        "hash": full_hash,
        "short": full_hash[:7],
        "subject": summary or subject.strip(),
        "raw_subject": subject.strip(),
        "type": commit_type,
        "scope": scope,
        "breaking": breaking,
    }


def collect_commits(root: str | Path = ".", since: str | None = None) -> list[dict]:
    """读取 git 提交并解析 conventional commit 类型、scope 与破坏性标记。"""
    root_path = Path(root).resolve()
    args = ["log", "--pretty=format:%H%x1f%s%x1f%b%x1e"]
    if since:
        args.append(f"{since}..HEAD")
    else:
        args.append("HEAD")
    proc = _run_git(root_path, args)
    if proc.returncode != 0:
        message = proc.stderr.strip() or proc.stdout.strip()
        raise ValueError(f"读取 git 提交记录失败：{message}")
    commits: list[dict] = []
    for record in proc.stdout.split("\x1e"):
        record = record.strip("\r\n")
        if not record:
            continue
        parts = record.split("\x1f")
        full_hash = parts[0].strip()
        if not full_hash:
            continue
        subject = parts[1].strip() if len(parts) > 1 else ""
        body = parts[2].strip() if len(parts) > 2 else ""
        commits.append(_parse_commit(full_hash, subject, body))
    return commits


def _format_commit(commit: dict, *, show_type: bool = False) -> str:
    subject = str(commit.get("subject") or commit.get("raw_subject") or "").strip()
    scope = commit.get("scope")
    if scope:
        subject = f"**{scope}**: {subject}"
    if show_type:
        commit_type = str(commit.get("type") or "other")
        subject = f"[{commit_type}] {subject}"
    short = str(commit.get("short") or str(commit.get("hash") or "")[:7])
    return f"- {subject} ({short})" if short else f"- {subject}"


def render_release_notes(version: str, commits: Sequence[dict], *, date: str | None = None) -> str:
    """生成 Markdown 发布说明（破坏性变更 / 新增 / 修复 / 其他）。"""
    normalized = normalize_version(version)
    release_date = date or _date.today().isoformat()
    lines = [
        f"# autodemo v{normalized} 发布说明",
        "",
        f"- 发布日期：{release_date}",
    ]
    if commits:
        lines.append(f"- 提交数量：{len(commits)}")
    lines.append("")
    if not commits:
        lines.extend(["## 变更", "", "- 无提交记录", ""])
        return "\n".join(lines).rstrip() + "\n"

    breaking = [item for item in commits if item.get("breaking")]
    if breaking:
        lines.extend(["## 破坏性变更", ""])
        lines.extend(_format_commit(item) for item in breaking)
        lines.append("")

    groups = [
        ("新增", lambda item: item.get("type") == "feat" and not item.get("breaking")),
        ("修复", lambda item: item.get("type") == "fix" and not item.get("breaking")),
        (
            "其他",
            lambda item: item.get("type") not in ("feat", "fix") and not item.get("breaking"),
        ),
    ]
    for title, predicate in groups:
        selected = [item for item in commits if predicate(item)]
        if not selected:
            continue
        lines.extend([f"## {title}", ""])
        show_type = title == "其他"
        lines.extend(_format_commit(item, show_type=show_type) for item in selected)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _merge_changelog(existing: str, version: str, notes: str, date: str) -> str:
    normalized = normalize_version(version)
    if any(
        match.group("version").lstrip("v") == normalized
        for match in _VERSION_HEADING_RE.finditer(existing or "")
    ):
        return existing
    body_lines = notes.strip().splitlines()
    if body_lines and body_lines[0].startswith("# "):
        body_lines = body_lines[1:]
    body = "\n".join(body_lines).strip()
    section = f"## v{normalized} - {date}\n\n{body}".rstrip()
    current = (existing or "").strip()
    if not current:
        return f"# 更新日志\n\n{section}\n"
    if current.startswith("# "):
        first, _, rest = current.partition("\n")
        rest = rest.lstrip("\n")
        if rest:
            return f"{first}\n\n{section}\n\n{rest}\n"
        return f"{first}\n\n{section}\n"
    return f"{section}\n\n{current}\n"


def update_changelog(
    path: str | Path,
    version: str,
    notes: str,
    *,
    date: str | None = None,
) -> bool:
    """将版本条目写入 CHANGELOG；同版本已存在时不重复写入，返回是否发生变更。"""
    target = Path(path)
    release_date = date or _date.today().isoformat()
    existing = target.read_text(encoding="utf-8") if target.is_file() else ""
    merged = _merge_changelog(existing, version, notes, release_date)
    if merged == existing:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(merged, encoding="utf-8", newline="\n")
    return True


def _resolve_path(root: Path, value: str | Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else root / path


def _collect_doc_files(
    root: Path, patterns: Sequence[str], *, strict: bool
) -> list[tuple[Path, Path]]:
    selected: dict[str, tuple[Path, Path]] = {}
    for pattern in patterns:
        has_glob = any(ch in pattern for ch in "*?[")
        if has_glob:
            matches = sorted(path for path in root.glob(pattern) if path.is_file())
        else:
            candidate = _resolve_path(root, pattern)
            matches = [candidate] if candidate.is_file() else []
        if strict and not matches:
            raise ValueError(f"未找到待归档文档：{pattern}")
        for path in matches:
            resolved = path.resolve()
            try:
                relative = resolved.relative_to(root)
            except ValueError as exc:
                raise ValueError(f"待归档文档必须位于仓库目录内：{pattern}") from exc
            selected[relative.as_posix()] = (resolved, relative)
    return [selected[key] for key in sorted(selected)]


def _parse_checksums(text: str) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for index, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        match = _CHECKSUM_RE.match(line)
        if not match:
            raise ValueError(f"校验和文件第 {index} 行格式非法：{line!r}")
        entries.append((match.group("digest"), match.group("path")))
    if not entries:
        raise ValueError("校验和文件为空")
    return entries


def verify_release_archive(source: str | Path) -> dict:
    """校验 docs 发布归档（目录或 zip）的清单、版本与逐文件 SHA-256。"""
    path = Path(source)
    if not path.exists():
        raise FileNotFoundError(f"发布归档不存在：{path}")
    checked = 0
    if path.is_dir():
        manifest_path = path / "release-manifest.json"
        checksums_path = path / "checksums.sha256"
        if not manifest_path.is_file():
            raise ValueError("归档缺少 release-manifest.json")
        if not checksums_path.is_file():
            raise ValueError("归档缺少 checksums.sha256")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        checksum_entries = _parse_checksums(checksums_path.read_text(encoding="utf-8"))
        listed: set[str] = set()
        for digest, relative in checksum_entries:
            target = path / relative
            if not target.is_file():
                raise ValueError(f"归档文件缺失：{relative}")
            actual = _sha256(target)
            if actual != digest:
                raise ValueError(f"归档文件校验失败：{relative}")
            listed.add(relative)
            checked += 1
        actual_files = {
            item.relative_to(path).as_posix()
            for item in path.rglob("*")
            if item.is_file() and item.name != "checksums.sha256"
        }
        extra = sorted(actual_files - listed)
        if extra:
            raise ValueError(f"归档包含未登记文件：{', '.join(extra[:5])}")
        version_text = (path / "VERSION").read_text(encoding="utf-8").strip()
    elif path.is_file():
        try:
            with zipfile.ZipFile(path) as archive:
                names = [name for name in archive.namelist() if not name.endswith("/")]
                checksum_names = [name for name in names if name.endswith("/checksums.sha256")]
                if not checksum_names:
                    raise ValueError("归档缺少 checksums.sha256")
                prefix = checksum_names[0].rsplit("/", 1)[0]
                checksum_entries = _parse_checksums(
                    archive.read(checksum_names[0]).decode("utf-8")
                )
                for digest, relative in checksum_entries:
                    member = f"{prefix}/{relative}"
                    try:
                        data = archive.read(member)
                    except KeyError as exc:
                        raise ValueError(f"归档文件缺失：{relative}") from exc
                    if _sha256_bytes(data) != digest:
                        raise ValueError(f"归档文件校验失败：{relative}")
                    checked += 1
                expected = {f"{prefix}/{relative}" for _, relative in checksum_entries}
                extra = sorted(set(names) - expected - {checksum_names[0]})
                if extra:
                    raise ValueError(f"归档包含未登记文件：{', '.join(extra[:5])}")
                manifest = json.loads(archive.read(f"{prefix}/release-manifest.json").decode("utf-8"))
                version_text = archive.read(f"{prefix}/VERSION").decode("utf-8").strip()
        except zipfile.BadZipFile as exc:
            raise ValueError(f"发布归档不是有效的 zip：{path}") from exc
    else:
        raise ValueError(f"不支持的发布归档路径：{path}")

    version = normalize_version(str(manifest.get("version") or ""))
    if manifest.get("kind") != RELEASE_KIND:
        raise ValueError(f"release-manifest.json kind 非法：{manifest.get('kind')!r}")
    if normalize_version(version_text) != version:
        raise ValueError(f"VERSION 与 manifest 版本不一致：{version_text} != {version}")
    if manifest.get("tag") != f"v{version}":
        raise ValueError(f"manifest tag 与版本不一致：{manifest.get('tag')!r}")
    return {
        "status": "ok",
        "kind": RELEASE_KIND,
        "version": version,
        "tag": manifest.get("tag"),
        "date": manifest.get("date"),
        "archive": str(path.resolve()),
        "checked_files": checked,
        "manifest": manifest,
        "exit_code": 0,
    }


def build_release(
    version: str | None = None,
    *,
    root: str | Path = ".",
    out_dir: str | Path = "dist",
    docs: Sequence[str] | None = None,
    since: str | None = None,
    changelog: str | Path | None = None,
    notes: str | Path | None = None,
    update_version: bool = False,
    write_changelog: bool = True,
    commits: Sequence[dict] | None = None,
    release_date: str | None = None,
) -> dict:
    """生成发布说明、更新 CHANGELOG 并把项目文档归档为自校验 zip。"""
    root_path = Path(root).resolve()
    project_version = read_project_version(root_path)
    if version is None or str(version).strip() == "":
        normalized = project_version
    else:
        normalized = normalize_version(version)
    if normalized != project_version and not update_version:
        raise ValueError(
            f"版本号 {normalized} 与项目当前版本 {project_version} 不一致；"
            "如需同步更新项目版本请加 --update-version"
        )
    written_versions = write_project_version(root_path, normalized) if update_version else []
    date_text = release_date or _date.today().isoformat()

    if commits is None:
        commit_list = collect_commits(root_path, since=since)
    else:
        commit_list = [dict(item) for item in commits]
    previous_tag = since or _latest_tag(root_path)
    head_commit = _head_commit(root_path)
    notes_text = render_release_notes(normalized, commit_list, date=date_text)

    changelog_path = _resolve_path(root_path, changelog or DEFAULT_CHANGELOG)
    existing_changelog = (
        changelog_path.read_text(encoding="utf-8") if changelog_path.is_file() else ""
    )
    merged_changelog = _merge_changelog(existing_changelog, normalized, notes_text, date_text)
    changelog_changed = merged_changelog != existing_changelog
    if write_changelog and changelog_changed:
        changelog_path.parent.mkdir(parents=True, exist_ok=True)
        changelog_path.write_text(merged_changelog, encoding="utf-8", newline="\n")

    out_path = _resolve_path(root_path, out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    notes_path = _resolve_path(root_path, notes) if notes else out_path / "RELEASE_NOTES.md"
    notes_path.parent.mkdir(parents=True, exist_ok=True)
    notes_path.write_text(notes_text, encoding="utf-8", newline="\n")

    stage_name = f"autodemo-v{normalized}"
    stage = out_path / stage_name
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    patterns = list(docs) if docs is not None else list(DEFAULT_DOC_PATTERNS)
    doc_sources = _collect_doc_files(root_path, patterns, strict=docs is not None)
    for source, relative in doc_sources:
        if relative.as_posix() in _RESERVED_PATHS:
            continue
        destination = stage / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)

    (stage / "VERSION").write_text(f"{normalized}\n", encoding="utf-8", newline="\n")
    (stage / "CHANGELOG.md").write_text(merged_changelog, encoding="utf-8", newline="\n")
    (stage / "RELEASE_NOTES.md").write_text(notes_text, encoding="utf-8", newline="\n")

    file_entries: list[dict] = []
    for item in sorted(stage.rglob("*")):
        if not item.is_file():
            continue
        relative = item.relative_to(stage).as_posix()
        file_entries.append(
            {
                "path": relative,
                "size": item.stat().st_size,
                "sha256": _sha256(item),
            }
        )

    features = sum(1 for item in commit_list if item.get("type") == "feat")
    fixes = sum(1 for item in commit_list if item.get("type") == "fix")
    breaking = sum(1 for item in commit_list if item.get("breaking"))
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "kind": RELEASE_KIND,
        "version": normalized,
        "tag": f"v{normalized}",
        "date": date_text,
        "created_at": _now(),
        "commit": head_commit,
        "previous_tag": previous_tag,
        "summary": {
            "commits": len(commit_list),
            "features": features,
            "fixes": fixes,
            "breaking": breaking,
        },
        "entrypoints": {
            "release_notes": "RELEASE_NOTES.md",
            "changelog": "CHANGELOG.md",
            "version": "VERSION",
        },
        "files": file_entries,
    }
    manifest_path = stage / "release-manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    checksum_lines: list[str] = []
    for item in sorted(stage.rglob("*")):
        if not item.is_file():
            continue
        relative = item.relative_to(stage).as_posix()
        checksum_lines.append(f"{_sha256(item)}  {relative}")
    checksums_path = stage / "checksums.sha256"
    checksums_path.write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")

    archive_path = out_path / f"{stage_name}-docs.zip"
    if archive_path.exists():
        archive_path.unlink()
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(stage.rglob("*")):
            if not item.is_file():
                continue
            relative = item.relative_to(stage).as_posix()
            archive.write(item, f"{stage_name}/{relative}")

    verification = verify_release_archive(archive_path)
    total_files = sum(1 for item in stage.rglob("*") if item.is_file())
    return {
        "status": "ok",
        "schema_version": SCHEMA_VERSION,
        "kind": RELEASE_KIND,
        "version": normalized,
        "tag": f"v{normalized}",
        "date": date_text,
        "commit": head_commit,
        "previous_tag": previous_tag,
        "commits": {
            "total": len(commit_list),
            "features": features,
            "fixes": fixes,
            "breaking": breaking,
        },
        "release_notes": str(notes_path.resolve()),
        "changelog": str(changelog_path.resolve()),
        "changelog_updated": bool(write_changelog and changelog_changed),
        "version_updated": bool(written_versions),
        "version_files": written_versions,
        "archive_dir": str(stage.resolve()),
        "archive": str(archive_path.resolve()),
        "manifest": str(manifest_path.resolve()),
        "checksums": str(checksums_path.resolve()),
        "doc_files": len(file_entries),
        "file_count": total_files,
        "archive_sha256": _sha256(archive_path),
        "archive_size": archive_path.stat().st_size,
        "verified": verification["status"] == "ok",
        "verified_files": verification["checked_files"],
        "exit_code": 0,
    }
