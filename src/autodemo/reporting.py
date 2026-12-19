"""Unified machine-readable reports, error classification and failure context."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SUGGESTED_ACTIONS = {
    "SELECTOR": "检查选择器/控件定位条件，查看 evidence 中的截图、DOM 或窗口列表，修正 YAML 后重跑该镜头",
    "TIMEOUT": "确认页面/控件是否加载完成，必要时增加 wait_for/win_wait 或提高 timeout（毫秒）",
    "NAVIGATION": "检查 base_url、路由与网络连通性，确认 --context 中的地址正确",
    "VALIDATION": "按报错修正 YAML 或上下文配置",
    "TOOL": "安装缺失依赖（ffmpeg / playwright 等）或设置 AUTODEMO_*_BIN 环境变量",
    "DESKTOP": "确认目标窗口已启动且可见，检查 desktop.size、DPI 缩放与窗口枚举信息",
    "ENVIRONMENT": "按 preflight 失败项准备环境：启动服务/端口、导出环境变量、准备文件或修正 base_url 后重跑；这不是选择器问题",
    "UNKNOWN": "查看 evidence 目录中的截图与日志后重跑该镜头",
}


def write_report(path: str | Path, report: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def classify_error(exc: BaseException) -> str:
    """Best-effort stable error category for Agent consumption."""
    explicit = getattr(exc, "code", None)
    if isinstance(explicit, str) and explicit:
        return explicit
    if isinstance(exc, ValueError):
        return "VALIDATION"
    text = f"{type(exc).__name__}: {exc}".lower()
    if "ffmpeg" in text and ("未找到" in text or "not found" in text):
        return "TOOL"
    if "python-pptx" in text or "pillow" in text or "可选依赖" in text:
        return "TOOL"
    if "timeout" in text or "timed out" in text or "超时" in text:
        return "TIMEOUT"
    if any(k in text for k in ("net::err", "err_connection", "err_name_not_resolved", "navigation")):
        return "NAVIGATION"
    if any(
        k in text
        for k in (
            "selector",
            "not found",
            "找不到",
            "未找到",
            "strict mode violation",
            "element is not",
            "waiting for locator",
            "target closed",
        )
    ):
        return "SELECTOR"
    if any(k in text for k in ("录屏", "桌面", "pywinauto", "uia", "窗口")):
        return "DESKTOP"
    return "UNKNOWN"


def _error_codes(report: dict[str, Any]) -> list[str]:
    codes: list[str] = []
    error = report.get("error")
    if isinstance(error, dict) and error.get("code"):
        codes.append(str(error["code"]))
    for finding in report.get("findings") or []:
        if finding.get("severity") in {"error", "fatal"} and finding.get("code"):
            codes.append(str(finding["code"]))
    return list(dict.fromkeys(codes))


def build_failure_context(report: dict[str, Any]) -> dict[str, Any]:
    codes = _error_codes(report)
    return {
        "status": report.get("status", "failed"),
        "demo": report.get("demo"),
        "platform": report.get("platform"),
        "report": report.get("report"),
        "error": report.get("error"),
        "error_codes": codes,
        "suggested_actions": [SUGGESTED_ACTIONS.get(code, SUGGESTED_ACTIONS["UNKNOWN"]) for code in codes]
        or [SUGGESTED_ACTIONS["UNKNOWN"]],
        "findings": report.get("findings") or [],
        "evidence": report.get("evidence") or {},
        "failed_shots": [
            shot
            for shot in report.get("shots") or []
            if shot.get("status") in {"failed", "error"} or shot.get("error")
        ],
    }


def write_failure_context(out_dir: str | Path, report: dict[str, Any]) -> dict[str, str]:
    """Write Agent-consumable failure context next to the report."""
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    context = build_failure_context(report)
    json_path = root / "failure-context.json"
    json_path.write_text(json.dumps(context, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [f"# 失败上下文：{context.get('demo') or '(unknown)'}", ""]
    error = context.get("error")
    if isinstance(error, dict):
        lines.append(f"- 错误类别：{error.get('code', 'UNKNOWN')}")
        lines.append(f"- 错误信息：{error.get('message', '')}")
    if context.get("error_codes"):
        lines.append(f"- 涉及类别：{', '.join(context['error_codes'])}")
    lines.extend(["", "## 建议动作", ""])
    lines.extend(f"- {action}" for action in context["suggested_actions"])
    if context.get("failed_shots"):
        lines.extend(["", "## 失败镜头", ""])
        for shot in context["failed_shots"]:
            lines.append(f"- {shot.get('id')}: {shot.get('error') or 'failed'}")
    evidence = context.get("evidence")
    if evidence:
        lines.extend(["", "## 证据", ""])
        if isinstance(evidence, dict):
            for name, path in evidence.items():
                lines.append(f"- {name}: {path}")
        else:
            lines.append(f"- 证据目录: {evidence}")
    md_path = root / "failure-context.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path.resolve()), "md": str(md_path.resolve())}
