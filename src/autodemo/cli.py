"""Command line interface."""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Iterable

from . import __version__
from .av import ensure_tool, ffprobe_duration, probe_media, resolve_tool
from .cache import artifact_key, is_reusable, mark_reused, write_meta
from .compose import build_shot_clip, burn_subtitles, concat_clips
from .qc import check_subtitles, check_video_quality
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

    from .record import record_shots

    recordings = record_shots(
        demo,
        args.out,
        only=only,
        force=args.force,
        evidence_dir=getattr(args, "evidence_dir", None),
    )
    return demo, recordings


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
    out_path.write_text(build_srt(items, demo.lead, demo.tail), encoding="utf-8")
    print(f"[字幕] {out_path}")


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
        target = demo.lead + audio_duration + demo.tail
        clip = clips_dir / f"{idx:02d}-{shot.id}.mp4"
        print(f"[合成] {idx}/{len(demo.shots)} {shot.id} → {target:.1f}s")
        build_shot_clip(video, audio, target, clip, lead=demo.lead)
        clips.append(clip)
        metas.append(
            {
                "index": idx,
                "id": shot.id,
                "video": str(video.resolve()),
                "audio": str(audio.resolve()),
                "clip": str(clip.resolve()),
                "audio_duration": audio_duration,
                "target_duration": target,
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
    out = Path(args.out) if args.out else Path("dist") / f"{demo.name}.mp4"
    metas = _compose_paths(demo, shots_dir, audio_dir, work, out)
    return {
        "status": "ok",
        "demo": demo.name,
        "platform": demo.platform,
        "output": str(out.resolve()),
        "shots": [
            {
                "index": meta["index"],
                "id": meta["id"],
                "video": meta["video"],
                "audio": meta["audio"],
                "clip": meta["clip"],
                "audio_duration": meta["audio_duration"],
                "target_duration": meta["target_duration"],
            }
            for meta in metas
        ],
        "findings": [],
    }


def _failed_shot_ids(report_path: Path, demo: Demo) -> list[str] | None:
    """Read the previous report and return shot ids that failed last time."""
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
    """Best-effort shot id for a failed build, from structured attrs or message."""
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
            found = check_video_quality(
                meta["clip"],
                meta["id"],
                demo.quality,
                narration_window=(demo.lead, demo.lead + meta["audio_duration"]),
            )
            clip_findings[meta["id"]] = found
            for finding in found:
                print(f"[质检] 镜头 {meta['id']}: {finding['code']} - {finding['message']}")
        all_findings = [
            finding
            for recorded in recordings
            for finding in getattr(recorded, "findings", [])
        ] + [finding for meta in metas for finding in clip_findings[meta["id"]]]
        for findings in subtitle_findings.values():
            all_findings.extend(findings)
        if all_findings:
            print(f"[质检] 共发现 {len(all_findings)} 个问题，详见报告 findings")

        burned_output: str | None = None
        if args.burn:
            burn_subtitles(out, srt_path, burned_path)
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
                    "clip": meta["clip"],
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
        _write_report(report_path, report)
        try:
            write_failure_context(report_path.parent, report)
        except Exception:
            pass
        if isinstance(exc, Exception):
            exc._autodemo_report = report  # type: ignore[attr-defined]
        raise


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
    p.add_argument("--report", default=None, help="构建报告 JSON 路径，默认 <work>/report.json")
    p.add_argument(
        "--retry-failed",
        action="store_true",
        help="读取上次构建报告，只重跑失败镜头（录制与配音按缓存键增量复用）",
    )
    p.set_defaults(func=_build)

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
        result = args.func(args)
        if getattr(args, "json", False) and isinstance(result, dict):
            print(json.dumps(result, ensure_ascii=False, indent=2))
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
            print(json.dumps(report, ensure_ascii=False, indent=2))
        print(f"[错误] {exc}", file=sys.stderr)
        return exit_code
    return 0


if __name__ == "__main__":
    sys.exit(main())
