"""Command line interface."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Iterable

from . import __version__
from .av import ensure_tool, ffprobe_duration, probe_media, resolve_tool
from .compose import build_shot_clip, burn_subtitles, concat_clips
from .schema import Demo, load_demo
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
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def _check(_args) -> None:
    ok = True

    ffmpeg_path = resolve_tool("ffmpeg")
    ffprobe_path = resolve_tool("ffprobe")
    if ffmpeg_path:
        print(f"ffmpeg     OK  {ffmpeg_path}")
    else:
        ok = False
        print("ffmpeg     未安装（winget install Gyan.FFmpeg）")
    if ffprobe_path:
        print(f"ffprobe    OK  {ffprobe_path}")
    else:
        ok = False
        print("ffprobe    未安装（随 ffmpeg 一起安装）")

    if importlib.util.find_spec("edge_tts") is None:
        ok = False
        print("edge-tts   未安装（pip install -e . 应已包含）")
    else:
        print("edge-tts   OK")

    if importlib.util.find_spec("playwright") is None:
        ok = False
        print("playwright 未安装（pip install -e . 应已包含）")
    else:
        print("playwright OK")
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                chromium = Path(p.chromium.executable_path)
            if chromium.exists():
                print(f"chromium   OK  {chromium}")
            else:
                ok = False
                print(f"chromium   未安装：{chromium}")
                print("           请运行: playwright install chromium")
        except Exception as exc:
            ok = False
            print(f"chromium   检查失败：{exc}")
            print("           请运行: playwright install chromium")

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
    else:
        ocr_name = "未检测到"
        for name, module in (("rapidocr", "rapidocr_onnxruntime"), ("pytesseract", "pytesseract")):
            if importlib.util.find_spec(module) is not None:
                ocr_name = name
                break
        if ocr_name == "未检测到":
            desktop_missing.append("OCR 引擎")
            print("desktop    UIA/图像匹配 OK；OCR 未检测到（win_wait_text 不可用）")
            print("           OCR 支持: pip install rapidocr-onnxruntime 或 pytesseract")
        else:
            print(f"desktop    OK（OCR: {ocr_name}）")

    if not ok:
        raise SystemExit(1)
    print("全部依赖就绪。")


def _record(args) -> list:
    demo = load_demo(args.demo, args.context)
    only = _parse_only(args.only)
    _validate_only(demo, only)

    from .record import record_shots

    return record_shots(demo, args.out, only=only, force=args.force)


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
        selected = only_set is not None and shot.id in only_set
        should_synth = selected or not audio_path.exists() or (force and only_set is None)

        if should_synth:
            from .tts import synth

            print(f"[配音] {idx}/{len(demo.shots)} {shot.id}（{demo.voice}）")
            synth(shot.narration, demo.voice, demo.rate, audio_path)
            reused = False
        else:
            print(f"[配音] {idx}/{len(demo.shots)} {shot.id}（复用已有音频）")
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


def _voice(args) -> list[dict]:
    demo = load_demo(args.demo, args.context, allow_unresolved_env=True)
    only = _parse_only(args.only)
    _validate_only(demo, only)
    return _produce_voice(demo, Path(args.out), only=only, force=args.force)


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


def _compose(args) -> list[dict]:
    demo = load_demo(args.demo, args.context, allow_unresolved_env=True)
    work = Path(args.work)
    shots_dir = Path(args.shots) if args.shots else work / "shots"
    audio_dir = Path(args.audio) if args.audio else work / "audio"
    out = Path(args.out) if args.out else Path("dist") / f"{demo.name}.mp4"
    return _compose_paths(demo, shots_dir, audio_dir, work, out)


def _build(args) -> dict:
    demo = load_demo(args.demo, args.context)
    work = Path(args.work)
    shots_dir = work / "shots"
    audio_dir = work / "audio"
    only = _parse_only(args.only)
    _validate_only(demo, only)
    out, srt_path, burned_path = _output_paths(args, demo)
    report_path = Path(args.report) if args.report else work / "report.json"

    try:
        recordings = _record(
            argparse.Namespace(
                demo=args.demo,
                context=args.context,
                out=str(shots_dir),
                only=args.only,
                force=args.force,
            )
        )
        items = _produce_voice(demo, audio_dir, only=only, force=args.force)
        _srt(demo, items, srt_path)
        metas = _compose_paths(demo, shots_dir, audio_dir, work, out)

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
                }
            )

        report = {
            "status": "ok",
            "demo": demo.name,
            "platform": demo.platform,
            "base_url": demo.base_url,
            "output": str(out.resolve()),
            "srt": str(srt_path.resolve()),
            "burned": burned_output,
            "media": media,
            "shots": shots_report,
        }
        _write_report(report_path, report)
        print(f"[报告] {report_path.resolve()}")
        return report
    except (Exception, SystemExit) as exc:
        _write_report(
            report_path,
            {
                "status": "failed",
                "demo": demo.name,
                "base_url": demo.base_url,
                "report": str(report_path.resolve()),
                "error": str(exc),
            },
        )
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
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check", parents=[common], help="检查依赖")
    p.set_defaults(func=_check)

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
        args.func(args)
    except SystemExit:
        raise
    except Exception as exc:
        if getattr(args, "debug", False):
            raise
        print(f"[错误] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
