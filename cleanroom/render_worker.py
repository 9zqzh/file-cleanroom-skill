"""Isolated render-fidelity probe.

Run as a fresh interpreter so MuPDF's process-global font cache cannot mix
faces between the original, a modified in-memory copy, and a reopened file.
Prints one JSON line after independently rendering:
* the original with only Watermark-tagged blocks stripped (expected), and
* the actual saved candidate reopened from disk (actual).
Both sides use the same 72 dpi opaque RGB settings and SHA-256 over samples.
"""
from __future__ import annotations

import hashlib
import json
import sys

import fitz

from .pdfops import strip_watermark_artifacts

MARKER = "__CLEANROOM_RENDER__"


def _digest(page: fitz.Page) -> str:
    pix = page.get_pixmap(matrix=fitz.Matrix(1, 1), colorspace=fitz.csRGB, alpha=False)
    return hashlib.sha256(pix.samples).hexdigest()


def main() -> int:
    original, candidate, keep_json = sys.argv[1:4]
    keep = [int(x) for x in json.loads(keep_json)]
    # Stage 1: original + in-memory Watermark stripping only; never open the
    # candidate in this phase.
    doc = fitz.open(original)
    try:
        for pi in range(doc.page_count):
            page = doc[pi]
            for xref in list(page.get_contents()):
                raw = doc.xref_stream(xref)
                clean, count = strip_watermark_artifacts(raw)
                if count:
                    doc.update_stream(xref, clean)
        expected = [_digest(doc[pi]) for pi in keep]
    finally:
        doc.close()
    # Stage 2: reopen the actual bytes written by the parent process.
    out = fitz.open(candidate)
    try:
        actual = [_digest(out[i]) for i in range(out.page_count)]
    finally:
        out.close()
    sys.stdout.write(MARKER + json.dumps({"expected": expected, "actual": actual}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

