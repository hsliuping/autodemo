"""M10：CI 流水线编排。

把 ``build-all`` 的批量构建结果转成 CI 可消费的交付包、待修复清单和证据包：
构建成功的 demo 逐个调用 ``package_demo``，失败的 demo 把 report、failure-context
与 evidence 目录打进 ``ci-evidence.zip``，最后生成 ``ci-report.json`` 与
``ci-summary.md``。CLI ``ci`` 与 MCP ``run_ci`` 都复用本模块。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

from . import __version__
from .bundle import distribute_packages, package_demo

SCHEMA_VERSION = 1
CI_KIND = "autodemo-ci"
DEFAULT_VERSION = f"{__version__}-ci"
_SAFE_COMPONENT_RE = re.compile(r"[^\w.-]+")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _md_escape(value) -> str:
    text = "" if value is None else str(value)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _safe_component(value: str) -> str:
    cleaned = _SAFE_COMPONENT_RE.sub("_", value).strip("._") or "demo"
    return cleaned[:80]


def _failure_suggestions(report_path: Path | None) -> list[str]:
    if report_path is None:
        return []
    context_path = report_path.parent / "failure-context.json"
    if not context_path.is_file():
        return []
    try:
        context = _read_json(context_path)
    except (OSError, json.JSONDecodeError):
        return []
    actions = context.get("suggested_actions")
    return [str(item) for item in actions if isinstance(item, str)] if isinstance(actions, list) else []


def _collect_evidence_entries(item: dict) -> list[tuple[str, Path | None, bytes | None]]:
    """返回 (zip 内相对路径, 磁盘文件, 内存字节) 列表，用于失败证据包。"""
    demo = _safe_component(str(item.get("demo") or "demo"))
    report_value = item.get("report")
    report_path = Path(report_value) if report_value else None
    entries: list[tuple[str, Path | None, bytes | None]] = []
    if report_path is not None and report_path.is_file():
        entries.append((f"{demo}/report.json", report_path, None))
        context_path = report_path.parent / "failure-context.json"
        if context_path.is_file():
            entries.append((f"{demo}/failure-context.json", context_path, None))
    else:
        error = item.get("error") or {"message": "报告文件不存在"}
        entries.append(
            (
                f"{demo}/error.json",
                None,
                json.dumps(error, ensure_ascii=False, indent=2).encode("utf-8"),
            )
        )
    report = {}
    if report_path is not None and report_path.is_file():
        try:
            report = _read_json(report_path)
        except (OSError, json.JSONDecodeError):
            report = {}
    evidence_value = report.get("evidence")
    evidence_dir = Path(evidence_value) if evidence_value else (report_path.parent if report_path else None)
    if evidence_dir is not None and evidence_dir.is_dir():
        for path in sorted(evidence_dir.rglob("*")):
            if path.is_file():
                entries.append(
                    (f"{demo}/evidence/{path.relative_to(evidence_dir).as_posix()}", path, None)
                )
    return entries


def _render_summary(report: dict) -> str:
    summary = report["summary"]
    lines = [
        "# autodemo CI 报告",
        "",
        f"- 状态：{report['status']}",
        f"- Demo：{summary['total']} 个，成功 {summary['ok']}，失败 {summary['failed']}，"
        f"交付包 {summary['packages']} 个",
        f"- findings：{summary['findings']}；待审片：{len(report['pending_review'])} 项",
        f"- 报告：{report['report']}",
        f"- 摘要：{report['summary_markdown']}",
    ]
    if report.get("evidence_archive"):
        lines.append(f"- 证据包：{report['evidence_archive']}（SHA-256 {report['evidence_sha256']}）")
    if report.get("distribution"):
        lines.append(f"- 分发目录：{report['distribution']['dist_dir']}（{report['distribution']['html']}）")
    lines += ["", "## Demo 结果", "", "| Demo | 状态 | 时长(s) | findings | 交付包 |", "|---|---:|---:|---:|---|"]
    for item in report["items"]:
        package = item.get("package") or {}
        archive = package.get("archive") if isinstance(package, dict) else None
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_escape(item.get("demo")),
                    _md_escape(item.get("status")),
                    _md_escape(item.get("duration")),
                    _md_escape(item.get("findings_count")),
                    _md_escape(archive),
                ]
            )
            + " |"
        )
    checklist = report["failure_checklist"]
    lines += ["", "## 待修复清单", ""]
    if not checklist["failed_demos"] and not checklist["findings"]:
        lines.append("无。")
    for item in checklist["failed_demos"]:
        lines.append(f"- [ ] {_md_escape(item.get('demo'))}：{_md_escape(item.get('error'))}")
    for finding in checklist["findings"]:
        severity = _md_escape(finding.get("severity"))
        lines.append(
            f"- [ ] {_md_escape(finding.get('demo'))}/{_md_escape(finding.get('shot_id')) or '整体'} "
            f"[{severity}] {_md_escape(finding.get('code'))}：{_md_escape(finding.get('message'))}"
        )
    if checklist["suggested_actions"]:
        lines += ["", "### 建议动作", ""]
        lines.extend(f"- {_md_escape(action)}" for action in checklist["suggested_actions"])
    return "\n".join(lines) + "\n"


def run_ci(
    demos: Sequence[str],
    *,
    work_root: str | Path = "ci_work",
    out_dir: str | Path = "dist",
    version: str = DEFAULT_VERSION,
    context: str | None = None,
    burn: bool = True,
    artifacts: bool = True,
    fail_on_findings: bool = False,
    distribution_dir: str | Path | None = None,
    base_url: str | None = None,
    report_path: str | Path | None = None,
    summary_path: str | Path | None = None,
    evidence_archive: str | Path | None = None,
    build_runner: Callable[[argparse.Namespace], dict] | None = None,
) -> dict:
    """批量构建并打包 demo，产出 CI 报告、待修复清单与证据包。"""
    from .cli import _build_all, _discover_demos
    from .schema import load_demo

    if not demos:
        raise ValueError("至少需要一个 demo.yaml 路径或目录/glob")
    resolved_demos = _discover_demos([str(value) for value in demos])
    work_root_path = Path(work_root)
    out_dir_path = Path(out_dir)
    report_file = Path(report_path) if report_path else work_root_path / "ci-report.json"
    summary_file = Path(summary_path) if summary_path else work_root_path / "ci-summary.md"
    evidence_file = Path(evidence_archive) if evidence_archive else out_dir_path / "ci-evidence.zip"
    packages_dir = out_dir_path / "packages"
    packages_dir.mkdir(parents=True, exist_ok=True)
    report_file.parent.mkdir(parents=True, exist_ok=True)
    summary_file.parent.mkdir(parents=True, exist_ok=True)
    evidence_file.parent.mkdir(parents=True, exist_ok=True)

    build_args = argparse.Namespace(
        demos=[str(path) for path in resolved_demos],
        work_root=str(work_root_path),
        out_dir=str(out_dir_path),
        context=context,
        burn=burn,
        artifacts=artifacts,
        continue_on_error=True,
        report=None,
        json=True,
    )
    build_report = build_runner(build_args) if build_runner is not None else _build_all(build_args)
    if not isinstance(build_report, dict):
        raise ValueError("构建编排器未返回 JSON 报告")

    items: list[dict] = []
    packages: list[dict] = []
    failures: list[dict] = []
    evidence_entries: list[tuple[str, Path | None, bytes | None]] = []
    findings: list[dict] = []

    for item in build_report.get("items") or []:
        if not isinstance(item, dict):
            continue
        record = dict(item)
        demo_name = str(item.get("demo") or "demo")
        record["findings_count"] = item.get("findings_count", 0)
        if item.get("status") == "ok":
            package_result = None
            package_error = None
            try:
                demo_obj = load_demo(str(item.get("yaml")))
                package_result = package_demo(
                    demo_obj,
                    work=str(Path(item["report"]).parent),
                    out_dir=str(packages_dir),
                    version=version,
                    video=item.get("output"),
                    with_artifacts=artifacts,
                )
                packages.append(
                    {
                        "demo": demo_name,
                        "version": package_result["version"],
                        "archive": package_result["archive"],
                        "sha256": package_result["sha256"],
                        "size": package_result["size"],
                    }
                )
                record["package"] = {
                    "archive": package_result["archive"],
                    "manifest": package_result["manifest"],
                    "checksums": package_result["checksums"],
                    "sha256": package_result["sha256"],
                }
            except (OSError, ValueError, KeyError) as exc:
                package_error = str(exc)
                failures.append({"demo": demo_name, "stage": "package", "error": package_error})
            if package_error is not None:
                record["status"] = "failed"
                record["error"] = {"code": "PACKAGE", "message": package_error}
        else:
            report_file_path = Path(item["report"]) if item.get("report") else None
            if report_file_path is not None and report_file_path.is_file():
                try:
                    detail = _read_json(report_file_path)
                    record["error"] = detail.get("error") or item.get("error") or {"message": "构建失败"}
                except (OSError, json.JSONDecodeError):
                    record["error"] = item.get("error") or {"message": "构建失败"}
            failures.append(
                {
                    "demo": demo_name,
                    "stage": "build",
                    "error": str((record.get("error") or {}).get("message") if isinstance(record.get("error"), dict) else record.get("error")),
                }
            )
            evidence_entries.extend(_collect_evidence_entries(item))
        items.append(record)
        item_report_path = Path(item["report"]) if item.get("report") else None
        if item_report_path is not None and item_report_path.is_file():
            try:
                for finding in _read_json(item_report_path).get("findings") or []:
                    if isinstance(finding, dict):
                        findings.append(
                            {
                                "demo": demo_name,
                                "shot_id": finding.get("shot_id"),
                                "code": finding.get("code"),
                                "severity": finding.get("severity"),
                                "message": finding.get("message"),
                            }
                        )
            except (OSError, json.JSONDecodeError):
                pass

    failed_count = sum(1 for item in items if item["status"] != "ok")
    if failed_count == 0:
        status = "ok"
    elif failed_count == len(items):
        status = "failed"
    else:
        status = "partial"
    if fail_on_findings and findings:
        status = "failed"

    suggested_actions: list[str] = []
    for item in items:
        if item["status"] == "ok":
            continue
        report_file_path = Path(item["report"]) if item.get("report") else None
        suggested_actions.extend(_failure_suggestions(report_file_path))
    suggested_actions = list(dict.fromkeys(suggested_actions))

    distribution = None
    if distribution_dir and packages:
        distribution = distribute_packages(
            [entry["archive"] for entry in packages],
            distribution_dir,
            base_url=base_url,
        )

    evidence_sha256 = None
    evidence_size = None
    if evidence_entries:
        with zipfile.ZipFile(evidence_file, "w", zipfile.ZIP_DEFLATED) as archive:
            for relative, source, data in evidence_entries:
                if source is not None:
                    archive.write(source, relative)
                else:
                    archive.writestr(relative, data or b"")
        evidence_sha256 = _sha256(evidence_file)
        evidence_size = evidence_file.stat().st_size

    summary = {
        "total": len(items),
        "ok": sum(1 for item in items if item["status"] == "ok"),
        "failed": failed_count,
        "packages": len(packages),
        "findings": len(findings),
        "pending_review": len(findings),
        "distribution": distribution is not None,
        "evidence": bool(evidence_entries),
        "fail_on_findings": fail_on_findings,
    }
    report = {
        "schema_version": SCHEMA_VERSION,
        "kind": CI_KIND,
        "version": version,
        "status": status,
        "summary": summary,
        "items": items,
        "packages": packages,
        "failures": failures,
        "pending_review": findings,
        "failure_checklist": {
            "failed_demos": failures,
            "findings": findings,
            "suggested_actions": suggested_actions,
        },
        "evidence_archive": str(evidence_file.resolve()) if evidence_entries else None,
        "evidence_sha256": evidence_sha256,
        "evidence_size": evidence_size,
        "distribution": distribution,
        "report": str(report_file.resolve()),
        "summary_markdown": str(summary_file.resolve()),
        "exit_code": 0 if status == "ok" else 1,
        "created_at": _now(),
    }
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary_file.write_text(_render_summary(report), encoding="utf-8")
    return report
