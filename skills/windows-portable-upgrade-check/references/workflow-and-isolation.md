# Workflow, Isolation Strategies & Profile Schema Reference

Load this reference when preparing a verification profile JSON for a specific Windows portable app or deciding whether an application can be safely isolated on the current host.

## 1. Documentation Extraction Checklist

Before launching any binary, inspect the target project's `README.md`, `UPGRADE.md`, `CHANGELOG.md`, GitHub Release notes, or bundled `.txt` docs and record:

1. **Launch Entry Point**: exact `.exe`, `.cmd`, `.bat`, or `.ps1` launcher and how version is queried (`--version`, About dialog, `VERSION` file cross-checked against runtime).
2. **Data & Settings Location**: where records/databases and settings/config live (relative `./data`, portable marker file like `portable.txt` / `doLocalConf.xml`, environment variable, CLI flag, or system `%APPDATA%` / `%LOCALAPPDATA%` / Registry `HKCU`).
3. **Documented Upgrade Procedure**:
   - `replace_app_keep_data`: remove old program files, keep data folder intact, copy new program files in.
   - `overlay_extract`: extract new ZIP over existing app directory without overwriting user data files.
   - `side_by_side_copy_data`: extract new ZIP into a clean folder and copy the data folder from old to new.

## 2. Windows Isolation Modes & Guardrails

| Mode | When Safe to Use | Guardrail |
|---|---|---|
| `portable_dir` | Docs confirm app stores all data relative to its own directory (e.g., `./data/` or portable marker file). | Verify data folder is created inside `<work_dir>/active-app/` after seeding, and backup is non-empty. |
| `env_var` | Docs explicitly support an app-specific env var (e.g., `PORTABLE_NOTES_DATA_DIR`, `MYAPP_HOME`). | Point env var strictly to `<work_dir>/isolated-data`. Never rely on overriding generic `APPDATA` alone unless docs confirm the app reads `%APPDATA%` rather than `SHGetKnownFolderPath`. |
| `cli_flag` | Docs explicitly support `--data-dir`, `--user-data-dir`, `--config-dir`, or `--profile`. | Pass `<work_dir>/isolated-data` in every launch command template. |
| `unisolatable` / `unknown` | App hardcodes `%APPDATA%`, `%LOCALAPPDATA%`, `%PROGRAMDATA%`, or Windows Registry without a documented override. | **STOP before launching.** Emit verdict `UNVERIFIED` (`ISOLATION_UNAVAILABLE`). Suggest running inside Windows Sandbox or a disposable VM if the user wants to test an unisolatable app. |

## 3. Verification Profile JSON Schema

Only run trusted apps and reviewed profiles. A work directory is not an OS sandbox: child processes may reach data outside it regardless of the declared path. Choose a new empty workspace for every run. Use a disposable Windows VM/Sandbox when genuine host isolation is needed.

The `relative_data_dir` and each `upgrade.preserve_paths` entry must be relative to the app root. Nested paths are supported; absolute or parent-traversing paths and links/reparse points are not supported. When both a parent and its descendants are listed, the parent protects its entire subtree. If a partial upgrade is interrupted, the tool records failure, retains the backup, and does not claim the unexecuted recovery succeeded.

Use this schema with `scripts/verify_portable_upgrade.py run --profile <file>`:

```json
{
  "app_name": "PortableNotes",
  "old_version": "1.0.0",
  "new_version": "1.1.0",
  "old_zip": "path/or/https://github.com/<owner>/<repo>/releases/download/v1.0.0/app-1.0.0.zip",
  "new_zip": "path/or/https://github.com/<owner>/<repo>/releases/download/v1.1.0/app-1.1.0.zip",
  "checksum_file": "optional/path/or/github-release-url/SHA256SUMS.txt",
  "old_sha256": "optional-64-hex",
  "new_sha256": "optional-64-hex",
  "strip_single_root": true,
  "timeout_seconds": 30,
  "doc_paths": ["optional/external/README.md"],
  "isolation": {
    "mode": "portable_dir",
    "relative_data_dir": "data"
  },
  "upgrade": {
    "method": "replace_app_keep_data",
    "preserve_paths": ["data"]
  },
  "synthetic_data": {
    "record_1_id": "SYNTH-REC-001",
    "record_1_text": "Synthetic pre-upgrade record",
    "record_2_id": "SYNTH-REC-002",
    "record_2_text": "Synthetic post-upgrade record",
    "setting_key": "theme",
    "setting_value": "high-contrast",
    "new_setting_key": "autosave_interval",
    "new_setting_value": "15"
  },
  "commands": {
    "version": ["{app_dir}\\PortableNotes.cmd", "--version"],
    "create_record_1": ["{app_dir}\\PortableNotes.cmd", "add-note", "--id", "{record_1_id}", "--text", "{record_1_text}"],
    "read_records": ["{app_dir}\\PortableNotes.cmd", "list-notes"],
    "set_setting": ["{app_dir}\\PortableNotes.cmd", "set-config", "--key", "{setting_key}", "--value", "{setting_value}"],
    "read_setting": ["{app_dir}\\PortableNotes.cmd", "get-config", "--key", "{setting_key}"],
    "create_record_2": ["{app_dir}\\PortableNotes.cmd", "add-note", "--id", "{record_2_id}", "--text", "{record_2_text}"],
    "set_new_setting": ["{app_dir}\\PortableNotes.cmd", "set-config", "--key", "{new_setting_key}", "--value", "{new_setting_value}"],
    "read_new_setting": ["{app_dir}\\PortableNotes.cmd", "get-config", "--key", "{new_setting_key}"]
  }
}
```

### Output contract for exact checks

- `version`: print the version alone, or one unambiguous dotted version on a single app-labelled line (e.g. `PortableNotes 1.0.0`). Substrings and other version suffixes do not match. For other version schemes, print the exact expected string.
- `read_records`: print one `id: text` line per record, or JSON mapping IDs to text, or a JSON array of objects with string `id` and `text` fields (optionally wrapped in `records`). A record only matches when the same exact ID has the expected body, not when unrelated fields contain each fragment.
- `read_setting` / `read_new_setting`: print the exact value or `key=value`; do not append diagnostic text.
- If an app has a different CLI format, use a small reviewed adapter command to output these formats. Do not parse a success message that did not actually read persisted data.

The platform override used by internal cross-platform diagnostics never makes a non-Windows host count as a genuine Windows pass.

### Supported Template Variables in `commands`
- `{app_dir}`: active or rolled-back extracted application directory
- `{data_dir}`: resolved isolated data directory (useful for `cli_flag` mode)
- `{record_1_id}`, `{record_1_text}`, `{record_2_id}`, `{record_2_text}`
- `{setting_key}`, `{setting_value}`, `{new_setting_key}`, `{new_setting_value}`

## 4. Windows Path & Encoding Notes
- Prefer testing at least one run with a temporary working directory containing **Chinese characters and spaces** (e.g., `%TEMP%\便携软件升级验收 中文 空格\run-1`) to expose broken batch quoting (`%~dp0`), ANSI/GBK code-page mismatches, or unescaped path joins.
- When launching `.cmd`/`.bat` files on Windows from Python, pass resolved executable paths with `shell=False` and UTF-8 environment (`PYTHONUTF8=1`, `PYTHONIOENCODING=utf-8`), and decode stdout/stderr with UTF-8 → GB18030/CP936 fallback.
