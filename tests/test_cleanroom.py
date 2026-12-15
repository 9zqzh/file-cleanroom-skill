from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path

import fitz

from cleanroom.pdf_engine import _is_blank_candidate, process_pdf, sha256_file
from cleanroom.inplace import clean_in_place
from cleanroom.pdfops import strip_watermark_artifacts


WATERMARK = (
    b"/Artifact <</Subtype/Watermark/Type/Pagination/AsposeTag(unit-test)>> BDC\n"
    b"q\n0.8 g\n0.9 0.3 -0.3 0.9 30 120 cm\n0 0 140 20 re\nf\nQ\nEMC\n"
)


class StreamSanitizerTests(unittest.TestCase):
    def test_only_explicit_watermark_section_is_removed(self):
        body_before = b"q\nBT\n/F1 12 Tf\n(Question 1) Tj\nET\nQ\n"
        other_artifact = b"/Artifact <</Subtype /Header>> BDC\nq\n0 0 1 rg\nQ\nEMC\n"
        body_after = b"q\nBT\n/F1 12 Tf\n(Keep me) Tj\nET\nQ\n"
        raw = body_before + other_artifact + WATERMARK + body_after
        new, n = strip_watermark_artifacts(raw)
        self.assertEqual(n, 1)
        self.assertEqual(new, body_before + other_artifact + body_after)
        self.assertIn(b"(Keep me)", new)
        self.assertNotIn(b"WATERMARK", new)

    def test_no_match_returns_identical_bytes(self):
        raw = b"q 1 0 0 1 0 0 cm /Im1 Do Q\n/Artifact <</Subtype /Footer>> BDC\nEMC\n"
        new, n = strip_watermark_artifacts(raw)
        self.assertEqual(n, 0)
        self.assertIs(new, raw)

    def test_operator_words_inside_strings_do_not_confuse_matching(self):
        raw = (
            b"/Artifact <</Subtype/Watermark>> BDC\n"
            b"q /P <</ActualText(EMC BDC)>> BDC\n(EMC) Tj\nEMC\nQ\n"
            b"EMC\n"
            b"q (BODY EMC BDC) Tj Q\n"
        )
        new, n = strip_watermark_artifacts(raw)
        self.assertEqual(n, 1)
        self.assertEqual(new, b"q (BODY EMC BDC) Tj Q\n")

    def test_malformed_section_raises_and_caller_can_leave_file_alone(self):
        with self.assertRaises(ValueError):
            strip_watermark_artifacts(b"/Artifact <</Subtype/Watermark>> BDC\nq Q\n")


def _make_two_page_pdf(path: Path) -> None:
    doc = fitz.open()
    p1 = doc.new_page(width=340, height=460)
    p1.insert_text((40, 70), "Question 1: what is 1 + 1 ?", fontsize=14)
    p1.insert_text((40, 95), "Answer: 2", fontsize=14)
    stream = doc.xref_stream(p1.get_contents()[0])
    doc.update_stream(p1.get_contents()[0], stream + b"\n" + WATERMARK)
    p2 = doc.new_page(width=340, height=460)
    # Force an (invisible white) drawing so the new page has a content stream.
    p2.draw_line((0, 0), (1, 1), color=(1, 1, 1), width=0.1)
    stream2 = doc.xref_stream(p2.get_contents()[0])
    doc.update_stream(p2.get_contents()[0], stream2 + b"\n" + WATERMARK)
    doc.save(path, garbage=0, deflate=True)
    doc.close()


def _make_one_page_watermark_pdf(path: Path) -> None:
    doc = fitz.open()
    p = doc.new_page(width=340, height=460)
    p.insert_text((40, 70), "Keep these words unchanged.", fontsize=14)
    stream = doc.xref_stream(p.get_contents()[0])
    doc.update_stream(p.get_contents()[0], stream + b"\n" + WATERMARK)
    doc.save(path, garbage=0, deflate=True)
    doc.close()


class EngineTests(unittest.TestCase):
    def test_dark_page_with_light_ruled_lines_is_not_blank(self):
        d = fitz.open()
        p = d.new_page(width=300, height=400)
        p.draw_rect(p.rect, color=None, fill=(0.2, 0.2, 0.2), width=0)
        for y in range(20, 390, 15):
            p.draw_line((10, y), (290, y), color=(0.65, 0.65, 0.65), width=0.4)
        blank, stats = _is_blank_candidate(p)
        self.assertFalse(blank)
        self.assertEqual(stats["background_rgb"], [51, 51, 51])
        self.assertGreater(stats["ink_pixels"], 24)
        d.close()

    def test_body_characters_survive_pending_blank_then_apply_delete(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            src = t / "mini.pdf"
            _make_two_page_pdf(src)
            original_sha = sha256_file(src)
            out1 = t / "out" / "mini.pdf"
            r1 = process_pdf(src, "sample/mini.pdf", out1)
            self.assertEqual(r1["status"], "cleaned_with_pending")
            self.assertTrue(r1["verified"], r1.get("verification"))
            self.assertEqual(r1["pages_before"], 2)
            self.assertEqual(r1["pages_after"], 2)  # uncertain blank is not deleted
            self.assertEqual(r1["watermark_blocks_removed"], 2)
            self.assertEqual(len(r1["questions"]), 1)
            self.assertEqual(r1["questions"][0]["page"], 2)
            d = fitz.open(out1)
            self.assertEqual(len(d), 2)
            self.assertEqual(d[0].get_text().strip(), "Question 1: what is 1 + 1 ?\nAnswer: 2")
            self.assertEqual(d[1].get_text().strip(), "")
            d.close()
            self.assertEqual(sha256_file(src), original_sha)

            qid = r1["questions"][0]["id"]
            out2 = t / "out" / "mini_final.pdf"
            r2 = process_pdf(src, "sample/mini.pdf", out2, answers={qid: "delete"})
            self.assertEqual(r2["status"], "cleaned")
            self.assertTrue(r2["verified"], r2.get("verification"))
            self.assertEqual(r2["pages_after"], 1)
            self.assertEqual(r2["removed_blank_pages"], [2])
            self.assertEqual(sha256_file(src), original_sha)
            d = fitz.open(out2)
            self.assertEqual(len(d), 1)
            self.assertEqual(d[0].get_text().strip(), "Question 1: what is 1 + 1 ?\nAnswer: 2")
            d.close()

            # Applying the same answer to the same original is reproducible.
            out3 = t / "out" / "mini_final_again.pdf"
            process_pdf(src, "sample/mini.pdf", out3, answers={qid: "delete"})
            self.assertEqual(hashlib.sha256(out2.read_bytes()).hexdigest(),
                             hashlib.sha256(out3.read_bytes()).hexdigest())

    def test_invalid_answer_keeps_page_and_warns(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            src = t / "mini.pdf"
            _make_two_page_pdf(src)
            # First find stable question id.
            r0 = process_pdf(src, "mini.pdf", t / "probe.pdf")
            qid = r0["questions"][0]["id"]
            r = process_pdf(src, "mini.pdf", t / "out.pdf", answers={qid: "DELETE EVERYTHING"})
            self.assertEqual(r["pages_after"], 2)
            self.assertEqual(r["removed_blank_pages"], [])
            self.assertEqual(r["questions"][0]["status"], "open")
            self.assertEqual(len(r["answer_warnings"]), 1)
            self.assertTrue(r["verified"])


    def test_owner_restricted_encryption_requires_explicit_permission(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            raw = t / "raw.pdf"
            _make_one_page_watermark_pdf(raw)
            encrypted = t / "encrypted.pdf"
            d = fitz.open(raw)
            d.save(encrypted, encryption=fitz.PDF_ENCRYPT_AES_256,
                   owner_pw="owner-only-secret", user_pw="",
                   permissions=fitz.PDF_PERM_PRINT | fitz.PDF_PERM_COPY)
            d.close()
            encrypted.replace(raw)
            d = fitz.open(raw)
            self.assertEqual(d.needs_pass, 0)  # opens with empty user password
            self.assertIn("AES", d.metadata.get("encryption", ""))
            d.close()
            blocked = process_pdf(raw, "encrypted.pdf", t / "blocked.pdf")
            self.assertEqual(blocked["status"], "needs_review")
            self.assertFalse(blocked["verified"])
            self.assertTrue(blocked.get("needs_encryption_decision"))
            self.assertIn("original_encryption_removed_only_if_allowed",
                          [k for k, v in blocked["verification"]["checks"].items() if not v])
            self.assertEqual(sha256_file(t / "blocked.pdf"), sha256_file(raw))  # untouched fallback
            allowed = process_pdf(raw, "encrypted.pdf", t / "allowed.pdf", allow_remove_encryption=True)
            self.assertEqual(allowed["status"], "cleaned")
            self.assertTrue(allowed["verified"])
            self.assertTrue(allowed["verification"]["checks"]["original_encryption_removed_only_if_allowed"])


class InPlacePolicyTests(unittest.TestCase):
    """User-authorised default: verified direct writes, no backups."""

    def test_no_question_direct_in_place_write_no_backup(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            src_dir = t / "originals"
            src_dir.mkdir()
            src = src_dir / "note.pdf"
            _make_one_page_watermark_pdf(src)
            before = sha256_file(src)
            run = clean_in_place([src_dir], {}, state_root=t / "state", quiet=True)
            self.assertEqual(run["mode"], "in_place")
            self.assertTrue(run["summary"]["all_verified"])
            self.assertEqual(run["summary"]["files_written_in_place"], 1)
            self.assertEqual(run["summary"]["watermark_blocks_removed"], 1)
            self.assertFalse(run["backup_created"])
            self.assertFalse(run["summary"]["backup_created"])
            self.assertNotEqual(sha256_file(src), before)  # original path rewritten
            rec = run["records"][0]
            self.assertEqual(Path(rec["output"]), src)
            self.assertTrue(rec["in_place_committed"])
            self.assertEqual(sha256_file(src), rec["output_sha256"])
            self.assertEqual(rec["original_sha256_before"], before)
            d = fitz.open(src)
            self.assertEqual(len(d), 1)
            self.assertEqual(d[0].get_text().strip(), "Keep these words unchanged.")
            d.close()
            # No backup/temp files beside the original; no staged PDF copies remain.
            self.assertEqual(sorted(p.name for p in src_dir.iterdir()), ["note.pdf"])
            self.assertEqual(list((t / "state").rglob("*.pdf")), [])
            self.assertTrue((t / "state").exists())

    def test_uncertain_question_blocks_all_writes_then_resume_commits(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            src_dir = t / "originals"
            src_dir.mkdir()
            src = src_dir / "two_pages.pdf"
            _make_two_page_pdf(src)
            before = sha256_file(src)
            state = t / "state"
            first = clean_in_place([src_dir], {}, state_root=state, quiet=True)
            self.assertEqual(first["mode"], "in_place_pending")
            self.assertFalse(first["summary"]["applied"])
            self.assertEqual(first["summary"]["cleaned_files"], 0)
            self.assertEqual(first["summary"]["files_written_in_place"], 0)
            self.assertEqual(first["proposed_summary"]["watermark_blocks_removed"], 2)
            self.assertEqual(first["proposed_summary"]["questions_open"], 1)
            self.assertEqual(sha256_file(src), before)  # nothing written while unresolved
            html = (Path(first["working_dir"]) / "清理报告.html").read_text(encoding="utf-8")
            self.assertIn("原文件暂未改写", html)
            self.assertIn("尚未改写任何原文件", html)
            self.assertEqual(len(first["questions"]), 1)
            qid = first["questions"][0]["id"]
            self.assertEqual(first["questions"][0]["page"], 2)
            # Resume with explicit user choice -> in-place commit of both cleanups.
            second = clean_in_place(resume=first["run_id"], answers={qid: "delete"}, state_root=state, quiet=True)
            self.assertEqual(second["mode"], "in_place")
            self.assertTrue(second["summary"]["all_verified"])
            self.assertEqual(second["summary"]["files_written_in_place"], 1)
            self.assertEqual(second["summary"]["blank_pages_deleted"], 1)
            self.assertEqual(second["summary"]["watermark_blocks_removed"], 2)
            self.assertEqual(second["summary"]["questions_open"], 0)
            self.assertFalse(second["summary"]["backup_created"])
            self.assertNotEqual(sha256_file(src), before)
            self.assertEqual(sha256_file(src), second["records"][0]["output_sha256"])
            d = fitz.open(src)
            self.assertEqual(len(d), 1)
            self.assertEqual(d[0].get_text().strip(), "Question 1: what is 1 + 1 ?\nAnswer: 2")
            d.close()
            self.assertEqual(sorted(p.name for p in src_dir.iterdir()), ["two_pages.pdf"])
            self.assertEqual(list(state.rglob("*.pdf")), [])  # candidate copies were removed
            commit_log = list(state.glob("*/_report/in_place_commit.json"))
            self.assertEqual(len(commit_log), 1)
            self.assertIn('"backup_created": false', commit_log[0].read_text(encoding="utf-8"))
            # Completed in-place run is terminal: asking to resume again never writes twice.
            again = clean_in_place(resume=first["run_id"], answers={}, state_root=state, quiet=True)
            self.assertEqual(again["mode"], "in_place")
            self.assertEqual(again["summary"]["files_written_in_place"], 1)


if __name__ == "__main__":
    unittest.main()
