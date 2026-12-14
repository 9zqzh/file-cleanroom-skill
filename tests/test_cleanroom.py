from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path

import fitz

from cleanroom.pdf_engine import process_pdf, sha256_file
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


if __name__ == "__main__":
    unittest.main()
