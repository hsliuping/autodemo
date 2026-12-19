"""Per-shot browser recording with Playwright."""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable
from urllib.parse import urlsplit

from playwright.sync_api import Page, sync_playwright

from .av import ensure_tool, ffmpeg, ffprobe_duration
from .cache import artifact_key, browser_version, is_reusable, mark_reused, write_meta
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
    """Inject a generic cursor/click highlight into every recorded page."""
    context.add_init_script(CURSOR_INIT_SCRIPT)


def install_mask_selectors(context, selectors: list[str]) -> None:
    """Hide caller-specified sensitive elements before first paint."""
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
        # The cursor layer must never break the requested browser action.
        pass


class ShotRecordError(RuntimeError):
    """Recording finished but the shot artifact is missing."""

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
    """Collect console, page errors and failed requests for Agent evidence."""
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
        # Diagnostics must not replace the original automation error.
        pass
    if diag is not None:
        try:
            _write_diagnostics(evidence, diag)
        except Exception:
            pass


def run_steps(page: Page, steps: list[dict], base_url: str, timeout: int = 30000, shot_id: str = "setup") -> None:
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
        except Exception as exc:
            raise RuntimeError(
                f"镜头 {shot_id} 第 {step_index} 步失败：动作={action}，目标={target!r}；原因：{exc}"
            ) from exc


def _split_continuous_clip(
    raw: Path,
    dest: Path,
    start: float,
    end: float | None,
    total: float | None,
) -> None:
    """Cut one shot out of a continuous recording, re-encoding for frame accuracy."""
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
    args: list[str] = ["-ss", f"{start:.3f}", "-i", str(raw)]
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
            if not should_record:
                mark_reused(dest, key)

        decisions[idx] = should_record
        artifacts.append(RecordedShot(index=idx, id=shot.id, path=dest, reused=not should_record))

    runs: list[list[int]] = []
    for idx, shot in enumerate(demo.shots, 1):
        if idx == 1 or not shot.continuation:
            runs.append([idx])
        else:
            runs[-1].append(idx)
    pending_runs = [run for run in runs if any(decisions[idx] for idx in run)]

    if not pending_runs:
        print("[录制] 所有镜头素材均已存在，跳过浏览器录制")
        shutil.rmtree(tmp, ignore_errors=True)
        return artifacts

    if any(len(run) > 1 for run in pending_runs):
        ensure_tool("ffmpeg", "连续镜头分镜需要")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=demo.headless, args=demo.browser_args)

        def new_context():
            context = browser.new_context(
                viewport={"width": demo.viewport.width, "height": demo.viewport.height},
                record_video_dir=str(tmp),
                record_video_size={"width": demo.viewport.width, "height": demo.viewport.height},
            )
            if demo.cursor_highlight:
                install_cursor_highlight(context)
            install_mask_selectors(context, demo.mask_selectors)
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

        ctx = new_context()
        setup_page: Page | None = None
        try:
            if demo.setup:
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
                    setup_page.close()
                    setup_page = None

            for run in pending_runs:
                first_idx = run[0]
                first_shot = demo.shots[first_idx - 1]
                shot_ctx = new_context() if first_shot.fresh_context else ctx
                page = shot_ctx.new_page()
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
                        t_start = time.monotonic() - t0
                        diag_before = _diag_mark(diag)
                        run_steps(page, shot.steps, demo.base_url, shot_id=shot.id)
                        bounds.append((idx, t_start))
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
                        idx = bounds[0][0]
                        shot = demo.shots[idx - 1]
                        dest = artifacts[idx - 1].path
                        if dest.exists():
                            dest.unlink()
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
                except Exception:
                    failed_shot = demo.shots[active_idx - 1]
                    _capture_failure(
                        page,
                        out,
                        f"{active_idx:02d}-{failed_shot.id}",
                        evidence_root=evidence_root,
                        diag=diag,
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

    shutil.rmtree(tmp, ignore_errors=True)
    return artifacts
