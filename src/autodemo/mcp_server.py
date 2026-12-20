"""MCP stdio server: expose the autodemo pipeline to Agents over JSON-RPC.

Tools wrap the CLI's JSON reports; the server itself never writes demo YAML,
so Agents always own the patch. See skills/autodemo/SKILL.md for the workflow.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import io
import json
from pathlib import Path
from typing import Iterable

try:
    from mcp.server.fastmcp import FastMCP
except ImportError as exc:  # pragma: no cover - environment without optional dep
    raise SystemExit(
        "未安装 MCP SDK，请先执行：pip install \"mcp>=1.0,<2\" "
        "（或在 requirements 中加入 optional-dependencies.mcp）"
    ) from exc

from .bundle import DEFAULT_VERSION, distribute_packages as _distribute_packages
from .cli import _failed_shot_ids, main as cli_main
from .knowledge import DEFAULT_TOPIC, get_guide as _get_guide, list_topics as _list_topics
from .voices import DEFAULT_VOICE, list_voices as _list_voices
from .reporting import SUGGESTED_ACTIONS
from .schema import SUPPORTED_ACTIONS, load_demo

mcp = FastMCP(
    "autodemo",
    instructions=(
        "autodemo 演示视频质检与构建工具集。"
        "固定闭环：validate_demo → run_shot/get_run_report → get_failure_evidence 或 "
        "diagnose_quality_findings → 修改 YAML → run_build/rerun_failed_shots。"
        "写或改 YAML 前先调用 get_knowledge 读取分镜设计、旁白叙事、系列规划、数据准备、交互踩坑与发布验收清单知识包；"
        "需要切换配音音色时先用 list_voices 查看可用男女声。"
        "所有产出均为 JSON；失败时先读证据再提补丁。"
    ),
)


def _run_cli(argv: list[str]) -> dict:
    """以 --json 方式执行 CLI 子命令，返回 JSON 结果与退出码。"""
    argv = [*argv, "--json"]
    out = io.StringIO()
    err = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_main(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        if not isinstance(exc.code, int) and str(exc):
            err.write(str(exc))
    payload = None
    text = out.getvalue().strip()
    if text:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = None
    if isinstance(payload, dict):
        result: dict = payload
    else:
        result = {"status": "ok" if code == 0 else "failed", "output": text}
    result["exit_code"] = code
    if err.getvalue().strip():
        result["stderr"] = err.getvalue().strip()[-2000:]
    return result


def _default_work(demo: str, work: str | None) -> Path:
    """默认工作目录放在 demo 旁边，避免外部 Agent 把产物散落到各处。"""
    return Path(work).expanduser().resolve() if work else Path(demo).expanduser().parent / "build_demo"


def _report_path(report: str | None, work: str | None) -> Path:
    return Path(report).expanduser().resolve() if report else _default_work("x", work) / "report.json"


def _load_report(report: str | None, work: str | None) -> dict | None:
    path = _report_path(report, work)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _kind(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:
        return "screenshot"
    if suffix == ".html":
        return "dom"
    if suffix == ".json":
        return "json"
    if suffix in {".log", ".txt"}:
        return "log"
    return "other"


def _evidence_files(root: Path, *, max_bytes: int = 20000) -> list[dict]:
    """列出证据文件的大小与文本预览，供外部 Agent 排障。"""
    files: list[dict] = []
    if not root.is_dir():
        return files
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        item = {
            "path": str(path.resolve()),
            "name": path.name,
            "relative": str(path.relative_to(root)),
            "size": path.stat().st_size,
            "kind": _kind(path),
        }
        if item["kind"] in {"log", "json"} and item["size"] <= max_bytes:
            try:
                item["preview"] = path.read_text(encoding="utf-8", errors="replace")[:1500]
            except OSError:
                pass
        files.append(item)
    return files


@mcp.tool(name="list_voices")
def list_voices_tool(locale: str = "", gender: str = "") -> dict:
    """列出可用配音音色（默认 zh-CN-YunxiNeural 男声；写 YAML 的 demo.voice 切换，如 zh-CN-XiaoxiaoNeural 女声）。"""
    voices = _list_voices(locale=locale or None, gender=gender or None)
    return {"status": "ok", "default": DEFAULT_VOICE, "voices": voices}


@mcp.tool(name="get_knowledge")
def get_knowledge(topic: str = DEFAULT_TOPIC) -> dict:
    """读取产品内置知识包（分镜设计、旁白叙事、系列级规划、演示数据准备、录制环境准备、交互踩坑、发布验收清单）。

    写或修改 demo.yaml 前先读一次；topic="list" 列出全部主题。
    """
    if topic in ("", "list"):
        return {"status": "ok", "topics": _list_topics()}
    try:
        guide = _get_guide(topic)
    except Exception as exc:
        return {
            "error": {
                "code": _error_code(exc),
                "message": str(exc),
                "type": type(exc).__name__,
            }
        }
    return {"status": "ok", **guide}


@mcp.tool(name="validate_demo")
def validate_demo(demo: str, context: str | None = None) -> dict:
    """校验 demo.yaml（镜头、选择器、quality 配置），返回镜头清单与质检阈值。"""
    try:
        spec = load_demo(demo, context)
    except Exception as exc:
        return {
            "valid": False,
            "error": {
                "code": _error_code(exc),
                "message": str(exc),
                "type": type(exc).__name__,
            },
        }
    return {
        "valid": True,
        "demo": spec.name,
        "platform": spec.platform,
        "base_url": spec.base_url,
        "voice": spec.voice,
        "shot_count": len(spec.shots),
        "shot_ids": [shot.id for shot in spec.shots],
        "quality": dataclasses.asdict(spec.quality),
    }


def _error_code(exc: BaseException) -> str:
    from .reporting import classify_error

    return classify_error(exc)


@mcp.tool(name="list_shots")
def list_shots(demo: str, context: str | None = None) -> dict:
    """列出每个镜头的索引、旁白、动作清单与 fresh_context 标记。"""
    try:
        spec = load_demo(demo, context)
    except Exception as exc:
        return {
            "error": {
                "code": _error_code(exc),
                "message": str(exc),
                "type": type(exc).__name__,
            }
        }
    return {
        "demo": spec.name,
        "shots": [
            {
                "index": index,
                "id": shot.id,
                "narration": shot.narration,
                "step_count": len(shot.steps),
                "actions": [
                    next((key for key in step if key in SUPPORTED_ACTIONS), "unknown")
                    for step in shot.steps
                ],
                "fresh_context": shot.fresh_context,
            }
            for index, shot in enumerate(spec.shots, 1)
        ],
    }


def _materials_ready(work: Path, demo) -> bool:
    shots_dir = work / "shots"
    audio_dir = work / "audio"
    for idx, shot in enumerate(demo.shots, 1):
        stem = f"{idx:02d}-{shot.id}"
        if not any((shots_dir / f"{stem}{suffix}").exists() for suffix in (".webm", ".mp4")):
            return False
        if not (audio_dir / f"{stem}.mp3").exists():
            return False
    return True


@mcp.tool(name="run_shot")
def run_shot(
    demo: str,
    shot_id: str,
    work: str | None = None,
    context: str | None = None,
    force: bool = False,
    compose: bool = True,
) -> dict:
    """单镜头执行：录制 + 配音；素材齐全时直接走 build --only 合成并质检。"""
    spec = load_demo(demo, context)
    if shot_id not in {shot.id for shot in spec.shots}:
        raise ValueError(f"demo 中不存在镜头 id: {shot_id}")
    work_path = _default_work(demo, work)
    argv_prefix = [demo, "--context", context] if context else [demo]
    if not _materials_ready(work_path, spec) or not compose:
        record = _run_cli(["record", *argv_prefix, "--out", str(work_path / "shots"), "--only", shot_id] + (["--force"] if force else []))
        voice = _run_cli(["voice", *argv_prefix, "--out", str(work_path / "audio"), "--only", shot_id] + (["--force"] if force else []))
        return {
            "shot_id": shot_id,
            "mode": "record+voice",
            "record": record,
            "voice": voice,
            "composed": False,
            "note": "其余镜头素材缺失，仅录制/配音；补齐素材后可 run_build --only",
        }
    build = _run_cli(
        [
            "build",
            *argv_prefix,
            "--work",
            str(work_path),
            "--only",
            shot_id,
            "--report",
            str(work_path / "report.json"),
        ]
        + (["--force"] if force else [])
    )
    return {
        "shot_id": shot_id,
        "mode": "build",
        "build": build,
        "composed": build.get("exit_code") == 0,
    }


@mcp.tool(name="run_build")
def run_build(
    demo: str,
    work: str | None = None,
    context: str | None = None,
    out: str | None = None,
    burn: bool = False,
    only: list[str] | None = None,
    force: bool = False,
    retry_failed: bool = False,
) -> dict:
    """全流程构建：录制 + 配音 + 字幕 + 合成 + 质检，返回报告并写 JSON。"""
    argv_prefix = [demo, "--context", context] if context else [demo]
    argv = ["build", *argv_prefix, "--work", str(_default_work(demo, work))]
    if out:
        argv += ["--out", out]
    if burn:
        argv.append("--burn")
    if only:
        argv += ["--only", ",".join(only)]
    if force:
        argv.append("--force")
    if retry_failed:
        argv.append("--retry-failed")
    argv += ["--report", str(_default_work(demo, work) / "report.json")]
    return _run_cli(argv)


@mcp.tool(name="get_run_report")
def get_run_report(work: str | None = None, report: str | None = None) -> dict:
    """读取上次构建报告 JSON（含失败报告与 findings）。

    报告里带 `studio` 提示：生成的视频可用审片台查看（autodemo studio --root <仓库根>，
    浏览器打开 http://127.0.0.1:8899）；agent 清点产物用 `--json` 只输出索引。
    """
    path = _report_path(report, work)
    data = _load_report(report, work)
    if data is None:
        return {"found": False, "path": str(path), "message": "报告不存在或无法解析"}
    failure_context_path = path.parent / "failure-context.json"
    return {
        "found": True,
        "path": str(path),
        "studio": {
            "command": f"autodemo studio --root {path.parent.parent}",
            "url": "http://127.0.0.1:8899",
            "note": "生成好的视频用审片台查看（浏览器界面）；agent 清点产物用 --json 只输出索引 JSON 不启动服务。",
        },
        "failure_context": str(failure_context_path) if failure_context_path.is_file() else None,
        "report": data,
    }


@mcp.tool(name="get_failure_evidence")
def get_failure_evidence(
    work: str | None = None,
    report: str | None = None,
    shot_id: str | None = None,
) -> dict:
    """读取失败报告与证据目录（截图/DOM/console/网络），返回证据清单与文本预览。"""
    data = _load_report(report, work) or {}
    evidence_root = data.get("evidence")
    root = Path(evidence_root) if evidence_root else _default_work("x", work) / "evidence"
    files = _evidence_files(root)
    if shot_id:
        files = [item for item in files if Path(item["path"]).parent.name == shot_id]
    filtered_findings = [
        finding
        for finding in data.get("findings") or []
        if shot_id is None or finding.get("shot_id") == shot_id
    ]
    return {
        "report_path": str(_report_path(report, work)),
        "evidence_root": str(root),
        "evidence_files": files,
        "findings": filtered_findings,
        "error": data.get("error"),
        "failed_shots": data.get("failed_shots")
        or [
            entry
            for entry in data.get("shots") or []
            if entry.get("status") in {"failed", "error"} or entry.get("error")
        ],
    }


@mcp.tool(name="diagnose_quality_findings")
def diagnose_quality_findings(work: str | None = None, report: str | None = None) -> dict:
    """汇总报告 findings，按错误类别分组并给出证据存在性检查。"""
    data = _load_report(report, work) or {}
    findings = data.get("findings") or []
    by_code: dict[str, list[dict]] = {}
    severity_counts: dict[str, int] = {}
    for finding in findings:
        code = str(finding.get("code", "UNKNOWN"))
        item = dict(finding)
        if not item.get("suggested_action"):
            item["suggested_action"] = SUGGESTED_ACTIONS.get(code, SUGGESTED_ACTIONS["UNKNOWN"])
        if item["evidence"]:
            missing = [
                path
                for path in item["evidence"]
                if not Path(path).is_file()
            ]
            if missing:
                item["evidence_missing"] = missing
        by_code.setdefault(code, []).append(item)
        severity_counts[item.get("severity", "error")] = severity_counts.get(
            item.get("severity", "error"), 0
        ) + 1
    return {
        "report_path": str(_report_path(report, work)),
        "has_errors": bool(severity_counts.get("error") or severity_counts.get("fatal")),
        "severity_counts": severity_counts,
        "by_code": by_code,
        "total": len(findings),
    }


@mcp.tool(name="rerun_failed_shots")
def rerun_failed_shots(
    demo: str,
    work: str | None = None,
    context: str | None = None,
    report: str | None = None,
    force: bool = False,
) -> dict:
    """读取上次报告，只重跑失败镜头；其余素材按缓存键复用。"""
    spec = load_demo(demo, context)
    report_path = _report_path(report, work)
    if not report_path.is_file():
        return {
            "status": "failed",
            "message": f"未找到上次构建报告：{report_path}，无法重跑失败镜头",
        }
    try:
        failed_ids = _failed_shot_ids(report_path, spec)
    except ValueError as exc:
        return {"status": "failed", "message": str(exc)}
    if not failed_ids:
        return {
            "status": "ok",
            "message": "上次报告中没有失败镜头，无需重跑",
            "failed_shot_ids": [],
        }
    argv_prefix = [demo, "--context", context] if context else [demo]
    build = _run_cli(
        [
            "build",
            *argv_prefix,
            "--work",
            str(_default_work(demo, work)),
            "--retry-failed",
            "--report",
            str(report_path),
        ]
        + (["--force"] if force else [])
    )
    return {
        "status": "ok" if build.get("exit_code") == 0 else "failed",
        "failed_shot_ids": failed_ids,
        "build": build,
    }


@mcp.tool()
def export_artifacts(
    demo: str,
    work: str | None = None,
    out: str | None = None,
    title: str | None = None,
    subtitle: str | None = None,
) -> dict:
    """导出多格式产物：PPTX、封面、关键帧、图文卡片、manifest.json 与完整文字稿。"""
    argv = ["export", demo]
    if work:
        argv += ["--work", work]
    if out:
        argv += ["--out", out]
    if title:
        argv += ["--title", title]
    if subtitle:
        argv += ["--subtitle", subtitle]
    return _run_cli(argv)


@mcp.tool()
def run_build_all(
    demos: list[str],
    work_root: str | None = None,
    out_dir: str | None = None,
    burn: bool = False,
    artifacts: bool = False,
    continue_on_error: bool = True,
    report: str | None = None,
) -> dict:
    """批量构建多个 demo.yaml（目录或 glob），汇总成功、失败、复用、质检与时长。"""
    argv = ["build-all", *demos]
    if work_root:
        argv += ["--work-root", work_root]
    if out_dir:
        argv += ["--out-dir", out_dir]
    if burn:
        argv.append("--burn")
    if artifacts:
        argv.append("--artifacts")
    if not continue_on_error:
        argv.append("--continue-on-error")
    if report:
        argv += ["--report", report]
    return _run_cli(argv)


@mcp.tool(name="package_deliverables")
def package_deliverables(
    demo: str,
    work: str | None = None,
    report: str | None = None,
    out_dir: str | None = None,
    artifacts: str | None = None,
    no_artifacts: bool = False,
    video: str | None = None,
    burned: str | None = None,
    srt: str | None = None,
    title: str | None = None,
    subtitle: str | None = None,
    version: str = DEFAULT_VERSION,
    dist_dir: str | None = None,
    base_url: str | None = None,
) -> dict:
    """打包最终交付物（zip + manifest + 校验和 + 离线演示页），可选同时分发。"""
    argv = ["package", demo, "--version", version]
    if work:
        argv += ["--work", work]
    if report:
        argv += ["--report", report]
    if out_dir:
        argv += ["--out-dir", out_dir]
    if artifacts:
        argv += ["--artifacts", artifacts]
    if no_artifacts:
        argv.append("--no-artifacts")
    if video:
        argv += ["--video", video]
    if burned:
        argv += ["--burned", burned]
    if srt:
        argv += ["--srt", srt]
    if title:
        argv += ["--title", title]
    if subtitle:
        argv += ["--subtitle", subtitle]
    if dist_dir:
        argv += ["--dist-dir", dist_dir]
    if base_url:
        argv += ["--base-url", base_url]
    return _run_cli(argv)


@mcp.tool(name="distribute_deliverables")
def distribute_deliverables(
    packages: list[str],
    to: str,
    base_url: str | None = None,
) -> dict:
    """将已有交付包 zip 复制到分发目录，更新 distribution.json 与 distribution.html。"""
    argv = ["distribute", *packages, "--to", to]
    if base_url:
        argv += ["--base-url", base_url]
    return _run_cli(argv)


@mcp.tool(name="run_ci")
def run_ci_tool(
    demos: list[str],
    work_root: str | None = None,
    out_dir: str | None = None,
    version: str | None = None,
    context: str | None = None,
    burn: bool = True,
    artifacts: bool = True,
    fail_on_findings: bool = False,
    dist_dir: str | None = None,
    base_url: str | None = None,
    report: str | None = None,
    summary: str | None = None,
    evidence: str | None = None,
) -> dict:
    """CI 流水线：批量构建并打包 demo，产出 CI 报告、待修复清单与失败证据包。"""
    argv = ["ci", *demos]
    if work_root:
        argv += ["--work-root", work_root]
    if out_dir:
        argv += ["--out-dir", out_dir]
    if version:
        argv += ["--version", version]
    if context:
        argv += ["--context", context]
    if not burn:
        argv.append("--no-burn")
    if not artifacts:
        argv.append("--no-artifacts")
    if fail_on_findings:
        argv.append("--fail-on-findings")
    if dist_dir:
        argv += ["--dist-dir", dist_dir]
    if base_url:
        argv += ["--base-url", base_url]
    if report:
        argv += ["--report", report]
    if summary:
        argv += ["--summary", summary]
    if evidence:
        argv += ["--evidence", evidence]
    return _run_cli(argv)


@mcp.tool(name="prepare_release")
def prepare_release_tool(
    version: str | None = None,
    out_dir: str | None = None,
    root: str | None = None,
    docs: list[str] | None = None,
    since: str | None = None,
    changelog: str | None = None,
    notes: str | None = None,
    update_version: bool = False,
    write_changelog: bool = True,
) -> dict:
    """生成发布说明与文档归档；可选同步项目版本号。"""
    argv = ["release"]
    if version:
        argv += ["--version", version]
    if out_dir:
        argv += ["--out-dir", out_dir]
    if root:
        argv += ["--root", root]
    if docs:
        argv += ["--docs", *docs]
    if since:
        argv += ["--since", since]
    if changelog:
        argv += ["--changelog", changelog]
    if notes:
        argv += ["--notes", notes]
    if update_version:
        argv.append("--update-version")
    if not write_changelog:
        argv.append("--no-write-changelog")
    return _run_cli(argv)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="autodemo-mcp", description="autodemo MCP Server（stdio）")
    parser.add_argument(
        "--transport", default="stdio",
        choices=["stdio", "sse", "streamable-http"],
        help="传输方式，默认 stdio",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    mcp.run(transport=args.transport)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
