"""命令行入口。"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import importlib.util
import io
import json
import re
import sys
from pathlib import Path
from typing import Iterable

from . import __version__
from .artifacts import export_artifacts
from .bundle import DEFAULT_VERSION, distribute_packages, package_demo, publish_package
from .ci import DEFAULT_VERSION as CI_DEFAULT_VERSION, run_ci
from .release import DEFAULT_CHANGELOG, build_release as _build_release
from .av import ensure_tool, ffprobe_duration, probe_media, resolve_tool
from .cache import artifact_key, is_reusable, mark_reused, read_meta, write_meta
from .cards import DEFAULT_CARDS_PORT, lint_cards, serve_cards
from .studio import DEFAULT_STUDIO_PORT, build_catalog, serve_studio
from .compose import build_shot_clip, burn_subtitles, clip_cache_key, concat_clips
from .knowledge import get_guide, list_topics
from .voices import DEFAULT_VOICE, list_voices
from .preflight import require_preflight, run_preflight
from .qc import (
    check_subtitles,
    check_uniform_frame,
    check_video_quality,
    check_white_screen,
    make_finding,
)
from .reporting import classify_error, write_failure_context, write_report
from .schema import SUPPORTED_ACTIONS, Demo, load_demo
from .screen import record_screen
from .subtitles import build_srt, split_chunks


def _parse_only(values: list[str] | None) -> list[str] | None:
    if not values:
        return None
    ids: list[str] = []
    for value in values:
        ids.extend(part.strip() for part in value.split(",") if part.strip())
    return list(dict.fromkeys(ids)) or None


def _validate_only(demo: Demo, only: list[str] | None) -> None:
    if only is None:
        return
    known = {shot.id for shot in demo.shots}
    unknown = sorted(set(only) - known)
    if unknown:
        raise ValueError(f"--only 包含 YAML 中不存在的镜头 id: {', '.join(unknown)}")


def _output_paths(args: argparse.Namespace, demo: Demo) -> tuple[Path, Path, Path]:
    out = Path(args.out) if getattr(args, "out", None) else Path("dist") / f"{demo.name}.mp4"
    srt = out.with_suffix(".srt")
    burned = out.with_name(f"{out.stem}-burned{out.suffix}")
    return out, srt, burned


def _write_report(path: Path, report: dict) -> None:
    write_report(path, report)


def _check(_args) -> None:
    ok = True
    checks: list[dict] = []

    def record(name: str, passed: bool, detail: str, *, optional: bool = False) -> None:
        nonlocal ok
        if not passed and not optional:
            ok = False
        checks.append({"name": name, "ok": passed, "optional": optional, "detail": detail})

    ffmpeg_path = resolve_tool("ffmpeg")
    ffprobe_path = resolve_tool("ffprobe")
    if ffmpeg_path:
        print(f"ffmpeg     OK  {ffmpeg_path}")
        record("ffmpeg", True, str(ffmpeg_path))
    else:
        print("ffmpeg     未安装（winget install Gyan.FFmpeg）")
        record("ffmpeg", False, "未安装（winget install Gyan.FFmpeg）")
    if ffprobe_path:
        print(f"ffprobe    OK  {ffprobe_path}")
        record("ffprobe", True, str(ffprobe_path))
    else:
        print("ffprobe    未安装（随 ffmpeg 一起安装）")
        record("ffprobe", False, "未安装（随 ffmpeg 一起安装）")

    if importlib.util.find_spec("edge_tts") is None:
        print("edge-tts   未安装（pip install -e . 应已包含）")
        record("edge-tts", False, "未安装（pip install -e . 应已包含）")
    else:
        print("edge-tts   OK")
        record("edge-tts", True, "OK")

    if importlib.util.find_spec("playwright") is None:
        print("playwright 未安装（pip install -e . 应已包含）")
        record("playwright", False, "未安装（pip install -e . 应已包含）")
    else:
        print("playwright OK")
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                chromium = Path(p.chromium.executable_path)
            if chromium.exists():
                print(f"chromium   OK  {chromium}")
                record("playwright", True, "OK")
                record("chromium", True, str(chromium))
            else:
                print(f"chromium   未安装：{chromium}")
                print("           请运行: playwright install chromium")
                record("playwright", True, "OK")
                record("chromium", False, f"未安装：{chromium}；请运行: playwright install chromium")
        except Exception as exc:
            print(f"chromium   检查失败：{exc}")
            print("           请运行: playwright install chromium")
            record("chromium", False, f"检查失败：{exc}；请运行: playwright install chromium")

    # Windows 桌面能力为可选项，缺失不影响 Web 流水线。
    desktop_missing: list[str] = []
    if importlib.util.find_spec("pywinauto") is None:
        desktop_missing.append("pywinauto")
    else:
        print("pywinauto  OK")
    if importlib.util.find_spec("PIL") is None:
        desktop_missing.append("pillow")
    if importlib.util.find_spec("cv2") is None:
        desktop_missing.append("opencv-python")
    if desktop_missing:
        print("desktop    可选依赖未安装：" + ", ".join(desktop_missing))
        print("           win32 平台需要: pip install -e \".[desktop]\"")
        record("desktop", False, "可选依赖未安装：" + ", ".join(desktop_missing), optional=True)
    else:
        ocr_name = "未检测到"
        for name, module in (("rapidocr", "rapidocr_onnxruntime"), ("pytesseract", "pytesseract")):
            if importlib.util.find_spec(module) is not None:
                ocr_name = name
                break
        if ocr_name == "未检测到":
            print("desktop    UIA/图像匹配 OK；OCR 未检测到（win_wait_text 不可用）")
            print("           OCR 支持: pip install rapidocr-onnxruntime 或 pytesseract")
            record("desktop", True, "UIA/图像匹配 OK；OCR 未检测到（win_wait_text 不可用）", optional=True)
            record("ocr", False, "未检测到；pip install rapidocr-onnxruntime 或 pytesseract", optional=True)
        else:
            print(f"desktop    OK（OCR: {ocr_name}）")
            record("desktop", True, f"OK（OCR: {ocr_name}）", optional=True)
            record("ocr", True, ocr_name, optional=True)

    # 多格式产物（PPTX/封面/图文卡片）为可选能力。
    artifacts_missing: list[str] = []
    if importlib.util.find_spec("pptx") is None:
        artifacts_missing.append("python-pptx")
    if importlib.util.find_spec("PIL") is None:
        artifacts_missing.append("pillow")
    if artifacts_missing:
        print("artifacts  可选依赖未安装：" + ", ".join(artifacts_missing))
        print("           多格式产物需要: pip install -e \".[artifacts]\"")
        record("artifacts", False, "可选依赖未安装：" + ", ".join(artifacts_missing), optional=True)
    else:
        print("artifacts  OK（PPTX/封面/图文卡片）")
        record("artifacts", True, "OK", optional=True)

    report = {"status": "ok" if ok else "failed", "checks": checks}
    if getattr(_args, "json", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if not ok:
            raise SystemExit(1)
        return
    if not ok:
        raise SystemExit(1)
    print("全部依赖就绪。")


def _validate(args) -> dict:
    demo = load_demo(args.demo, args.context)
    shots = []
    for index, shot in enumerate(demo.shots, 1):
        actions = [
            next((key for key in step if key in SUPPORTED_ACTIONS), "unknown")
            for step in shot.steps
        ]
        shots.append(
            {
                "index": index,
                "id": shot.id,
                "narration": shot.narration,
                "actions": actions,
                "fresh_context": shot.fresh_context,
                "step_count": len(shot.steps),
            }
        )
    return {
        "status": "ok",
        "demo": demo.name,
        "platform": demo.platform,
        "shots": shots,
        "quality": dataclasses.asdict(demo.quality),
    }


def _record_run(args) -> tuple[Demo, list]:
    demo = load_demo(args.demo, args.context)
    only = _parse_only(args.only)
    _validate_only(demo, only)
    require_preflight(demo, log=print, work_dir=args.out)
    if demo.fingerprint:
        mismatched: list[str] = []
        for idx, shot in enumerate(demo.shots, 1):
            meta = read_meta(Path(args.out) / f"{idx:02d}-{shot.id}.webm")
            inputs = (meta or {}).get("inputs") or {}
            if inputs.get("fingerprint") not in ("", demo.fingerprint):
                mismatched.append(shot.id)
        if mismatched:
            print(
                f"[缓存] 录制环境指纹变化（{'、'.join(mismatched)}），建议全量重录（--force）"
            )

    from .record import record_shots

    if demo.cards_dir:
        with serve_cards(demo.cards_dir) as server:
            print(f"[图卡] 静态服务已拉起：{server['url']}（根目录 {demo.cards_dir}）")
            recordings = record_shots(
                demo,
                args.out,
                only=only,
                force=args.force,
                evidence_dir=getattr(args, "evidence_dir", None),
            )
    else:
        recordings = record_shots(
            demo,
            args.out,
            only=only,
            force=args.force,
            evidence_dir=getattr(args, "evidence_dir", None),
        )
    return demo, recordings


def _preflight(args) -> dict:
    demo = load_demo(args.demo, args.context)
    if demo.preflight.empty:
        print(f"[前置检查] {demo.name} 未配置 demo.preflight")
        return {
            "status": "ok",
            "demo": demo.name,
            "platform": demo.platform,
            "checks": [],
            "exit_code": 0,
        }
    result = run_preflight(demo, log=print)
    if result["ok"]:
        return {
            "status": "ok",
            "demo": demo.name,
            "platform": demo.platform,
            "checks": result["checks"],
            "exit_code": 0,
        }
    summary = "；".join(
        f"{check['kind']} {check['target']}：{check['detail']}" for check in result["failed"]
    )
    return {
        "status": "failed",
        "demo": demo.name,
        "platform": demo.platform,
        "checks": result["checks"],
        "error": {
            "code": "ENVIRONMENT",
            "message": f"环境前置检查未通过（{len(result['failed'])} 项）：{summary}",
            "type": "PreflightError",
        },
        "exit_code": 1,
    }


def _record(args) -> dict:
    demo, recordings = _record_run(args)
    return {
        "status": "ok",
        "demo": demo.name,
        "platform": demo.platform,
        "shots": [
            {
                "index": recorded.index,
                "id": recorded.id,
                "video": str(Path(recorded.path).resolve()),
                "reused": recorded.reused,
            }
            for recorded in recordings
        ],
        "findings": [
            finding for recorded in recordings for finding in getattr(recorded, "findings", [])
        ],
    }


def _produce_voice(
    demo: Demo,
    audio_dir: Path,
    only: list[str] | None = None,
    force: bool = False,
) -> list[dict]:
    ensure_tool("ffprobe", "测量音频时长需要")
    audio_dir.mkdir(parents=True, exist_ok=True)
    only_set = set(only) if only is not None else None
    items: list[dict] = []

    for idx, shot in enumerate(demo.shots, 1):
        audio_path = audio_dir / f"{idx:02d}-{shot.id}.mp3"
        key = artifact_key(demo, shot, audio=True)
        selected = only_set is not None and shot.id in only_set
        should_synth = (
            selected
            or (force and only_set is None)
            or not is_reusable(audio_path, key)
        )

        if should_synth:
            from .tts import synth

            # F13：旁白/上下文变更导致音频失效时明确提示
            if audio_path.is_file() and not selected and not force:
                previous = read_meta(audio_path) or {}
                inputs = previous.get("inputs") or {}
                if inputs.get("narration") not in (None, shot.narration):
                    print(f"[配音] 镜头 {shot.id} 旁白已变更，旧音频失效，自动重新生成")
            print(f"[配音] {idx}/{len(demo.shots)} {shot.id}（{demo.voice}）")
            synth(shot.narration, demo.voice, demo.rate, audio_path)
            write_meta(audio_path, key)
            reused = False
        else:
            print(f"[配音] {idx}/{len(demo.shots)} {shot.id}（复用已有音频）")
            mark_reused(audio_path, key)
            reused = True

        items.append(
            {
                "id": shot.id,
                "audio": ffprobe_duration(audio_path),
                "chunks": split_chunks(shot.narration, demo.subtitle_max_chars),
                "audio_path": audio_path,
                "reused": reused,
            }
        )
    return items


def _voice(args) -> dict:
    demo = load_demo(args.demo, args.context, allow_unresolved_env=True)
    only = _parse_only(args.only)
    _validate_only(demo, only)
    items = _produce_voice(demo, Path(args.out), only=only, force=args.force)
    return {
        "status": "ok",
        "demo": demo.name,
        "platform": demo.platform,
        "shots": [
            {
                "index": idx,
                "id": item["id"],
                "audio": str(item["audio_path"].resolve()),
                "duration": item["audio"],
                "reused": item["reused"],
            }
            for idx, item in enumerate(items, 1)
        ],
        "findings": [],
    }


def _srt(demo: Demo, items: list[dict], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tails = [shot.tail if shot.tail is not None else demo.tail for shot in demo.shots]
    out_path.write_text(build_srt(items, demo.lead, demo.tail, tails=tails), encoding="utf-8")
    print(f"[字幕] {out_path}")


def _cut_pad_findings(metas: list[dict]) -> list[dict]:
    """F6：CUT/PAD 显式化——视频超 target 或不足 target 的镜头写入质检发现。"""
    findings: list[dict] = []
    for meta in metas:
        cut = float(meta.get("cut_seconds") or 0.0)
        pad = float(meta.get("pad_seconds") or 0.0)
        if cut > 0:
            findings.append(
                make_finding(
                    "CUT",
                    meta["id"],
                    f"镜头视频 {meta['video_duration']:.2f}s 超过目标 {meta['target_duration']:.2f}s，"
                    f"末尾 {cut:.2f}s 被裁掉（末尾动作可能丢失）",
                    severity="warning",
                    retryable=False,
                    suggested_action="为该镜头增加 tail/hold，或减少录制末尾的等待",
                )
            )
        if pad > 0:
            findings.append(
                make_finding(
                    "PAD",
                    meta["id"],
                    f"镜头视频 {meta['video_duration']:.2f}s 不足目标 {meta['target_duration']:.2f}s，"
                    f"克隆末帧 {pad:.2f}s",
                    severity="info",
                    retryable=False,
                    suggested_action="确认末帧停留足够；必要时缩短 tail/hold",
                )
            )
    return findings


def _compose_paths(
    demo: Demo,
    shots_dir: str | Path,
    audio_dir: str | Path,
    work: str | Path,
    out: Path,
) -> list[dict]:
    ensure_tool("ffmpeg", "合成需要")
    ensure_tool("ffprobe", "测量素材时长需要")

    shots_path = Path(shots_dir)
    audio_path = Path(audio_dir)
    clips_dir = Path(work) / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)

    clips: list[Path] = []
    metas: list[dict] = []
    for idx, shot in enumerate(demo.shots, 1):
        video = shots_path / f"{idx:02d}-{shot.id}.webm"
        if not video.exists():
            desktop_video = shots_path / f"{idx:02d}-{shot.id}.mp4"
            if desktop_video.exists():
                video = desktop_video
        audio = audio_path / f"{idx:02d}-{shot.id}.mp3"
        if not video.exists() or not audio.exists():
            raise FileNotFoundError(f"缺少素材: {video} / {audio}")

        audio_duration = ffprobe_duration(audio)
        shot_tail = shot.tail if shot.tail is not None else demo.tail
        target = demo.lead + audio_duration + shot_tail
        try:
            video_duration = float(probe_media(video)["duration"])
        except Exception:
            video_duration = 0.0
        cut_seconds = round(max(video_duration - target, 0.0), 2)
        if cut_seconds < 0.05:
            cut_seconds = 0.0
        pad_seconds = round(max(target - video_duration, 0.0), 2)
        if pad_seconds < 0.05:
            pad_seconds = 0.0
        clip = clips_dir / f"{idx:02d}-{shot.id}.mp4"
        key = clip_cache_key(video, audio, target, demo.lead, demo.compose)
        reused = is_reusable(clip, key)
        if reused:
            print(f"[合成] {idx}/{len(demo.shots)} {shot.id} → {target:.1f}s（复用已有片段）")
            mark_reused(clip, key)
        else:
            print(f"[合成] {idx}/{len(demo.shots)} {shot.id} → {target:.1f}s")
            build_shot_clip(video, audio, target, clip, lead=demo.lead, spec=demo.compose)
            write_meta(clip, key)
        flag = ""
        if cut_seconds:
            flag = f" [CUT {cut_seconds:.2f}s]"
        elif pad_seconds:
            flag = f" [PAD {pad_seconds:.2f}s]"
        if flag:
            print(f"[合成] {idx}/{len(demo.shots)} {shot.id}{flag}")
        clips.append(clip)
        metas.append(
            {
                "index": idx,
                "id": shot.id,
                "video": str(video.resolve()),
                "audio": str(audio.resolve()),
                "clip": str(clip.resolve()),
                "audio_duration": audio_duration,
                "video_duration": round(video_duration, 2),
                "target_duration": target,
                "cut_seconds": cut_seconds,
                "pad_seconds": pad_seconds,
                "clip_reused": reused,
            }
        )

    concat_clips(clips, out, clips_dir)
    print(f"[完成] {out.resolve()}")
    return metas


def _compose(args) -> dict:
    demo = load_demo(args.demo, args.context, allow_unresolved_env=True)
    work = Path(args.work)
    shots_dir = Path(args.shots) if args.shots else work / "shots"
    audio_dir = Path(args.audio) if args.audio else work / "audio"
    out, srt_path, burned_path = _output_paths(args, demo)
    metas = _compose_paths(demo, shots_dir, audio_dir, work, out)

    items = [
        {
            "audio": meta["audio_duration"],
            "chunks": split_chunks(shot.narration, demo.subtitle_max_chars),
        }
        for shot, meta in zip(demo.shots, metas)
    ]
    _srt(demo, items, srt_path)
    findings = [
        finding
        for shot in demo.shots
        for finding in check_subtitles(srt_path, shot.id, shot.narration, demo.quality)
    ] + _cut_pad_findings(metas)
    for finding in findings:
        print(f"[质检] 镜头 {finding['shot_id']}: {finding['code']} - {finding['message']}")

    burned_output: str | None = None
    if args.burn:
        burn_subtitles(out, srt_path, burned_path, demo.subtitle)
        burned_output = str(burned_path.resolve())
        print(f"[字幕烧录] {burned_path.resolve()}")

    return {
        "status": "ok",
        "demo": demo.name,
        "platform": demo.platform,
        "output": str(out.resolve()),
        "srt": str(srt_path.resolve()),
        "burned": burned_output,
        "shots": [
            {
                "index": meta["index"],
                "id": meta["id"],
                "video": meta["video"],
                "audio": meta["audio"],
                "clip": meta["clip"],
                "audio_duration": meta["audio_duration"],
                "target_duration": meta["target_duration"],
                "video_duration": meta["video_duration"],
                "cut_seconds": meta["cut_seconds"],
                "pad_seconds": meta["pad_seconds"],
                "clip_reused": meta["clip_reused"],
            }
            for meta in metas
        ],
        "findings": findings,
    }


def _failed_shot_ids(report_path: Path, demo: Demo) -> list[str] | None:
    """读取上次构建报告，返回上次失败的镜头 ID 列表。"""
    if not report_path.is_file():
        raise ValueError(f"未找到上次构建报告：{report_path}，无法使用 --retry-failed")
    try:
        previous = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"上次构建报告无法解析：{report_path}（{exc}）") from exc
    known = {shot.id for shot in demo.shots}
    failed: list[str] = []
    for entry in previous.get("shots") or []:
        shot_id = entry.get("id")
        if shot_id in known and (
            entry.get("status") in {"failed", "error"} or entry.get("error")
        ):
            failed.append(shot_id)
    for entry in previous.get("failed_shots") or []:
        shot_id = entry.get("id") if isinstance(entry, dict) else None
        if shot_id in known:
            failed.append(shot_id)
    if not failed:
        error = previous.get("error") or {}
        message = str(error.get("message", "")) if isinstance(error, dict) else ""
        match = re.search(r"镜头\s+([A-Za-z0-9_-]+)", message)
        if match and match.group(1) in known:
            failed.append(match.group(1))
    return list(dict.fromkeys(failed)) or None


def _shot_id_from_exception(exc: BaseException, demo: Demo | None) -> str | None:
    """尽力识别失败镜头 ID：优先结构化属性，其次从报错信息提取。"""
    known = {shot.id for shot in demo.shots} if demo is not None else None
    candidate = getattr(exc, "shot_id", None)
    if isinstance(candidate, str) and (known is None or candidate in known):
        return candidate
    match = re.search(r"镜头\s+([A-Za-z0-9_-]+)", str(exc))
    if match and (known is None or match.group(1) in known):
        return match.group(1)
    return None


def _build(args) -> dict:
    demo = load_demo(args.demo, args.context)
    work = Path(args.work)
    shots_dir = work / "shots"
    audio_dir = work / "audio"
    only = _parse_only(args.only)
    out, srt_path, burned_path = _output_paths(args, demo)
    report_path = Path(args.report) if args.report else work / "report.json"
    if getattr(args, "retry_failed", False):
        retry_ids = _failed_shot_ids(report_path, demo)
        if retry_ids:
            print(f"[重跑] 仅重跑上次失败的镜头：{', '.join(retry_ids)}")
            only = retry_ids
            args.only = [",".join(retry_ids)]
        else:
            print("[重跑] 上次报告中没有失败镜头，按常规增量流程执行")
    _validate_only(demo, only)
    evidence_dir = work / "evidence"

    try:
        _, recordings = _record_run(
            argparse.Namespace(
                demo=args.demo,
                context=args.context,
                out=str(shots_dir),
                only=args.only,
                force=args.force,
                evidence_dir=str(evidence_dir),
            )
        )
        items = _produce_voice(demo, audio_dir, only=only, force=args.force)
        _srt(demo, items, srt_path)
        metas = _compose_paths(demo, shots_dir, audio_dir, work, out)

        subtitle_findings: dict[str, list[dict]] = {}
        for shot in demo.shots:
            found = check_subtitles(srt_path, shot.id, shot.narration, demo.quality)
            subtitle_findings[shot.id] = found
            for finding in found:
                print(f"[质检] 镜头 {shot.id}: {finding['code']} - {finding['message']}")

        recorded_by_id = {recorded.id: recorded for recorded in recordings}
        clip_findings: dict[str, list[dict]] = {}
        for meta in metas:
            allow_freeze = demo.shots[meta["index"] - 1].allow_freeze
            found = check_video_quality(
                meta["clip"],
                meta["id"],
                demo.quality,
                narration_window=(demo.lead, demo.lead + meta["audio_duration"]),
                allow_freeze=allow_freeze,
            )
            clip_findings[meta["id"]] = found
            for finding in found:
                print(f"[质检] 镜头 {meta['id']}: {finding['code']} - {finding['message']}")
            for finding in check_white_screen(
                meta["clip"], meta["id"], demo.quality, evidence_dir=evidence_dir
            ):
                print(f"[质检] 镜头 {meta['id']}: {finding['code']} - {finding['message']}")
                clip_findings[meta["id"]].append(finding)
            for finding in check_uniform_frame(
                meta["clip"], meta["id"], demo.quality, evidence_dir=evidence_dir
            ):
                print(f"[质检] 镜头 {meta['id']}: {finding['code']} - {finding['message']}")
                clip_findings[meta["id"]].append(finding)
        all_findings = (
            [
                finding
                for recorded in recordings
                for finding in getattr(recorded, "findings", [])
            ]
            + [finding for meta in metas for finding in clip_findings[meta["id"]]]
            + _cut_pad_findings(metas)
        )
        for findings in subtitle_findings.values():
            all_findings.extend(findings)
        if all_findings:
            print(f"[质检] 共发现 {len(all_findings)} 个问题，详见报告 findings")

        burned_output: str | None = None
        if args.burn:
            burn_subtitles(out, srt_path, burned_path, demo.subtitle)
            burned_output = str(burned_path.resolve())
            print(f"[字幕烧录] {burned_path.resolve()}")

        try:
            media = probe_media(out)
        except Exception as exc:
            media = {"probe_error": str(exc)}

        item_by_id = {item["id"]: item for item in items}
        meta_by_id = {meta["id"]: meta for meta in metas}
        shots_report = []
        for recorded in recordings:
            item = item_by_id[recorded.id]
            meta = meta_by_id[recorded.id]
            recorded_items = recorded_by_id.get(recorded.id)
            shot_findings = (
                list(getattr(recorded_items, "findings", []) or [])
                + clip_findings.get(recorded.id, [])
                + subtitle_findings.get(recorded.id, [])
            )
            shots_report.append(
                {
                    "index": recorded.index,
                    "id": recorded.id,
                    "video": str(recorded.path.resolve()),
                    "video_reused": recorded.reused,
                    "audio": str(item["audio_path"].resolve()),
                    "audio_reused": item["reused"],
                    "audio_duration": item["audio"],
                    "target_duration": meta["target_duration"],
                    "video_duration": meta["video_duration"],
                    "cut_seconds": meta["cut_seconds"],
                    "pad_seconds": meta["pad_seconds"],
                    "clip": meta["clip"],
                    "clip_reused": meta["clip_reused"],
                    "findings": shot_findings,
                }
            )

        report = {
            "status": "ok",
            "demo": demo.name,
            "platform": demo.platform,
            "base_url": demo.base_url,
            "report": str(report_path.resolve()),
            "output": str(out.resolve()),
            "srt": str(srt_path.resolve()),
            "burned": burned_output,
            "media": media,
            "shots": shots_report,
            "findings": all_findings,
            "evidence": str(evidence_dir.resolve()),
        }
        if getattr(args, "artifacts", False):
            art_dir = out.parent / f"{out.stem}-artifacts"
            print(f"[产物] 生成多格式产物 → {art_dir}")
            exported = export_artifacts(
                demo,
                work=work,
                out_dir=art_dir,
                video=out,
                report_path=report_path,
                findings=all_findings,
                srt=srt_path,
                title=getattr(args, "title", None),
                subtitle=getattr(args, "subtitle", None),
            )
            report["artifacts"] = exported["artifacts"]
            report["manifest"] = exported["manifest"]
            report["chapters"] = exported["chapters"]
            print(f"[产物] PPTX {exported['artifacts']['pptx']}")
        _write_report(report_path, report)
        print(f"[报告] {report_path.resolve()}")
        return report
    except (Exception, SystemExit) as exc:
        error_code = classify_error(exc) if isinstance(exc, BaseException) else "UNKNOWN"
        failed_shots: list[dict] = []
        message = str(exc)
        failed_id = _shot_id_from_exception(exc, demo)
        if failed_id:
            failed_shots.append(
                {"id": failed_id, "status": "failed", "error": message}
            )
        report = {
            "status": "failed",
            "demo": demo.name,
            "platform": demo.platform,
            "base_url": demo.base_url,
            "report": str(report_path.resolve()),
            "evidence": str(evidence_dir.resolve()),
            "shots": failed_shots,
            "failed_shots": failed_shots,
            "findings": [],
            "error": {
                "code": error_code,
                "message": str(exc),
                "type": type(exc).__name__,
            },
        }
        checks = getattr(exc, "checks", None)
        if checks:
            report["preflight"] = checks
        _write_report(report_path, report)
        try:
            write_failure_context(report_path.parent, report)
        except Exception:
            pass
        if isinstance(exc, Exception):
            exc._autodemo_report = report  # type: ignore[attr-defined]
        raise


def _read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _export(args) -> dict:
    demo = load_demo(args.demo, args.context, allow_unresolved_env=True)
    work = Path(args.work)
    out_dir = Path(args.out) if args.out else Path("dist") / f"{demo.name}-artifacts"
    video = Path(args.video) if args.video else None
    result = export_artifacts(
        demo,
        work=work,
        out_dir=out_dir,
        video=video,
        report_path=Path(args.report) if args.report else work / "report.json",
        title=args.title,
        subtitle=args.subtitle,
        keyframe_ratio=args.keyframe_at,
    )
    say = (lambda *a, **k: None) if getattr(args, "json", False) else print
    say(f"[产物] 封面 {result['artifacts']['cover']}")
    say(f"[产物] PPTX {result['artifacts']['pptx']}")
    say(
        f"[产物] 关键帧 {len(result['artifacts']['keyframes'])} 张，"
        f"图文卡片 {len(result['artifacts']['cards'])} 张"
    )
    say(f"[产物] 文字稿 {result['artifacts']['transcript']}")
    say(f"[产物] 清单 {result['manifest']}")
    return result


def _package(args) -> dict:
    demo = load_demo(args.demo, args.context, allow_unresolved_env=True)
    result = package_demo(
        demo,
        version=args.version,
        work=args.work,
        out_dir=args.out_dir,
        report=args.report,
        artifacts=args.artifacts,
        video=args.video,
        burned=args.burned,
        srt=args.srt,
        title=args.title,
        subtitle=args.subtitle,
        with_artifacts=not args.no_artifacts,
    )
    if args.dist_dir:
        published = publish_package(result["archive"], args.dist_dir, base_url=args.base_url)
        result["distribution"] = {
            "dist_dir": published["dist_dir"],
            "catalog": published["catalog"],
            "html": published["html"],
            "base_url": published["base_url"],
            "archive": published["archive"],
            "url": published["entry"]["url"],
            "sha256": published["sha256"],
            "size": published["size"],
            "entry": published["entry"],
        }
    say = (lambda *a, **k: None) if getattr(args, "json", False) else print
    say(f"[交付包] 目录 {result['package_dir']}")
    say(f"[交付包] 压缩包 {result['archive']}（{result['size']} 字节，SHA-256 {result['sha256']}）")
    say(f"[交付包] 清单 {result['manifest']} · 校验和 {result['checksums']}")
    if args.dist_dir:
        say(f"[分发] 目录 {result['distribution']['dist_dir']} · 索引 {result['distribution']['catalog']}")
        say(f"[分发] 页面 {result['distribution']['html']}")
    return result


def _distribute(args) -> dict:
    result = distribute_packages(list(args.packages), args.to, base_url=args.base_url)
    say = (lambda *a, **k: None) if getattr(args, "json", False) else print
    for entry in result.get("published", result["packages"]):
        say(f"[分发] {entry['name']} {entry['version']} -> {entry['archive']}（{entry['sha256']}）")
    say(f"[分发] 目录 {result['dist_dir']} · 索引 {result['catalog']} · 页面 {result['html']}")
    return result


def _release(args) -> dict:
    say = (lambda *a, **k: None) if getattr(args, "json", False) else print
    result = _build_release(
        args.version,
        root=getattr(args, "root", "."),
        out_dir=args.out_dir,
        docs=getattr(args, "docs", None),
        since=args.since,
        changelog=args.changelog,
        notes=args.notes,
        update_version=args.update_version,
        write_changelog=not args.no_write_changelog,
    )
    say(
        f"[release] 状态={result['status']} 版本={result['tag']} "
        f"报告={result['release_notes']} 归档={result['archive']}"
    )
    return result


def _ci(args) -> dict:
    result = run_ci(
        list(args.demos),
        work_root=args.work_root,
        out_dir=args.out_dir,
        version=args.version,
        context=args.context,
        burn=args.burn,
        artifacts=args.artifacts,
        fail_on_findings=args.fail_on_findings,
        distribution_dir=args.dist_dir,
        base_url=args.base_url,
        report_path=args.report,
        summary_path=args.summary,
        evidence_archive=args.evidence,
    )
    say = (lambda *a, **k: None) if getattr(args, "json", False) else print
    summary = result["summary"]
    say(f"[CI] 状态 {result['status']} · 成功 {summary['ok']}/{summary['total']} · 交付包 {summary['packages']}")
    say(f"[CI] 报告 {result['report']} · 清单 {result['summary_markdown']}")
    if result.get("evidence_archive"):
        say(f"[CI] 证据包 {result['evidence_archive']}（SHA-256 {result['evidence_sha256']}）")
    if args.dist_dir and result.get("distribution"):
        say(f"[CI] 分发目录 {result['distribution']['dist_dir']} · 页面 {result['distribution']['html']}")
    return result


def _discover_demos(patterns: list[str]) -> list[Path]:
    found: list[Path] = []
    for pattern in patterns:
        path = Path(pattern)
        if path.is_dir():
            candidates = sorted([*path.glob("*.yaml"), *path.glob("*.yml")])
        elif any(ch in pattern for ch in "*?["):
            candidates = sorted(p for p in Path().glob(pattern) if p.is_file())
        else:
            candidates = [path] if path.is_file() else []
        if not candidates:
            raise ValueError(f"未找到 demo YAML：{pattern}")
        found.extend(candidates)
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in found:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return unique


def _build_all(args) -> dict:
    demos = _discover_demos(list(args.demos))
    work_root = Path(args.work_root)
    out_dir = Path(args.out_dir)
    report_path = Path(args.report) if args.report else work_root / "build-all-report.json"
    say = (lambda *a, **k: None) if getattr(args, "json", False) else print
    items: list[dict] = []

    for index, demo_path in enumerate(demos, 1):
        stem = demo_path.stem
        work = work_root / stem
        out = out_dir / f"{stem}.mp4"
        item_report = work / "report.json"
        say(f"[批量] {index}/{len(demos)} {demo_path}")
        argv = [
            "build",
            str(demo_path),
            "--work",
            str(work),
            "-o",
            str(out),
            "--report",
            str(item_report),
        ]
        if args.context:
            argv += ["--context", args.context]
        if args.burn:
            argv.append("--burn")
        if args.artifacts:
            argv.append("--artifacts")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
            try:
                code = main(argv)
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1

        report = _read_json(item_report)
        shots = report.get("shots") or []
        reused_shots = sum(
            1
            for shot in shots
            if isinstance(shot, dict) and (shot.get("video_reused") or shot.get("audio_reused"))
        )
        findings = report.get("findings") or []
        media = report.get("media") or {}
        status = "ok" if code == 0 and report.get("status") == "ok" else "failed"
        error = report.get("error")
        if error is None and status != "ok":
            error = {
                "code": "UNKNOWN",
                "message": buffer.getvalue().strip()[-500:] or f"退出码 {code}",
            }
        items.append(
            {
                "demo": report.get("demo") or stem,
                "yaml": str(demo_path.resolve()),
                "status": status,
                "exit_code": code,
                "report": str(item_report.resolve()) if item_report.is_file() else None,
                "output": report.get("output"),
                "duration": round(float(media.get("duration") or 0.0), 3),
                "shot_count": len(shots),
                "reused_shots": reused_shots,
                "findings_count": len(findings),
                "artifacts": report.get("artifacts"),
                "error": error,
            }
        )
        say(
            f"[批量] {index}/{len(demos)} {items[-1]['demo']}: {status} "
            f"(时长 {items[-1]['duration']:.1f}s, 复用镜头 {items[-1]['reused_shots']}/{items[-1]['shot_count']}, "
            f"findings {items[-1]['findings_count']})"
        )
        if status != "ok" and not args.continue_on_error:
            break

    ok_count = sum(1 for item in items if item["status"] == "ok")
    failed_count = len(items) - ok_count
    if failed_count == 0 and len(items) == len(demos):
        status = "ok"
    elif ok_count == 0:
        status = "failed"
    else:
        status = "partial"
    pending_review: list[dict] = []
    for item in items:
        if item["report"]:
            for finding in (_read_json(Path(item["report"])).get("findings") or []):
                if isinstance(finding, dict):
                    pending_review.append(
                        {
                            "demo": item["demo"],
                            "shot_id": finding.get("shot_id"),
                            "code": finding.get("code"),
                            "severity": finding.get("severity"),
                            "message": finding.get("message"),
                        }
                    )
    summary = {
        "total": len(demos),
        "processed": len(items),
        "ok": ok_count,
        "failed": failed_count,
        "skipped": len(demos) - len(items),
        "findings": sum(item["findings_count"] for item in items),
        "pending_review": pending_review,
        "reused_shots": sum(item["reused_shots"] for item in items),
        "total_duration": round(sum(item["duration"] for item in items), 2),
    }
    aggregate = {
        "status": status,
        "demo": "build-all",
        "report": str(report_path.resolve()),
        "total": len(demos),
        "items": items,
        "summary": summary,
        "exit_code": 0 if status == "ok" else 1,
    }
    _write_report(report_path, aggregate)
    say(
        f"[批量] 汇总：{status} · 成功 {ok_count} / 失败 {failed_count} / 跳过 "
        f"{summary['skipped']} · findings {summary['findings']}"
    )
    say(f"[报告] {report_path.resolve()}")
    return aggregate


def _verify(args) -> dict:
    """F7：SRT↔YAML 核对 + 占位符检查 + 结构校验。"""
    from .verify import verify_file

    srt_path = Path(args.srt) if getattr(args, "srt", None) else None
    result = verify_file(args.demo, context=args.context, srt_path=srt_path)
    say = (lambda *a, **k: None) if getattr(args, "json", False) else print
    for finding in result["findings"]:
        say(
            f"[校验] {finding['severity']} {finding['code']} "
            f"{finding['shot_id'] or '-'}: {finding['message']}"
        )
    say(f"[校验] {result['status']}（{len(result['findings'])} 项）")
    result["exit_code"] = 0 if result["status"] == "ok" else 1
    return result


def _voices(args) -> dict:
    """音色目录：列出可用配音音色（含默认男声与女声）。"""
    items = list_voices(locale=args.locale or None, gender=args.gender or None)
    if not getattr(args, "json", False):
        for item in items:
            mark = "（默认）" if item["default"] else ""
            print(f"[音色] {item['id']}{mark}  {item['gender']}  {item['description']}")
    result = {"status": "ok", "default": DEFAULT_VOICE, "voices": items}
    result["exit_code"] = 0
    return result


def _knowledge(args) -> dict:
    """知识包：列出主题或输出指定主题全文（如分镜设计指南）。"""
    if args.topic in (None, "", "list"):
        topics = [
            {"id": item["id"], "title": item["title"], "summary": item["summary"]}
            for item in list_topics()
        ]
        if not getattr(args, "json", False):
            for item in topics:
                print(f"[知识] {item['id']}：{item['title']} —— {item['summary']}")
        result = {"status": "ok", "topics": topics}
        result["exit_code"] = 0
        return result
    guide = get_guide(args.topic)
    if not getattr(args, "json", False):
        print(guide["content"])
    result = {"status": "ok", **guide}
    result["exit_code"] = 0
    return result


def _cards(args) -> dict:
    """F9：图卡素材 lint / 静态服务。"""
    if args.action == "lint":
        issues = lint_cards(args.dir)
        errors = [issue for issue in issues if issue["severity"] == "error"]
        if not getattr(args, "json", False):
            for issue in issues:
                print(f"[素材] {issue['severity']} {issue['path']}: {issue['message']}")
            print(f"[素材] {len(errors)} 个错误 / {len(issues) - len(errors)} 个警告")
        result = {
            "status": "ok" if not errors else "failed",
            "dir": str(Path(args.dir).resolve()),
            "issues": issues,
        }
        result["exit_code"] = 0 if not errors else 1
        return result
    with serve_cards(args.dir, port=args.port) as server:
        print(f"[素材] 静态服务：{server['url']}（根目录 {Path(args.dir).resolve()}，Ctrl+C 退出）")
        try:
            while True:
                import time

                time.sleep(1.0)
        except KeyboardInterrupt:
            pass
        return {
            "status": "ok",
            "dir": str(Path(args.dir).resolve()),
            **server,
        }


def _studio(args) -> dict:
    """本地审片台：--json 只输出系列索引不启动服务；否则启动只读 Web 界面。"""
    root = Path(args.root).resolve()
    if getattr(args, "json", False):
        catalog = build_catalog(root)
        result = {"status": "ok", **catalog}
        result["exit_code"] = 0
        return result
    episodes = build_catalog(root)["episodes"]
    print(f"[审片台] http://127.0.0.1:{args.port}（根目录 {root}，共 {len(episodes)} 集，Ctrl+C 退出）")
    info = serve_studio(root, port=args.port, open_browser=not args.no_open)
    result = {"status": "ok", **info}
    result["exit_code"] = 0
    return result


def _record_screen(args) -> None:
    ensure_tool("ffmpeg", "winget install Gyan.FFmpeg")
    record_screen(Path(args.out), args.seconds, args.size, args.fps, args.monitor)
    print(f"[录屏] {args.out}（{args.seconds}s）")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="autodemo", description="自动演示视频流水线")
    ap.add_argument("--version", action="version", version=f"autodemo {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--debug", action="store_true", help="显示完整错误堆栈")
    common.add_argument("--json", action="store_true", help="输出机器可读 JSON 报告")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check", parents=[common], help="检查依赖")
    p.set_defaults(func=_check)

    p = sub.add_parser("validate", parents=[common], help="校验 demo.yaml 并输出镜头清单")
    p.add_argument("demo", help="demo.yaml 路径")
    p.add_argument("--context", help="外部系统生成的 demo-context.json")
    p.set_defaults(func=_validate)

    p = sub.add_parser("preflight", parents=[common], help="执行 demo.preflight 环境前置检查")
    p.add_argument("demo", help="demo.yaml 路径")
    p.add_argument("--context", help="外部系统生成的 demo-context.json")
    p.set_defaults(func=_preflight)

    p = sub.add_parser(
        "verify",
        parents=[common],
        help="交付校验：SRT 与 YAML 旁白逐字核对、占位符解析与结构体检",
    )
    p.add_argument("demo", help="demo.yaml 路径")
    p.add_argument("--context", help="外部系统生成的 demo-context.json")
    p.add_argument("--srt", default=None, help="待核对的 SRT 路径（省略时只做占位符与结构校验）")
    p.set_defaults(func=_verify)

    p = sub.add_parser("voices", parents=[common], help="音色目录：查看可用的男女声配音音色")
    p.add_argument("--locale", default=None, help="按语言过滤，如 zh-CN")
    p.add_argument("--gender", default=None, choices=["male", "female"], help="按性别过滤")
    p.set_defaults(func=_voices)

    p = sub.add_parser("knowledge", parents=[common], help="知识包：查看分镜设计等演示经验")
    p.add_argument("topic", nargs="?", default=None, help="主题 id（省略或 list 列出全部主题）")
    p.set_defaults(func=_knowledge)

    p = sub.add_parser("cards", parents=[common], help="图卡素材：静态服务或 lint")
    p.add_argument("action", choices=["serve", "lint"], help="serve 启动静态服务；lint 检查素材完整性")
    p.add_argument("dir", help="卡片根目录（demo.cards_dir）")
    p.add_argument("--port", type=int, default=DEFAULT_CARDS_PORT, help=f"serve 端口，默认 {DEFAULT_CARDS_PORT}")
    p.set_defaults(func=_cards)

    p = sub.add_parser("studio", parents=[common], help="审片台：本地只读 Web 界面，汇总系列构建产物审片")
    p.add_argument("--root", default=".", help="扫描根目录，默认当前目录")
    p.add_argument("--port", type=int, default=DEFAULT_STUDIO_PORT, help=f"服务端口，默认 {DEFAULT_STUDIO_PORT}")
    p.add_argument("--no-open", action="store_true", help="启动服务后不自动打开浏览器")
    p.set_defaults(func=_studio)

    p = sub.add_parser("record", parents=[common], help="只录屏（逐镜头 webm；win32 平台为 mp4）")
    p.add_argument("demo", help="demo.yaml 路径")
    p.add_argument("--context", help="外部系统生成的 demo-context.json")
    p.add_argument("-o", "--out", default="build_demo/shots")
    p.add_argument("--only", action="append", help="只处理指定镜头 id；可重复或用逗号分隔")
    p.add_argument("--force", action="store_true", help="强制重新录制全部未用 --only 限定的镜头")
    p.set_defaults(func=_record)

    p = sub.add_parser("voice", parents=[common], help="只配音（逐镜头 mp3）")
    p.add_argument("demo")
    p.add_argument("--context", help="外部系统生成的 demo-context.json")
    p.add_argument("-o", "--out", default="build_demo/audio")
    p.add_argument("--only", action="append", help="只处理指定镜头 id；可重复或用逗号分隔")
    p.add_argument("--force", action="store_true", help="强制重新生成全部未用 --only 限定的配音")
    p.set_defaults(func=_voice)

    p = sub.add_parser("compose", parents=[common], help="只合成（已有素材 → 成片）")
    p.add_argument("demo")
    p.add_argument("--context", help="外部系统生成的 demo-context.json")
    p.add_argument("--shots", default=None, help="默认 <work>/shots")
    p.add_argument("--audio", default=None, help="默认 <work>/audio")
    p.add_argument("-o", "--out", default=None)
    p.add_argument("--burn", action="store_true", help="生成 SRT 并烧录硬字幕版本（<out>-burned.mp4）")
    p.add_argument("--work", default="build_demo")
    p.set_defaults(func=_compose)

    p = sub.add_parser("build", parents=[common], help="全流程：录屏 + 配音 + 字幕 + 合成")
    p.add_argument("demo")
    p.add_argument("--context", help="外部系统生成的 demo-context.json")
    p.add_argument("-o", "--out", default=None)
    p.add_argument("--work", default="build_demo")
    p.add_argument("--burn", action="store_true", help="额外烧录字幕版本")
    p.add_argument("--only", action="append", help="只重建指定镜头 id；可重复或用逗号分隔")
    p.add_argument("--force", action="store_true", help="强制重建全部镜头素材")
    p.add_argument(
        "--artifacts",
        action="store_true",
        help="构建完成后导出多格式产物（PPTX/封面/关键帧/图文卡片/manifest）到 <out 目录>/<name>-artifacts",
    )
    p.add_argument("--title", default=None, help="--artifacts 时封面与 PPTX 标题，默认 demo.name")
    p.add_argument("--subtitle", default=None, help="--artifacts 时副标题")
    p.add_argument("--report", default=None, help="构建报告 JSON 路径，默认 <work>/report.json")
    p.add_argument(
        "--retry-failed",
        action="store_true",
        help="读取上次构建报告，只重跑失败镜头（录制与配音按缓存键增量复用）",
    )
    p.set_defaults(func=_build)

    p = sub.add_parser(
        "export",
        parents=[common],
        help="从已有构建产物导出多格式产物（PPTX/封面/关键帧/图文卡片/manifest/文字稿）",
    )
    p.add_argument("demo")
    p.add_argument("--context", help="外部系统生成的 demo-context.json")
    p.add_argument("--work", default="build_demo", help="中间产物目录（clips/shots/audio/report.json）")
    p.add_argument("--out", default=None, help="产物目录，默认 dist/<demo name>-artifacts")
    p.add_argument("--video", default=None, help="成片视频；默认取构建报告 output 或 <work>/<name>.mp4")
    p.add_argument("--report", default=None, help="构建报告 JSON，默认 <work>/report.json")
    p.add_argument("--title", default=None, help="封面与 PPTX 标题，默认 demo.name")
    p.add_argument("--subtitle", default=None, help="副标题")
    p.add_argument(
        "--keyframe-at",
        type=float,
        default=0.6,
        help="关键帧取自每镜旁白窗口内的比例位置（0-1）",
    )
    p.set_defaults(func=_export)

    p = sub.add_parser(
        "package",
        parents=[common],
        help="打包最终交付物为交付目录与 zip（含 manifest、校验和、离线演示页），可同时分发",
    )
    p.add_argument("demo", help="demo.yaml 路径")
    p.add_argument("--context", help="外部系统生成的 demo-context.json")
    p.add_argument("--work", default="build_demo", help="中间产物目录（读取其中的 report.json）")
    p.add_argument("--report", default=None, help="构建报告 JSON，默认 <work>/report.json")
    p.add_argument("-o", "--out-dir", default="dist", help="交付包输出目录，默认 dist")
    p.add_argument("--artifacts", default=None, help="多格式产物目录（含 manifest.json），默认从报告/成片旁推导")
    p.add_argument("--no-artifacts", action="store_true", help="不打包多格式产物，仅打包视频/字幕/报告")
    p.add_argument("--video", default=None, help="成片视频；默认取构建报告 output")
    p.add_argument("--burned", default=None, help="硬字幕视频；默认取构建报告 burned")
    p.add_argument("--srt", default=None, help="字幕文件；默认取构建报告 srt 或成片同名 .srt")
    p.add_argument("--title", default=None, help="交付包标题；默认取 artifacts manifest 或 demo.name")
    p.add_argument("--subtitle", default=None, help="交付包副标题；默认取 artifacts manifest")
    p.add_argument("--version", default=DEFAULT_VERSION, help=f"交付包版本号，默认 {DEFAULT_VERSION}")
    p.add_argument("--dist-dir", default=None, help="打包后同时复制到分发目录并更新 distribution.json")
    p.add_argument("--base-url", default=None, help="分发目录对外基础 URL，用于生成下载链接")
    p.set_defaults(func=_package)

    p = sub.add_parser(
        "distribute",
        parents=[common],
        help="将已有交付包 .zip 分发到目录并更新目录清单 distribution.json 与索引页",
    )
    p.add_argument("packages", nargs="+", help="交付包 .zip 路径")
    p.add_argument("--to", required=True, help="分发目录（可设为静态文件服务器目录）")
    p.add_argument("--base-url", default=None, help="分发目录对外基础 URL，用于生成下载链接")
    p.set_defaults(func=_distribute)

    p = sub.add_parser(
        "release",
        parents=[common],
        help="生成发布说明与文档归档；可选同步项目版本号，产物默认输出到 dist",
    )
    p.add_argument("--version", default=None, help="发布版本号（vX.Y.Z / X.Y.Z）；默认读取项目版本")
    p.add_argument("--root", default=".", help="项目根目录，默认当前目录")
    p.add_argument("--out-dir", default="dist", help="发布归档输出目录，默认 dist")
    p.add_argument("--docs", nargs="*", default=None, help="待归档文档相对路径或 glob（默认 README/docs/skills 等）")
    p.add_argument("--since", default=None, help="git 起始引用，如 v0.9.0")
    p.add_argument("--changelog", default=DEFAULT_CHANGELOG, help=f"CHANGELOG 路径，默认 {DEFAULT_CHANGELOG}")
    p.add_argument("--notes", default=None, help="发布说明输出路径，默认 <out-dir>/RELEASE_NOTES.md")
    p.add_argument("--update-version", action="store_true", help="同步更新 __init__.py 与 pyproject.toml 版本号")
    p.add_argument("--no-write-changelog", action="store_true", help="只归档，不修改 CHANGELOG.md")
    p.set_defaults(func=_release)

    p = sub.add_parser(
        "ci",
        parents=[common],
        help="CI 流水线：批量构建并打包 demo，产出 ci-report.json、待修复清单与证据包",
    )
    p.add_argument("demos", nargs="+", help="demo.yaml 路径、目录或 glob（可多个）")
    p.add_argument("--context", help="外部系统生成的 demo-context.json")
    p.add_argument("--work-root", default="ci_work", help="批量构建中间产物根目录")
    p.add_argument("--out-dir", default="dist", help="交付包与证据输出目录，默认 dist")
    p.add_argument("--version", default=CI_DEFAULT_VERSION, help=f"交付包版本号，默认 {CI_DEFAULT_VERSION}")
    p.add_argument("--no-burn", dest="burn", action="store_false", help="生成软字幕版本")
    p.add_argument("--no-artifacts", dest="artifacts", action="store_false", help="不打包多格式产物")
    p.add_argument("--fail-on-findings", action="store_true", help="存在任一质检发现即判 CI 失败")
    p.add_argument("--dist-dir", default=None, help="将成功交付包发布到该分发目录")
    p.add_argument("--base-url", default=None, help="分发目录对外基础 URL")
    p.add_argument("--report", default=None, help="CI 报告 JSON，默认 <work-root>/ci-report.json")
    p.add_argument("--summary", default=None, help="CI 待修复清单 Markdown，默认 <work-root>/ci-summary.md")
    p.add_argument("--evidence", default=None, help="失败证据包 zip，默认 <out-dir>/ci-evidence.zip")
    p.set_defaults(func=_ci)

    p = sub.add_parser(
        "build-all",
        parents=[common],
        help="批量构建多个 demo.yaml（支持目录/glob），汇总成功、失败、复用、质检与时长",
    )
    p.add_argument("demos", nargs="+", help="demo.yaml 路径、目录（取 *.yaml/*.yml）或 glob 模式")
    p.add_argument("--context", help="外部系统生成的 demo-context.json（应用于全部 demo）")
    p.add_argument("--work-root", default="build_all", help="每个 demo 的中间产物根目录")
    p.add_argument("--out-dir", default="dist", help="成片输出目录")
    p.add_argument("--burn", action="store_true", help="每个 demo 额外烧录字幕版本")
    p.add_argument("--artifacts", action="store_true", help="每个 demo 构建后导出多格式产物")
    p.add_argument(
        "--continue-on-error",
        action="store_true",
        help="单个 demo 失败后继续构建其余 demo（默认遇到失败即停止）",
    )
    p.add_argument("--report", default=None, help="批量汇总报告 JSON，默认 <work-root>/build-all-report.json")
    p.set_defaults(func=_build_all)

    p = sub.add_parser("record-screen", parents=[common], help="录制物理屏幕（无法自动化的桌面应用用）")
    p.add_argument("out", help="输出 mp4 路径")
    p.add_argument("--seconds", type=int, default=60)
    p.add_argument("--size", default="1920x1080")
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--monitor", type=int, default=0)
    p.set_defaults(func=_record_screen)

    return ap


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if getattr(args, "json", False):
            # --json 模式下进度日志走 stderr，保证 stdout 只有一份可解析的 JSON
            with contextlib.redirect_stdout(sys.stderr):
                result = args.func(args)
        else:
            result = args.func(args)
        if getattr(args, "json", False) and isinstance(result, dict):
            print(json.dumps(result, ensure_ascii=False, indent=2))
        if isinstance(result, dict) and isinstance(result.get("exit_code"), int):
            return result["exit_code"]
    except SystemExit:
        raise
    except Exception as exc:
        if getattr(args, "debug", False):
            raise
        exit_code = 2 if isinstance(exc, ValueError) else 1
        if getattr(args, "json", False):
            report = getattr(exc, "_autodemo_report", None)
            if not isinstance(report, dict):
                report = {
                    "status": "failed",
                    "error": {
                        "code": classify_error(exc),
                        "message": str(exc),
                        "type": type(exc).__name__,
                    },
                }
                checks = getattr(exc, "checks", None)
                if checks:
                    report["preflight"] = checks
            print(json.dumps(report, ensure_ascii=False, indent=2))
        print(f"[错误] {exc}", file=sys.stderr)
        return exit_code
    return 0


if __name__ == "__main__":
    sys.exit(main())
