# Changelog

All notable changes to File Cleanroom are documented here.

## [1.1.1] - 2026-12-16

### Fixed

- Render-fidelity verification now runs in isolated worker processes. This removes MuPDF global-font-cache false positives on PDFs with unusual embedded fonts; structural checks stay strict.
- Pre-existing MuPDF diagnostics (font metrics, missing resources, ActualText positions) are recorded as informational instead of failing otherwise byte/text/render-identical candidates.
- Owner-restricted PDFs that open without a password are no longer opaque verification failures: cleanup that removes encryption is gated on explicit user authorization via `clean --allow-remove-encryption`.
- Blank-page screening is background-independent: a dark page with light ruled lines or light text is no longer mistaken for an empty white page and is never proposed for deletion.

## [1.1.0] - 2026-12-15

### Changed — default operating policy

- **In-place by default.** The new `clean` command analyses PDFs, verifies every candidate, and atomically writes the cleaned result back to the original path. It creates **no backup**, no desktop preview copy and no persistent old-version copy.
- **Uncertainty still blocks writes.** If a batch has any open question (for example a page that becomes blank after watermark removal), the whole batch stays read-only. The run enters `in_place_pending`, shows thumbnail-backed choices, and waits for the user's answer.
- **Decisions resume directly in place.** `clean --resume <RUN_ID> --answers <decisions.json>` rebuilds candidates from the untouched originals, validates them again, writes atomically and removes temporary candidate copies. Missing answers never delete pages.
- Reports now distinguish `in_place_pending` (nothing written) from `in_place` (original paths updated, `backup_created: false`).
- Added machine-readable `policy.json` recording the standing user authorization.
- Legacy `preview` / `apply` / `commit` commands remain available only as an explicit read-only/copy fallback.

### Added

- Atomic in-place commit path with pre-write source/candidate SHA-256 checks, same-directory temporary file, second hash check and `os.replace`.
- `in_place_commit.json` audit log and per-record `original_sha256_before` / `output_sha256`.
- Two new regression tests for direct no-backup writes and the pending-question write gate (8 tests total).

## [1.0.0] - 2026-12-15

### Added

- Conservative PDF object-level cleanup: removes complete `/Artifact` sections explicitly marked `/Subtype /Watermark`; no reflow, no re-OCR, no pixel edits.
- High-precision full-page QR-ad detection and whole-page deletion.
- Post-save fidelity checks: content-stream bytes, extracted text, render hashes, page boxes, embedded raster images, metadata, outline targets, strict `pypdf` reopen and MuPDF warnings.
- Thumbnail-backed multiple-choice question sheets for uncertain blank-page deletions; answered decisions are stored in JSON and can be replayed.
- Batch runner with SHA-256 inventory, CSV/HTML/JSON reports, question batching, and optional copy-preview plus explicit `commit` workflow.
- Unit and end-to-end tests for stream parsing, sanitizer preservation, pending questions and answer replay.
