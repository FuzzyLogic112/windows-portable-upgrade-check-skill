# Acceptance Report Contract & Reason Codes

Every verification run MUST emit a Markdown acceptance report following this exact structure (produced automatically by `scripts/verify_portable_upgrade.py run` or `render-report`).

## Required Sections

1. **Header & Executive Summary**:
   - Final Verdict (`PASS` / `FAIL` / `UNVERIFIED`)
   - Execution timestamp (local + UTC)
   - Expected versions (`old → new`) and Observed versions (`old / new / rollback`)
   - Host runtime environment (OS, Python, PowerShell)
   - Temporary extraction directory (explicitly noting if Chinese + spaces path was exercised)
   - Isolation mode & host data safety statement
2. **Section 1 — Package Provenance & Official Checksums**:
   - Role (`old` / `new`), source type (`local` / `github_release` / `missing` / `untrusted`), source path/URL, expected official SHA-256, computed SHA-256, verification status (`VERIFIED` / `MISMATCH` / `NOT_PROVIDED` / `UNVERIFIED`).
3. **Section 2 — Project Documentation Extraction Summary**:
   - Inspected documentation files, documented upgrade method & preserved paths, any unisolatable storage warnings detected.
4. **Section 3 — Acceptance Step Matrix**:
   - Table with columns: `Step ID | Phase | Step Description | Expected Result | Actual Result | Status`.
5. **Section 4 — Failure Evidence & Unverified Explanations**:
   - Every `FAIL` or `UNVERIFIED` step listed individually with its `reason_code`, expected vs actual behavior, and JSON evidence block (command, exit code, stdout/stderr, data-directory file diff against pre-upgrade backup).

## Standard Reason Codes

| Status | Reason Code | Meaning |
|---|---|---|
| `UNVERIFIED` | `MISSING_OLD_PACKAGE` | Old release ZIP path/URL omitted or file not found. |
| `UNVERIFIED` | `MISSING_NEW_PACKAGE` | New release ZIP path/URL omitted or file not found. |
| `UNVERIFIED` | `DOWNLOAD_FAILED` | Trusted GitHub Release download failed due to network/HTTP error. |
| `UNVERIFIED` | `NON_WINDOWS_ENV` | Current host OS is not Windows (`win32`); native Windows execution skipped. |
| `UNVERIFIED` | `ISOLATION_UNAVAILABLE` | App cannot isolate config/data inside temp workspace without risking host user data. |
| `UNVERIFIED` | `APP_LAUNCH_FAILED` | Executable failed to start (`FileNotFoundError`, OS error, timeout, missing runtime). |
| `FAIL` | `UNTRUSTED_DOWNLOAD_SOURCE` | Download URL is not a trusted HTTPS GitHub Release asset URL. |
| `FAIL` | `CHECKSUM_MISMATCH` | Computed SHA-256 does not match official checksum. |
| `FAIL` | `UNSAFE_OR_CORRUPT_ZIP` | ZIP contains Zip Slip traversal, absolute paths, or corruption. |
| `FAIL` | `OLD_VERSION_MISMATCH` / `NEW_VERSION_MISMATCH` / `ROLLBACK_VERSION_MISMATCH` | Launched app reported a different version than expected. |
| `FAIL` | `OLD_RECORD_NOT_PERSISTED` / `OLD_SETTING_NOT_PERSISTED` | Old version failed to keep data across its own restart. |
| `FAIL` | `DATA_LOSS_AFTER_UPGRADE` | New version launched, but pre-upgrade synthetic record was lost or unreadable. |
| `FAIL` | `SETTING_LOSS_AFTER_UPGRADE` | New version lost or corrupted the pre-upgrade setting. |
| `FAIL` | `NEW_WRITE_FAILED` | New version failed to persist a post-upgrade record or setting change. |
| `FAIL` | `ROLLBACK_RESTORE_FAILED` / `ROLLBACK_RECORD_MISMATCH` / `ROLLBACK_SETTING_MISMATCH` | Independent-directory rollback failed to cleanly restore pre-upgrade state or leaked post-upgrade data. |

## Exit Code Mapping

- `0` -> `PASS`
- `1` -> `FAIL`
- `2` -> `UNVERIFIED`
