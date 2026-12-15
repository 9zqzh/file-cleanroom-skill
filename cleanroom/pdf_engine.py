"""Conservative PDF analysis, cleaning and independent post-save checks."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import fitz  # PyMuPDF
import numpy as np

from . import __version__
from .pdfops import strip_watermark_artifacts


# A call-to-action page with almost no other text.  These patterns are only
# used together with the low-text + embedded-image gates below.
_AD_CTA = re.compile(r"(扫码|扫一扫|二维码)")
_AD_BENEFIT = re.compile(
    r"(真题|试题|考试资料|学习资料|免费领取|领取资料|获取资料|关注公众号|"
    r"更多.{0,6}(真题|试题|资料|考试)|资料(裙|群)|加(微信|微|V))",
    re.IGNORECASE,
)
_WS = re.compile(r"\s+")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _short_hash(text: str, n: int = 12) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:n]


def _pixel_digest(pix: fitz.Pixmap) -> str:
    return hashlib.sha256(pix.samples).hexdigest()


def _render_digest(page: fitz.Page) -> str:
    # 72 dpi, opaque RGB: enough to detect missing/extra visible marks and
    # deterministic across reopen with the same MuPDF build.
    pix = page.get_pixmap(matrix=fitz.Matrix(1, 1), colorspace=fitz.csRGB, alpha=False)
    return _pixel_digest(pix)


def _isolated_render_hashes(original: Path, candidate: Path, keep_indices: Sequence[int]) -> Tuple[List[str], List[str], str]:
    """Render reference/actual in a fresh interpreter (isolated font cache)."""
    cmd = [
        sys.executable, "-m", "cleanroom.render_worker",
        str(original), str(candidate), json.dumps([int(x) for x in keep_indices]),
    ]
    try:
        proc = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", timeout=300,
        )
    except Exception as e:
        return [], [], "%s: %s" % (type(e).__name__, e)
    if proc.returncode != 0:
        return [], [], "render worker exit %s" % proc.returncode
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith("__CLEANROOM_RENDER__"):
            try:
                data = json.loads(line[len("__CLEANROOM_RENDER__"):])
                return list(data.get("expected", [])), list(data.get("actual", [])), ""
            except Exception as e:
                return [], [], "bad render worker JSON: %s" % e
    return [], [], "render worker produced no result"


def _ink_stats(page: fitz.Page, dpi: int = 96) -> Dict[str, Any]:
    """Quantify visible non-background ink on a rendered page (no OCR)."""
    z = dpi / 72.0
    pix = page.get_pixmap(matrix=fitz.Matrix(z, z), colorspace=fitz.csRGB, alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    # Compare every pixel with the dominant RGB background rather than
    # assuming dark ink on white paper.  A real note page can be dark gray
    # with lighter ruled lines (or white text on a dark background); both
    # count as meaningful marks.  Using absolute RGB distance catches darker
    # and lighter deviations, including colored seals.
    rgb = arr[:, :, :3].astype(np.int16)
    bg_rgb = np.median(rgb.reshape(-1, 3), axis=0).astype(np.int16)
    distance = np.max(np.abs(rgb - bg_rgb.reshape(1, 1, 3)), axis=2)
    threshold = 38
    mask = distance > threshold
    n = int(mask.sum())
    frac = float(n) / float(mask.size) if mask.size else 0.0
    bbox = None
    if n:
        ys, xs = np.where(mask)
        bbox = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
    return {
        "dpi": dpi,
        "pixels": int(mask.size),
        "ink_pixels": n,
        "ink_fraction": round(frac, 8),
        "background_rgb": [int(v) for v in bg_rgb],
        "background_level": int(round(float(bg_rgb.mean()))),
        "threshold": threshold,
        "ink_bbox_px": bbox,
    }


def _is_blank_candidate(page: fitz.Page) -> Tuple[bool, Dict[str, Any]]:
    """Return a candidate flag only when a page looks visually empty.

    Pages with any real extractable text are never candidates here.  Sparse
    formula pages have text and/or visible marks; deliberately blank writing
    space is not auto-deleted either -- every candidate becomes a question.
    """
    txt = page.get_text("text")
    visible_chars = len(_WS.sub("", txt))
    if visible_chars > 0:
        return False, {"reason": "has_text", "visible_chars": visible_chars}
    stats = _ink_stats(page)
    # Extremely conservative: only effectively empty pages (dust/JPEG specks).
    blank = stats["ink_pixels"] <= 24 and stats["ink_fraction"] <= 0.00005
    stats["reason"] = "no_text_near_zero_ink" if blank else "no_text_but_visible_marks"
    return blank, stats


def _placed_images(page: fitz.Page) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        for im in page.get_image_info(xrefs=True):
            bbox = im.get("bbox")
            if not bbox:
                continue
            x0, y0, x1, y1 = [float(v) for v in bbox]
            if (x1 - x0) >= 8 and (y1 - y0) >= 8:
                out.append(
                    {
                        "xref": int(im.get("xref", 0) or 0),
                        "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                        "width": int(im.get("width", 0) or 0),
                        "height": int(im.get("height", 0) or 0),
                    }
                )
    except Exception:
        pass
    return out


def _qr_decode_optional(page: fitz.Page) -> Optional[bool]:
    """Optionally confirm a QR with OpenCV when installed; never required."""
    try:
        import cv2  # type: ignore
    except Exception:
        return None
    try:
        pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), colorspace=fitz.csRGB, alpha=False)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        img = cv2.cvtColor(arr[:, :, :3], cv2.COLOR_RGB2BGR)
        detector = cv2.QRCodeDetector()
        ok, decoded, points, _ = detector.detectAndDecodeMulti(img)
        if ok and any(bool(x) for x in decoded):
            return True
        # detectAndDecodeMulti can reject one damaged symbol; detection alone
        # is weaker evidence, so only return False when both fail.
        found, pts = detector.detect(img)
        return bool(found and pts is not None and len(pts) > 0)
    except Exception:
        return None


def _detect_full_page_ad(page: fitz.Page) -> Optional[Dict[str, Any]]:
    text = page.get_text("text")
    compact = _WS.sub("", text)
    if not compact or len(compact) > 80:
        return None
    if not _AD_CTA.search(compact) or not _AD_BENEFIT.search(compact):
        return None
    images = _placed_images(page)
    if not images:
        return None
    area = float(page.rect.width * page.rect.height) or 1.0
    max_cov = max(
        ((im["bbox"][2] - im["bbox"][0]) * (im["bbox"][3] - im["bbox"][1])) / area
        for im in images
    )
    if max_cov < 0.08:
        return None
    qr = _qr_decode_optional(page)
    return {
        "text_excerpt": compact[:80],
        "image_count": len(images),
        "largest_image_page_coverage": round(max_cov, 4),
        "qr_decoded": qr,
    }


def _watermark_label_spans(doc: fitz.Document) -> List[str]:
    """Collect readable text from semitransparent rotated overlays for reports."""
    seen: List[str] = []
    cues = ("公众号", "微信", "扫码", "小红书", "抖音", "关注", "领取", "资料", "题库", "QQ", "qq", "vx", "VX")
    for page in doc:
        try:
            d = page.get_text("dict")
        except Exception:
            continue
        for block in d.get("blocks", []):
            for line in block.get("lines", []):
                direction = line.get("dir", (1.0, 0.0))
                rotated = abs(direction[1]) > 0.05
                for span in line.get("spans", []):
                    t = span.get("text", "").strip()
                    if not t:
                        continue
                    translucent = float(span.get("alpha", 255)) < 250
                    large = float(span.get("size", 0)) >= 24
                    if ((rotated and large) or (translucent and large)) and len(t) >= 4 and any(c in t for c in cues):
                        if t not in seen:
                            seen.append(t)
    return seen


def _question_id(orig_sha: str, kind: str, page_no: int) -> str:
    return "q_" + _short_hash("%s|%s|%d" % (orig_sha, kind, page_no))


def make_blank_question(
    rel: str, orig_sha: str, page_no: int, stats: Dict[str, Any], wm_in_page: int
) -> Dict[str, Any]:
    qid = _question_id(orig_sha, "blank_page", page_no)
    basis = "去掉水印层后，该页没有可提取的文字、没有可见图片或有效图形"
    if stats.get("ink_pixels", 0):
        basis = "去掉水印层后，该页没有可提取的文字，仅剩极少像素痕迹"
    q = {
        "id": qid,
        "kind": "blank_page",
        "severity": "medium",
        "file": rel,
        "file_sha256": orig_sha,
        "page": page_no,
        "watermark_blocks_removed_on_page": wm_in_page,
        "title": "原第 %d 页：疑似无意义空页，是否删除整页？" % page_no,
        "finding": basis + "（非背景像素 %d 个，占 %.6f%%）。"
        % (stats.get("ink_pixels", 0), 100.0 * stats.get("ink_fraction", 0.0)),
        "why_uncertain": "它可能是扫描/转换留下的尾页，也可能是原文档有意保留的留白或双面打印背面；删除会改变页数。",
        "evidence": stats,
        "default": "keep",
        "options": [
            {
                "id": "delete",
                "label": "删除整页",
                "detail": "从清理副本中删掉这一页，不留空页；其他页相对顺序与版式不变。",
            },
            {
                "id": "keep",
                "label": "保留这一页",
                "detail": "保留这一页（该页水印仍会按高置信规则清除），原页数不变。",
            },
        ],
    }
    return q


def _render_thumb(doc: fitz.Document, page_index: int, dest: Path, max_w: int = 460) -> Dict[str, Any]:
    page = doc[page_index]
    zoom = max(0.25, min(2.0, max_w / max(1.0, float(page.rect.width))))
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csRGB, alpha=False)
    dest.parent.mkdir(parents=True, exist_ok=True)
    pix.pil_save(str(dest), format="JPEG", quality=82, optimize=True)
    return {"file": dest.name, "width": pix.width, "height": pix.height}


def _extract_raw_images(doc: fitz.Document, page: fitz.Page) -> List[str]:
    digs: List[str] = []
    for im in page.get_images(full=True):
        xref = im[0]
        try:
            raw = doc.extract_image(xref).get("image", b"")
            digs.append(hashlib.sha256(raw).hexdigest())
        except Exception:
            digs.append("unreadable:%s" % xref)
    return sorted(digs)


def process_pdf(
    src: Path,
    rel: str,
    dest: Path,
    answers: Optional[Dict[str, str]] = None,
    preview_dir: Optional[Path] = None,
    source_root_label: Optional[str] = None,
    allow_remove_encryption: bool = False,
) -> Dict[str, Any]:
    """Analyze one PDF, produce a cleaned copy, verify it and return a result.

    The source file is never opened for writing.  Caller may later use the
    verified temp-file replacement path for an explicit in-place run.
    """
    answers = answers or {}
    src = Path(src)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    orig_sha = sha256_file(src)
    result: Dict[str, Any] = {
        "kind": "pdf",
        "relative_path": rel,
        "source": str(src),
        "output": str(dest),
        "source_sha256": orig_sha,
        "original_bytes": src.stat().st_size,
        "engine_version": __version__,
        "actions": [],
        "questions": [],
        "answer_warnings": [],
        "verified": False,
        "status": "pending",
    }

    doc: Optional[fitz.Document] = None
    work: Optional[fitz.Document] = None
    tmp: Optional[Path] = None
    try:
        doc = fitz.open(src)
    except Exception as e:
        result.update(status="unsupported", review_reason="PDF 打开失败，未改动: %s" % e)
        shutil.copy2(src, dest)
        result["output_sha256"] = sha256_file(dest)
        return result

    try:
        if not doc.is_pdf:
            result.update(status="unsupported", review_reason="不是可识别的 PDF，未改动")
            shutil.copy2(src, dest)
            result["output_sha256"] = sha256_file(dest)
            return result
        if doc.needs_pass:
            result.update(status="unsupported", review_reason="PDF 已加密/需要密码，未改动")
            shutil.copy2(src, dest)
            result["output_sha256"] = sha256_file(dest)
            return result
        # Signatures/forms can be invalidated even by selective edits.  Leave
        # these for explicit review rather than silently changing signed files.
        needs_review_reason = None
        try:
            if int(doc.get_sigflags()) >= 0:
                needs_review_reason = "检测到数字签名/签名域，自动改写可能使签名失效"
        except Exception:
            pass
        try:
            if bool(getattr(doc, "is_repaired", False)):
                needs_review_reason = "PDF 结构曾被修复工具重建，先不自动改写"
        except Exception:
            pass
        if needs_review_reason:
            result.update(status="needs_review", review_reason=needs_review_reason)
            shutil.copy2(src, dest)
            result["output_sha256"] = sha256_file(dest)
            return result

        n_pages = doc.page_count
        orig_meta = dict(doc.metadata or {})
        orig_toc = doc.get_toc(simple=True)
        wm_labels = _watermark_label_spans(doc)
        # Collect all facts needed later while the original is the ONLY
        # document open.  MuPDF's process-global font cache can mix faces if
        # the original and a sanitized copy are rendered while both handles
        # are alive, producing false pixel diffs for unusual embedded fonts.
        orig_raw_images = {pi: _extract_raw_images(doc, doc[pi]) for pi in range(n_pages)}
        orig_page_facts: List[Dict[str, Any]] = []
        for pi in range(n_pages):
            op = doc[pi]
            orig_xrefs = list(op.get_contents())
            orig_page_facts.append(
                {
                    "orig_xrefs": orig_xrefs,
                    "orig_streams": [doc.xref_stream(x) for x in orig_xrefs],
                    "rect": [round(float(v), 3) for v in op.rect],
                    "mediabox": [round(float(v), 3) for v in op.mediabox],
                    "cropbox": [round(float(v), 3) for v in op.cropbox],
                    "rotation": int(op.rotation),
                }
            )
        # Keep exactly ONE MuPDF document handle for sanitizing, in-memory
        # rendering and saving.  Opening a second copy of the same file can
        # contaminate the process-global font cache and yield false render
        # mismatches on a few pages with unusual embedded fonts.
        work = doc
        doc = None

        pages: List[Dict[str, Any]] = []
        for pi in range(n_pages):
            wp = work[pi]
            fact = orig_page_facts[pi]
            orig_xrefs = fact["orig_xrefs"]
            orig_streams = fact["orig_streams"]
            work_xrefs = list(wp.get_contents())
            if work_xrefs != orig_xrefs:
                raise RuntimeError("page %d: content stream identities changed unexpectedly" % (pi + 1))
            sanitized: List[bytes] = []
            n_blocks = 0
            errors: List[str] = []
            for xref, raw in zip(orig_xrefs, orig_streams):
                try:
                    clean, cnt = strip_watermark_artifacts(raw)
                except Exception as e:
                    errors.append(str(e))
                    clean, cnt = raw, 0
                sanitized.append(clean)
                n_blocks += cnt
                if cnt:
                    work.update_stream(xref, clean)
            pages.append(
                {
                    "index": pi,
                    "orig_streams": orig_streams,
                    "sanitized_streams": sanitized,
                    "watermark_blocks": n_blocks,
                    "sanitize_errors": errors,
                    "rect": fact["rect"],
                    "mediabox": fact["mediabox"],
                    "cropbox": fact["cropbox"],
                    "rotation": fact["rotation"],
                }
            )

        # If any watermark-tagged block could not be parsed, do not save a
        # half-cleaned file.  The original bytes are copied and flagged.
        if any(p["sanitize_errors"] for p in pages):
            result.update(
                status="needs_review",
                review_reason="发现格式异常的水印标记块，已终止对该文件的自动改写并保留原样",
                parse_errors=[
                    {"page": p["index"] + 1, "errors": p["sanitize_errors"]}
                    for p in pages
                    if p["sanitize_errors"]
                ],
            )
            shutil.copy2(src, dest)
            result["output_sha256"] = sha256_file(dest)
            return result

        total_wm = sum(p["watermark_blocks"] for p in pages)
        wm_pages = [p["index"] + 1 for p in pages if p["watermark_blocks"]]

        ads: Dict[int, Dict[str, Any]] = {}
        for pi in range(n_pages):
            ev = _detect_full_page_ad(work[pi])
            if ev:
                ads[pi] = ev

        # Candidate blanks are evaluated on the in-memory sanitized pages.
        blank_candidates: Dict[int, Dict[str, Any]] = {}
        for p in pages:
            pi = p["index"]
            if pi in ads:
                continue
            flag, stats = _is_blank_candidate(work[pi])
            p["blank_metrics"] = stats
            if flag:
                blank_candidates[pi] = stats

        questions: List[Dict[str, Any]] = []
        for pi in sorted(blank_candidates):
            q = make_blank_question(rel, orig_sha, pi + 1, blank_candidates[pi], pages[pi]["watermark_blocks"])
            ans = answers.get(q["id"])
            valid = {o["id"] for o in q["options"]}
            if ans is not None and ans not in valid:
                result["answer_warnings"].append("问题 %s 的答案 %r 无效，按保留处理" % (q["id"], ans))
                ans = None
            q["answer"] = ans
            q["status"] = "answered" if ans else "open"
            questions.append(q)
        result["questions"] = questions

        delete_blanks = {q["page"] - 1 for q in questions if q.get("answer") == "delete"}
        delete_set = set(ads) | delete_blanks
        keep_indices = [i for i in range(n_pages) if i not in delete_set]
        keep_set = set(keep_indices)

        # Expected output state for independent post-save checks.
        expected: Dict[int, Dict[str, Any]] = {}
        for pi in range(n_pages):
            wp = work[pi]
            expected[pi] = {
                "text": wp.get_text("text"),
            }
        assert work is not None
        # Remove pages from the end so original indices stay valid.
        for pi in sorted(delete_set, reverse=True):
            work.delete_page(pi)

        actual_changes = bool(total_wm or delete_set)
        result["pages_before"] = n_pages
        result["pages_after"] = len(keep_indices)
        result["remaining_original_pages"] = [i + 1 for i in keep_indices]
        result["watermark_blocks_removed"] = total_wm
        result["watermark_pages"] = wm_pages
        result["watermark_text_samples"] = wm_labels
        result["removed_ad_pages"] = [i + 1 for i in sorted(ads)]
        result["ad_evidence"] = [
            {"original_page": i + 1, **ads[i]} for i in sorted(ads)
        ]
        result["removed_blank_pages"] = sorted(i + 1 for i in delete_blanks)
        result["pending_blank_pages"] = [
            q["page"] for q in questions if q["status"] == "open"
        ]

        if total_wm:
            result["actions"].append(
                {
                    "type": "remove_watermark_artifacts",
                    "count": total_wm,
                    "pages": wm_pages,
                    "labels": wm_labels,
                    "method": "删除 PDF 中明确标记为 /Artifact /Subtype /Watermark 的完整叠加层；正文内容流逐字节保留",
                }
            )
        if ads:
            result["actions"].append(
                {
                    "type": "delete_full_page_ads",
                    "original_pages": [i + 1 for i in sorted(ads)],
                    "count": len(ads),
                    "evidence": result["ad_evidence"],
                }
            )
        if delete_blanks:
            result["actions"].append(
                {
                    "type": "delete_confirmed_blank_pages",
                    "original_pages": sorted(i + 1 for i in delete_blanks),
                    "count": len(delete_blanks),
                    "decisions": {
                        q["id"]: q["answer"] for q in questions if q.get("answer") == "delete"
                    },
                }
            )

        # Pure no-op: preserve the input bytes exactly.
        if not actual_changes:
            shutil.copy2(src, dest)
            result.update(status="needs_review" if questions else "unchanged", verified=True)
            result["verification"] = {
                "mode": "byte_for_byte_copy",
                "source_equals_output_sha256": sha256_file(dest) == orig_sha,
                "checks": {"exact_copy": True},
            }
            result["output_sha256"] = sha256_file(dest)
            return result

        fd, tmp_name = tempfile.mkstemp(prefix=".cleanroom_", suffix=".tmp", dir=str(dest.parent))
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            # garbage=0 / deflate=True avoids MuPDF's garbage collector errors
            # seen on these producer-generated PDFs.  Unreferenced resources
            # may remain in the file; all visible watermark drawing commands
            # are gone and the tagged watermark resources are not painted.
            # Keep the original trailer /ID so applying the same decisions to
            # the same original yields reproducible output bytes as well.
            work.save(tmp, garbage=0, deflate=True, no_new_id=True)
        finally:
            work.close()
            work = None

        # ---------- independent verification after reopen ----------
        # The original handle was closed before work was opened and expected
        # renders were taken with only the sanitized document alive.  Reopen
        # the saved candidate alone as well so the pixel comparison is not
        # polluted by MuPDF's process-global font cache.
        out = fitz.open(tmp)
        checks: Dict[str, bool] = {}
        details: Dict[str, Any] = {}
        exp_render, act_render, render_err = _isolated_render_hashes(src, tmp, keep_indices)
        render_worker_ok = (not render_err) and len(exp_render) == len(keep_indices) and len(act_render) == len(keep_indices)
        if render_err:
            details["render_worker_error"] = render_err
        checks["page_count"] = out.page_count == len(keep_indices)
        checks["pypdf_strict_open"] = False
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(tmp), strict=True)
            checks["pypdf_strict_open"] = len(reader.pages) == len(keep_indices)
        except Exception as e:
            details["pypdf_error"] = "%s: %s" % (type(e).__name__, e)

        stream_ok = text_ok = render_ok = boxes_ok = images_ok = True
        mismatch_pages: List[Dict[str, Any]] = []
        for oi, opi in enumerate(keep_indices):
            pp = pages[opi]
            outp = out[oi]
            actual_streams = [out.xref_stream(x) for x in outp.get_contents()]
            got_stream = b"\n".join(actual_streams)
            want_stream = b"\n".join(pp["sanitized_streams"])
            s_ok = got_stream == want_stream
            t_ok = outp.get_text("text") == expected[opi]["text"]
            r_ok = bool(render_worker_ok and act_render[oi] == exp_render[oi])
            b_ok = (
                [round(float(v), 3) for v in outp.rect] == pp["rect"]
                and [round(float(v), 3) for v in outp.mediabox] == pp["mediabox"]
                and [round(float(v), 3) for v in outp.cropbox] == pp["cropbox"]
                and int(outp.rotation) == pp["rotation"]
            )
            i_ok = _extract_raw_images(out, outp) == orig_raw_images[opi]
            if not (s_ok and t_ok and r_ok and b_ok and i_ok):
                mismatch_pages.append(
                    {"original_page": opi + 1, "stream": s_ok, "text": t_ok, "render": r_ok, "box": b_ok, "raster_images": i_ok}
                )
            stream_ok &= s_ok
            text_ok &= t_ok
            render_ok &= r_ok
            boxes_ok &= b_ok
            images_ok &= i_ok
        checks.update(
            content_streams=stream_ok,
            text=text_ok,
            render=render_ok,
            boxes_rotation=boxes_ok,
            raster_images=images_ok,
        )
        out_meta = dict(out.metadata or {})
        # A PDF that opens with an empty user password but carries owner
        # restrictions is saved decrypted by MuPDF.  Compare all other
        # metadata strictly and gate removal of encryption on explicit user
        # permission via allow_remove_encryption.
        orig_encryption = orig_meta.get("encryption")
        out_encryption = out_meta.get("encryption")
        orig_meta_cmp = {k: v for k, v in orig_meta.items() if k != "encryption"}
        out_meta_cmp = {k: v for k, v in out_meta.items() if k != "encryption"}
        meta_ok = out_meta_cmp == orig_meta_cmp
        checks["metadata_equal"] = meta_ok
        if orig_encryption:
            checks["original_encryption_removed_only_if_allowed"] = bool(
                out_encryption == orig_encryption or allow_remove_encryption
            )
        warnings: List[str] = []
        # Outline entries are navigational targets.  Removing pages must not
        # silently make an outline point at a different page.  PyMuPDF does
        # not remap outlines for us, so accept only the unchanged-target case.
        if orig_toc:
            expected_toc = []
            for level, title, page_no in orig_toc:
                old_index = page_no - 1
                if old_index in delete_set:
                    expected_toc.append([level, title, None])
                else:
                    shift = sum(1 for d in delete_set if d < old_index)
                    expected_toc.append([level, title, page_no - shift])
            checks["outline_targets_preserved"] = out.get_toc(simple=True) == expected_toc
            if not checks["outline_targets_preserved"]:
                warnings.append("书签目标未按删页安全映射，已回退原文件")
        try:
            warn_text = fitz.TOOLS.mupdf_warnings()
            if warn_text:
                # On real-world producer files these diagnostics are often
                # pre-existing in the original (e.g. unusual font metrics or
                # ActualText positions).  Record them as information only;
                # the byte/text/render/image/box checks are authoritative.
                warnings.append("MuPDF diagnostics (informational): " + warn_text[:600])
        except Exception:
            pass
        out.close()
        all_ok = all(checks.values())
        details["mismatch_pages"] = mismatch_pages
        details["warnings"] = warnings
        result["verification"] = {
            "mode": "post_save_reopen",
            "checks": checks,
            "all_passed": all_ok,
            "details": details,
        }
        if not all_ok:
            # Fail closed: never publish an output that did not pass checks.
            tmp.unlink(missing_ok=True)
            tmp = None
            shutil.copy2(src, dest)
            only_encryption_gate = (
                bool(orig_encryption)
                and not allow_remove_encryption
                and all(
                    v
                    for k, v in checks.items()
                    if k != "original_encryption_removed_only_if_allowed"
                )
            )
            if only_encryption_gate:
                result.update(
                    status="needs_review",
                    verified=False,
                    needs_encryption_decision=True,
                    review_reason=(
                        "原 PDF 带所有者限制加密（无需打开密码）。清理会解除该加密；"
                        "需用户确认是否允许，确认前保持原文件原样。"
                    ),
                )
            else:
                result.update(status="verification_failed", verified=False)
            result["output_sha256"] = sha256_file(dest)
            return result

        os.replace(tmp, dest)
        tmp = None
        result["verified"] = True
        result["status"] = "cleaned" if not any(q["status"] == "open" for q in questions) else "cleaned_with_pending"
        result["output_sha256"] = sha256_file(dest)
        result["output_bytes"] = dest.stat().st_size
        result["metadata_preserved"] = bool(meta_ok)

        # ---------- compact before/after preview for the human report ----------
        if preview_dir is not None:
            if doc is None:
                doc = fitz.open(src)
            preview_dir = Path(preview_dir)
            stem = "doc%03d" % (abs(int(_short_hash(rel, 8), 16)) % 1000)
            # First watermark page, if any, gives a representative before/after.
            if wm_pages:
                opi = wm_pages[0] - 1
                if opi in keep_set:
                    oi = keep_indices.index(opi)
                    b = _render_thumb(doc, opi, preview_dir / (stem + "_wm_before.jpg"))
                    outdoc = fitz.open(dest)
                    try:
                        a = _render_thumb(outdoc, oi, preview_dir / (stem + "_wm_after.jpg"))
                    finally:
                        outdoc.close()
                    result["preview"] = {
                        "kind": "watermark_pair",
                        "original_page": opi + 1,
                        "before": {**b, "path": "_report/previews/" + b["file"]},
                        "after": {**a, "path": "_report/previews/" + a["file"]},
                    }
            if "preview" not in result and "removed_ad_pages" in result and result["removed_ad_pages"]:
                # Only ad removal changed this file; show the removed page.
                ad_pi = result["removed_ad_pages"][0] - 1
                shot = _render_thumb(doc, ad_pi, preview_dir / (stem + "_ad_removed.jpg"))
                result["preview"] = {
                    "kind": "removed_ad",
                    "original_page": ad_pi + 1,
                    "before": {**shot, "path": "_report/previews/" + shot["file"]},
                }
        return result
    except Exception as e:
        result.update(status="error", error="%s: %s" % (type(e).__name__, e), verified=False)
        # Safe fallback for a failed working copy; only if no temp was published.
        try:
            if not dest.exists():
                shutil.copy2(src, dest)
        except Exception:
            pass
        return result
    finally:
        if work is not None:
            try:
                work.close()
            except Exception:
                pass
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass
        if tmp is not None and tmp.exists():
            try:
                tmp.unlink()
            except Exception:
                pass
