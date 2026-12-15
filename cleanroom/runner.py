"""Batch discovery, run manifest generation and human-decision glue."""
from __future__ import annotations

import csv
import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import fitz

from . import __version__
from .pdf_engine import _render_thumb, process_pdf, sha256_file
from .report import build_question_html, build_questions_index_html, build_report_html


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _safe_rel(root: Path, file: Path) -> str:
    return root.name + "/" + file.relative_to(root).as_posix()


def discover(inputs: Sequence[Path], output_dir: Path) -> List[Tuple[Path, str, Path]]:
    """Return (source, display relative path, output path), deterministically."""
    tasks: List[Tuple[Path, str, Path]] = []
    seen = set()
    planned_dests = set()
    for raw in inputs:
        p = Path(raw).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError("输入不存在: %s" % p)
        if p.is_file():
            candidates = [(p, p.name)]
        elif p.is_dir():
            candidates = []
            for dirpath, dirnames, filenames in os.walk(p, followlinks=False):
                dirnames[:] = sorted(
                    d for d in dirnames
                    if not _is_within(Path(dirpath) / d, output_dir)
                )
                for name in sorted(filenames):
                    f = Path(dirpath) / name
                    if _is_within(f, output_dir):
                        continue
                    candidates.append((f, _safe_rel(p, f)))
        else:
            continue
        for src, rel in candidates:
            key = str(src).casefold()
            if key in seen:
                continue
            seen.add(key)
            dest = output_dir.joinpath(*rel.split("/"))
            # Extraordinary basename collision guard (e.g. two single-file inputs).
            if str(dest).casefold() in planned_dests:
                dest = dest.with_name(dest.stem + "__duplicate" + dest.suffix)
            planned_dests.add(str(dest).casefold())
            tasks.append((src, rel, dest))
    tasks.sort(key=lambda t: t[1].casefold())
    return tasks


def _non_pdf_record(src: Path, rel: str, dest: Path) -> Dict[str, Any]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    sha = sha256_file(src)
    ext = src.suffix.lower() or "(无扩展名)"
    return {
        "kind": ext.lstrip(".") or "file",
        "relative_path": rel,
        "source": str(src),
        "output": str(dest),
        "source_sha256": sha,
        "output_sha256": sha256_file(dest),
        "original_bytes": src.stat().st_size,
        "verified": sha256_file(dest) == sha,
        "status": "not_processed_copy",
        "review_reason": "当前已完整实测的处理路径是 PDF；此 %s 文件未自动改写，已原样复制。请先作为新格式插件/人工样例评审。" % ext,
        "actions": [],
        "questions": [],
        "verification": {"mode": "byte_for_byte_copy", "checks": {"exact_copy": True}},
    }


def _make_question_previews(
    records: List[Dict[str, Any]], output_dir: Path, preview_dir: Path
) -> None:
    """Attach before/after thumbnails to questions (for human choice cards)."""
    for rec in records:
        for q in rec.get("questions", []):
            if rec.get("kind") != "pdf" or "page" not in q:
                continue
            if rec.get("status") == "verification_failed" or not rec.get("verified"):
                continue
            qid = q["id"]
            page_no = int(q["page"])
            before_file = "q_%s_before.jpg" % qid
            after_file = "q_%s_after.jpg" % qid
            try:
                src_doc = fitz.open(rec["source"])
                try:
                    if 1 <= page_no <= src_doc.page_count:
                        b = _render_thumb(src_doc, page_no - 1, preview_dir / before_file, max_w=340)
                        q["preview_before"] = {"path": "_report/previews/" + before_file, **b, "file": before_file}
                finally:
                    src_doc.close()
                remaining = rec.get("remaining_original_pages", [])
                if page_no in remaining and Path(rec["output"]).exists():
                    out_doc = fitz.open(rec["output"])
                    try:
                        oi = remaining.index(page_no)
                        a = _render_thumb(out_doc, oi, preview_dir / after_file, max_w=340)
                        q["preview_after"] = {"path": "_report/previews/" + after_file, **a, "file": after_file}
                    finally:
                        out_doc.close()
            except Exception as e:
                q["preview_error"] = "%s: %s" % (type(e).__name__, e)


def _summary(records: List[Dict[str, Any]], questions: List[Dict[str, Any]]) -> Dict[str, Any]:
    processed = [r for r in records if r.get("kind") == "pdf"]
    cleaned = [r for r in processed if r.get("status") in ("cleaned", "cleaned_with_pending")]
    unchanged = [r for r in processed if r.get("status") == "unchanged"]
    verified = [r for r in records if r.get("verified")]
    labels: List[str] = []
    for r in processed:
        for x in r.get("watermark_text_samples", []):
            if x not in labels:
                labels.append(x)
    s = {
        "files_total": len(records),
        "pdf_files": len(processed),
        "non_pdf_files": len(records) - len(processed),
        "cleaned_files": len(cleaned),
        "unchanged_pdf_files": len(unchanged),
        "needs_review_files": sum(1 for r in records if r.get("status") in ("needs_review", "verification_failed", "error")),
        "unsupported_or_other_files": sum(1 for r in records if r.get("status") in ("unsupported", "not_processed_copy")),
        "verified_files": len(verified),
        "all_verified": len(verified) == len(records),
        "original_pages": sum(int(r.get("pages_before", 0)) for r in processed),
        "output_pages": sum(int(r.get("pages_after", 0)) for r in processed),
        "watermark_blocks_removed": sum(int(r.get("watermark_blocks_removed", 0)) for r in processed),
        "files_with_watermarks_cleaned": sum(1 for r in processed if r.get("watermark_blocks_removed", 0)),
        "watermark_labels": labels,
        "full_page_ads_removed": sum(len(r.get("removed_ad_pages", [])) for r in processed),
        "blank_pages_deleted": sum(len(r.get("removed_blank_pages", [])) for r in processed),
        "questions_total": len(questions),
        "questions_open": sum(1 for q in questions if q.get("status") == "open"),
        "questions_answered": sum(1 for q in questions if q.get("status") == "answered"),
    }
    return s


def _write_csv(records: List[Dict[str, Any]], path: Path) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "相对路径", "类型", "状态", "校验", "原页数", "输出页数",
            "移除水印叠加层", "删除整页广告(原页码)", "已删空页(原页码)", "待确认空页(原页码)",
            "原文件SHA256", "输出文件SHA256", "输出字节", "处理说明/原因",
        ])
        for r in records:
            pending = [str(q["page"]) for q in r.get("questions", []) if q.get("status") == "open"]
            proof = "通过" if r.get("verified") else "未通过/待查"
            desc = r.get("review_reason") or r.get("error") or ""
            w.writerow([
                r.get("relative_path"), r.get("kind"), r.get("status"), proof,
                r.get("pages_before", ""), r.get("pages_after", ""),
                r.get("watermark_blocks_removed", ""),
                ",".join(map(str, r.get("removed_ad_pages", []))),
                ",".join(map(str, r.get("removed_blank_pages", []))),
                ",".join(pending), r.get("source_sha256", ""), r.get("output_sha256", ""),
                r.get("output_bytes", r.get("original_bytes", "")), desc,
            ])


def run_batch(
    inputs: Sequence[Path],
    output_dir: Path,
    answers: Optional[Dict[str, str]] = None,
    question_batch_size: int = 40,
    quiet: bool = False,
    allow_remove_encryption: bool = False,
) -> Dict[str, Any]:
    output_dir = Path(output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    answers = answers or {}
    report_dir = output_dir / "_report"
    preview_dir = report_dir / "previews"
    preview_dir.mkdir(parents=True, exist_ok=True)

    tasks = discover(inputs, output_dir)
    records: List[Dict[str, Any]] = []
    for i, (src, rel, dest) in enumerate(tasks, 1):
        t0 = datetime.now()
        if not quiet:
            print("[%d/%d] %s" % (i, len(tasks), rel), flush=True)
        try:
            if src.suffix.lower() == ".pdf":
                rec = process_pdf(
                    src, rel, dest, answers=answers, preview_dir=preview_dir,
                    allow_remove_encryption=allow_remove_encryption,
                )
            else:
                rec = _non_pdf_record(src, rel, dest)
        except Exception as e:
            rec = {
                "kind": src.suffix.lower().lstrip(".") or "file",
                "relative_path": rel,
                "source": str(src),
                "output": str(dest),
                "source_sha256": sha256_file(src) if src.exists() else "",
                "status": "error",
                "verified": False,
                "error": "%s: %s" % (type(e).__name__, e),
                "actions": [],
                "questions": [],
            }
        # Human-readable one-line outcome in addition to structured record.
        rec["duration_ms"] = int((datetime.now() - t0).total_seconds() * 1000)
        records.append(rec)
        if not quiet:
            if rec.get("kind") == "pdf":
                print(
                    "   -> %s | 页 %s→%s | 水印层 -%s | 整页广告 -%s | 空页待决 %s | 校验 %s"
                    % (
                        rec.get("status"),
                        rec.get("pages_before"),
                        rec.get("pages_after"),
                        rec.get("watermark_blocks_removed", 0),
                        len(rec.get("removed_ad_pages", [])),
                        len(rec.get("pending_blank_pages", [])),
                        "通过" if rec.get("verified") else "未通过",
                    ),
                    flush=True,
                )
            else:
                print("   -> 原样保留（%s）" % rec.get("status"), flush=True)

    # Final source-integrity assertion for every file.
    for rec in records:
        src = Path(rec["source"])
        try:
            now_hash = sha256_file(src)
        except Exception:
            now_hash = ""
        rec["source_unchanged"] = bool(now_hash and now_hash == rec.get("source_sha256"))
        if rec.get("kind") == "pdf" and not rec["source_unchanged"]:
            rec["verified"] = False
            rec["status"] = "source_changed_during_run"

    # Questions are the only route from an uncertain finding to a page deletion.
    all_questions: List[Dict[str, Any]] = []
    for rec in records:
        for q in rec.get("questions", []):
            q["source_file"] = rec.get("source")
            q["relative_path"] = rec.get("relative_path")
            all_questions.append(q)
    all_questions.sort(key=lambda q: (q.get("relative_path", ""), q.get("page", 0), q.get("id", "")))
    _make_question_previews(records, output_dir, preview_dir)

    created = _now()
    summary = _summary(records, all_questions)
    retired = report_dir / "history"
    old_run = report_dir / "run.json"
    if old_run.exists():
        retired.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        shutil.copy2(old_run, retired / ("run_%s.json" % stamp))
    run = {
        "schema": "cleanroom.run.v1",
        "engine_version": __version__,
        "created_at": created,
        "inputs": [str(Path(p).expanduser().resolve()) for p in inputs],
        "output_dir": str(output_dir),
        "answers_received": answers,
        "summary": summary,
        "records": records,
        "questions": all_questions,
    }
    (report_dir / "run.json").write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    (report_dir / "questions.json").write_text(
        json.dumps({"run_at": created, "questions": all_questions}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    open_qs = [q for q in all_questions if q.get("status") == "open"]
    (report_dir / "answers.template.json").write_text(
        json.dumps(
            {
                "_说明": "把需要的值从 keep 改为 delete，再用 `python -m cleanroom apply --run-dir <本目录上级> --answers <此文件的副本>`。也可以直接在浏览器打开‘待我确认.html’选题并导出 decisions.json。",
                "answers": {q["id"]: q.get("default", "keep") for q in open_qs},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    _write_csv(records, report_dir / "inventory.csv")
    (output_dir / "清理报告.html").write_text(build_report_html(run), encoding="utf-8")
    question_html = output_dir / "待我确认.html"
    for stale in output_dir.glob("待我确认_第*批.html"):
        try:
            stale.unlink()
        except OSError:
            pass
    if open_qs:
        size = max(1, int(question_batch_size))
        batches = [open_qs[i:i + size] for i in range(0, len(open_qs), size)]
        if len(batches) == 1:
            question_html.write_text(build_question_html(run, batches[0]), encoding="utf-8")
        else:
            named: List[Tuple[str, List[Dict[str, Any]]]] = []
            for bi, subset in enumerate(batches, 1):
                fname = "待我确认_第%02d批.html" % bi
                named.append((fname, subset))
                (output_dir / fname).write_text(build_question_html(run, subset), encoding="utf-8")
            question_html.write_text(build_questions_index_html(run, named, size), encoding="utf-8")
    else:
        try:
            question_html.unlink()
        except FileNotFoundError:
            pass
    return run


def load_answers(path: Path) -> Dict[str, str]:
    raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if isinstance(raw, dict) and isinstance(raw.get("answers"), dict):
        raw = raw["answers"]
    if not isinstance(raw, dict):
        raise ValueError("答案文件必须是 JSON 对象，例如 {\"answers\": {\"q_...\": \"delete\"}}")
    return {str(k): str(v) for k, v in raw.items() if not str(k).startswith("_")}
