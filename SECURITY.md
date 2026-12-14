# Security and privacy

File Cleanroom runs locally. The `clean`, `preview`, `apply` and `commit` commands do not send document contents to any online AI service or third-party endpoint. Dependencies are ordinary PyPI packages listed in `requirements.txt`.

## Important data-handling facts

- **In-place, no backup is the default from 1.1.0.** `clean` writes verified results to the original path and intentionally does not retain old file versions. Use version control, filesystem snapshots or a separate copy yourself if you need rollback. Do not use `clean` on files you cannot afford to lose.
- **Unresolved questions block writes.** `clean` leaves the whole batch untouched while any question is open; answering is explicit (`delete`/`keep`) and never guessed.
- **Reports may contain sensitive metadata.** `runs/<RUN_ID>/` keeps filenames, textual findings, thumbnails of ambiguous pages and hashes. Do not publish or commit the `runs/` directory. It is excluded by `.gitignore`.
- **No forensic erasure.** Only visible high-confidence overlays/pages are removed. Unpainted old watermark resources can remain as internal PDF objects.
- **Scope limits.** The automatic cleaner currently handles PDFs only; raster/Office files are copied untouched and flagged. Do not describe the tool as OCR rewriting or general-purpose redaction.

## Reporting a vulnerability

Please open a private GitHub Security Advisory for `9zqzh/file-cleanroom-skill` rather than posting exploit details or private documents in a public issue. Include the affected version (`cleanroom --version`), a minimal synthetic reproducer if possible, and the command used. Never attach real personal or confidential documents.

Only the latest released version is supported with security fixes.

