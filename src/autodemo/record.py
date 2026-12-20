"""逐镜头浏览器录制（Playwright）。"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable
from urllib.parse import urlsplit

from playwright.sync_api import Page, sync_playwright

from .av import ensure_tool, ffmpeg, ffprobe_duration, probe_media
from .cache import (
    artifact_key,
    browser_version,
    is_reusable,
    mark_reused,
    read_meta,
    write_meta,
)
from .qc import check_blank_page, check_page_diagnostics
from .schema import SUPPORTED_ACTIONS, Demo, Shot


CURSOR_HOST_ID = "__autodemo_cursor_host"

CURSOR_INIT_SCRIPT = r"""
(() => {
  if (window.__autodemoCursorInstalled) return;
  window.__autodemoCursorInstalled = true;

  const install = () => {
    if (!document.documentElement || document.getElementById('__autodemo_cursor_host')) return;

    const host = document.createElement('div');
    host.id = '__autodemo_cursor_host';
    host.style.cssText = [
      'position: fixed',
      'inset: 0',
      'width: 100%',
      'height: 100%',
      'margin: 0',
      'padding: 0',
      'pointer-events: none !important',
      'z-index: 2147483647'
    ].join('; ');
    const shadow = host.attachShadow({ mode: 'open' });
    shadow.innerHTML = `
      <style>
        :host {
          all: initial;
          pointer-events: none !important;
        }
        .layer {
          position: fixed;
          inset: 0;
          pointer-events: none;
          z-index: 2147483647;
        }
        #cursor {
          position: fixed;
          left: 0;
          top: 0;
          pointer-events: none;
          width: 22px;
          height: 22px;
          margin: -11px 0 0 -11px;
          border-radius: 50%;
          border: 2px solid rgba(255, 213, 74, 0.98);
          background: rgba(15, 23, 42, 0.28);
          box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.75), 0 1px 5px rgba(0, 0, 0, 0.35);
          opacity: 0;
          transition: opacity 120ms ease, transform 80ms ease, background-color 80ms ease;
        }
        #cursor.down {
          transform: scale(0.78);
          background: rgba(255, 213, 74, 0.38);
        }
        .ripple {
          position: fixed;
          pointer-events: none;
          width: 12px;
          height: 12px;
          margin: -6px 0 0 -6px;
          border-radius: 50%;
          border: 2px solid rgba(255, 213, 74, 0.96);
          box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.55);
          animation: autodemo-ripple 620ms ease-out forwards;
        }
        @keyframes autodemo-ripple {
          from { opacity: 0.96; transform: scale(0.55); }
          to { opacity: 0; transform: scale(3.3); }
        }
      </style>
      <div class="layer" id="layer"></div>
      <div id="cursor"></div>
    `;

    document.documentElement.appendChild(host);
    const cursor = shadow.getElementById('cursor');
    const layer = shadow.getElementById('layer');
    let visible = false;

    const move = (event) => {
      if (!visible) {
        cursor.style.opacity = '1';
        visible = true;
      }
      cursor.style.left = `${event.clientX}px`;
      cursor.style.top = `${event.clientY}px`;
    };

    window.addEventListener('mousemove', move, { passive: true, capture: true });
    window.addEventListener('mousedown', (event) => {
      move(event);
      cursor.classList.add('down');
      const ripple = document.createElement('div');
      ripple.className = 'ripple';
      ripple.style.left = `${event.clientX}px`;
      ripple.style.top = `${event.clientY}px`;
      layer.appendChild(ripple);
      window.setTimeout(() => ripple.remove(), 700);
    }, { passive: true, capture: true });
    window.addEventListener('mouseup', () => {
      cursor.classList.remove('down');
    }, { passive: true, capture: true });
  };

  if (document.readyState === 'loading') {
    window.addEventListener('DOMContentLoaded', install, { once: true });
  } else {
    install();
  }
})();
"""


def install_cursor_highlight(context) -> None:
    """向每个录制页面注入通用鼠标光环与点击波纹。"""
    context.add_init_script(CURSOR_INIT_SCRIPT)


def install_mask_selectors(context, selectors: list[str]) -> None:
    """首帧渲染前按 demo.mask_selectors 隐藏敏感元素。"""
    if not selectors:
        return

    rules = "\n".join(f"{selector} {{ display: none !important; }}" for selector in selectors)
    script = f"""
(() => {{
  const css = {json.dumps(rules)};
  const install = () => {{
    const root = document.head || document.documentElement;
    if (!root || document.getElementById('__autodemo_mask_style')) return;
    const style = document.createElement('style');
    style.id = '__autodemo_mask_style';
    style.textContent = css;
    root.appendChild(style);
  }};
  install();
  if (document.readyState === 'loading') {{
    document.addEventListener('DOMContentLoaded', install, {{ once: true }});
  }}
}})();
"""
    context.add_init_script(script)


def _cdp_color(value: str) -> dict | None:
    """把 #rrggbb / #rrggbbaa 解析为 CDP RGBA 对象。"""
    text = value.strip().lstrip("#")
    if len(text) not in (6, 8) or any(ch not in "0123456789abcdefABCDEF" for ch in text):
        return None
    r, g, b = (int(text[i : i + 2], 16) for i in (0, 2, 4))
    a = int(text[6:8], 16) / 255 if len(text) == 8 else 1
    return {"r": r, "g": g, "b": b, "a": a}


def install_page_background(context, color: str) -> None:
    """Paint a solid backdrop on the root element from document creation.

    只作用于 documentElement 的内联背景，业务页面自己的 body/根容器背景加载后自然覆盖；
    镜头脚本就绪后可自行 removeProperty 还原。
    """
    if not color:
        return
    script = f"""
(() => {{
  const color = {json.dumps(color)};
  const apply = () => {{
    const el = document.documentElement;
    if (!el) return;
    if (!el.hasAttribute('data-autodemo-bg')) el.setAttribute('data-autodemo-bg', '1');
    el.style.setProperty('background', color);
  }};
  apply();
  if (document.readyState === 'loading') {{
    document.addEventListener('DOMContentLoaded', apply, {{ once: true }});
  }}
}})();
"""
    context.add_init_script(script)


def _set_cursor_hidden(page: Page, hidden: bool) -> None:
    try:
        page.evaluate(
            "(hidden) => {"
            "const host = document.getElementById(" + repr(CURSOR_HOST_ID) + ");"
            "if (host) host.style.display = hidden ? 'none' : '';"
            "}",
            hidden,
        )
    except Exception:
        # 光环层任何异常都不能中断用户请求的浏览器动作。
        pass


def install_nav_overlay(context, text: str = "页面加载中") -> None:
    """在 document-start 安装不依赖 body 的加载遮罩。

    整页 goto 从提交导航到 SPA 首屏渲染之间可能露出浏览器/页面底色。遮罩由
    init script 尽早挂到 documentElement，默认覆盖加载期；业务镜头通过 ready
    步骤或 goto 后的自动收起逻辑释放，避免把无内容空段录进成片。
    """
    script = r"""
(() => {
  if (window.__autodemo_nav_overlay_installed) return;
  window.__autodemo_nav_overlay_installed = true;
  var STYLE_ID = "__autodemo_nav_overlay_style";
  var BOX_ID = "__autodemo_nav_overlay";
  var TEXT = __TEXT__;

  function ensure() {
    var root = document.documentElement;
    if (!root) return;
    var style = document.getElementById(STYLE_ID);
    if (!style) {
      style = document.createElement("style");
      style.id = STYLE_ID;
      style.textContent = [
        "html.__autodemo_nav_loading #" + BOX_ID + " { display: flex; }",
        "#" + BOX_ID + " {",
        "  display: none;",
        "  position: fixed;",
        "  inset: 0;",
        "  z-index: 2147483646;",
        "  align-items: center;",
        "  justify-content: center;",
        "  background: #e6ebf4;",
        "  color: #1e293b;",
        "  font-family: 'Microsoft YaHei', 'PingFang SC', 'Noto Sans CJK SC', sans-serif;",
        "  pointer-events: none;",
        "}",
        "#" + BOX_ID + " .autodemo-nav-card {",
        "  min-width: 300px;",
        "  padding: 28px 34px;",
        "  border-radius: 18px;",
        "  background: rgba(255,255,255,0.96);",
        "  border: 1px solid rgba(148,163,184,0.35);",
        "  box-shadow: 0 18px 50px rgba(15,23,42,0.14);",
        "  text-align: center;",
        "  font-size: 24px;",
        "  font-weight: 700;",
        "  letter-spacing: 0.04em;",
        "}",
        "#" + BOX_ID + " .autodemo-nav-sub {",
        "  margin-top: 10px;",
        "  font-size: 14px;",
        "  font-weight: 400;",
        "  color: #64748b;",
        "}"
      ].join("\n");
      root.appendChild(style);
    }
    var box = document.getElementById(BOX_ID);
    if (!box) {
      box = document.createElement("div");
      box.id = BOX_ID;
      var card = document.createElement("div");
      card.className = "autodemo-nav-card";
      var label = document.createElement("div");
      label.className = "autodemo-nav-label";
      label.textContent = TEXT;
      var sub = document.createElement("div");
      sub.className = "autodemo-nav-sub";
      sub.textContent = "页面内容加载完成后自动继续";
      card.appendChild(label);
      card.appendChild(sub);
      box.appendChild(card);
      root.appendChild(box);
    } else {
      var label = box.querySelector(".autodemo-nav-label");
      if (label) label.textContent = TEXT;
    }
    root.classList.add("__autodemo_nav_loading");
  }

  window.__autodemoShowNavOverlay = function (nextText) {
    if (typeof nextText === "string" && nextText.trim()) TEXT = nextText;
    ensure();
  };
  window.__autodemoHideNavOverlay = function () {
    var root = document.documentElement;
    if (root) root.classList.remove("__autodemo_nav_loading");
  };

  ensure();
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", ensure, { once: true });
  }
})();
""".replace("__TEXT__", json.dumps(text, ensure_ascii=False))
    context.add_init_script(script)


def install_freeze_animations(context, enabled: bool) -> None:
    """F4：关闭 CSS 动画/过渡，透明化 loading mask 与 spinner（防 SPA 切换灰白帧）。"""
    if not enabled:
        return
    context.add_init_script(
        "(() => {"
        " const css = '*{transition:none!important;animation:none!important}'"
        " + ' .el-loading-mask{background:transparent!important}'"
        " + ' .el-loading-mask .el-loading-spinner{display:none!important}'"
        " + ' .el-loading-mask .el-loading-text{display:none!important}';"
        " const apply = () => {"
        "   const root = document.head || document.documentElement;"
        "   if (!root || document.getElementById('__autodemo_freeze_style')) return false;"
        "   const s = document.createElement('style');"
        "   s.id = '__autodemo_freeze_style';"
        "   s.textContent = css;"
        "   root.appendChild(s);"
        "   return true;"
        " };"
        # 尽早注入；documentElement 尚未建立时等 DOMContentLoaded 再补
        " if (!apply()) document.addEventListener('DOMContentLoaded', () => apply(), { once: true });"
        "})();"
    )


def _ready_mask_js(mask_text: str) -> str:
    """F1：注入全屏深色就绪遮罩（深蓝渐变 + 居中文案 + ⟳）。"""
    return (
        "() => {"
        " const style = document.createElement('style');"
        " style.textContent = '#demo-ready-mask{position:fixed;inset:0;z-index:2147483646;"
        " display:flex;align-items:center;justify-content:center;"
        " background:linear-gradient(135deg,#0f172a 0%,#1e293b 100%);"
        " color:#e2e8f0;font-size:22px;letter-spacing:1px;"
        " opacity:0;transition:opacity .18s ease;cursor:default;}'"
        " ' #demo-ready-mask .demo-ready-text{display:flex;gap:10px;align-items:center;}'"
        " ' #demo-ready-mask .demo-ready-spin{display:inline-block;}';"
        " document.head.appendChild(style);"
        " const mask = document.createElement('div'); mask.id = 'demo-ready-mask';"
        " const text = document.createElement('span'); text.className = 'demo-ready-text';"
        f" text.textContent = {json.dumps(mask_text, ensure_ascii=False)};"
        " const spin = document.createElement('span'); spin.className = 'demo-ready-spin';"
        " spin.textContent = '⟳'; text.appendChild(spin);"
        " document.body.appendChild(mask);"
        " requestAnimationFrame(() => mask.style.opacity = '1');"
        " return mask.id; }"
    )


def _ready_release_js() -> str:
    """就绪后移除根元素底色并淡出遮罩。"""
    return (
        "() => {"
        " const mask = document.getElementById('demo-ready-mask');"
        " if (mask) { mask.style.opacity = '0'; setTimeout(() => mask.remove(), 220); }"
        " if (typeof window.__autodemoHideNavOverlay === 'function') window.__autodemoHideNavOverlay();"
        " document.documentElement.style.removeProperty('background'); }"
    )


def _predicate_js(action: str, spec: str) -> str:
    """把 wait_* 原语编译为 JS 真值表达式（selector/文本经 JSON 转义防注入）。"""
    if action == "wait_gone":
        selector = json.dumps(spec)
        return (
            "() => { const els = document.querySelectorAll(" + selector + ");"
            " return els.length === 0 || Array.from(els).every("
            " e => getComputedStyle(e).display === 'none'"
            " || getComputedStyle(e).visibility === 'hidden'); }"
        )
    if action == "wait_text":
        text = json.dumps(spec)
        return "() => document.body ? document.body.innerText.includes(" + text + ") : false"
    if action == "wait_enabled":
        selector = json.dumps(spec)
        return (
            "() => { const els = document.querySelectorAll(" + selector + ");"
            " if (els.length === 0) return false;"
            " const el = els[els.length - 1];"
            " return !el.disabled && el.getAttribute('aria-disabled') !== 'true'"
            " && getComputedStyle(el).visibility !== 'hidden'; }"
        )
    return spec  # wait_function：调用方传完整函数体


def _run_wait(page: Page, step: dict, shot_id: str, step_index: int) -> None:
    """F3：wait_gone/wait_function/wait_text/wait_enabled 统一轮询（100ms，超时秒）。"""
    action = _action_name(step)
    spec = step[action]
    timeout_ms = int(float(step.get("timeout", 8)) * 1000)
    try:
        page.wait_for_function(_predicate_js(action, spec), timeout=timeout_ms, polling=100)
    except Exception as exc:
        raise RuntimeError(
            f"镜头 {shot_id} 第 {step_index} 步失败：动作={action} 等待超时 {timeout_ms}ms；{exc}"
        ) from exc


def _run_ready(page: Page, step: dict, shot_id: str, step_index: int) -> bool:
    """F1：goto 后保持 document-start 加载遮罩，就绪判据满足后释放；超时保留遮罩。"""
    spec = step["ready"]
    timeout_ms = int(float(spec.get("timeout", 10)) * 1000)
    mask_text = str(spec.get("mask") or "正在载入…")
    try:
        page.evaluate(
            "(text) => { if (window.__autodemoShowNavOverlay) window.__autodemoShowNavOverlay(text); }",
            mask_text,
        )
        if spec.get("selector"):
            # Playwright 的 wait_for_selector 不接受 polling；此前误传会令 ready 静默失败，
            # 导致 document-start 遮罩一直停留。轮询参数只用于 wait_for_function。
            page.wait_for_selector(spec["selector"], timeout=timeout_ms)
        else:
            page.wait_for_function(spec["fn"], timeout=timeout_ms, polling=100)
        page.evaluate(_ready_release_js())
        return True
    except Exception:
        # 宁缺勿造：超时保持遮罩（统一加载卡也远好于无内容纯色段）
        return False


def _ancestor_visibility(page: Page, selector: str) -> dict:
    """F10：失败元素祖先链可见性摘要（display/visibility/opacity + el-collapse 状态）。"""
    try:
        return page.evaluate(
            """
            (selector) => {
              const els = document.querySelectorAll(selector);
              if (els.length === 0) return {found: false, selector};
              const el = els[els.length - 1];
              const chain = [];
              let node = el;
              while (node && node !== document.body && chain.length < 8) {
                const style = getComputedStyle(node);
                chain.push({
                  tag: node.tagName.toLowerCase(),
                  display: style.display,
                  visibility: style.visibility,
                  opacity: style.opacity,
                  hidden: node.hidden === true || node.getAttribute('aria-hidden') === 'true',
                  cls: String(node.className || '').slice(0, 80),
                });
                node = node.parentElement;
              }
              const collapse = el.closest ? el.closest('.el-collapse-item') : null;
              return {
                found: true,
                selector,
                chain,
                inside_collapse: !!collapse,
                collapse_display: collapse ? getComputedStyle(collapse).display : null,
              };
            }
            """,
            selector,
        )
    except Exception as exc:  # noqa: BLE001
        return {"found": False, "selector": selector, "error": str(exc)}


def _run_hook(item: str, *, label: str) -> None:
    """F12：pre_record/post_record 钩子（http(s) GET 或本地 Python 脚本）。"""
    if item.startswith(("http://", "https://")):
        with urllib.request.urlopen(item, timeout=15) as resp:  # noqa: S310
            resp.read()
        return
    path = Path(item)
    if not path.is_file():
        raise RuntimeError(f"{label} 钩子脚本不存在：{path}")
    subprocess.run([sys.executable, str(path)], check=True)  # noqa: S603


class ShotRecordError(RuntimeError):
    """录制已结束但镜头产物缺失。"""

    def __init__(self, shot_id: str, message: str) -> None:
        super().__init__(message)
        self.shot_id = shot_id


@dataclass
class RecordedShot:
    index: int
    id: str
    path: Path
    reused: bool
    findings: list[dict] = field(default_factory=list)
    allow_freeze: bool = False
    timeline: dict = field(default_factory=dict)


def _action_name(step: dict) -> str:
    actions = [key for key in step if key in SUPPORTED_ACTIONS]
    if not actions:
        raise ValueError(f"未知步骤: {list(step)}")
    return actions[0]


def _action_target(action: str, step: dict) -> str:
    value = step.get(action)
    if action == "goto":
        return value if isinstance(value, str) else str(value.get("path", ""))
    if action == "fill":
        return str(value.get("selector", ""))
    if action == "scroll":
        return f"dy={value.get('dy', 300)}"
    if action == "eval":
        return str(value)[:80]
    return str(value)


def _install_diagnostics(page: Page) -> dict:
    """采集 console、页面异常与失败请求，作为外部 Agent 的排障证据。"""
    diag: dict = {
        "console": [],
        "pageerror": [],
        "failed_requests": [],
        "request_failed": [],
    }

    def on_console(message) -> None:
        try:
            diag["console"].append({"type": message.type, "text": message.text})
        except Exception:
            pass

    def on_pageerror(error) -> None:
        try:
            diag["pageerror"].append(str(error))
        except Exception:
            pass

    def on_response(response) -> None:
        try:
            if response.status >= 400:
                diag["failed_requests"].append({"url": response.url, "status": response.status})
        except Exception:
            pass

    def on_requestfailed(request) -> None:
        try:
            diag["request_failed"].append(
                {"url": request.url, "failure": str(request.failure or "request failed")}
            )
        except Exception:
            pass

    try:
        page.on("console", on_console)
        page.on("pageerror", on_pageerror)
        page.on("response", on_response)
        page.on("requestfailed", on_requestfailed)
    except Exception:
        pass
    return diag


def _diag_mark(diag: dict) -> dict[str, int]:
    return {key: len(values) for key, values in diag.items() if isinstance(values, list)}


def _diag_slice(diag: dict, mark: dict[str, int]) -> dict[str, list]:
    return {
        key: values[mark.get(key, 0):]
        for key, values in diag.items()
        if isinstance(values, list)
    }


def _write_diagnostics(evidence: Path, diag: dict) -> None:
    evidence.mkdir(parents=True, exist_ok=True)
    lines = [f"[{item.get('type', '')}] {item.get('text', '')}" for item in diag.get("console", [])]
    lines.extend(f"[pageerror] {message}" for message in diag.get("pageerror", []))
    (evidence / "console.log").write_text("\n".join(lines), encoding="utf-8")
    network = list(diag.get("failed_requests", [])) + list(diag.get("request_failed", []))
    (evidence / "network.json").write_text(
        json.dumps(network, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _capture_failure(
    page: Page | None,
    out_dir: Path,
    stem: str,
    evidence_root: Path | None = None,
    diag: dict | None = None,
    selector: str = "",
) -> None:
    if page is None:
        return
    evidence = (evidence_root or out_dir / "evidence") / stem
    try:
        shot_png = out_dir / f"{stem}.error.png"
        page.screenshot(path=str(shot_png), full_page=True)
        html = page.content()
        (out_dir / f"{stem}.error.html").write_text(html, encoding="utf-8")
        evidence.mkdir(parents=True, exist_ok=True)
        if shot_png.exists():
            shutil.copy2(shot_png, evidence / "error.png")
        (evidence / "dom.html").write_text(html, encoding="utf-8")
    except Exception:
        # 诊断采集失败时不能覆盖原始自动化错误。
        pass
    if selector:
        summary = _ancestor_visibility(page, selector)
        try:
            (evidence / "visibility.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass
    if diag is not None:
        try:
            _write_diagnostics(evidence, diag)
        except Exception:
            pass


def run_steps(
    page: Page,
    steps: list[dict],
    base_url: str,
    timeout: int = 30000,
    shot_id: str = "setup",
    timings: dict | None = None,
) -> float | None:
    """执行镜头步骤；返回镜头内首次 ready 成功的 monotonic 时间戳。

    传入 ``timings`` 时写入 ``nav_hidden_at``：本次步骤中首次隐藏导航加载
    遮罩的 monotonic 时间戳（goto 自动收起或 ready 成功时），供录制阶段
    自动裁掉片头遮罩段。
    """
    first_ready_at: float | None = None
    nav_hidden_at: float | None = None
    for step_index, step in enumerate(steps, 1):
        action = _action_name(step)
        target = _action_target(action, step)
        try:
            step_timeout = int(step.get("timeout", timeout))
            if action == "goto":
                spec = step["goto"]
                path = spec if isinstance(spec, str) else spec["path"]
                url = path if path.startswith("http") else base_url.rstrip("/") + "/" + path.lstrip("/")
                page.goto(
                    url,
                    timeout=step_timeout,
                    wait_until=step.get("wait_until", "domcontentloaded"),
                )
                has_ready_gate = any(
                    _action_name(later_step) == "ready" for later_step in steps[step_index:]
                )
                if not has_ready_gate:
                    # 无显式 ready 判据的静态卡/简单页：给 load 一个短等待后收遮罩。
                    try:
                        page.wait_for_load_state("load", timeout=min(step_timeout, 3000))
                    except Exception:
                        pass
                    try:
                        page.evaluate(
                            "() => window.__autodemoHideNavOverlay && window.__autodemoHideNavOverlay()"
                        )
                        if nav_hidden_at is None:
                            nav_hidden_at = time.monotonic()
                    except Exception:
                        pass
            elif action == "click":
                page.click(step["click"], timeout=step_timeout)
            elif action == "fill":
                spec = step["fill"]
                page.fill(spec["selector"], str(spec.get("text", "")), timeout=step_timeout)
            elif action == "press":
                page.keyboard.press(step["press"])
            elif action == "hover":
                page.hover(step["hover"], timeout=step_timeout)
            elif action == "wait":
                time.sleep(float(step["wait"]))
            elif action == "wait_for":
                page.wait_for_selector(step["wait_for"], timeout=step_timeout)
            elif action == "scroll":
                page.mouse.wheel(0, int(step["scroll"].get("dy", 300)))
            elif action == "eval":
                page.evaluate(step["eval"])
            elif action == "screenshot":
                _set_cursor_hidden(page, True)
                try:
                    page.screenshot(
                        path=str(step["screenshot"]),
                        full_page=bool(step.get("full_page", False)),
                    )
                finally:
                    _set_cursor_hidden(page, False)
            elif action == "ready":
                ready_ok = _run_ready(page, step, shot_id, step_index)
                if ready_ok:
                    ready_at = time.monotonic()
                    if first_ready_at is None:
                        first_ready_at = ready_at
                    if nav_hidden_at is None:
                        nav_hidden_at = ready_at
            elif action in {"wait_gone", "wait_function", "wait_text", "wait_enabled"}:
                _run_wait(page, step, shot_id, step_index)
        except Exception as exc:
            error = RuntimeError(
                f"镜头 {shot_id} 第 {step_index} 步失败：动作={action}，目标={target!r}；原因：{exc}"
            )
            # F10：把失败目标带给 record_shots 采集祖先链可见性摘要
            error.step_selector = (  # type: ignore[attr-defined]
                target
                if action
                in {"click", "fill", "hover", "wait_for", "wait_gone", "wait_enabled"}
                else ""
            )
            raise error from exc
    if timings is not None:
        timings["nav_hidden_at"] = nav_hidden_at
    return first_ready_at


NAV_MASK_TRIM_SAFETY_SECONDS = 0.12


def leading_mask_gate_seconds(
    shot: Shot,
    shot_wall_start: float,
    first_ready_at: float | None,
    timings: dict,
) -> tuple[float, bool]:
    """计算片头需要裁掉的秒数，返回 (秒数, 是否为片头遮罩自动裁剪)。

    - 显式 ``record_after_ready``：裁到镜头内首个 ready 成功点；
    - 默认行为：镜头以 goto 开场时，遮罩隐藏前画面只有空白页与「页面加载中」
      遮罩，不应进入成片（否则视频封面就是加载卡），自动裁到遮罩隐藏点。
      这层保护由引擎兜底，不依赖 YAML 手工声明。
    - 自动裁剪额外留出 ``NAV_MASK_TRIM_SAFETY_SECONDS`` 安全余量：遮罩隐藏到
      下一帧渲染、以及录制视频时间戳相对 t0 的启动偏移，都会让隐藏瞬间之后
      仍残留一两帧遮罩。
    """
    if shot.record_after_ready and first_ready_at is not None:
        return max(0.0, first_ready_at - shot_wall_start), False
    nav_hidden_at = timings.get("nav_hidden_at")
    starts_with_goto = bool(shot.steps) and _action_name(shot.steps[0]) == "goto"
    if starts_with_goto and nav_hidden_at is not None:
        gate = max(0.0, nav_hidden_at - shot_wall_start) + NAV_MASK_TRIM_SAFETY_SECONDS
        return gate, True
    return 0.0, False


def _split_continuous_clip(
    raw: Path,
    dest: Path,
    start: float,
    end: float | None,
    total: float | None,
) -> None:
    """从连续录制中切出单个镜头，重新编码保证帧精确。"""
    start = max(start, 0.0)
    if total is not None:
        if start >= total - 0.05:
            start = max(total - 0.05, 0.0)
        if end is not None:
            end = min(end, total)
    if end is not None and end <= start + 0.05:
        end = start + 0.05
    if dest.exists():
        dest.unlink()
    # F5：-ss 放输入侧在长 raw 上会落到末尾关键帧之后导致整段冻结；改放输出侧精确重编码。
    args: list[str] = ["-i", str(raw), "-ss", f"{start:.3f}"]
    if end is not None:
        args += ["-t", f"{end - start:.3f}"]
    args += [
        "-an",
        "-c:v",
        "libvpx-vp9",
        "-deadline",
        "realtime",
        "-cpu-used",
        "8",
        "-b:v",
        "0",
        "-crf",
        "24",
        str(dest),
    ]
    ffmpeg(args)


def record_shots(
    demo: Demo,
    out_dir: str | Path,
    only: Iterable[str] | None = None,
    force: bool = False,
    evidence_dir: str | Path | None = None,
) -> list[RecordedShot]:
    """Record one webm per shot. `setup` runs on a throwaway page first.

    Cookies persist inside the context, so a login setup applies to all shots.
    Existing recordings are reused unless they are explicitly selected or
    ``force=True`` is used without an ``only`` filter.

    Shots marked ``continuation: true`` are recorded in the same page and the
    same continuous video as the previous shot, then cut apart afterwards;
    the page state and view are carried over so the cut is seamless.
    """
    if demo.platform == "win32":
        from .desktop import record_desktop_shots

        return record_desktop_shots(
            demo, out_dir, only=only, force=force, evidence_dir=evidence_dir
        )

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    evidence_root = Path(evidence_dir) if evidence_dir else out / "evidence"
    tmp = out / "_pw"
    tmp.mkdir(parents=True, exist_ok=True)

    only_set = set(only) if only is not None else None
    if only_set is not None:
        known = {shot.id for shot in demo.shots}
        unknown = sorted(only_set - known)
        if unknown:
            raise ValueError(f"--only 包含 YAML 中不存在的镜头 id: {', '.join(unknown)}")

    artifacts: list[RecordedShot] = []
    decisions: dict[int, bool] = {}
    keys: dict[int, dict] = {}
    pv_version = browser_version()

    for idx, shot in enumerate(demo.shots, 1):
        dest = out / f"{idx:02d}-{shot.id}.webm"
        key = artifact_key(demo, shot, browser_version=pv_version)
        keys[idx] = key
        selected = only_set is not None and shot.id in only_set
        if selected or (only_set is None and force):
            should_record = True
        else:
            should_record = not is_reusable(dest, key)
        # F13：事故期录的残片 webm（时长 0/解析失败）自动隔离，避免静默复用
        if not should_record and dest.exists():
            try:
                info = probe_media(dest)
            except Exception:
                info = None
            duration = float(info.get("duration") or 0.0) if isinstance(info, dict) else 0.0
            invalid = isinstance(info, dict) and info.get("has_video", True) and duration <= 0.05
            if invalid:
                broken = dest.with_name(dest.name + ".broken")
                try:
                    dest.replace(broken)
                    should_record = True
                    print(
                        f"[录制] 镜头 {shot.id} 旧 webm 不可用（时长 {duration:.2f}s），"
                        f"已隔离为 {broken.name} 并重新录制"
                    )
                except Exception:
                    pass
        # F13：录制环境指纹变化提示全量重录（fingerprint 已进 cache key，会触发重录）
        if should_record and demo.fingerprint and dest.exists():
            old_meta = read_meta(dest)
            if isinstance(old_meta, dict):
                old_inputs = old_meta.get("inputs") or {}
                old_fp = old_inputs.get("fingerprint", "") if isinstance(old_inputs, dict) else ""
                if old_fp and old_fp != demo.fingerprint:
                    print(
                        f"[录制] 环境指纹变化（{old_fp} → {demo.fingerprint}），"
                        f"镜头 {shot.id} 将重录；建议全量重录保持一致"
                    )
        if not should_record:
            mark_reused(dest, key)

        # F14：含 screenshot 步骤的图卡/读屏镜头自动豁免 FREEZE_FRAME
        allow_freeze = shot.allow_freeze or any(
            _action_name(step) == "screenshot" for step in shot.steps
        )
        decisions[idx] = should_record
        artifacts.append(
            RecordedShot(
                index=idx, id=shot.id, path=dest, reused=not should_record, allow_freeze=allow_freeze
            )
        )

    runs: list[list[int]] = []
    for idx, shot in enumerate(demo.shots, 1):
        if idx == 1 or not shot.continuation:
            runs.append([idx])
        else:
            runs[-1].append(idx)
    pending_runs = [run for run in runs if any(decisions[idx] for idx in run)]
    if demo.shots and demo.shots[-1].continuation:
        print("[录制] 警告：末镜 continuation=true，末段切分易 FREEZE，建议末镜拆回独立 goto")

    if not pending_runs:
        print("[录制] 所有镜头素材均已存在，跳过浏览器录制")
        shutil.rmtree(tmp, ignore_errors=True)
        return artifacts

    if any(len(run) > 1 for run in pending_runs):
        ensure_tool("ffmpeg", "连续镜头分镜需要")

    for item in demo.pre_record:
        print(f"[钩子] pre_record: {item}")
        _run_hook(item, label="pre_record")

    try:
        p = sync_playwright().start()
        browser = p.chromium.launch(headless=demo.headless, args=demo.browser_args)

        def effective_freeze(shot: Shot) -> bool:
            if shot.freeze_animations is None:
                return demo.freeze_animations
            return shot.freeze_animations

        def new_context(freeze_animations: bool | None = None):
            context = browser.new_context(
                viewport={"width": demo.viewport.width, "height": demo.viewport.height},
                record_video_dir=str(tmp),
                record_video_size={"width": demo.viewport.width, "height": demo.viewport.height},
            )
            if demo.cursor_highlight:
                install_cursor_highlight(context)
            install_mask_selectors(context, demo.mask_selectors)
            install_page_background(context, demo.page_background)
            install_nav_overlay(context)
            install_freeze_animations(
                context,
                demo.freeze_animations if freeze_animations is None else freeze_animations,
            )
            if demo.block_external:
                base_host = urlsplit(demo.base_url).hostname or ""

                def _guard(route):
                    host = urlsplit(route.request.url).hostname or ""
                    if host in (base_host, "127.0.0.1", "localhost"):
                        route.continue_()
                    else:
                        route.abort()

                context.route("**/*", _guard)
            return context

        first_pending = demo.shots[pending_runs[0][0] - 1] if pending_runs else None
        ctx = new_context(effective_freeze(first_pending)) if first_pending else new_context()
        setup_page: Page | None = None
        shared_setup_page = False
        try:
            if demo.setup:
                if demo.shared_setup:
                    # F15：setup 与首镜共享同一页面/上下文，预热导航对首镜直接生效
                    shared_setup_page = True
                    print(f"[录制] setup（与首镜共享上下文，{len(demo.setup)} 步）")
                else:
                    print(f"[录制] setup（不导出，{len(demo.setup)} 步）")
                setup_page = ctx.new_page()
                setup_diag = _install_diagnostics(setup_page)
                try:
                    run_steps(setup_page, demo.setup, demo.base_url, shot_id="setup")
                except Exception:
                    _capture_failure(
                        setup_page, out, "setup", evidence_root=evidence_root, diag=setup_diag
                    )
                    raise
                finally:
                    if not shared_setup_page:
                        setup_page.close()
                        setup_page = None

            for run_index, run in enumerate(pending_runs):
                first_idx = run[0]
                first_shot = demo.shots[first_idx - 1]
                if shared_setup_page and run_index == 0 and first_idx == 1:
                    shot_ctx = ctx
                    page = setup_page
                    setup_page = None
                else:
                    shot_ctx = (
                        new_context(effective_freeze(first_shot))
                        if first_shot.fresh_context
                        else ctx
                    )
                    page = shot_ctx.new_page()
                if demo.page_background:
                    # 仅 Chromium：把渲染器默认底色（含导航提交瞬间的空白帧）设为深色
                    color = _cdp_color(demo.page_background)
                    if color:
                        try:
                            cdp = shot_ctx.new_cdp_session(page)
                            cdp.send(
                                "Emulation.setDefaultBackgroundColorOverride",
                                {"color": color},
                            )
                        except Exception:
                            pass
                diag = _install_diagnostics(page)
                video = page.video
                t0 = time.monotonic()
                bounds: list[tuple[int, float]] = []
                active_idx = first_idx
                try:
                    for idx in run:
                        active_idx = idx
                        shot = demo.shots[idx - 1]
                        if not decisions[idx]:
                            artifacts[idx - 1].reused = False
                        suffix = "（承接上一镜，连续录制）" if shot.continuation else ""
                        print(f"[录制] {idx}/{len(demo.shots)} {shot.id}{suffix}")
                        shot_wall_start = time.monotonic()
                        t_start = shot_wall_start - t0
                        diag_before = _diag_mark(diag)
                        timings: dict = {}
                        first_ready_at = run_steps(
                            page,
                            shot.steps,
                            demo.base_url,
                            shot_id=shot.id,
                            timings=timings,
                        )
                        gate_seconds, auto_mask_trim = leading_mask_gate_seconds(
                            shot, shot_wall_start, first_ready_at, timings
                        )
                        effective_start = t_start + gate_seconds
                        if gate_seconds > 0.05:
                            label = (
                                "自动裁掉片头加载遮罩段"
                                if auto_mask_trim
                                else "从首个就绪点开始"
                            )
                            print(f"[录制] {shot.id}: {label}，裁除 {gate_seconds:.2f}s")
                        bounds.append((idx, effective_start))
                        recorded = artifacts[idx - 1]
                        recorded.findings = check_blank_page(
                            page,
                            shot.id,
                            demo.quality,
                            evidence_dir=evidence_root / shot.id,
                        )
                        diag_shot = _diag_slice(diag, diag_before)
                        if any(diag_shot.values()):
                            shot_evidence = evidence_root / shot.id
                            try:
                                _write_diagnostics(shot_evidence, diag_shot)
                                evidence_files = [
                                    str(shot_evidence / "console.log"),
                                    str(shot_evidence / "network.json"),
                                ]
                            except Exception:
                                evidence_files = []
                            recorded.findings.extend(
                                check_page_diagnostics(diag_shot, shot.id, evidence=evidence_files)
                            )
                        if recorded.findings:
                            for finding in recorded.findings:
                                print(
                                    f"[质检] 镜头 {shot.id}: {finding['code']} - {finding['message']}"
                                )
                    page.close()
                    raw = video.path()
                    if not raw.exists():
                        failed_shot = demo.shots[bounds[-1][0] - 1]
                        raise ShotRecordError(
                            failed_shot.id, f"镜头 {failed_shot.id} 录制完成但未生成视频文件"
                        )
                    if len(bounds) == 1:
                        idx, effective_start = bounds[0]
                        shot = demo.shots[idx - 1]
                        dest = artifacts[idx - 1].path
                        if dest.exists():
                            dest.unlink()
                        if effective_start > 0.05:
                            try:
                                total = ffprobe_duration(raw)
                            except Exception:
                                total = None
                            _split_continuous_clip(raw, dest, effective_start, None, total)
                        else:
                            shutil.move(str(raw), str(dest))
                        if not dest.exists():
                            raise ShotRecordError(
                                shot.id, f"镜头 {shot.id} 录制完成但未生成视频文件：{dest}"
                            )
                        write_meta(dest, keys[idx])
                    else:
                        total: float | None
                        try:
                            total = ffprobe_duration(raw)
                        except Exception:
                            total = None
                        for pos, (idx, t_start) in enumerate(bounds):
                            end = bounds[pos + 1][1] if pos + 1 < len(bounds) else None
                            shot = demo.shots[idx - 1]
                            dest = artifacts[idx - 1].path
                            _split_continuous_clip(raw, dest, t_start, end, total)
                            if not dest.exists():
                                raise ShotRecordError(
                                    shot.id, f"镜头 {shot.id} 录制完成但未生成视频文件：{dest}"
                                )
                            write_meta(dest, keys[idx])
                except Exception as exc:
                    failed_shot = demo.shots[active_idx - 1]
                    _capture_failure(
                        page,
                        out,
                        f"{active_idx:02d}-{failed_shot.id}",
                        evidence_root=evidence_root,
                        diag=diag,
                        selector=getattr(exc, "step_selector", ""),
                    )
                    try:
                        page.close()
                    except Exception:
                        pass
                    raise
                finally:
                    if first_shot.fresh_context:
                        shot_ctx.close()
        finally:
            if setup_page is not None:
                try:
                    setup_page.close()
                except Exception:
                    pass
            browser.close()
            p.stop()
    finally:
        for item in demo.post_record:
            try:
                print(f"[钩子] post_record: {item}")
                _run_hook(item, label="post_record")
            except Exception as exc:  # noqa: BLE001
                print(f"[钩子] post_record 失败：{item}；{exc}")

    shutil.rmtree(tmp, ignore_errors=True)
    return artifacts
