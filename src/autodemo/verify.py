"""F7：交付校验——SRT 与 YAML 旁白逐字核对、占位符解析与结构体检。"""

from __future__ import annotations

import json
import os
import re
import yaml
from pathlib import Path

from .qc import make_finding
from .schema import Demo
from .subtitles import split_chunks

PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
SRT_CUE_RE = re.compile(r"(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*\n(.+)")
MAX_WAIT_BUDGET = 60.0  # 整片显式等待总和的基础预算（秒）
WAIT_BUDGET_PER_SHOT = 25.0  # 镜头数较多时按每镜预算递增，避免长片误报


def _norm(text: str) -> str:
    """归一化：剥离汉字与 ASCII 字符之间的空格（字幕切分可接受差异），

    保留两个汉字之间的空格（该差异属于错误）。
    """
    chars = list(text)
    out: list[str] = []
    for i, ch in enumerate(chars):
        if ch == " ":
            prev = chars[i - 1] if i > 0 else ""
            nxt = chars[i + 1] if i + 1 < len(chars) else ""
            prev_cjk = bool(CJK_RE.match(prev))
            next_cjk = bool(CJK_RE.match(nxt))
            if prev_cjk != next_cjk:
                continue
        out.append(ch)
    return "".join(out)


def parse_srt(path: str | Path) -> list[tuple[float, float, str]]:
    """解析 SRT 为 (start, end, text) 列表；文件缺失时抛 FileNotFoundError。"""
    text = Path(path).read_text(encoding="utf-8")
    cues: list[tuple[float, float, str]] = []
    for match in SRT_CUE_RE.finditer(text):
        start = _ts_seconds(match.group(1))
        end = _ts_seconds(match.group(2))
        cues.append((start, end, match.group(3).strip()))
    return cues


def _ts_seconds(value: str) -> float:
    value = value.replace(",", ".")
    h, m, s = value.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def _ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _check_subtitles(demo: Demo, srt_path: Path) -> list[dict]:
    """逐镜头把 SRT cue 与 YAML 旁白分块核对；差异定位到镜头与 cue。"""
    try:
        cues = parse_srt(srt_path)
    except FileNotFoundError:
        return [
            make_finding(
                "SUBTITLE_MISSING",
                "",
                f"未找到 SRT 文件：{srt_path}",
                severity="error",
                retryable=False,
                suggested_action="先运行 voice/compose 生成 SRT，或用 --srt 指定路径",
            )
        ]
    findings: list[dict] = []
    pos = 0
    for shot in demo.shots:
        chunks = split_chunks(shot.narration, demo.subtitle_max_chars)
        for chunk in chunks:
            target = _norm(chunk)
            found = None
            while pos < len(cues):
                if _norm(cues[pos][2]) == target:
                    found = cues[pos]
                    pos += 1
                    break
                pos += 1
            if found is None:
                findings.append(
                    make_finding(
                        "SUBTITLE_MISMATCH",
                        shot.id,
                        f"旁白片段「{chunk}」在 SRT 中找不到逐字一致的 cue",
                        severity="error",
                        retryable=False,
                        suggested_action=f"检查镜头 {shot.id} 的字幕切分是否遗漏该片段",
                    )
                )
    # 剩余未消费的 cue 属于 YAML 之外的内容
    for start, end, text in cues[pos:]:
        findings.append(
            make_finding(
                "SUBTITLE_MISMATCH",
                "",
                f"SRT cue「{text}」在 YAML 旁白中不存在（{_ts(start)}–{_ts(end)}）",
                severity="error",
                retryable=False,
                suggested_action="删除多余字幕或补充对应旁白",
            )
        )
    return findings


def _substitute(raw: str, variables: dict) -> str:
    """把 variables 表中的 {{ name }} 替换为其值（env.* 原样保留）。"""

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1).strip()
        if name.startswith("env."):
            return match.group(0)
        if name in variables and variables[name] is not None:
            return str(variables[name])
        return match.group(0)

    return PLACEHOLDER_RE.sub(_replace, raw)


def _context_variables(context: str | Path | None) -> dict:
    context_path = Path(context) if context is not None else None
    if context_path is None or not context_path.is_file():
        return {}
    try:
        data = json.loads(context_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    variables = data.get("variables") if isinstance(data, dict) else None
    return variables if isinstance(variables, dict) else {}


def _demo_variables(raw: str) -> dict:
    """demo.variables 自带的变量表（YAML 内定义，无需 --context）。"""
    try:
        doc = yaml.safe_load(raw)
    except yaml.YAMLError:
        return {}
    if not isinstance(doc, dict):
        return {}
    variables = doc.get("variables")
    return variables if isinstance(variables, dict) else {}


def _placeholder_findings(yaml_path: Path, context: str | Path | None = None) -> list[dict]:
    """列出 YAML 中未解析的 {{...}} 占位符（context / demo.variables 已代入的不算）。"""
    try:
        raw = yaml_path.read_text(encoding="utf-8")
    except OSError:
        return []
    raw = _substitute(raw, _context_variables(context))
    raw = _substitute(raw, _demo_variables(raw))
    missing_context: list[str] = []
    missing_env: list[str] = []
    for match in PLACEHOLDER_RE.finditer(raw):
        token = match.group(0)
        name = match.group(1).strip()
        if name.startswith("env."):
            env_name = name[4:].strip()
            if not os.environ.get(env_name, "").strip() and token not in missing_env:
                missing_env.append(f"{env_name}（{token}）")
            continue
        if token not in missing_context:
            missing_context.append(token)
    findings: list[dict] = []
    if missing_context:
        findings.append(
            make_finding(
                "PLACEHOLDER_UNRESOLVED",
                "",
                "YAML 中存在未替换的占位符：" + "、".join(missing_context),
                severity="error",
                retryable=False,
                suggested_action="通过 --context 提供变量，或在 demo.variables 中定义",
            )
        )
    if missing_env:
        findings.append(
            make_finding(
                "PLACEHOLDER_UNRESOLVED",
                "",
                "环境变量未设置：" + "、".join(missing_env),
                severity="error",
                retryable=False,
                suggested_action="按 YAML 要求 export 对应环境变量（如 AUTODEMO_USER/AUTODEMO_PASS）",
            )
        )
    return findings


def _check_structure(demo: Demo, context: str | Path | None = None) -> list[dict]:
    """结构体检：等待预算提示（随镜头数缩放）与 continuation 末镜提示。"""
    findings: list[dict] = []
    total_wait = 0.0
    wait_actions = {"ready", "wait_gone", "wait_function", "wait_text", "wait_enabled"}
    for shot in demo.shots:
        for step in shot.steps:
            if "wait" in step and isinstance(step["wait"], (int, float)):
                total_wait += float(step["wait"])
            for action in wait_actions:
                if action in step:
                    timeout = step.get("timeout")
                    if isinstance(timeout, (int, float)) and not isinstance(timeout, bool):
                        total_wait += float(timeout)
    budget = max(MAX_WAIT_BUDGET, WAIT_BUDGET_PER_SHOT * len(demo.shots))
    if total_wait > budget:
        findings.append(
            make_finding(
                "STRUCTURE_WARN",
                "",
                f"镜头显式等待总和 {total_wait:.0f}s 超过预算 {budget:.0f}s（基础 {MAX_WAIT_BUDGET:g}s + 每镜 {WAIT_BUDGET_PER_SHOT:g}s），检查 target 预算",
                severity="warning",
                retryable=False,
                suggested_action=(
                    "压缩等待步骤或为对应镜头配置 tail/hold；"
                    "拆镜/长镜头判断见 autodemo knowledge shot-design"
                ),
            )
        )
    if demo.shots and demo.shots[-1].continuation:
        findings.append(
            make_finding(
                "STRUCTURE_WARN",
                demo.shots[-1].id,
                "末镜挂 continuation：长链末段切分可能冻结在上一镜末帧",
                severity="warning",
                retryable=False,
                suggested_action="末镜改为独立 goto，或依赖已修复的精确切分",
            )
        )
    return findings


def verify_demo(
    demo: Demo,
    *,
    yaml_path: str | Path,
    srt_path: str | Path | None = None,
    context: str | Path | None = None,
) -> dict:
    """运行全部校验，返回 {status, findings}；status 为 ok/failed。"""
    findings: list[dict] = []
    if srt_path is not None:
        findings.extend(_check_subtitles(demo, Path(srt_path)))
    findings.extend(_placeholder_findings(Path(yaml_path), context))
    findings.extend(_check_structure(demo, context))
    return {
        "status": "failed" if any(f["severity"] == "error" for f in findings) else "ok",
        "demo": demo.name,
        "srt": str(srt_path) if srt_path is not None else None,
        "findings": findings,
    }


def verify_file(
    yaml_path: str | Path,
    *,
    context: str | Path | None = None,
    srt_path: str | Path | None = None,
) -> dict:
    """CLI 入口：占位符缺失时给出未替换清单而非异常堆栈。"""
    from .schema import load_demo

    try:
        demo = load_demo(yaml_path, context, allow_unresolved_env=True)
    except Exception as exc:
        findings = _placeholder_findings(Path(yaml_path), context)
        if not findings:
            findings = [
                make_finding(
                    "STRUCTURE_ERROR",
                    "",
                    str(exc),
                    severity="error",
                    retryable=False,
                    suggested_action="检查 YAML 结构与 --context 参数",
                )
            ]
        return {
            "status": "failed",
            "demo": "",
            "srt": str(srt_path) if srt_path is not None else None,
            "findings": findings,
            "error": str(exc),
        }
    return verify_demo(demo, yaml_path=yaml_path, srt_path=srt_path, context=context)
