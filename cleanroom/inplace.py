"""Default operating mode: verified, atomic, in-place cleaning.

User policy (confirmed 2026-12-15): after accepting the sample result, the
user authorised direct modification of original files at their original paths
with no separate backup.  This module implements that as the default ``clean``
workflow while keeping the original conservative decision rules:

* deterministic high-confidence edits are written in place, atomically;
* if any genuine question is open, NO originals are changed in that pass --
  candidates stay in the skill's private run directory until the user answers;
* after all questions are answered, candidates are rebuilt from the untouched
  originals, verified again, then written in place;
* staged candidate copies are removed after successful replacement (no backup).
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import __version__
from .pdf_engine import sha256_file
from .report import build_report_html
from .runner import _summary, load_answers, run_batch


SKILL_ROOT = Path(__file__).resolve().parent.parent


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def default_state_root() -> Path:
    env = os.environ.get("CLEANROOM_STATE_DIR")
    return Path(env).expanduser().resolve() if env else (SKILL_ROOT / "runs").resolve()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cleanroom_meta_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp_name, path)
    finally:
        try:
            if Path(tmp_name).exists():
                Path(tmp_name).unlink()
        except OSError:
            pass


def _save_run(stage_dir: Path, run: Dict[str, Any]) -> None:
    report_dir = stage_dir / "_report"
    manifest = dict(run)
    _atomic_write_text(report_dir / "run.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    _atomic_write_text(stage_dir / "清理报告.html", build_report_html(run))
    if run.get("mode") == "in_place_pending":
        open_qs = [q for q in run.get("questions", []) if q.get("status") == "open"]
        _atomic_write_text(
            report_dir / "answers.template.json",
            json.dumps(
                {
                    "_说明": "把需要删除的题从 keep 改为 delete，保存为一个新 JSON；然后运行 `python -m cleanroom clean --resume <RUN_ID> --answers <新文件>`。原文件现在仍未改动；答完后会直接原位写回，不留备份。也可以直接打开‘待我确认.html’选择并导出 decisions.json。",
                    "answers": {q["id"]: q.get("default", "keep") for q in open_qs},
                },
                ensure_ascii=False,
                indent=2,
            ),
        )


def _new_run_dir(state_root: Path) -> Tuple[str, Path]:
    state_root.mkdir(parents=True, exist_ok=True)
    while True:
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
        stage_dir = state_root / run_id
        if not stage_dir.exists():
            stage_dir.mkdir(parents=True)
            return run_id, stage_dir


def _resolve_run_dir(state_root: Path, run_ref: str) -> Path:
    p = Path(run_ref).expanduser()
    if p.is_dir():
        if (p / "_report" / "run.json").exists():
            return p.resolve()
        if (p / "run.json").exists():
            return p.parent.resolve()
    q = state_root / run_ref
    if (q / "_report" / "run.json").exists():
        return q.resolve()
    raise FileNotFoundError("找不到运行记录：%s" % run_ref)


def _iter_leaf_dirs(stage_dir: Path) -> List[Path]:
    result: List[Path] = []
    for root, dirs, files in os.walk(stage_dir):
        rp = Path(root).resolve()
        if rp == (stage_dir / "_report").resolve() or (stage_dir / "_report").resolve() in rp.parents:
            dirs[:] = []
            continue
        result.append(rp)
    return sorted(result, key=lambda p: len(p.parts), reverse=True)


def _remove_staged_candidate_dirs(stage_dir: Path) -> None:
    """After commit remove all mirrored candidate copies; keep only reports."""
    report = (stage_dir / "_report").resolve()
    for rp in _iter_leaf_dirs(stage_dir):
        if rp == stage_dir.resolve() or rp == report or report in rp.parents:
            continue
        try:
            rp.rmdir()  # only empty directories; never remove unverified files
        except OSError:
            pass


def _validate_commit_targets(run: Dict[str, Any], stage_dir: Path) -> List[Dict[str, Any]]:
    if run.get("summary", {}).get("questions_open", 0):
        raise RuntimeError("仍有待你拍板的问题，拒绝写回原件")
    targets: List[Dict[str, Any]] = []
    problems: List[str] = []
    for rec in run.get("records", []):
        if rec.get("kind") != "pdf":
            continue
        st = rec.get("status")
        if st == "cleaned":
            src = Path(rec.get("source", ""))
            cand = Path(rec.get("output", ""))
            if not rec.get("verified"):
                problems.append("%s：候选未通过校验" % rec.get("relative_path"))
                continue
            checks = rec.get("verification", {}).get("checks", {})
            if not checks or not all(bool(v) for v in checks.values()):
                problems.append("%s：复验项不全通过" % rec.get("relative_path"))
                continue
            if not src.is_file() or not cand.is_file():
                problems.append("%s：原件或已验证候选不存在" % rec.get("relative_path"))
                continue
            try:
                cand.resolve().relative_to(stage_dir.resolve())
            except ValueError:
                problems.append("%s：候选不在本次运行工作区内" % rec.get("relative_path"))
                continue
            if src.resolve() == cand.resolve():
                problems.append("%s：候选路径等同于原件，拒绝继续" % rec.get("relative_path"))
                continue
            if sha256_file(src) != rec.get("source_sha256"):
                problems.append("%s：原件在本轮分析后已被其他程序改动" % rec.get("relative_path"))
                continue
            if sha256_file(cand) != rec.get("output_sha256"):
                problems.append("%s：候选文件哈希与验证时不一致" % rec.get("relative_path"))
                continue
            targets.append(rec)
        elif st in ("cleaned_with_pending",):
            problems.append("%s：仍有待决问题却标记为可提交" % rec.get("relative_path"))
        # unchanged / needs_review / verification_failed / error / unsupported:
        # nothing is written for these records.
    if problems:
        raise RuntimeError("写回前检查失败，所有原件仍未改动：\n" + "\n".join("  - " + x for x in problems))
    return targets


def _commit_candidates_in_place(run: Dict[str, Any], stage_dir: Path) -> List[Dict[str, Any]]:
    """Atomically replace originals with verified staged candidates.

    No backup file is created.  A temporary file is placed beside each target
    only for the duration of an atomic os.replace and is removed immediately.
    """
    targets = _validate_commit_targets(run, stage_dir)
    target_ids = {id(r) for r in targets}
    # Remember candidate paths before switching record.output to the original.
    candidate_paths = [Path(r.get("output", "")) for r in run.get("records", [])]
    staged_files: List[Tuple[Path, Path, Dict[str, Any]]] = []
    committed: List[Dict[str, Any]] = []
    committed_at = _now()
    try:
        # First stage every replacement next to its target and re-hash it.
        for rec in targets:
            src = Path(rec["source"])
            cand = Path(rec["output"])
            fd, tmp_name = tempfile.mkstemp(prefix=".cleanroom_write_", suffix=".tmp", dir=str(src.parent))
            os.close(fd)
            tmp = Path(tmp_name)
            shutil.copy2(cand, tmp)
            if sha256_file(tmp) != rec["output_sha256"]:
                raise RuntimeError("暂存后哈希不一致：%s" % rec.get("relative_path"))
            staged_files.append((tmp, src, rec))
        # All checks passed: atomically move each verified file to its original path.
        for tmp, src, rec in staged_files:
            os.replace(tmp, src)
            committed.append(
                {
                    "relative_path": rec.get("relative_path"),
                    "path": str(src),
                    "original_sha256_before": rec.get("source_sha256"),
                    "in_place_sha256": rec.get("output_sha256"),
                }
            )
    except Exception:
        for tmp, _, _ in staged_files:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
        raise

    # Update the audit records to describe what is actually on disk now.
    for rec in run.get("records", []):
        if rec.get("kind") == "pdf":
            if id(rec) in target_ids:
                rec["original_sha256_before"] = rec.get("source_sha256")
                rec["output"] = rec.get("source")
                rec["current_sha256"] = rec.get("output_sha256")
                rec["in_place_committed"] = True
                rec["in_place_committed_at"] = committed_at
                rec.pop("source_unchanged", None)
            else:
                rec["output"] = rec.get("source")
                rec["in_place_committed"] = False
                rec.pop("source_unchanged", None)
        else:
            rec["output"] = rec.get("source")
            rec["in_place_committed"] = False
            rec.pop("source_unchanged", None)

    # Delete ALL staged mirrors after the originals are safely in place.
    # Reports and thumbnails under _report are kept; candidate document copies
    # are not backups and are not retained.
    for p in candidate_paths:
        try:
            if p.exists() and stage_dir.resolve() in p.resolve().parents:
                p.unlink()
        except OSError:
            pass
    _remove_staged_candidate_dirs(stage_dir)
    run["commit_log"] = committed
    return committed


def clean_in_place(
    inputs: Optional[Sequence[Path]] = None,
    answers: Optional[Dict[str, str]] = None,
    *,
    resume: Optional[str] = None,
    state_root: Optional[Path] = None,
    run_id: Optional[str] = None,
    question_batch_size: int = 40,
    quiet: bool = False,
    allow_remove_encryption: bool = False,
) -> Dict[str, Any]:
    """Analyze → (ask if uncertain) → atomically write back in place, no backups.

    Returns the final run manifest. If ``summary.questions_open > 0``, the mode
    is ``in_place_pending`` and no original has been modified. Resume with
    ``resume=<run_id>`` after supplying the user's ``answers``.
    """
    root = Path(state_root).expanduser().resolve() if state_root else default_state_root()
    if resume:
        stage_dir = _resolve_run_dir(root, resume)
        prev = json.loads((stage_dir / "_report" / "run.json").read_text(encoding="utf-8"))
        if prev.get("mode") == "in_place":
            return prev
        if prev.get("mode") != "in_place_pending":
            raise RuntimeError("这个运行不是待决的原地清理任务：%s" % prev.get("mode"))
        # Pending runs have not modified any original. Refuse stale decisions if
        # the originals changed unexpectedly in the meantime.
        changed = []
        for rec in prev.get("records", []):
            src = Path(rec.get("source", ""))
            if not src.is_file() or sha256_file(src) != rec.get("source_sha256"):
                changed.append(rec.get("relative_path"))
        if changed:
            raise RuntimeError("原文件在待决期间发生变化，拒绝套用旧答案：" + "、".join(map(str, changed)))
        input_paths = [Path(x) for x in prev.get("inputs", [])]
        run_id_final = prev.get("run_id")
    else:
        if not inputs:
            raise ValueError("clean 需要 --input 指定文件或目录")
        input_paths = [Path(x).expanduser().resolve() for x in inputs]
        if not resume:
            if run_id is None:
                run_id, stage_dir = _new_run_dir(root)
            else:
                stage_dir = root / run_id
                if stage_dir.exists():
                    raise FileExistsError("run_id 已存在：%s" % run_id)
                stage_dir.mkdir(parents=True)
        run_id_final = run_id

    run = run_batch(
        input_paths,
        stage_dir,
        answers=answers or {},
        question_batch_size=question_batch_size,
        quiet=quiet,
        allow_remove_encryption=allow_remove_encryption,
    )
    run["run_id"] = run_id_final
    run["created_at"] = run.get("created_at") or _now()
    run["in_place"] = True
    run["backup_created"] = False
    run["state_root"] = str(root)
    run["working_dir"] = str(stage_dir)
    run["allow_remove_encryption"] = bool(allow_remove_encryption)

    if run.get("summary", {}).get("questions_open", 0):
        # Transaction gate: do NOT modify any original while a genuine
        # uncertainty is unresolved. Staged candidates are only analysis
        # artifacts in the private run dir; no backup is kept after commit.
        proposed = copy.deepcopy(run.get("summary", {}))
        run["proposed_summary"] = proposed
        run["mode"] = "in_place_pending"
        run["committed_at"] = None
        # Actual applied counts are zero because originals are untouched.
        s = run.setdefault("summary", {})
        s["cleaned_files"] = 0
        s["watermark_blocks_removed"] = 0
        s["full_page_ads_removed"] = 0
        s["blank_pages_deleted"] = 0
        s["files_written_in_place"] = 0
        s["applied"] = False
        s["pending_candidates_ready"] = True
        s["backup_created"] = False
        _save_run(stage_dir, run)
        return run

    committed = _commit_candidates_in_place(run, stage_dir)
    run["mode"] = "in_place"
    run["committed_at"] = _now()
    run["files_written_in_place"] = len(committed)
    run["backup_created"] = False
    # Recompute final summary from the records that now describe the on-disk originals.
    summary = _summary(run.get("records", []), run.get("questions", []))
    summary["files_written_in_place"] = len(committed)
    summary["backup_created"] = False
    summary["applied"] = True
    run["summary"] = summary
    log_path = stage_dir / "_report" / "in_place_commit.json"
    _atomic_write_text(
        log_path,
        json.dumps(
            {
                "schema": "cleanroom.in_place_commit.v1",
                "at": run["committed_at"],
                "backup_created": False,
                "files": committed,
                "note": "已按用户长期授权直接修改原文件原路径；未另存备份，临时候选副本已清除。",
            },
            ensure_ascii=False,
            indent=2,
        ),
    )
    _save_run(stage_dir, run)
    return run
