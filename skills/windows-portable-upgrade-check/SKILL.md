---
name: windows-portable-upgrade-check
description: Use when verifying whether a Windows portable ZIP app preserves user data and settings across an old-to-new release upgrade and whether rolling back from a pre-upgrade backup restores the old version cleanly, or when validating Windows 免安装/绿色版 ZIP 升级兼容性与备份回滚验收.
license: MIT
metadata:
  version: "0.1.1"
compatibility: Windows 10/11 with PowerShell 5.1+ and Python 3.9+ for bundled helper scripts; marks native Windows execution steps UNVERIFIED on non-Windows hosts instead of fabricating pass results.
---

# Windows Portable Upgrade & Rollback Check

Verify end-to-end that upgrading a Windows portable ZIP application from an old release to a new release keeps user records and settings intact, and that restoring a pre-upgrade backup into an independent directory rolls back cleanly — using **synthetic test data only**, without modifying installed host software or real user data.

## Hard Guardrails (Read First)

1. **Synthetic data only; zero host contamination.** Never read, copy, mutate, or "temporarily back up and restore" real `%APPDATA%`, `%LOCALAPPDATA%`, `%PROGRAMDATA%`, `Program Files`, or user documents. Only reviewed, trusted applications and profiles may run. File-path checks constrain the declared test directories; they do not constrain all subprocess access and are not an OS sandbox. Use a disposable Windows VM/Sandbox for untrusted or unisolatable apps.
2. **Never fake isolation.** If project docs show the app hardcodes `%APPDATA%` / Registry with no portable mode, env var override, or CLI `--data-dir` switch (note: overriding `$env:APPDATA` does NOT isolate apps calling `SHGetKnownFolderPath`), STOP before launching and mark the run `UNVERIFIED`.
3. **Strict three-state verdict contract.** Every step and the overall report use ONLY `PASS`, `FAIL`, or `UNVERIFIED` (never "CONDITIONAL PASS" or "SMOKE CHECK ONLY"):
   - `PASS`: all required steps executed on Windows and verified with concrete evidence.
   - `FAIL`: any integrity check, version match, persistence check, upgrade retention check, new write check, or rollback check failed (pinpoint exact Step ID and failure evidence).
   - `UNVERIFIED`: non-Windows host, missing old/new package, unisolatable config/data, or inability to launch the app.
4. **Trusted downloads only.** Accept local ZIP paths or HTTPS GitHub Release asset URLs (`https://github.com/<owner>/<repo>/releases/download/<tag>/<asset>`). Reject arbitrary URLs. Store releases in role-specific folders, recheck the recorded SHA-256 before every extraction (including rollback), and require a new empty work directory. Always validate ZIP entries against Zip Slip (`..` or absolute paths) before extraction.
5. **Independent-directory rollback.** Restore the old ZIP + pre-upgrade backup into a **separate** directory (not by overwriting the upgraded folder in place) and confirm post-upgrade writes do not leak into the restored state.

## Required Verification Workflow

Follow all five stages in order. Invoke bundled scripts through their interpreter (`python` or `powershell -NoProfile -ExecutionPolicy Bypass -File ...`), never by bare path.

### Stage 1 — Acquire Packages, Verify Official Checksums & Read Docs

1. Collect both `old` and `new` ZIPs (local paths or trusted GitHub Release URLs) plus any official `SHA256SUMS` / `.sha256` file.
   - If either package is missing, stop and record `UNVERIFIED` (`MISSING_OLD_PACKAGE` / `MISSING_NEW_PACKAGE`).
2. Compute SHA-256 for both ZIPs (`python scripts/verify_portable_upgrade.py verify-checksum ...`).
   - Official checksum present and matches -> record `VERIFIED`.
   - Official checksum mismatches -> halt immediately with `FAIL` (`CHECKSUM_MISMATCH`).
   - No official checksum published -> record `NOT_PROVIDED` alongside the computed SHA-256.
3. Inspect the ZIP safely (`python scripts/verify_portable_upgrade.py inspect --zip <zip>`) and read project documentation (`README*`, `UPGRADE*`, release notes, docs) BEFORE running any executable. Extract:
   - Normal launch entry point & version check command
   - Data/settings directory and isolation mechanism (`portable_dir`, `env_var`, or `cli_flag`)
   - Documented upgrade method (`replace_app_keep_data`, `overlay_extract`, or `side_by_side_copy_data`)

### Stage 2 — Temp Extraction & Isolation Pre-Flight

1. Extract the old ZIP into an isolated temporary directory (test paths with spaces or non-ASCII/Chinese characters when validating Windows path robustness).
2. Confirm running on Windows (`win32`). On non-Windows hosts, mark execution steps `UNVERIFIED` (`NON_WINDOWS_ENV`).
3. Confirm resolved test data directory stays strictly inside the temporary workspace and docs do not declare non-isolatable host storage. Otherwise stop before launching and report `UNVERIFIED` (`ISOLATION_UNAVAILABLE`).

### Stage 3 — Old Version Baseline & Restart Persistence

1. Launch the old version via its normal entry point and confirm the actual reported version matches the expected old version. (If the binary cannot start at all, mark `UNVERIFIED` with `APP_LAUNCH_FAILED`.)
2. Through the app's **normal entry point** (never by hand-editing JSON/SQLite files on disk):
   - Create one synthetic record (e.g., `SYNTH-REC-001`).
   - Modify one setting (e.g., `theme=high-contrast`).
3. Exit cleanly, launch a **fresh process (restart)** of the old version, and confirm both the synthetic record and the modified setting still read back. Do NOT skip this restart check before upgrading.

### Stage 4 — Pre-Upgrade Backup, Documented Upgrade & New Version Check

1. Copy the entire isolated test data directory to `<work_dir>/backups/pre-upgrade-data/` and record per-file SHA-256 hashes.
2. **Inspect the new package's documentation and current isolation config before applying/launching the new version (`NEW_ISOLATION_CHECK`).** If the new release explicitly drops/forbids isolation or its docs cannot confirm support for the configured isolation mode (`portable_dir`, `env_var`, or `cli_flag`), skip executing the new version and mark `UNVERIFIED` (`NEW_ISOLATION_UNVERIFIED`).
3. Apply the upgrade strictly following project documentation (`replace_app_keep_data`, `overlay_extract`, or `side_by_side_copy_data`).
4. Launch the upgraded new version and verify:
   - Actual reported version matches expected new version.
   - Pre-upgrade synthetic record (`SYNTH-REC-001`) is readable (if lost -> `FAIL` at `NEW_VERIFY_OLD_RECORD` with stdout/stderr and file diff evidence).
   - Pre-upgrade setting (`theme=high-contrast`) is preserved.
   - After creating a new synthetic record (`SYNTH-REC-002`) and modifying a setting (`autosave_interval=15`) in the new version, spawn **fresh processes** to re-read **all four** items: old record, old setting, new record, and new setting (if old data/setting is lost after new writes -> `FAIL` at `NEW_WRITE_AND_VERIFY`).
5. Even if a post-upgrade data/setting check fails, still execute Stage 5 rollback verification so the report proves whether the pre-upgrade backup recovers user data.

### Stage 5 — Independent-Directory Rollback & Markdown Report

1. Extract the verified old ZIP into a brand-new sibling directory `<work_dir>/rollback-old/` and restore `<work_dir>/backups/pre-upgrade-data/` into its isolated data path (verifying SHA-256 hashes match the backup).
2. Launch the restored old version and verify:
   - Reported version equals the old version, not merely a substring.
   - Original synthetic record (`SYNTH-REC-001`) and original setting (`theme=high-contrast`) match pre-upgrade state.
   - Post-upgrade synthetic record (`SYNTH-REC-002`) is absent (no state leakage).
3. Generate the standardized Markdown acceptance report containing versions, checksums, documentation summary, step-by-step expected vs actual table, and failure/unverified evidence.

## Running the Bundled Scripts

### CLI / Scriptable Portable Apps (Automated End-to-End)

Build a verification profile JSON (see `references/workflow-and-isolation.md`) using the documented exact-output contract for versions, ID/record pairs, and setting values. Run in a new empty test directory. Interrupted upgrades retain the backup but independent recovery remains UNVERIFIED until executed. Then run:

```powershell
# PowerShell 5.1+ wrapper (handles UTF-8 and Chinese + spaces paths cleanly)
powershell -NoProfile -ExecutionPolicy Bypass `
  -File scripts\Invoke-PortableUpgradeCheck.ps1 `
  -Profile .\upgrade-profile.json `
  -WorkDir "$env:TEMP\便携软件升级验收 中文 空格\run-1" `
  -Report .\acceptance-report.md `
  -JsonOut .\acceptance-result.json
```

Or run the Python engine directly:

```powershell
python scripts\verify_portable_upgrade.py run `
  --profile .\upgrade-profile.json `
  --report .\acceptance-report.md
```

Exit codes: `0` = `PASS`, `1` = `FAIL`, `2` = `UNVERIFIED`.

### GUI-Only Portable Apps (Guided Hybrid Mode)

1. Use `python scripts/verify_portable_upgrade.py verify-checksum` and `inspect` for deterministic provenance, checksum, Zip Slip safety, and doc extraction.
2. Perform Stages 3–5 through the app's real GUI windows inside the isolated temp directory (never hand-editing storage files to simulate writes), verifying process exit between restarts.
3. Record each step's expected/actual result and evidence into the JSON structure documented in `references/report-template.md`, then render the report with `python scripts/verify_portable_upgrade.py render-report --input result.json --output report.md`.

## Common Rationalizations to Reject

| Rationalization | Why It Fails | Required Action |
|---|---|---|
| "Only new ZIP is here; I can still sign off on upgrade by checking fresh launch." | Fresh launch cannot test migration or old-data retention. | Mark `UNVERIFIED` (`MISSING_OLD_PACKAGE`). |
| "App writes to `%APPDATA%`; I'll back up the user's real folder, test, and restore." | Directly risks corrupting or losing real host user data. | Stop before launching; mark `UNVERIFIED` (`ISOLATION_UNAVAILABLE`). |
| "Old version exited 0 on save; skip restarting old version to save time." | Save-on-exit or memory-only bugs look like upgrade regressions later. | Always restart old version before taking the backup. |
| "New version launched and `settings.json` looks right on disk; call it PASS." | Record stores (`records.json`, SQLite) can still be dropped or unmigrated. | Read back BOTH records and settings through the app's normal entry point, plus test a new write + restart. |
| "Restore backup straight into the upgraded folder to test rollback." | Leftover new-version DLLs/files mask broken rollback instructions. | Always extract old ZIP + restore backup in an independent sibling directory. |

## Bundled References

- Read `references/workflow-and-isolation.md` when drafting a verification profile JSON, choosing an isolation mode, or handling tricky Windows portable apps (`.cmd`, `.exe`, Electron, Qt, SQLite).
- Read `references/report-template.md` for the exact Markdown report layout, JSON schema for `render-report`, and verdict reason codes.
