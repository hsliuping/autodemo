#!/usr/bin/env python3
"""跨平台仓库自测入口（M10）。

在本地、GitHub Actions 或其他通用 CI 中执行同一套自动化测试：
1. Python 单元测试（unittest discover）
2. Node 扩展测试（node --test extension/test/*.test.js）
3. 示例 demo 校验冒烟（autodemo validate examples/example.yaml）
并写出 ``ci-report.json``，失败时返回非零退出码。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = 1
CI_KIND = "autodemo-repo-ci"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _tail(text: str, limit: int = 4000) -> str:
    return text[-limit:] if len(text) > limit else text


def run_step(name: str, command: list[str], *, env: dict[str, str] | None = None) -> dict:
    started = time.monotonic()
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    try:
        completed = subprocess.run(
            command,
            cwd=ROOT,
            env=merged_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        exit_code = completed.returncode
        stdout = completed.stdout
        stderr = completed.stderr
    except OSError as exc:
        exit_code = 127
        stdout = ""
        stderr = str(exc)
    duration = round(time.monotonic() - started, 3)
    return {
        "name": name,
        "command": command,
        "status": "ok" if exit_code == 0 else "failed",
        "exit_code": exit_code,
        "duration_seconds": duration,
        "stdout_tail": _tail(stdout),
        "stderr_tail": _tail(stderr),
    }


def collect_steps(*, python: bool = True, node: bool = True, smoke: bool = True) -> list[dict]:
    steps: list[dict] = []
    src_path = str(ROOT / "src")
    if python:
        env = {
            "PYTHONPATH": src_path + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        }
        steps.append(
            run_step(
                "python-unittest",
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                env=env,
            )
        )
    if node:
        node_bin = shutil.which("node")
        test_files = sorted(str(path) for path in (ROOT / "extension" / "test").glob("*.test.js"))
        if node_bin is None:
            steps.append(
                {
                    "name": "node-extension-tests",
                    "command": ["node", "--test", *test_files],
                    "status": "failed",
                    "exit_code": 127,
                    "duration_seconds": 0.0,
                    "stdout_tail": "",
                    "stderr_tail": "未找到 node 可执行文件",
                }
            )
        elif not test_files:
            steps.append(
                {
                    "name": "node-extension-tests",
                    "command": [],
                    "status": "failed",
                    "exit_code": 1,
                    "duration_seconds": 0.0,
                    "stdout_tail": "",
                    "stderr_tail": "extension/test 下没有 *.test.js",
                }
            )
        else:
            steps.append(run_step("node-extension-tests", [node_bin, "--test", *test_files]))
    if smoke:
        env = {
            "PYTHONPATH": src_path + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        }
        steps.append(
            run_step(
                "smoke-validate-example",
                [sys.executable, "-m", "autodemo.cli", "validate", "examples/example.yaml", "--json"],
                env=env,
            )
        )
    return steps


def build_report(steps: list[dict], *, started_at: str | None = None) -> dict:
    status = "ok" if steps and all(step.get("status") == "ok" for step in steps) else "failed"
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": CI_KIND,
        "status": status,
        "started_at": started_at or _now(),
        "finished_at": _now(),
        "duration_seconds": round(sum(float(step.get("duration_seconds") or 0) for step in steps), 3),
        "steps": steps,
    }


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="autodemo 仓库自动化测试与 CI 报告")
    parser.add_argument("--report", default="ci-report.json", help="报告输出路径，默认 ci-report.json")
    parser.add_argument("--python-only", action="store_true", help="只跑 Python 测试")
    parser.add_argument("--node-only", action="store_true", help="只跑 Node 扩展测试")
    parser.add_argument("--skip-smoke", action="store_true", help="跳过示例 demo 校验")
    parser.add_argument("--json", action="store_true", help="仅向 stdout 输出 JSON 报告")
    args = parser.parse_args(argv)
    if args.python_only and args.node_only:
        parser.error("--python-only 与 --node-only 不能同时使用")
    started = _now()
    steps = collect_steps(
        python=not args.node_only,
        node=not args.python_only,
        smoke=not args.skip_smoke,
    )
    report = build_report(steps, started_at=started)
    report_path = Path(args.report)
    if not report_path.is_absolute():
        report_path = ROOT / report_path
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        for step in steps:
            print(f"[CI] {step['name']}: {step['status']} ({step['duration_seconds']}s)")
            if step["status"] != "ok" and step.get("stdout_tail"):
                print(step["stdout_tail"])
            if step["status"] != "ok" and step.get("stderr_tail"):
                print(step["stderr_tail"], file=sys.stderr)
        print(f"[CI] 总结: {report['status']} · 报告 {report_path}")
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
