"""F9：界面素材托管——图卡静态服务与素材 lint。"""

from __future__ import annotations

import contextlib
import functools
import http.server
import re
import socket
import threading
from pathlib import Path
from typing import Iterator

CLASS_DEF_RE = re.compile(r"\.([A-Za-z_][\w-]*)")
CLASS_USE_RE = re.compile(r'class\s*=\s*["\']([^"\']+)["\']')
DEFAULT_CARDS_PORT = 8765


def _card_dirs(cards_dir: Path) -> list[Path]:
    """卡片目录 = 含 .html 的子目录；根目录本身含 html 时视为单卡目录。"""
    if any(cards_dir.glob("*.html")):
        return [cards_dir]
    dirs: list[Path] = []
    for child in sorted(cards_dir.iterdir()):
        if child.is_dir() and any(child.glob("*.html")):
            dirs.append(child)
    return dirs


def lint_cards(cards_dir: str | Path) -> list[dict]:
    """素材 lint：卡片目录必须含 styles.css，HTML 引用的类名需在 styles.css 中定义。"""
    root = Path(cards_dir)
    issues: list[dict] = []
    if not root.is_dir():
        return [{"severity": "error", "path": str(root), "message": "素材目录不存在"}]
    cards = _card_dirs(root)
    if not cards:
        return [{"severity": "error", "path": str(root), "message": "目录下没有找到卡片 HTML"}]
    for card in cards:
        styles = card / "styles.css"
        if not styles.is_file():
            issues.append(
                {
                    "severity": "error",
                    "path": str(card),
                    "message": "缺少 styles.css（深色色板必须与基础样式配套，否则浅底浅字不可见）",
                }
            )
            continue
        css_text = styles.read_text(encoding="utf-8", errors="replace")
        defined = set(CLASS_DEF_RE.findall(css_text))
        for html_file in sorted(card.glob("*.html")):
            html_text = html_file.read_text(encoding="utf-8", errors="replace")
            used: set[str] = set()
            for match in CLASS_USE_RE.finditer(html_text):
                used.update(token for token in match.group(1).split() if token)
            missing = sorted(used - defined)
            if missing:
                issues.append(
                    {
                        "severity": "warning",
                        "path": str(html_file),
                        "message": "HTML 使用的类名未在 styles.css 中定义：" + ", ".join(missing),
                    }
                )
            if not used:
                issues.append(
                    {
                        "severity": "warning",
                        "path": str(html_file),
                        "message": "HTML 未引用任何 class，styles.css 不会生效",
                    }
                )
    return issues


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass


@contextlib.contextmanager
def serve_cards(
    cards_dir: str | Path, port: int = DEFAULT_CARDS_PORT, host: str = "127.0.0.1"
) -> Iterator[dict]:
    """在后台线程拉起静态文件服务，退出上下文即关闭。"""
    root = Path(cards_dir).resolve()
    if not root.is_dir():
        raise ValueError(f"卡片目录不存在：{cards_dir}")

    class _ReusableServer(http.server.ThreadingHTTPServer):
        allow_reuse_address = True

    handler = functools.partial(_QuietHandler, directory=str(root))
    try:
        server = _ReusableServer((host, port), handler)
    except OSError:
        # 端口已被占用时尝试复用（可能已有手工服务在跑）
        with socket.socket() as sock:
            sock.settimeout(1.0)
            if sock.connect_ex((host, port)) == 0:
                yield {"url": f"http://{host}:{port}", "port": port, "reused": True}
                return
        raise
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"url": f"http://{host}:{port}", "port": port, "reused": False}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
