"""Command line interface for the File Cleanroom skill."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__
from .inplace import clean_in_place
from .pdf_engine import sha256_file
from .runner import load_answers, run_batch


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _print_summary(run: Dict[str, Any]) -> None:
    mode = run.get("mode")
    if mode == "in_place_pending":
        s = run.get("proposed_summary") or run.get("summary", {})
        print("", flush=True)
        print("=== 只读分析完成：原文件暂未改动，等待你拍板 ===", flush=True)
        print("输入 %d；候选中预计移除水印层 %d、整页广告 %d；待确认空页 %d" % (
            s.get("files_total", 0), s.get("watermark_blocks_removed", 0),
            s.get("full_page_ads_removed", 0), s.get("questions_open", 0)), flush=True)
        print("运行 ID：%s" % run.get("run_id"), flush=True)
        print("报告：%s" % str(Path(run["working_dir"]) / "清理报告.html"), flush=True)
        print("待你拍板：%s" % str(Path(run["working_dir"]) / "待我确认.html"), flush=True)
        print("你把答案文件给我后，用 clean --resume %s --answers <decisions.json> 继续；届时才会直接原位写回，不另存备份。" % run.get("run_id"), flush=True)
        return
    if mode == "in_place":
        s = run["summary"]
        print("", flush=True)
        print("=== 文件净化完成（已直接原位写回，无备份；本机处理，无在线调用） ===", flush=True)
        print("输入文件 %d；实际原位写回 %d；无需改写 %d；校验通过 %d/%d" % (
            s.get("files_total", 0), s.get("files_written_in_place", 0),
            s.get("unchanged_pdf_files", 0), s.get("verified_files", 0), s.get("files_total", 0)), flush=True)
        print("水印叠加层 -%d；整页广告 -%d；按决定删除空页 -%d；剩余待决 %d" % (
            s.get("watermark_blocks_removed", 0), s.get("full_page_ads_removed", 0),
            s.get("blank_pages_deleted", 0), s.get("questions_open", 0)), flush=True)
        print("运行 ID：%s；备份：未创建；临时副本已清除。" % run.get("run_id"), flush=True)
        print("报告：%s" % str(Path(run["working_dir"]) / "清理报告.html"), flush=True)
        bad = [r for r in run.get("records", []) if not r.get("verified")]
        if bad:
            print("注意：%d 个文件未通过校验/需复核，详见报告（这些文件原样未改）。" % len(bad), flush=True)
        return
    s = run["summary"]
    print("", flush=True)
    print("=== 文件净化完成（本机处理，无在线调用） ===", flush=True)
    print("输入文件 %d；已清理副本 %d；通过校验 %d/%d" % (
        s["files_total"], s["cleaned_files"], s["verified_files"], s["files_total"]), flush=True)
    print("水印叠加层 -%d；整页广告 -%d；按决定删除空页 -%d；待确认空页 %d" % (
        s["watermark_blocks_removed"], s["full_page_ads_removed"],
        s["blank_pages_deleted"], s["questions_open"]), flush=True)
    print("报告：%s" % str(Path(run["output_dir"]) / "清理报告.html"), flush=True)
    if s["questions_open"]:
        print("待你拍板：%s" % str(Path(run["output_dir"]) / "待我确认.html"), flush=True)
    bad = [r for r in run["records"] if not r.get("verified")]
    if bad:
        print("注意：%d 个文件未通过校验/出错，详见报告。" % len(bad), flush=True)


def _cmd_preview(args: argparse.Namespace) -> int:
    output = Path(args.output).expanduser().resolve()
    input_paths = [Path(x).expanduser().resolve() for x in args.input]
    for src in input_paths:
        if output == src or (src.is_dir() and _is_within(output, src)):
            print("拒绝：预览输出目录不能位于输入目录内，也不能等于输入。原始文件必须保持只读。", file=sys.stderr)
            return 2
    if output.exists() and any(output.iterdir()) and not args.overwrite:
        print("拒绝：输出目录非空。%s\n请换一个新的输出目录（推荐），或确认后用 --overwrite 重新生成预览。" % output, file=sys.stderr)
        return 2
    output.mkdir(parents=True, exist_ok=True)
    answers: Dict[str, str] = {}
    if args.answers:
        answers = load_answers(Path(args.answers))
    run = run_batch(input_paths, output, answers=answers, question_batch_size=args.question_batch_size, quiet=args.quiet)
    _print_summary(run)
    return 0 if run["summary"]["all_verified"] else 1


def _cmd_apply(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir).expanduser().resolve()
    report_dir = run_dir / "_report" if (run_dir / "_report" / "run.json").exists() else run_dir
    manifest = report_dir / "run.json"
    if not manifest.exists():
        print("找不到预览记录 run.json：%s" % report_dir, file=sys.stderr)
        return 2
    prev = json.loads(manifest.read_text(encoding="utf-8"))
    if prev.get("schema") != "cleanroom.run.v1":
        print("不认识的运行记录格式：%s" % prev.get("schema"), file=sys.stderr)
        return 2
    # Refuse to apply choices to a document that changed since the preview.
    mismatches: List[str] = []
    for rec in prev.get("records", []):
        src = Path(rec.get("source", ""))
        if not src.exists() or sha256_file(src) != rec.get("source_sha256"):
            mismatches.append(rec.get("relative_path", str(src)))
    if mismatches:
        print("原文件在预览之后发生了变化，不能用旧预览的决定直接应用：", file=sys.stderr)
        for x in mismatches:
            print("  - " + x, file=sys.stderr)
        print("请重新生成一份预览。", file=sys.stderr)
        return 3
    try:
        answers = load_answers(Path(args.answers))
    except Exception as e:
        print("答案文件读取失败：%s" % e, file=sys.stderr)
        return 2
    run = run_batch(prev["inputs"], Path(prev["output_dir"]), answers=answers,
                    question_batch_size=args.question_batch_size, quiet=args.quiet)
    _print_summary(run)
    return 0 if run["summary"]["all_verified"] else 1


def _cmd_clean(args: argparse.Namespace) -> int:
    """New default: in-place cleaning, no backup; questions still gate writes."""
    try:
        answers: Dict[str, str] = {}
        if args.answers:
            answers = load_answers(Path(args.answers))
        if args.resume:
            if args.input:
                print("--resume 时不需要再给 --input，会使用该次运行记录中的原始输入。", file=sys.stderr)
                return 2
            run = clean_in_place(
                answers=answers, resume=args.resume, state_root=Path(args.state_dir) if args.state_dir else None,
                question_batch_size=args.question_batch_size, quiet=args.quiet,
                allow_remove_encryption=bool(args.allow_remove_encryption),
            )
        else:
            if not args.input:
                print("clean 需要至少一个 --input/-i（或使用 --resume 运行 ID）。", file=sys.stderr)
                return 2
            if args.answers and not args.quiet:
                print("提示：提供了 --answers；会直接按给定选择进行单轮原位清理。", flush=True)
            run = clean_in_place(
                inputs=[Path(x) for x in args.input], answers=answers,
                state_root=Path(args.state_dir) if args.state_dir else None,
                run_id=args.run_id,
                question_batch_size=args.question_batch_size, quiet=args.quiet,
                allow_remove_encryption=bool(args.allow_remove_encryption),
            )
    except Exception as e:
        print("原位清理失败：%s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 3
    _print_summary(run)
    if run.get("mode") == "in_place":
        return 0 if run.get("summary", {}).get("all_verified") else 1
    if run.get("mode") == "in_place_pending":
        return 0
    return 1


def _cmd_commit(args: argparse.Namespace) -> int:
    """Explicit third step: replace reviewed originals with verified copies."""
    run_dir = Path(args.run_dir).expanduser().resolve()
    report_dir = run_dir / "_report" if (run_dir / "_report" / "run.json").exists() else run_dir
    manifest = report_dir / "run.json"
    if not manifest.exists():
        print("找不到运行记录：%s" % manifest, file=sys.stderr)
        return 2
    if not args.confirm_original:
        print("commit 会覆盖原路径文件。请先确认已审阅预览；确认后加 --confirm-original 再运行。", file=sys.stderr)
        return 2
    prev = json.loads(manifest.read_text(encoding="utf-8"))
    done_marker = report_dir / "COMMITTED.json"
    if done_marker.exists():
        print("这批预览已经提交过一次，为防重复覆盖已停止。请重新预览。详见 %s" % done_marker, file=sys.stderr)
        return 5
    if prev.get("questions_open", 0) or prev.get("summary", {}).get("questions_open", 1):
        print("仍有待你拍板的题，拒绝覆盖原文件。请先用 decisions.json 执行 apply，直到待决项为 0。", file=sys.stderr)
        return 4
    records = prev.get("records", [])
    # Validate everything before touching any original.
    targets: List[Dict[str, Any]] = []
    errors: List[str] = []
    for rec in records:
        if rec.get("kind") != "pdf":
            continue
        status = rec.get("status")
        if status == "unchanged":
            continue
        if status != "cleaned":
            errors.append("%s：状态为 %s，不是可提交的已清理文件" % (rec.get("relative_path"), status))
            continue
        src, out = Path(rec.get("source", "")), Path(rec.get("output", ""))
        if not src.is_file() or not out.is_file():
            errors.append("%s：原件或预览副本不存在" % rec.get("relative_path"))
            continue
        if src.resolve() == out.resolve():
            errors.append("%s：输出与原文件是同一路径" % rec.get("relative_path"))
            continue
        if not rec.get("verified"):
            errors.append("%s：预览记录未标记为校验通过" % rec.get("relative_path"))
            continue
        if sha256_file(src) != rec.get("source_sha256"):
            errors.append("%s：原件在预览后发生变化，未覆盖" % rec.get("relative_path"))
            continue
        if sha256_file(out) != rec.get("output_sha256"):
            errors.append("%s：预览副本在审阅后被改过或已损坏，拒绝用其覆盖" % rec.get("relative_path"))
            continue
        targets.append(rec)
    if errors:
        print("提交前检查失败，原文件全部未动：", file=sys.stderr)
        for e in errors:
            print("  - " + e, file=sys.stderr)
        return 3
    if args.dry_run:
        print("检查通过：将原位替换 %d 个已清理 PDF；其余文件不改。这是 dry-run，没有写入。" % len(targets))
        return 0
    # Stage every copy beside its original first, then atomically replace.
    staged: List[tuple] = []
    committed: List[Dict[str, Any]] = []
    try:
        for rec in targets:
            src, out = Path(rec["source"]), Path(rec["output"])
            fd, tmp_name = tempfile.mkstemp(prefix=".cleanroom_commit_", suffix=".tmp", dir=str(src.parent))
            os.close(fd)
            tmp = Path(tmp_name)
            shutil.copy2(out, tmp)
            if sha256_file(tmp) != rec["output_sha256"]:
                raise RuntimeError("暂存校验失败：%s" % rec["relative_path"])
            staged.append((tmp, src, rec))
        for tmp, src, rec in staged:
            os.replace(tmp, src)
            committed.append({
                "relative_path": rec["relative_path"],
                "path": str(src),
                "original_sha256": rec["source_sha256"],
                "committed_sha256": rec["output_sha256"],
            })
            print("已原位替换：%s" % rec["relative_path"], flush=True)
    except Exception as e:
        print("提交过程中出错：%s" % e, file=sys.stderr)
        for tmp, _, _ in staged:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
        # Record whatever was already committed so recovery is transparent.
        marker = {
            "status": "partial_or_failed", "at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "committed": committed, "error": str(e),
        }
        done_marker.write_text(json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8")
        return 6
    marker = {
        "status": "committed",
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "note": "这些原路径文件已被预览中通过校验的清理副本替换。报告和本次提交记录保留在 _report。",
        "committed": committed,
    }
    done_marker.write_text(json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8")
    print("提交完成：原位更新 %d 个文件，日志 %s" % (len(committed), done_marker))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m cleanroom",
        description="文件净化器：默认 clean 直接原位修改原文件原路径（不留备份）；批量移除 PDF 水印叠加层/整页广告，疑似空页先出选择题，答完再原子写回。preview/apply/commit 为旧的可选副本预览流程。",
    )
    p.add_argument("--version", action="version", version="cleanroom " + __version__)
    sub = p.add_subparsers(dest="command", required=True)

    pv = sub.add_parser("preview", help="[可选副本预览] 只读扫描，生成桌面副本/报告/题单；不是默认原位流程")
    pv.add_argument("--input", "-i", action="append", required=True, help="输入目录或文件，可重复指定")
    pv.add_argument("--output", "-o", required=True, help="预览输出目录（必须在输入目录之外）")
    pv.add_argument("--answers", "-a", default=None, help="可选：已填写的 decisions.json / answers.json")
    pv.add_argument("--question-batch-size", type=int, default=40, help="每份题单最多多少题，默认 40")
    pv.add_argument("--overwrite", action="store_true", help="允许覆盖非空输出目录（仍绝不改原文件）")
    pv.add_argument("--quiet", action="store_true", help="少打印逐文件进度")
    pv.set_defaults(func=_cmd_preview)

    ap = sub.add_parser("apply", help="读取预览目录与你的 decisions.json，重新生成已含决定的副本")
    ap.add_argument("--run-dir", required=True, help="预览输出目录（或其中的 _report 目录）")
    ap.add_argument("--answers", "-a", required=True, help="网页导出的 decisions.json 或手改的 answers.json")
    ap.add_argument("--question-batch-size", type=int, default=40)
    ap.add_argument("--quiet", action="store_true")
    ap.set_defaults(func=_cmd_apply)

    cp = sub.add_parser("commit", help="审阅并应用完待决项后，显式把校验通过的副本原位替换原件")
    cp.add_argument("--run-dir", required=True)
    cp.add_argument("--confirm-original", action="store_true", help="确认覆盖原路径（预览阶段不要使用）")
    cp.add_argument("--dry-run", action="store_true", help="只检查能否提交，不写文件")
    cp.set_defaults(func=_cmd_commit)

    cl = sub.add_parser(
        "clean",
        help="【默认】直接原位清理：通过校验后原子写回原文件，无备份；有不确定项时先只读分析并出选择题，答完再写回",
    )
    cl.add_argument("--input", "-i", action="append", default=[], help="输入目录或文件，可重复；resume 时省略")
    cl.add_argument("--answers", "-a", default=None, help="可选 decisions.json / answers.json；若所有待决项已答，立即原位写回")
    cl.add_argument("--resume", default=None, help="继续某个待决的运行（打印的 RUN_ID，或运行目录路径）；与 --answers 配合")
    cl.add_argument("--state-dir", default=None, help=argparse.SUPPRESS)
    cl.add_argument("--run-id", default=None, help=argparse.SUPPRESS)
    cl.add_argument("--question-batch-size", type=int, default=40)
    cl.add_argument(
        "--allow-remove-encryption", action="store_true",
        help="仅在用户明确同意后使用：允许清理解除原 PDF 的所有者限制加密（仍不设打开密码/不备份）",
    )
    cl.add_argument("--quiet", action="store_true")
    cl.set_defaults(func=_cmd_clean)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
