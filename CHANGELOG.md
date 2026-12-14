# Changelog

All notable changes to File Cleanroom are documented here.

## [1.0.0] - 2026-12-15

### Added

- Conservative PDF object-level cleanup: removes complete `/Artifact` sections explicitly marked `/Subtype /Watermark`; no reflow, no re-OCR, no pixel edits.
- High-precision full-page QR-ad detection and whole-page deletion.
- Post-save fidelity checks: content-stream bytes, extracted text, render hashes, page boxes, embedded raster images, metadata, outline targets, strict `pypdf` reopen and MuPDF warnings.
- Thumbnail-backed multiple-choice question sheets for uncertain blank-page deletions; answered decisions are stored in JSON and can be replayed.
- Batch runner with SHA-256 inventory, CSV/HTML/JSON reports, question batching, and optional copy-preview plus explicit `commit` workflow.
- Unit and end-to-end tests for stream parsing, sanitizer preservation, pending questions and answer replay.

