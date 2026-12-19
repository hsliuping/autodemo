"""录制前环境前置检查：环境变量、本地文件、TCP 端口与 HTTP 接口。

检查项在 ``demo.preflight`` 中声明；失败统一归类为 ``ENVIRONMENT``，
与「选择器失效（SELECTOR）」区分开，便于 CI / Agent 区分环境未就绪与流程问题。
"""

from __future__ import annotations

import os
import shutil
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .av import resolve_tool
from .schema import Demo


class PreflightError(RuntimeError):
    """环境前置检查未通过；``code`` 固定为 ENVIRONMENT。"""

    code = "ENVIRONMENT"

    def __init__(self, message: str, checks: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.checks = checks or []


def _check_env(demo: Demo) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for name in demo.preflight.env:
        value = os.environ.get(name, "").strip()
        ok = bool(value)
        results.append(
            {
                "kind": "env",
                "target": name,
                "ok": ok,
                "detail": f"已设置（{len(value)} 字符）" if ok else "未设置或为空",
            }
        )
    return results


def _check_files(demo: Demo) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for path in demo.preflight.files:
        exists = Path(path).is_file()
        results.append(
            {
                "kind": "file",
                "target": path,
                "ok": exists,
                "detail": "文件存在" if exists else "文件不存在",
            }
        )
    return results


def _check_tcp(demo: Demo) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for check in demo.preflight.tcp:
        host = check["host"]
        port = int(check["port"])
        timeout = float(check["timeout"])
        ok = False
        detail = f"{host}:{port} 连接失败"
        try:
            with socket.create_connection((host, port), timeout=timeout):
                ok = True
                detail = f"{host}:{port} 可连接"
        except OSError as exc:
            detail = f"{host}:{port} 连接失败：{exc}"
        results.append(
            {
                "kind": "tcp",
                "target": f"{host}:{port}",
                "ok": ok,
                "detail": detail,
                "timeout": timeout,
            }
        )
    return results


def _check_http(demo: Demo) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for check in demo.preflight.http:
        url = _join_url(demo.base_url, check["url"])
        expect = list(check["expect_status"]) if check["expect_status"] else None
        timeout = float(check["timeout"])
        contains = check.get("contains")
        status = -1
        body = ""
        detail = f"{url} 请求失败"
        try:
            request = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = int(response.status)
                body = response.read().decode("utf-8", errors="replace")
            status_ok = status in expect if expect else 200 <= status < 400
            if status_ok and (not contains or contains in body):
                ok = True
                detail = f"HTTP {status}"
                if contains:
                    detail = f"HTTP {status}，响应包含 {contains!r}"
            else:
                ok = False
                expected_text = str(expect) if expect else "2xx/3xx"
                detail = f"HTTP {status}（期望 {expected_text}）"
                if contains and status_ok and contains not in body:
                    detail = f"HTTP {status}，但响应未包含 {contains!r}"
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            status_ok = status in expect if expect else False
            ok = status_ok and (not contains or contains in exc.read())
            expected_text = str(expect) if expect else "2xx/3xx"
            detail = f"HTTP {status}（期望 {expected_text}）"
            if ok and contains:
                detail = f"HTTP {status}，响应包含 {contains!r}"
        except OSError as exc:
            ok = False
            detail = f"{url} 请求失败：{exc}"
        results.append(
            {
                "kind": "http",
                "url": url,
                "target": url,
                "ok": ok,
                "detail": detail,
                "timeout": timeout,
                "status": status,
            }
        )
    return results


def _check_tools() -> list[dict[str, Any]]:
    """F8/F11：ffmpeg / ffprobe 可执行探测（自动定位）。"""
    results: list[dict[str, Any]] = []
    for name in ("ffmpeg", "ffprobe"):
        resolved = resolve_tool(name)
        ok = bool(resolved)
        results.append(
            {
                "kind": "tool",
                "target": name,
                "ok": ok,
                "detail": resolved if resolved else "未找到（winget install Gyan.FFmpeg 或设置 AUTODEMO_*_BIN）",
            }
        )
    return results


def _check_disk(demo: Demo, work_dir: str | Path | None) -> list[dict[str, Any]]:
    """F8：磁盘余量阈值检查（demo.disk_min_gb，0 表示跳过）。"""
    if demo.disk_min_gb <= 0:
        return []
    target = Path(work_dir) if work_dir is not None else Path.cwd()
    probe = target if target.exists() else Path(target.anchor or ".")
    try:
        usage = shutil.disk_usage(probe)
    except OSError as exc:
        return [
            {
                "kind": "disk",
                "target": str(probe),
                "ok": False,
                "detail": f"无法读取磁盘余量：{exc}",
            }
        ]
    free_gb = usage.free / (1024 ** 3)
    ok = free_gb >= demo.disk_min_gb
    return [
        {
            "kind": "disk",
            "target": str(probe),
            "ok": ok,
            "detail": (
                f"可用 {free_gb:.1f}GB"
                if ok
                else f"可用 {free_gb:.1f}GB 低于阈值 {demo.disk_min_gb:g}GB"
            ),
            "free_gb": round(free_gb, 2),
        }
    ]


def _check_login(demo: Demo) -> list[dict[str, Any]]:
    """F8：登录体检——登录页可达 + 凭据环境变量已设置（避免录制中途 500 才暴露）。"""
    if not demo.login or demo.platform != "web":
        return []
    results: list[dict[str, Any]] = []
    for role, env_key, target in (
        ("user", "user_env", "登录凭据(用户名)"),
        ("pass", "pass_env", "登录凭据(密码)"),
    ):
        env_name = str(demo.login.get(env_key) or "")
        present = bool(os.environ.get(env_name, "").strip()) if env_name else False
        results.append(
            {
                "kind": "login",
                "target": f"{target} {env_name}",
                "ok": present,
                "detail": "已设置" if present else f"环境变量 {env_name} 未设置或为空",
                "role": role,
            }
        )
    path = str(demo.login.get("path") or "/login")
    url = _join_url(demo.base_url, path)
    timeout = float(demo.login.get("timeout") or 15.0)
    ok = False
    detail = ""
    status = -1
    try:
        request = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(response.status)
            body = response.read().decode("utf-8", errors="replace")
        if 200 <= status < 400:
            ok = True
            detail = f"登录页 HTTP {status}"
            ready = str(demo.login.get("ready") or "")
            if ready and "<" not in ready and ready not in body:
                ok = False
                detail = f"登录页 HTTP {status}，但响应未包含标记 {ready!r}"
        else:
            detail = f"登录页 HTTP {status}"
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        detail = f"登录页 HTTP {status}（可能后端未就绪，登录会失败）"
    except OSError as exc:
        detail = f"登录页请求失败：{exc}"
    results.append(
        {
            "kind": "login",
            "target": url,
            "ok": ok,
            "detail": detail,
            "status": status,
        }
    )
    return results


def _join_url(base_url: str, url: str) -> str:
    url = url.strip()
    if url.startswith(("http://", "https://")):
        return url
    if not base_url:
        return url
    return f"{base_url.rstrip('/')}/{url.lstrip('/')}"


def run_preflight(
    demo: Demo,
    log: Callable[[str], None] | None = None,
    *,
    work_dir: str | Path | None = None,
) -> dict[str, Any]:
    """执行 demo.preflight 声明的检查项及内置体检（工具/磁盘/登录）。"""
    checks: list[dict[str, Any]] = []
    checks.extend(_check_env(demo))
    checks.extend(_check_files(demo))
    checks.extend(_check_tcp(demo))
    checks.extend(_check_http(demo))
    if demo.preflight.tools:
        checks.extend(_check_tools())
    checks.extend(_check_disk(demo, work_dir))
    checks.extend(_check_login(demo))
    failed = [check for check in checks if not check["ok"]]

    if log is not None:
        for check in checks:
            mark = "OK" if check["ok"] else "失败"
            log(f"[前置检查] {check['kind']} {check['target']} {mark} - {check['detail']}")
        if checks:
            log(f"[前置检查] 共 {len(checks)} 项，通过 {len(checks) - len(failed)} 项")

    return {
        "ok": not failed,
        "checks": checks,
        "failed": failed,
    }


def require_preflight(
    demo: Demo,
    log: Callable[[str], None] | None = None,
    *,
    work_dir: str | Path | None = None,
) -> dict[str, Any]:
    """运行前置检查；未通过时抛出 ``PreflightError``。"""
    result = run_preflight(demo, log=log, work_dir=work_dir)
    if not result["ok"]:
        summary = "；".join(
            f"{check['kind']} {check['target']}：{check['detail']}" for check in result["failed"]
        )
        raise PreflightError(f"环境前置检查未通过（{len(result['failed'])} 项）：{summary}", result["checks"])
    return result
