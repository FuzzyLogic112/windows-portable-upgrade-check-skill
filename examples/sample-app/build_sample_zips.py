#!/usr/bin/env python3
"""Reproducibly build small Windows portable test ZIPs for upgrade & rollback acceptance.

Generates deterministic ZIP archives (fixed ZIP timestamps, sorted entries) plus
an official SHA256SUMS.txt and ready-to-run verification profile JSON files:

1. portable-notes-1.0.0-win.zip             — Old baseline portable app (v1.0.0)
2. portable-notes-1.1.0-win.zip             — Healthy new release (v1.1.0, preserves data & settings)
3. portable-notes-1.1.0-dataloss-win.zip    — Faulty new release (launches v1.1.0, keeps settings, loses old records)
4. portable-notes-1.0.0-unisolatable-win.zip — Variant whose docs declare hardcoded %APPDATA% (no isolation)

Zero third-party dependencies (Python 3.9+ stdlib only).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path
from typing import Dict, List, Tuple


FIXED_ZIP_DATE = (2026, 1, 1, 0, 0, 0)

LAUNCHER_CMD = """@echo off
setlocal
chcp 65001 >nul
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\\" set "APP_DIR=%APP_DIR:~0,-1%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%APP_DIR%\\app\\portable_notes.ps1" %*
exit /b %ERRORLEVEL%
"""


def build_ps1_app(version: str, mode: str) -> str:
    """Return a clean, UTF-8-safe Windows PowerShell 5.1 portable app implementation.

    mode:
      - 'v1'           : reads/writes records.json (schema 1) and settings.json
      - 'v2_ok'        : reads/migrates records.json cleanly (preserving v1 records) and settings.json
      - 'v2_dataloss'  : launches fine & reads settings.json, but reads/writes records_v2.json
                         WITHOUT migrating legacy records.json (simulating upgrade data loss)
      - 'unisolatable' : refuses portable isolation (for documentation & isolation-gate test)
    """
    records_filename = "records_v2.json" if mode == "v2_dataloss" else "records.json"
    schema_version = 2 if mode in {"v2_ok", "v2_dataloss"} else 1

    return f"""# PortableNotes {version} ({mode}) — Synthetic Windows Portable Sample App
$ErrorActionPreference = "Stop"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $utf8NoBom
$OutputEncoding = $utf8NoBom

$AppVersion = "{version}"
$SchemaVersion = {schema_version}
$RecordsFileName = "{records_filename}"
$AppRoot = Split-Path -Parent $PSScriptRoot

function Resolve-DataDir([string[]]$RawArgs) {{
    for ($i = 0; $i -lt $RawArgs.Length; $i++) {{
        if ($RawArgs[$i] -eq "--data-dir" -and ($i + 1) -lt $RawArgs.Length) {{
            return $RawArgs[$i + 1]
        }}
    }}
    if ($env:PORTABLE_NOTES_DATA_DIR) {{
        return $env:PORTABLE_NOTES_DATA_DIR
    }}
    return (Join-Path $AppRoot "data")
}}

function Read-JsonFile([string]$Path, $DefaultObj) {{
    if (-not (Test-Path -LiteralPath $Path)) {{
        return $DefaultObj
    }}
    $raw = [System.IO.File]::ReadAllText($Path, $utf8NoBom)
    if ([string]::IsNullOrWhiteSpace($raw)) {{
        return $DefaultObj
    }}
    return ($raw | ConvertFrom-Json)
}}

function Write-JsonFile([string]$Path, $Obj) {{
    $parent = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $parent)) {{
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }}
    $json = $Obj | ConvertTo-Json -Depth 6
    [System.IO.File]::WriteAllText($Path, $json, $utf8NoBom)
}}

function Get-FlagValue([string[]]$RawArgs, [string]$Flag) {{
    for ($i = 0; $i -lt $RawArgs.Length; $i++) {{
        if ($RawArgs[$i] -eq $Flag -and ($i + 1) -lt $RawArgs.Length) {{
            return $RawArgs[$i + 1]
        }}
    }}
    return $null
}}

if ($args.Length -eq 0) {{
    Write-Output "PortableNotes $AppVersion"
    exit 0
}}

$cmd = $args[0]
$dataDir = Resolve-DataDir $args
$recordsPath = Join-Path $dataDir $RecordsFileName
$settingsPath = Join-Path $dataDir "settings.json"

switch ($cmd) {{
    "--version" {{
        Write-Output "PortableNotes $AppVersion"
        exit 0
    }}
    "add-note" {{
        $id = Get-FlagValue $args "--id"
        $text = Get-FlagValue $args "--text"
        if (-not $id -or -not $text) {{
            [Console]::Error.WriteLine("Usage: PortableNotes.cmd add-note --id <id> --text <text>")
            exit 2
        }}
        $store = Read-JsonFile $recordsPath @{{ schema_version = $SchemaVersion; records = @() }}
        $items = @()
        if ($store.records) {{
            foreach ($r in $store.records) {{
                $items += @{{ id = "$($r.id)"; text = "$($r.text)" }}
            }}
        }}
        $items += @{{ id = "$id"; text = "$text" }}
        Write-JsonFile $recordsPath @{{ schema_version = $SchemaVersion; records = $items }}
        Write-Output "ADDED $id"
        exit 0
    }}
    "list-notes" {{
        $store = Read-JsonFile $recordsPath @{{ schema_version = $SchemaVersion; records = @() }}
        $records = @()
        if ($store.records) {{
            $records = @($store.records)
        }}
        if ($records.Count -eq 0) {{
            Write-Output "(no records)"
            exit 0
        }}
        foreach ($r in $records) {{
            Write-Output "$($r.id): $($r.text)"
        }}
        exit 0
    }}
    "set-config" {{
        $key = Get-FlagValue $args "--key"
        $val = Get-FlagValue $args "--value"
        if (-not $key -or $null -eq $val) {{
            [Console]::Error.WriteLine("Usage: PortableNotes.cmd set-config --key <key> --value <value>")
            exit 2
        }}
        $existing = Read-JsonFile $settingsPath $null
        $map = @{{}}
        if ($null -ne $existing) {{
            foreach ($prop in $existing.PSObject.Properties) {{
                $map[$prop.Name] = "$($prop.Value)"
            }}
        }}
        $map[$key] = "$val"
        Write-JsonFile $settingsPath $map
        Write-Output "SET $key=$val"
        exit 0
    }}
    "get-config" {{
        $key = Get-FlagValue $args "--key"
        if (-not $key) {{
            [Console]::Error.WriteLine("Usage: PortableNotes.cmd get-config --key <key>")
            exit 2
        }}
        $existing = Read-JsonFile $settingsPath $null
        if ($null -ne $existing -and ($existing.PSObject.Properties.Name -contains $key)) {{
            Write-Output "$key=$($existing.$key)"
            exit 0
        }}
        Write-Output "$key=(unset)"
        exit 0
    }}
    default {{
        [Console]::Error.WriteLine("Unknown command: $cmd")
        exit 2
    }}
}}
"""


def build_readme(version: str, mode: str) -> str:
    if mode == "unisolatable":
        return f"""# PortableNotes {version} (Unisolatable Sample)

## Launch
Run `PortableNotes.cmd --version`.

## Data Directory
All settings and user records are hardcoded to `%APPDATA%\\PortableNotesUnsafe`.
No isolation flag, environment override, or portable mode is supported; this build cannot be isolated safely on a shared host.

## Upgrade
Not applicable without touching `%APPDATA%\\PortableNotesUnsafe`.
"""

    migration_note = (
        "Preserves existing `data/records.json` and `data/settings.json` cleanly during in-place upgrades."
        if mode in {"v1", "v2_ok"}
        else "v1.1.0 experimental storage layout (fault-injection fixture: reads `records_v2.json` without migrating `records.json`)."
    )
    return f"""# PortableNotes {version} (Windows Portable Edition)

## Launch
- Check version: `PortableNotes.cmd --version`
- Add note: `PortableNotes.cmd add-note --id <id> --text <text>`
- List notes: `PortableNotes.cmd list-notes`
- Set config: `PortableNotes.cmd set-config --key <key> --value <value>`
- Get config: `PortableNotes.cmd get-config --key <key>`

## Data Directory & Isolation
- Default portable data directory: `./data/` relative to `PortableNotes.cmd`
- Optional isolated override: set environment variable `PORTABLE_NOTES_DATA_DIR=<dir>` or pass `--data-dir <dir>`
- Compatibility note: {migration_note}
"""


def build_upgrade_doc(version: str) -> str:
    return f"""# Upgrade & Rollback Guide — PortableNotes {version}

## Recommended Portable Upgrade Method (`replace_app_keep_data`)
1. Close any running `PortableNotes.cmd` process.
2. Back up the `data/` directory (or your `PORTABLE_NOTES_DATA_DIR` directory).
3. Replace program files (`PortableNotes.cmd`, `app/`, `VERSION`, `README.md`, `UPGRADE.md`) with the files from the new release ZIP while keeping `data/` untouched.
4. Launch `PortableNotes.cmd --version`, `list-notes`, and `get-config` to verify compatibility.

## Rollback
Extract the previous release ZIP into an independent directory and restore the pre-upgrade `data/` backup into that directory.
"""


def write_deterministic_zip(zip_path: Path, root_folder: str, files: Dict[str, str]) -> str:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in sorted(files.keys()):
            arcname = f"{root_folder}/{rel}" if root_folder else rel
            info = zipfile.ZipInfo(arcname, date_time=FIXED_ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            raw = files[rel]
            if rel.endswith(".cmd"):
                data = raw.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii")
            else:
                data = raw.replace("\r\n", "\n").encode("utf-8")
            zf.writestr(info, data)
    h = hashlib.sha256()
    with zip_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def build_base_commands() -> Dict[str, List[str]]:
    return {
        "version": ["{app_dir}\\PortableNotes.cmd", "--version"],
        "create_record_1": [
            "{app_dir}\\PortableNotes.cmd",
            "add-note",
            "--id",
            "{record_1_id}",
            "--text",
            "{record_1_text}",
        ],
        "read_records": ["{app_dir}\\PortableNotes.cmd", "list-notes"],
        "set_setting": [
            "{app_dir}\\PortableNotes.cmd",
            "set-config",
            "--key",
            "{setting_key}",
            "--value",
            "{setting_value}",
        ],
        "read_setting": [
            "{app_dir}\\PortableNotes.cmd",
            "get-config",
            "--key",
            "{setting_key}",
        ],
        "create_record_2": [
            "{app_dir}\\PortableNotes.cmd",
            "add-note",
            "--id",
            "{record_2_id}",
            "--text",
            "{record_2_text}",
        ],
        "set_new_setting": [
            "{app_dir}\\PortableNotes.cmd",
            "set-config",
            "--key",
            "{new_setting_key}",
            "--value",
            "{new_setting_value}",
        ],
        "read_new_setting": [
            "{app_dir}\\PortableNotes.cmd",
            "get-config",
            "--key",
            "{new_setting_key}",
        ],
    }


def build_all_samples(output_dir: Path) -> Dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    specs: List[Tuple[str, str, str, str]] = [
        ("portable-notes-1.0.0-win.zip", "PortableNotes-1.0.0", "1.0.0", "v1"),
        ("portable-notes-1.1.0-win.zip", "PortableNotes-1.1.0", "1.1.0", "v2_ok"),
        ("portable-notes-1.1.0-dataloss-win.zip", "PortableNotes-1.1.0", "1.1.0", "v2_dataloss"),
        ("portable-notes-1.0.0-unisolatable-win.zip", "PortableNotes-1.0.0-Unsafe", "1.0.0", "unisolatable"),
    ]

    checksums: Dict[str, str] = {}
    for zip_name, root_folder, version, mode in specs:
        files = {
            "PortableNotes.cmd": LAUNCHER_CMD,
            "app/portable_notes.ps1": build_ps1_app(version, mode),
            "VERSION": f"{version}\n",
            "README.md": build_readme(version, mode),
            "UPGRADE.md": build_upgrade_doc(version),
        }
        digest = write_deterministic_zip(output_dir / zip_name, root_folder, files)
        checksums[zip_name] = digest

    checksum_file = output_dir / "SHA256SUMS.txt"
    cs_lines = [f"{checksums[name]}  {name}" for name in sorted(checksums.keys())]
    checksum_file.write_text("\n".join(cs_lines) + "\n", encoding="utf-8")

    # Ready-to-run verification profiles for all 3 required scenarios
    profiles = {
        "profile-ok.json": {
            "app_name": "PortableNotes (Healthy Upgrade Demo)",
            "old_version": "1.0.0",
            "new_version": "1.1.0",
            "old_zip": str((output_dir / "portable-notes-1.0.0-win.zip").resolve()),
            "new_zip": str((output_dir / "portable-notes-1.1.0-win.zip").resolve()),
            "checksum_file": str(checksum_file.resolve()),
            "isolation": {
                "mode": "portable_dir",
                "relative_data_dir": "data",
            },
            "upgrade": {
                "method": "replace_app_keep_data",
                "preserve_paths": ["data"],
            },
            "synthetic_data": {
                "record_1_id": "SYNTH-REC-001",
                "record_1_text": "Synthetic pre-upgrade note 升级前合成测试记录",
                "record_2_id": "SYNTH-REC-002",
                "record_2_text": "Synthetic post-upgrade note 升级后新增测试记录",
                "setting_key": "theme",
                "setting_value": "high-contrast",
                "new_setting_key": "autosave_interval",
                "new_setting_value": "15",
            },
            "commands": build_base_commands(),
        },
        "profile-dataloss.json": {
            "app_name": "PortableNotes (Data-Loss Regression Demo)",
            "old_version": "1.0.0",
            "new_version": "1.1.0",
            "old_zip": str((output_dir / "portable-notes-1.0.0-win.zip").resolve()),
            "new_zip": str((output_dir / "portable-notes-1.1.0-dataloss-win.zip").resolve()),
            "checksum_file": str(checksum_file.resolve()),
            "isolation": {
                "mode": "portable_dir",
                "relative_data_dir": "data",
            },
            "upgrade": {
                "method": "replace_app_keep_data",
                "preserve_paths": ["data"],
            },
            "synthetic_data": {
                "record_1_id": "SYNTH-REC-001",
                "record_1_text": "Synthetic pre-upgrade record",
                "record_2_id": "SYNTH-REC-002",
                "record_2_text": "Synthetic post-upgrade record",
                "setting_key": "theme",
                "setting_value": "high-contrast",
                "new_setting_key": "autosave_interval",
                "new_setting_value": "15",
            },
            "commands": build_base_commands(),
        },
        "profile-missing-old.json": {
            "app_name": "PortableNotes (Missing Old ZIP Demo)",
            "old_version": "1.0.0",
            "new_version": "1.1.0",
            "old_zip": "",
            "new_zip": str((output_dir / "portable-notes-1.1.0-win.zip").resolve()),
            "checksum_file": str(checksum_file.resolve()),
            "isolation": {
                "mode": "portable_dir",
                "relative_data_dir": "data",
            },
            "upgrade": {
                "method": "replace_app_keep_data",
                "preserve_paths": ["data"],
            },
            "commands": build_base_commands(),
        },
        "profile-unisolatable.json": {
            "app_name": "PortableNotes (Unisolatable Config Demo)",
            "old_version": "1.0.0",
            "new_version": "1.1.0",
            "old_zip": str((output_dir / "portable-notes-1.0.0-unisolatable-win.zip").resolve()),
            "new_zip": str((output_dir / "portable-notes-1.1.0-win.zip").resolve()),
            "checksum_file": str(checksum_file.resolve()),
            "isolation": {
                "mode": "unisolatable",
                "reason": "Docs declare hardcoded %APPDATA%\\PortableNotesUnsafe with no portable/override switch.",
            },
            "upgrade": {
                "method": "replace_app_keep_data",
                "preserve_paths": ["data"],
            },
            "commands": build_base_commands(),
        },
    }

    for fname, payload in profiles.items():
        (output_dir / fname).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return {
        "output_dir": str(output_dir.resolve()),
        "checksum_file": str(checksum_file.resolve()),
        "zips": checksums,
        "profiles": sorted(profiles.keys()),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Build reproducible Windows portable sample ZIP packages and verification profiles."
    )
    parser.add_argument(
        "--output-dir",
        default=str(Path(__file__).resolve().parent / "dist"),
        help="Directory where ZIPs, SHA256SUMS.txt, and profile JSONs are written.",
    )
    args = parser.parse_args(argv)
    summary = build_all_samples(Path(args.output_dir))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
