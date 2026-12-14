from __future__ import annotations

import unittest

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


if __name__ == "__main__":
    unittest.main()
