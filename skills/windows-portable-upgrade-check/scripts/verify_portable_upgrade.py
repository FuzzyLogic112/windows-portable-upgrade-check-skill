#!/usr/bin/env python3
"""Windows Portable Upgrade & Rollback Verification Engine.

Deterministic verification harness for the `windows-portable-upgrade-check`
Agent Skill. Validates upgrading a Windows portable ZIP application from an
old release to a new release, checks data & setting retention, and verifies
independent-directory rollback from a pre-upgrade backup using synthetic data.

Zero third-party dependencies (Python 3.9+ stdlib only).
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Optional, Sequence, Tuple


TRUSTED_GITHUB_WEB_HOSTS = {"github.com"}
TRUSTED_GITHUB_ASSET_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
}
GITHUB_RELEASE_PATH_RE = re.compile(
    r"^/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/releases/download/[^/]+/[^/]+$"
)
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")

UNISOLATABLE_DOC_PATTERNS = [
    re.compile(r"cannot\s+be\s+isolated", re.IGNORECASE),
    re.compile(r"no\s+isolation\s+(flag|mode|override|support)", re.IGNORECASE),
    re.compile(r"no\s+longer\s+supports?\s+(portable|isolation|--data-dir)", re.IGNORECASE),
    re.compile(r"(removed|dropped|disabled)\s+(portable|isolation)\s*(mode|support|directory|override|flag)?", re.IGNORECASE),
    re.compile(r"portable\s+(mode|directory|isolation)\s+(is\s+)?(not\s+supported|unsupported|removed|disabled)", re.IGNORECASE),
    re.compile(r"hardcoded\s+to\s+%?(APPDATA|LOCALAPPDATA|PROGRAMDATA)%?", re.IGNORECASE),
    re.compile(r"always\s+(writes?|stores?|saves?)\s+(to\s+)?%?(APPDATA|LOCALAPPDATA|PROGRAMDATA|HKCU|registry)%?", re.IGNORECASE),
    re.compile(r"无法隔离|不支持隔离|取消(?:了)?(?:便携|隔离)|移除(?:了)?(?:便携|隔离)|不再支持(?:便携|隔离)|不支持便携(?:模式|目录)|固定写入\s*%?(APPDATA|LOCALAPPDATA|PROGRAMDATA)%?", re.IGNORECASE),
]

@dataclasses.dataclass
class StepRecord:
    step_id: str
    phase: str
    title: str
    expected: str
    actual: str
    status: str  # PASS | FAIL | UNVERIFIED | SKIPPED
    reason_code: str = ""
    evidence: Dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class PackageProvenance:
    role: str  # old | new
    source: str
    source_type: str  # local | github_release | missing | untrusted
    resolved_path: Optional[str] = None
    expected_sha256: Optional[str] = None
    actual_sha256: Optional[str] = None
    checksum_status: str = "UNVERIFIED"  # VERIFIED | MISMATCH | NOT_PROVIDED | UNVERIFIED
    notes: str = ""


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_now_iso() -> str:
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def is_url(value: str) -> bool:
    parsed = urllib.parse.urlparse(value)
    return parsed.scheme.lower() in {"http", "https", "file", "ftp"}


def validate_trusted_github_release_url(url: str) -> Tuple[bool, str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "https":
        return False, f"URL scheme must be https (got '{parsed.scheme}')."
    host = (parsed.hostname or "").lower()
    if host not in TRUSTED_GITHUB_WEB_HOSTS:
        return False, f"Untrusted host '{host}'. Only https://github.com/<owner>/<repo>/releases/download/... is allowed."
    if parsed.username or parsed.password:
        return False, "Credentials embedded in URL are not allowed."
    if not GITHUB_RELEASE_PATH_RE.match(parsed.path):
        return False, (
            f"Path '{parsed.path}' is not a GitHub Release asset download URL "
            "(/<owner>/<repo>/releases/download/<tag>/<asset>)."
        )
    return True, "Trusted GitHub Release download URL."


class _TrustedGitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(newurl)
        host = (parsed.hostname or "").lower()
        if parsed.scheme.lower() != "https" or host not in TRUSTED_GITHUB_ASSET_HOSTS:
            raise urllib.error.URLError(
                f"Blocked redirect to untrusted location: {parsed.scheme}://{host}"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_trusted_github_asset(url: str, dest_dir: Path) -> Path:
    ok, reason = validate_trusted_github_release_url(url)
    if not ok:
        raise ValueError(reason)
    dest_dir.mkdir(parents=True, exist_ok=True)
    filename = Path(urllib.parse.unquote(urllib.parse.urlparse(url).path)).name
    if not filename or filename in {".", ".."}:
        raise ValueError(f"Invalid asset filename in URL: {url}")
    target = dest_dir / filename
    opener = urllib.request.build_opener(_TrustedGitHubRedirectHandler())
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "windows-portable-upgrade-check-skill/0.1.1"},
    )
    with opener.open(req, timeout=60) as resp, target.open("wb") as out:
        shutil.copyfileobj(resp, out)
    return target


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def parse_checksum_text(text: str) -> Dict[str, str]:
    """Parse SHA256SUMS / sha256sum / Get-FileHash text into {basename_lower: sha256}."""
    mapping: Dict[str, str] = {}
    single_hashes: List[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Standard format: <64-hex>  <filename> or <64-hex> *<filename>
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if m:
            digest = m.group(1).lower()
            fname = m.group(2).strip().strip('"').strip("'")
            base = Path(fname.replace("\\", "/")).name.lower()
            mapping[base] = digest
            continue
        # PowerShell format: SHA256 <64-hex> <path>
        m_ps = re.match(r"^SHA256\s+([0-9a-fA-F]{64})\s+(.+)$", line, re.IGNORECASE)
        if m_ps:
            digest = m_ps.group(1).lower()
            fname = m_ps.group(2).strip()
            base = Path(fname.replace("\\", "/")).name.lower()
            mapping[base] = digest
            continue
        # Single raw digest line
        if SHA256_HEX_RE.match(line):
            single_hashes.append(line.lower())
    if not mapping and len(single_hashes) == 1:
        mapping["*"] = single_hashes[0]
    return mapping


def load_checksums(checksum_source: Optional[str], download_dir: Path) -> Tuple[Dict[str, str], Optional[str]]:
    if not checksum_source:
        return {}, None
    if is_url(checksum_source):
        ok, reason = validate_trusted_github_release_url(checksum_source)
        if not ok:
            raise ValueError(f"Untrusted checksum URL: {reason}")
        local_file = download_trusted_github_asset(checksum_source, download_dir)
        text = local_file.read_text(encoding="utf-8", errors="replace")
        return parse_checksum_text(text), str(local_file)
    path = Path(checksum_source)
    if not path.is_file():
        raise FileNotFoundError(f"Checksum file not found: {path}")
    text = path.read_text(encoding="utf-8", errors="replace")
    return parse_checksum_text(text), str(path.resolve())


def safe_extract_zip(zip_path: Path, dest_dir: Path, strip_single_root: bool = True) -> List[str]:
    """Safely extract ZIP preventing Zip Slip / path traversal."""
    reject_link(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    extracted: List[str] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if not infos:
            return extracted

        # Validate all members before extracting anything.
        top_segments = set()
        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            if not raw_name or raw_name.startswith("/") or re.match(r"^[A-Za-z]:", raw_name):
                raise ValueError(f"Unsafe absolute path in ZIP: {info.filename!r}")
            parts = [p for p in raw_name.split("/") if p not in {"", "."}]
            if any(p == ".." for p in parts):
                raise ValueError(f"Unsafe path traversal (Zip Slip) in ZIP: {info.filename!r}")
            if parts:
                normalize_relative_path(raw_name)
                top_segments.add(parts[0])

        strip_prefix = ""
        if strip_single_root and len(top_segments) == 1:
            sole_root = next(iter(top_segments))
            # Strip only if it actually behaves as a wrapper folder (contains nested items)
            has_nested = any(
                len([p for p in i.filename.replace("\\", "/").split("/") if p not in {"", "."}]) > 1
                for i in infos
            )
            if has_nested:
                strip_prefix = sole_root + "/"

        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            if strip_prefix:
                if raw_name == strip_prefix or raw_name.rstrip("/") == strip_prefix.rstrip("/"):
                    continue
                if raw_name.startswith(strip_prefix):
                    rel_name = raw_name[len(strip_prefix):]
                else:
                    rel_name = raw_name
            else:
                rel_name = raw_name

            rel_name = rel_name.lstrip("/")
            if not rel_name:
                continue

            target_path = app_child(dest_dir, rel_name)

            if info.is_dir() or raw_name.endswith("/"):
                target_path.mkdir(parents=True, exist_ok=True)
            else:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, target_path.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                extracted.append(rel_name)
    return sorted(extracted)


def is_path_within(candidate: Path, parent: Path) -> bool:
    try:
        candidate.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _is_windows_reserved_name(part: str) -> bool:
    if hasattr(os.path, "isreserved") and os.name == "nt":
        return os.path.isreserved(part)
    stem = part.split(".", 1)[0].upper()
    return stem in {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }


def normalize_relative_path(value: str) -> str:
    """Return a portable path relative to app root; reject path escapes and ambiguous names."""
    if not isinstance(value, str) or not value:
        raise ValueError("Expected a non-empty relative app path.")
    value = value.replace("\\", "/")
    parts = value.split("/")
    if (PureWindowsPath(value).anchor or any(
        part == ".." or ":" in part or "\x00" in part
        for part in parts
    )):
        raise ValueError(f"Expected a relative app path with no traversal: {value!r}")
    parts = [part for part in parts if part not in {"", "."}]
    if not parts or any(part.endswith((".", " ")) or _is_windows_reserved_name(part) for part in parts):
        raise ValueError(f"Ambiguous or empty app path: {value!r}")
    return "/".join(parts)


def reject_link(path: Path) -> None:
    """Reject links and Windows reparse points before touching test paths."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Linked/reparse path is unsupported in test workspace: {path}")


def app_child(root: Path, relative: str) -> Path:
    rel = normalize_relative_path(relative)
    reject_link(root)
    path = root
    for part in rel.split("/"):
        path = path / part
        reject_link(path)
    if path.resolve() == root.resolve() or not is_path_within(path, root):
        raise ValueError(f"Path is not strictly within app root: {relative!r}")
    return path


def reject_linked_tree(root: Path) -> None:
    reject_link(root)
    if root.is_dir():
        for child in root.iterdir():
            reject_linked_tree(child)


def path_key(rel: str) -> Tuple[str, ...]:
    parts = tuple(normalize_relative_path(rel).split("/"))
    return tuple(part.casefold() for part in parts) if os.name == "nt" else parts


def version_matches(stdout: str, expected: str) -> bool:
    """Match exact version output, or one unambiguous dotted version from app-labelled output."""
    if not expected:
        return False
    if stdout.strip() == expected:
        return True
    if len(stdout.strip().splitlines()) != 1:
        return False
    versions = re.findall(r"(?<![\w.+-])v?\d+(?:\.\d+)+(?:[+-][\w.+-]+)?(?![\w.+-])", stdout)
    return len(versions) == 1 and versions[0].removeprefix("v") == expected.removeprefix("v")


def parse_records(stdout: str) -> Optional[List[Tuple[str, str]]]:
    """Parse documented 'id: text' lines or JSON record arrays/maps, never substring matches."""
    value = stdout.strip()
    if value in {"", "(no records)"}:
        return []
    try:
        parsed = json.loads(value)
    except ValueError:
        records = []
        for line in value.splitlines():
            key, sep, text = line.partition(": ")
            if not sep or not key:
                return None
            records.append((key, text))
        return records
    if isinstance(parsed, dict) and isinstance(parsed.get("records"), list):
        parsed = parsed["records"]
    if isinstance(parsed, dict):
        if all(isinstance(k, str) and isinstance(v, str) for k, v in parsed.items()):
            return list(parsed.items())
        return None
    if isinstance(parsed, list) and all(
        isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("text"), str)
        for r in parsed
    ):
        return [(r["id"], r["text"]) for r in parsed]
    return None


def record_matches(stdout: str, record_id: str, text: str) -> bool:
    records = parse_records(stdout)
    return records is not None and [v for k, v in records if k == record_id] == [text]


def record_absent(stdout: str, record_id: str) -> bool:
    records = parse_records(stdout)
    return records is not None and not any(k == record_id for k, _ in records)


def setting_matches(stdout: str, key: str, value: str) -> bool:
    return stdout.strip() in {value, f"{key}={value}"}


def snapshot_directory(root: Path) -> Dict[str, Dict[str, Any]]:
    """Return relative-path -> {size, sha256} manifest for all files under root."""
    manifest: Dict[str, Dict[str, Any]] = {}
    reject_linked_tree(root)
    if not root.exists():
        return manifest
    for item in sorted(root.rglob("*")):
        if item.is_file():
            rel = item.relative_to(root).as_posix()
            manifest[rel] = {
                "size": item.stat().st_size,
                "sha256": sha256_file(item),
            }
    return manifest


def diff_snapshots(before: Dict[str, Dict[str, Any]], after: Dict[str, Dict[str, Any]]) -> Dict[str, List[str]]:
    before_keys = set(before.keys())
    after_keys = set(after.keys())
    added = sorted(after_keys - before_keys)
    removed = sorted(before_keys - after_keys)
    changed = sorted(
        k for k in (before_keys & after_keys) if before[k]["sha256"] != after[k]["sha256"]
    )
    unchanged = sorted(
        k for k in (before_keys & after_keys) if before[k]["sha256"] == after[k]["sha256"]
    )
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged": unchanged,
    }


def decode_windows_output(raw: bytes) -> str:
    if not raw:
        return ""
    for enc in ("utf-8", "utf-8-sig", "gb18030", "cp936", "mbcs"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def inspect_docs_in_dir(app_dir: Path, extra_doc_paths: Sequence[str] = ()) -> Dict[str, Any]:
    """Scan README/UPGRADE/docs files for launch, data dir, upgrade, and isolation clues."""
    doc_files: List[Path] = []
    seen = set()

    for extra in extra_doc_paths:
        p = Path(extra)
        if p.is_file() and str(p.resolve()) not in seen:
            doc_files.append(p)
            seen.add(str(p.resolve()))

    if app_dir.is_dir():
        for pattern in ("README*", "UPGRADE*", "CHANGELOG*", "INSTALL*", "*.txt", "docs/*.md"):
            for p in sorted(app_dir.glob(pattern)):
                if p.is_file() and p.stat().st_size <= 512_000:
                    key = str(p.resolve())
                    if key not in seen:
                        doc_files.append(p)
                        seen.add(key)

    excerpts: Dict[str, str] = {}
    full_texts: Dict[str, str] = {}
    unisolatable_hits: List[str] = []
    hints: Dict[str, List[str]] = {
        "launch_mentions": [],
        "data_dir_mentions": [],
        "upgrade_mentions": [],
        "isolation_mentions": [],
    }

    for doc in doc_files:
        text = doc.read_text(encoding="utf-8", errors="replace")
        rel = doc.name
        if app_dir.is_dir() and is_path_within(doc, app_dir):
            rel = doc.relative_to(app_dir).as_posix()
        excerpts[rel] = text[:1200]
        full_texts[rel] = text
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            low = stripped.lower()
            if any(k in low for k in (".exe", ".cmd", ".bat", "launch", "启动", "运行")):
                if len(hints["launch_mentions"]) < 8:
                    hints["launch_mentions"].append(f"{rel}: {stripped}")
            if any(k in low for k in ("data", "config", "settings", "appdata", "数据目录", "配置")):
                if len(hints["data_dir_mentions"]) < 8:
                    hints["data_dir_mentions"].append(f"{rel}: {stripped}")
            if any(k in low for k in ("upgrade", "update", "backup", "rollback", "升级", "覆盖", "备份", "回滚")):
                if len(hints["upgrade_mentions"]) < 8:
                    hints["upgrade_mentions"].append(f"{rel}: {stripped}")
            if any(k in low for k in ("isolat", "portable", "env", "--data-dir", "隔离", "便携")):
                if len(hints["isolation_mentions"]) < 8:
                    hints["isolation_mentions"].append(f"{rel}: {stripped}")
            for pat in UNISOLATABLE_DOC_PATTERNS:
                if pat.search(stripped):
                    unisolatable_hits.append(f"{rel}: {stripped}")

    return {
        "files_inspected": list(excerpts.keys()),
        "unisolatable_hits": sorted(set(unisolatable_hits)),
        "hints": hints,
        "_combined_lower": "\n".join(full_texts.values()).lower(),
    }


def _public_doc_summary(doc_info: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in doc_info.items() if not k.startswith("_")}


def verify_new_package_isolation(
    staged_new_dir: Path,
    new_doc_info: Dict[str, Any],
    isolation_mode: str,
    isolation_cfg: Dict[str, Any],
    commands: Dict[str, Any],
) -> Tuple[bool, str]:
    """Verify the new release package's own docs and layout still support the configured isolation mode."""
    if new_doc_info.get("unisolatable_hits"):
        return (
            False,
            "New package documentation explicitly declares isolation unsupported: "
            + "; ".join(new_doc_info["unisolatable_hits"]),
        )
    if not new_doc_info.get("files_inspected"):
        return (
            False,
            "New package contains no documentation files to confirm data isolation before launch.",
        )
    combined_low = str(new_doc_info.get("_combined_lower", ""))
    iso_mentions = new_doc_info.get("hints", {}).get("isolation_mentions", [])

    if isolation_mode == "portable_dir":
        rel_data = normalize_relative_path(str(isolation_cfg.get("relative_data_dir", "data")))
        candidate = app_child(staged_new_dir, rel_data)
        if candidate.exists() and not candidate.is_dir():
            return (
                False,
                f"New package replaces configured relative_data_dir '{rel_data}' with a non-directory file.",
            )
        if not iso_mentions:
            return (
                False,
                f"New package documentation does not confirm portable directory isolation (mode='portable_dir', relative_data_dir='{rel_data}').",
            )
        return True, f"New package docs confirm portable directory isolation (relative_data_dir='{rel_data}')."

    if isolation_mode == "env_var":
        env_var_name = str(isolation_cfg.get("env_var", "")).strip()
        if not env_var_name:
            return False, "Missing isolation.env_var in current isolation configuration."
        if env_var_name.lower() not in combined_low:
            return (
                False,
                f"New package documentation does not confirm support for configured isolation env_var '{env_var_name}'.",
            )
        return True, f"New package docs confirm env_var isolation via '{env_var_name}'."

    if isolation_mode == "cli_flag":
        data_cmds = [
            k for k in (
                "create_record_1", "read_records", "set_setting", "read_setting",
                "create_record_2", "set_new_setting", "read_new_setting",
            )
            if k in commands
        ]
        if not data_cmds or any(
            not any("{data_dir}" in str(tok) for tok in commands[k])
            for k in data_cmds
        ):
            return (
                False,
                "Current cli_flag isolation configuration does not pass '{data_dir}' to all data/config commands.",
            )
        cli_flags_found: List[str] = []
        explicit_flag = str(isolation_cfg.get("cli_flag") or isolation_cfg.get("flag") or "").strip()
        if explicit_flag:
            cli_flags_found.append(explicit_flag)
        for k in data_cmds:
            argv = list(commands[k])
            for idx, tok in enumerate(argv):
                if "{data_dir}" in str(tok):
                    if "=" in str(tok) and str(tok).startswith("-"):
                        cli_flags_found.append(str(tok).split("=", 1)[0])
                    elif idx > 0 and str(argv[idx - 1]).startswith("-"):
                        cli_flags_found.append(str(argv[idx - 1]))
        if cli_flags_found:
            if not any(flag.lower() in combined_low for flag in set(cli_flags_found)):
                return (
                    False,
                    f"New package documentation does not confirm support for CLI isolation flag(s) {sorted(set(cli_flags_found))}.",
                )
        elif not iso_mentions:
            return (
                False,
                "New package documentation does not confirm CLI data-directory isolation.",
            )
        return True, "New package docs and command templates confirm cli_flag isolation."

    return False, f"Cannot confirm isolation for mode '{isolation_mode}'."


def validate_profile_parameters(profile: Any) -> List[Dict[str, str]]:
    """Validate profile JSON fields and return descriptive errors with field names and expected formats."""
    errors: List[Dict[str, str]] = []

    def add_err(field: str, val: Any, expected_fmt: str) -> None:
        errors.append(
            {
                "field": field,
                "invalid_value": repr(val),
                "expected_format": expected_fmt,
                "message": f"Invalid profile parameter '{field}' (got {val!r}); expected {expected_fmt}.",
            }
        )

    if not isinstance(profile, dict):
        add_err("profile", type(profile).__name__, "JSON object ({...})")
        return errors

    if "app_name" in profile and (not isinstance(profile["app_name"], str) or not profile["app_name"].strip()):
        add_err("app_name", profile["app_name"], "non-empty string")

    for ver_key in ("old_version", "new_version"):
        if ver_key not in profile or not isinstance(profile[ver_key], str) or not profile[ver_key].strip():
            add_err(ver_key, profile.get(ver_key), "non-empty version string (e.g. '1.0.0')")

    for str_opt in ("old_zip", "new_zip", "checksum_file"):
        if str_opt in profile and profile[str_opt] is not None and not isinstance(profile[str_opt], str):
            add_err(str_opt, profile[str_opt], "string file path or trusted HTTPS GitHub Release URL")

    for sha_key in ("old_sha256", "new_sha256"):
        if sha_key in profile and profile[sha_key] not in (None, ""):
            val = profile[sha_key]
            if not isinstance(val, str) or not SHA256_HEX_RE.match(val.strip()):
                add_err(sha_key, val, "64-character hexadecimal SHA-256 string")

    if "strip_single_root" in profile and not isinstance(profile["strip_single_root"], bool):
        add_err("strip_single_root", profile["strip_single_root"], "boolean (true or false)")

    if "timeout_seconds" in profile:
        ts = profile["timeout_seconds"]
        if isinstance(ts, bool) or not isinstance(ts, int) or ts <= 0:
            add_err("timeout_seconds", ts, "positive integer in seconds (e.g. 30)")

    if "doc_paths" in profile:
        dp = profile["doc_paths"]
        if not isinstance(dp, list) or any(not isinstance(x, str) or not x.strip() for x in dp):
            add_err("doc_paths", dp, "array of non-empty file path strings")

    if "isolation" not in profile or not isinstance(profile["isolation"], dict):
        add_err(
            "isolation",
            profile.get("isolation"),
            "JSON object (e.g. {\"mode\": \"portable_dir\", \"relative_data_dir\": \"data\"})",
        )
    else:
        iso = profile["isolation"]
        if "mode" in iso and (not isinstance(iso["mode"], str) or not iso["mode"].strip()):
            add_err("isolation.mode", iso["mode"], "non-empty string ('portable_dir', 'env_var', 'cli_flag', or 'unisolatable')")
        if "relative_data_dir" in iso and not isinstance(iso["relative_data_dir"], str):
            add_err("isolation.relative_data_dir", iso["relative_data_dir"], "relative directory path string (e.g. 'data')")
        if "env_var" in iso and not isinstance(iso["env_var"], str):
            add_err("isolation.env_var", iso["env_var"], "environment variable name string (e.g. 'PORTABLE_NOTES_DATA_DIR')")

    if "upgrade" in profile:
        upg = profile["upgrade"]
        if not isinstance(upg, dict):
            add_err("upgrade", upg, "JSON object with 'method' and optional 'preserve_paths'")
        else:
            valid_methods = {"replace_app_keep_data", "overlay_extract", "side_by_side_copy_data"}
            if "method" in upg and (not isinstance(upg["method"], str) or upg["method"] not in valid_methods):
                add_err(
                    "upgrade.method",
                    upg["method"],
                    "one of: 'replace_app_keep_data', 'overlay_extract', 'side_by_side_copy_data'",
                )
            if "preserve_paths" in upg:
                pp = upg["preserve_paths"]
                if not isinstance(pp, list) or any(not isinstance(x, str) for x in pp):
                    add_err("upgrade.preserve_paths", pp, "array of relative path strings (e.g. ['data'])")

    if "synthetic_data" in profile:
        sd = profile["synthetic_data"]
        if not isinstance(sd, dict):
            add_err("synthetic_data", sd, "JSON object of synthetic test strings")
        else:
            for sk, sv in sd.items():
                if not isinstance(sv, str) or not sv.strip():
                    add_err(f"synthetic_data.{sk}", sv, "non-empty string")

    cmds = profile.get("commands")
    if not isinstance(cmds, dict) or not cmds:
        add_err("commands", cmds, "non-empty JSON object mapping command names to string argument arrays")
    else:
        required_cmds = ("version", "create_record_1", "read_records", "set_setting", "read_setting", "create_record_2")
        for req_k in required_cmds:
            if req_k not in cmds:
                add_err(f"commands.{req_k}", None, "non-empty array of command argument strings")
        for ck, cv in cmds.items():
            if not isinstance(cv, list) or not cv or any(not isinstance(tok, str) or not tok for tok in cv):
                add_err(
                    f"commands.{ck}",
                    cv,
                    "non-empty array of non-empty strings (e.g. ['{app_dir}\\\\App.exe', '--version'])",
                )

    return errors


def get_powershell_version() -> str:
    if sys.platform != "win32":
        return "N/A (non-Windows)"
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()"],
            capture_output=True,
            timeout=10,
        )
        if proc.returncode == 0:
            return decode_windows_output(proc.stdout).strip()
    except Exception:
        pass
    return "Unavailable"


def check_host_safety_outside_workdir(target_path: Path, work_dir: Path) -> Tuple[bool, str]:
    try:
        rel = target_path.relative_to(work_dir).as_posix()
        app_child(work_dir, rel)
        return True, "Declared data path is within the temporary workspace (not an OS sandbox)."
    except (OSError, ValueError) as exc:
        return False, f"Invalid workspace data path: {exc}"


def format_command_template(
    template: Sequence[str],
    variables: Dict[str, str],
) -> List[str]:
    result: List[str] = []
    for token in template:
        replaced = token
        for k, v in variables.items():
            replaced = replaced.replace("{" + k + "}", v)
        result.append(replaced)
    return result


def run_app_command(
    argv: List[str],
    cwd: Path,
    extra_env: Dict[str, str],
    timeout_seconds: int = 30,
) -> Dict[str, Any]:
    """Run a target portable app command safely on Windows (including Chinese + spaces paths)."""
    if not argv:
        return {
            "launch_error": "Empty command argv",
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "argv": argv,
        }

    exe_path = Path(argv[0])
    if not exe_path.is_absolute():
        candidate = cwd / exe_path
        if candidate.exists():
            exe_path = candidate
    if not exe_path.exists() and shutil.which(argv[0]) is None:
        return {
            "launch_error": f"Executable not found: {argv[0]}",
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "argv": argv,
        }

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra_env)

    resolved_argv = [str(exe_path)] + list(argv[1:])

    # On Windows, launching .cmd / .bat directly via CreateProcess works with spaces
    # AND Unicode paths without cmd /c outer-quote mangling when shell=False is used
    # and the executable path is resolved. Wait: if executable is .ps1, invoke via powershell.exe.
    suffix = exe_path.suffix.lower()
    if suffix == ".ps1":
        exec_cmd = [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(exe_path),
            *argv[1:],
        ]
    else:
        exec_cmd = resolved_argv

    try:
        proc = subprocess.run(
            exec_cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            timeout=timeout_seconds,
            shell=False,
        )
        return {
            "launch_error": "",
            "returncode": proc.returncode,
            "stdout": decode_windows_output(proc.stdout).strip(),
            "stderr": decode_windows_output(proc.stderr).strip(),
            "argv": exec_cmd,
        }
    except FileNotFoundError as exc:
        return {
            "launch_error": f"FileNotFoundError: {exc}",
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "argv": exec_cmd,
        }
    except PermissionError as exc:
        return {
            "launch_error": f"PermissionError: {exc}",
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "argv": exec_cmd,
        }
    except OSError as exc:
        return {
            "launch_error": f"OSError: {exc}",
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "argv": exec_cmd,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "launch_error": f"TimeoutExpired after {timeout_seconds}s",
            "returncode": -1,
            "stdout": decode_windows_output(exc.stdout or b"").strip(),
            "stderr": decode_windows_output(exc.stderr or b"").strip(),
            "argv": exec_cmd,
        }


def apply_documented_upgrade(
    new_zip: Path,
    active_app_dir: Path,
    work_dir: Path,
    method: str,
    preserve_rel_paths: Sequence[str],
    strip_single_root: bool = True,
    pre_staged: Optional[Tuple[Path, List[str]]] = None,
) -> Dict[str, Any]:
    """Upgrade portable app according to documented method while preserving isolated data."""
    preserve = {}
    for rel in preserve_rel_paths:
        normalized = normalize_relative_path(rel)
        preserve[path_key(normalized)] = normalized
    # A parent's entire subtree is already covered; avoid copying it twice.
    preserve = {key: rel for key, rel in preserve.items()
                if not any(key[:i] in preserve for i in range(1, len(key)))}
    if active_app_dir.resolve() == work_dir.resolve() or not is_path_within(active_app_dir, work_dir):
        raise ValueError("Active app must be strictly within work directory.")
    reject_linked_tree(active_app_dir)
    for rel in preserve.values():
        app_child(active_app_dir, rel)
    if pre_staged is not None:
        staging_dir, extracted_new = pre_staged
    else:
        staging_dir = app_child(work_dir, "_upgrade_staging")
        if staging_dir.exists():
            raise ValueError("Upgrade staging directory must be new.")
        extracted_new = safe_extract_zip(new_zip, staging_dir, strip_single_root=strip_single_root)

    def protected(key: Tuple[str, ...]) -> bool:
        return any(key[:len(parent)] == parent for parent in preserve)

    def ancestor(key: Tuple[str, ...]) -> bool:
        return any(parent[:len(key)] == key for parent in preserve)

    def prune(directory: Path) -> None:
        for child in directory.iterdir():
            rel = child.relative_to(active_app_dir).as_posix()
            key = path_key(rel)
            app_child(active_app_dir, rel)
            if protected(key):
                continue
            if child.is_dir():
                if ancestor(key):
                    prune(child)
                else:
                    shutil.rmtree(child)
            else:
                child.unlink()

    if method in {"replace_app_keep_data", "overlay_extract"}:
        # A new file replacing a parent directory would make preserving descendants impossible.
        for rel in extracted_new:
            key = path_key(rel)
            if not protected(key) and ancestor(key):
                raise ValueError(f"New file conflicts with a preserved subtree: {rel}")
        if method == "replace_app_keep_data":
            prune(active_app_dir)
        copied: List[str] = []
        skipped_preserved: List[str] = []
        for rel in extracted_new:
            src = app_child(staging_dir, rel)
            dst = app_child(active_app_dir, rel)
            if protected(path_key(rel)) and dst.exists():
                skipped_preserved.append(rel)
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(rel)
        shutil.rmtree(staging_dir)
        return {
            "method": method,
            "target_app_dir": str(active_app_dir),
            "copied_files": copied,
            "skipped_preserved": skipped_preserved,
        }

    if method == "side_by_side_copy_data":
        new_app_dir = app_child(work_dir, "active-app-new")
        if new_app_dir.exists():
            raise ValueError("Side-by-side target directory must be new.")
        shutil.move(str(staging_dir), str(new_app_dir))
        copied_data: List[str] = []
        for rel in preserve.values():
            old_data = app_child(active_app_dir, rel)
            new_data = app_child(new_app_dir, rel)
            if old_data.exists():
                if new_data.exists():
                    if new_data.is_dir():
                        shutil.rmtree(new_data)
                    else:
                        new_data.unlink()
                if old_data.is_dir():
                    shutil.copytree(old_data, new_data)
                else:
                    new_data.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(old_data, new_data)
                copied_data.append(rel)
        return {
            "method": method,
            "target_app_dir": str(new_app_dir),
            "copied_files": extracted_new,
            "copied_preserved_data": copied_data,
        }

    raise ValueError(f"Unsupported upgrade method: {method}")


def sanitize_text_paths(text: str, work_dir: Optional[Path] = None) -> str:
    """Replace host-specific user profile & temp prefixes with portable placeholders."""
    out = text
    replacements: List[Tuple[str, str]] = []
    temp_root = Path(tempfile.gettempdir()).resolve()
    replacements.append((str(temp_root), "%TEMP%"))
    replacements.append((str(temp_root).replace("\\", "/"), "%TEMP%"))

    for env_key, placeholder in (
        ("TEMP", "%TEMP%"),
        ("TMP", "%TEMP%"),
        ("LOCALAPPDATA", "%LOCALAPPDATA%"),
        ("APPDATA", "%APPDATA%"),
        ("USERPROFILE", "%USERPROFILE%"),
    ):
        val = os.environ.get(env_key)
        if val:
            resolved_val = str(Path(val).resolve())
            replacements.append((val, placeholder))
            replacements.append((val.replace("\\", "/"), placeholder))
            replacements.append((resolved_val, placeholder))
            replacements.append((resolved_val.replace("\\", "/"), placeholder))

    # Only fall back to <WORK_PARENT> if work_dir is NOT inside %TEMP% or %USERPROFILE%
    if work_dir is not None:
        parent = str(work_dir.resolve().parent)
        already_covered = any(
            src and parent.lower().startswith(src.lower()) for src, _ in replacements
        )
        if not already_covered:
            replacements.append((parent, "<WORK_PARENT>"))
            replacements.append((parent.replace("\\", "/"), "<WORK_PARENT>"))

    # Sort longest first to avoid partial prefix replacement
    for src, dst in sorted(set(replacements), key=lambda pair: len(pair[0]), reverse=True):
        if src:
            out = out.replace(src, dst)
    return out


def compute_overall_verdict(steps: Sequence[StepRecord]) -> str:
    statuses = {s.status for s in steps}
    if "FAIL" in statuses:
        return "FAIL"
    if "UNVERIFIED" in statuses:
        return "UNVERIFIED"
    if not steps:
        return "UNVERIFIED"
    return "PASS"


def execute_verification(
    profile: Dict[str, Any],
    old_zip_override: Optional[str] = None,
    new_zip_override: Optional[str] = None,
    old_sha256_override: Optional[str] = None,
    new_sha256_override: Optional[str] = None,
    checksum_file_override: Optional[str] = None,
    require_checksum: bool = False,
    work_dir_override: Optional[str] = None,
    simulate_platform: Optional[str] = None,
    sanitize_paths: bool = False,
) -> Dict[str, Any]:
    effective_platform = simulate_platform or sys.platform
    profile_errors = validate_profile_parameters(profile)
    safe_profile: Dict[str, Any] = profile if isinstance(profile, dict) else {}

    raw_app_name = safe_profile.get("app_name", "Unknown Portable App")
    app_name = raw_app_name if isinstance(raw_app_name, str) and raw_app_name.strip() else "Unknown Portable App"
    expected_old_ver = str(safe_profile.get("old_version", "")) if isinstance(safe_profile.get("old_version"), str) else ""
    expected_new_ver = str(safe_profile.get("new_version", "")) if isinstance(safe_profile.get("new_version"), str) else ""
    raw_strip = safe_profile.get("strip_single_root", True)
    strip_single_root = raw_strip if isinstance(raw_strip, bool) else True

    old_source = old_zip_override if old_zip_override is not None else safe_profile.get("old_zip", "")
    new_source = new_zip_override if new_zip_override is not None else safe_profile.get("new_zip", "")
    checksum_source = (
        checksum_file_override if checksum_file_override is not None else safe_profile.get("checksum_file", "")
    )

    work_dir_error = None
    if work_dir_override:
        requested = Path(work_dir_override)
        work_dir = requested.resolve()
        auto_created_workdir = False
        try:
            reject_link(requested)
            work_dir.mkdir(parents=True, exist_ok=True)
            if any(work_dir.iterdir()):
                raise ValueError("Work directory must be empty; choose a new directory for each run.")
        except (OSError, ValueError) as exc:
            work_dir_error = str(exc)
    else:
        work_dir = Path(tempfile.mkdtemp(prefix="win-portable-upgrade-check-")).resolve()
        auto_created_workdir = True

    downloads_dir = work_dir / "downloads"
    active_app_dir = work_dir / "active-app"
    rollback_app_dir = work_dir / "rollback-old"
    backup_dir = work_dir / "backups" / "pre-upgrade-data"

    steps: List[StepRecord] = []
    provenance: Dict[str, PackageProvenance] = {
        "old": PackageProvenance(role="old", source=str(old_source or ""), source_type="missing"),
        "new": PackageProvenance(role="new", source=str(new_source or ""), source_type="missing"),
    }
    observed_versions = {
        "old": None,
        "new": None,
        "rollback": None,
    }
    doc_inspection: Dict[str, Any] = {
        "files_inspected": [],
        "unisolatable_hits": [],
        "hints": {},
    }
    new_doc_inspection: Dict[str, Any] = {
        "files_inspected": [],
        "unisolatable_hits": [],
        "hints": {},
    }
    raw_iso = safe_profile.get("isolation")
    isolation_cfg: Dict[str, Any] = raw_iso if isinstance(raw_iso, dict) else {}
    isolation_mode = str(isolation_cfg.get("mode", "unknown")).lower() if isinstance(isolation_cfg.get("mode", "unknown"), str) else "unknown"
    raw_upg = safe_profile.get("upgrade")
    upgrade_cfg: Dict[str, Any] = raw_upg if isinstance(raw_upg, dict) else {}
    upgrade_method = str(upgrade_cfg.get("method", "replace_app_keep_data"))
    raw_pp = upgrade_cfg.get("preserve_paths", [])
    preserve_paths = [x for x in raw_pp if isinstance(x, str)] if isinstance(raw_pp, list) else []
    raw_ts = safe_profile.get("timeout_seconds", 30)
    timeout_seconds = raw_ts if (isinstance(raw_ts, int) and not isinstance(raw_ts, bool) and raw_ts > 0) else 30

    # Synthetic test data (always synthetic; never uses real host user data)
    raw_synth = safe_profile.get("synthetic_data")
    synth: Dict[str, Any] = raw_synth if isinstance(raw_synth, dict) else {}
    synth_rec_1_id = str(synth.get("record_1_id", "SYNTH-REC-001"))
    synth_rec_1_text = str(synth.get("record_1_text", "Synthetic pre-upgrade verification record"))
    synth_rec_2_id = str(synth.get("record_2_id", "SYNTH-REC-002"))
    synth_rec_2_text = str(synth.get("record_2_text", "Synthetic post-upgrade verification record"))
    synth_setting_key = str(synth.get("setting_key", "theme"))
    synth_setting_val = str(synth.get("setting_value", "high-contrast"))
    synth_new_setting_key = str(synth.get("new_setting_key", "autosave_interval"))
    synth_new_setting_val = str(synth.get("new_setting_value", "15"))

    def finalize_result() -> Dict[str, Any]:
        verdict = compute_overall_verdict(steps)
        result: Dict[str, Any] = {
            "schema_version": "1.0",
            "generated_at_utc": utc_now_iso(),
            "generated_at_local": local_now_iso(),
            "app_name": app_name,
            "verdict": verdict,
            "expected_versions": {
                "old": expected_old_ver,
                "new": expected_new_ver,
            },
            "observed_versions": observed_versions,
            "environment": {
                "platform": sys.platform,
                "simulated_platform": simulate_platform,
                "os": platform.platform(),
                "python": platform.python_version(),
                "powershell": get_powershell_version() if effective_platform == "win32" else "N/A (non-Windows)",
                "work_dir": str(work_dir),
                "work_dir_has_non_ascii_and_spaces": (
                    any(ord(ch) > 127 for ch in str(work_dir)) and (" " in str(work_dir))
                ),
                "auto_created_workdir": auto_created_workdir,
            },
            "isolation": {
                "mode": isolation_mode,
                "config": isolation_cfg,
                "host_data_policy": "Synthetic test data only. Directory checks are not an OS sandbox; only run reviewed applications and profiles.",
            },
            "upgrade": {
                "method": upgrade_method,
                "preserve_paths": preserve_paths,
            },
            "packages": {
                "old": dataclasses.asdict(provenance["old"]),
                "new": dataclasses.asdict(provenance["new"]),
            },
            "documentation": _public_doc_summary(doc_inspection),
            "new_documentation": _public_doc_summary(new_doc_inspection),
            "synthetic_data": {
                "record_1_id": synth_rec_1_id,
                "record_1_text": synth_rec_1_text,
                "record_2_id": synth_rec_2_id,
                "record_2_text": synth_rec_2_text,
                "setting_key": synth_setting_key,
                "setting_value": synth_setting_val,
                "new_setting_key": synth_new_setting_key,
                "new_setting_value": synth_new_setting_val,
            },
            "steps": [dataclasses.asdict(s) for s in steps],
        }
        if sanitize_paths:
            result = _sanitize_obj(result, work_dir)
        return result

    if work_dir_error:
        steps.append(StepRecord("WORKDIR_PREFLIGHT", "Environment & Isolation",
                                "Require a fresh work directory", "Empty workspace",
                                work_dir_error, "FAIL", "WORKDIR_NOT_EMPTY_OR_INVALID"))
        return finalize_result()

    if profile_errors:
        fields_str = ", ".join(
            f"{err['field']} (expected {err['expected_format']}, got {err['invalid_value']})"
            for err in profile_errors
        )
        steps.append(
            StepRecord(
                step_id="PROFILE_VALIDATION",
                phase="Configuration & Profile",
                title="Validate verification profile parameters",
                expected="All profile parameters conform to documented types and formats.",
                actual=f"Invalid profile parameter(s): {fields_str}",
                status="FAIL",
                reason_code="INVALID_PROFILE_PARAMETER",
                evidence={"invalid_parameters": profile_errors},
            )
        )
        return finalize_result()
    try:
        if not isinstance(upgrade_cfg.get("preserve_paths", []), list):
            raise ValueError("upgrade.preserve_paths must be a list of relative paths.")
        preserve_paths = [normalize_relative_path(rel) for rel in preserve_paths]
        if isolation_mode == "portable_dir":
            rel_data = normalize_relative_path(isolation_cfg.get("relative_data_dir", "data"))
    except (TypeError, ValueError) as exc:
        steps.append(StepRecord("ISOLATION_PREFLIGHT", "Environment & Isolation",
                                "Validate relative app paths", "Relative paths inside app directory",
                                str(exc), "UNVERIFIED", "ISOLATION_UNAVAILABLE"))
        return finalize_result()

    # --- STEP 1: Load official checksums (if provided) ---
    checksum_map: Dict[str, str] = {}
    if checksum_source:
        try:
            checksum_map, resolved_cs = load_checksums(checksum_source, downloads_dir / "checksums")
            steps.append(
                StepRecord(
                    step_id="PROVENANCE_CHECKSUM_LOAD",
                    phase="Provenance & Checksum",
                    title="Load official checksum manifest",
                    expected="Official checksum file parses cleanly from local path or trusted GitHub Release URL.",
                    actual=f"Loaded {len(checksum_map)} checksum entry(ies) from {resolved_cs}.",
                    status="PASS",
                )
            )
        except ValueError as exc:
            steps.append(
                StepRecord(
                    step_id="PROVENANCE_CHECKSUM_LOAD",
                    phase="Provenance & Checksum",
                    title="Load official checksum manifest",
                    expected="Official checksum source must be a local file or trusted GitHub Release URL.",
                    actual=str(exc),
                    status="FAIL",
                    reason_code="UNTRUSTED_CHECKSUM_SOURCE",
                    evidence={"source": checksum_source, "error": str(exc)},
                )
            )
            return finalize_result()
        except Exception as exc:
            steps.append(
                StepRecord(
                    step_id="PROVENANCE_CHECKSUM_LOAD",
                    phase="Provenance & Checksum",
                    title="Load official checksum manifest",
                    expected="Official checksum file must be readable.",
                    actual=f"Failed to load checksum file: {exc}",
                    status="UNVERIFIED",
                    reason_code="CHECKSUM_FILE_UNREADABLE",
                    evidence={"source": checksum_source, "error": str(exc)},
                )
            )
            return finalize_result()

    # --- STEP 2: Resolve old and new ZIP packages ---
    resolved_zips: Dict[str, Optional[Path]] = {"old": None, "new": None}
    package_abort = False
    for role, src, explicit_sha in (
        ("old", old_source, old_sha256_override or profile.get("old_sha256")),
        ("new", new_source, new_sha256_override or profile.get("new_sha256")),
    ):
        prov = provenance[role]
        step_id = f"PACKAGE_{role.upper()}_ACQUIRE"
        if not src:
            prov.source_type = "missing"
            prov.notes = f"Missing {role} release ZIP package."
            steps.append(
                StepRecord(
                    step_id=step_id,
                    phase="Provenance & Checksum",
                    title=f"Acquire {role} version ZIP package",
                    expected=f"A valid local ZIP or trusted GitHub Release ZIP URL for {role} version.",
                    actual=f"No {role} ZIP path or URL provided.",
                    status="UNVERIFIED",
                    reason_code=f"MISSING_{role.upper()}_PACKAGE",
                    evidence={"role": role, "source": ""},
                )
            )
            package_abort = True
            continue

        if is_url(src):
            ok, msg = validate_trusted_github_release_url(src)
            if not ok:
                prov.source_type = "untrusted"
                prov.notes = msg
                steps.append(
                    StepRecord(
                        step_id=step_id,
                        phase="Provenance & Checksum",
                        title=f"Acquire {role} version ZIP package",
                        expected="Download URL must be a trusted HTTPS GitHub Release asset URL.",
                        actual=msg,
                        status="FAIL",
                        reason_code="UNTRUSTED_DOWNLOAD_SOURCE",
                        evidence={"role": role, "url": src, "error": msg},
                    )
                )
                package_abort = True
                continue
            try:
                downloaded = download_trusted_github_asset(src, downloads_dir / role)
                prov.source_type = "github_release"
                prov.resolved_path = str(downloaded)
                resolved_zips[role] = downloaded
                steps.append(
                    StepRecord(
                        step_id=step_id,
                        phase="Provenance & Checksum",
                        title=f"Acquire {role} version ZIP package",
                        expected="Trusted GitHub Release ZIP downloads cleanly into isolated temp folder.",
                        actual=f"Downloaded {downloaded.name} ({downloaded.stat().st_size} bytes) from trusted GitHub Release URL.",
                        status="PASS",
                    )
                )
            except Exception as exc:
                prov.source_type = "github_release"
                prov.notes = str(exc)
                steps.append(
                    StepRecord(
                        step_id=step_id,
                        phase="Provenance & Checksum",
                        title=f"Acquire {role} version ZIP package",
                        expected="Trusted GitHub Release ZIP downloads cleanly.",
                        actual=f"Download failed: {exc}",
                        status="UNVERIFIED",
                        reason_code="DOWNLOAD_FAILED",
                        evidence={"role": role, "url": src, "error": str(exc)},
                    )
                )
                package_abort = True
                continue
        else:
            p = Path(src)
            if not p.is_file():
                prov.source_type = "missing"
                prov.notes = f"Local ZIP not found: {src}"
                steps.append(
                    StepRecord(
                        step_id=step_id,
                        phase="Provenance & Checksum",
                        title=f"Acquire {role} version ZIP package",
                        expected=f"Existing local ZIP file for {role} version.",
                        actual=f"Local {role} ZIP file does not exist: {src}",
                        status="UNVERIFIED",
                        reason_code=f"MISSING_{role.upper()}_PACKAGE",
                        evidence={"role": role, "source": src},
                    )
                )
                package_abort = True
                continue
            prov.source_type = "local"
            prov.resolved_path = str(p.resolve())
            resolved_zips[role] = p.resolve()
            steps.append(
                StepRecord(
                    step_id=step_id,
                    phase="Provenance & Checksum",
                    title=f"Acquire {role} version ZIP package",
                    expected=f"Existing local ZIP file for {role} version.",
                    actual=f"Located local ZIP {p.name} ({p.stat().st_size} bytes).",
                    status="PASS",
                )
            )

        # Compute & verify SHA-256
        zip_path = resolved_zips[role]
        assert zip_path is not None
        actual_sha = sha256_file(zip_path)
        prov.actual_sha256 = actual_sha

        expected_sha = explicit_sha.strip().lower() if explicit_sha else None
        if not expected_sha and checksum_map:
            expected_sha = checksum_map.get(zip_path.name.lower()) or checksum_map.get("*")
        prov.expected_sha256 = expected_sha

        cs_step_id = f"CHECKSUM_{role.upper()}_VERIFY"
        if expected_sha:
            if actual_sha == expected_sha:
                prov.checksum_status = "VERIFIED"
                steps.append(
                    StepRecord(
                        step_id=cs_step_id,
                        phase="Provenance & Checksum",
                        title=f"Verify SHA-256 checksum ({role})",
                        expected=f"SHA-256 matches official checksum {expected_sha}.",
                        actual=f"Matched: {actual_sha}",
                        status="PASS",
                    )
                )
            else:
                prov.checksum_status = "MISMATCH"
                steps.append(
                    StepRecord(
                        step_id=cs_step_id,
                        phase="Provenance & Checksum",
                        title=f"Verify SHA-256 checksum ({role})",
                        expected=f"SHA-256 matches official checksum {expected_sha}.",
                        actual=f"Mismatch! Computed {actual_sha}, expected {expected_sha}.",
                        status="FAIL",
                        reason_code="CHECKSUM_MISMATCH",
                        evidence={
                            "role": role,
                            "file": zip_path.name,
                            "expected_sha256": expected_sha,
                            "actual_sha256": actual_sha,
                        },
                    )
                )
                package_abort = True
        else:
            prov.checksum_status = "NOT_PROVIDED"
            if require_checksum:
                steps.append(
                    StepRecord(
                        step_id=cs_step_id,
                        phase="Provenance & Checksum",
                        title=f"Verify SHA-256 checksum ({role})",
                        expected="Official SHA-256 checksum provided and verified (--require-checksum).",
                        actual=f"No official checksum provided; computed SHA-256 = {actual_sha}.",
                        status="FAIL",
                        reason_code="CHECKSUM_REQUIRED_MISSING",
                        evidence={"role": role, "file": zip_path.name, "actual_sha256": actual_sha},
                    )
                )
                package_abort = True
            else:
                steps.append(
                    StepRecord(
                        step_id=cs_step_id,
                        phase="Provenance & Checksum",
                        title=f"Verify SHA-256 checksum ({role})",
                        expected="Verify against official checksum if available, otherwise record computed SHA-256.",
                        actual=f"No official checksum provided (recorded computed SHA-256: {actual_sha}).",
                        status="PASS",
                        reason_code="CHECKSUM_NOT_PROVIDED",
                    )
                )

    if package_abort:
        steps.append(
            StepRecord(
                step_id="EXECUTION_HALTED_PACKAGE",
                phase="Lifecycle",
                title="Upgrade & rollback execution",
                expected="Both old and new verified ZIP packages must be present before execution.",
                actual="Halted before extraction because required package acquisition or checksum check did not pass.",
                status="UNVERIFIED" if not any(s.status == "FAIL" for s in steps) else "SKIPPED",
                reason_code="PREREQUISITE_NOT_MET",
            )
        )
        return finalize_result()

    old_zip = resolved_zips["old"]
    new_zip = resolved_zips["new"]
    assert old_zip is not None and new_zip is not None

    def verify_package_unchanged(role: str, path: Path) -> None:
        actual = sha256_file(path)
        if actual != provenance[role].actual_sha256:
            steps.append(StepRecord(f"CHECKSUM_{role.upper()}_RECHECK", "Provenance & Checksum",
                                    f"Recheck {role} package before extraction",
                                    f"SHA-256 {provenance[role].actual_sha256}", f"SHA-256 {actual}",
                                    "FAIL", "PACKAGE_CHANGED_AFTER_VERIFICATION"))
            raise ValueError(f"{role} package changed after verification")

    # --- STEP 3: Safe extract old ZIP & inspect documentation ---
    try:
        verify_package_unchanged("old", old_zip)
        old_files = safe_extract_zip(old_zip, active_app_dir, strip_single_root=strip_single_root)
        steps.append(
            StepRecord(
                step_id="EXTRACT_OLD_SAFE",
                phase="Extraction & Docs",
                title="Safely extract old ZIP into temporary directory",
                expected="Archive extracts cleanly into temp work dir with zero Zip Slip traversal.",
                actual=f"Extracted {len(old_files)} file(s) into {active_app_dir}.",
                status="PASS",
            )
        )
    except Exception as exc:
        steps.append(
            StepRecord(
                step_id="EXTRACT_OLD_SAFE",
                phase="Extraction & Docs",
                title="Safely extract old ZIP into temporary directory",
                expected="Valid ZIP with safe relative paths.",
                actual=f"Extraction blocked/failed: {exc}",
                status="FAIL",
                reason_code="UNSAFE_OR_CORRUPT_ZIP",
                evidence={"zip": old_zip.name, "error": str(exc)},
            )
        )
        return finalize_result()

    doc_inspection = inspect_docs_in_dir(active_app_dir, profile.get("doc_paths", []))
    steps.append(
        StepRecord(
            step_id="DOC_INSPECTION",
            phase="Extraction & Docs",
            title="Inspect project documentation for launch, data dir, and upgrade method",
            expected="Review project docs to confirm entry point, data isolation, and documented upgrade procedure.",
            actual=(
                f"Inspected {len(doc_inspection['files_inspected'])} doc file(s): "
                + (", ".join(doc_inspection["files_inspected"]) or "none bundled; using external profile")
            ),
            status="PASS",
        )
    )

    # --- STEP 4: Isolation Pre-Flight Gate (static safety check runs on all OSes) ---
    if isolation_mode in {"none", "unisolatable", "unknown"} or doc_inspection["unisolatable_hits"]:
        reason_detail = (
            "; ".join(doc_inspection["unisolatable_hits"])
            if doc_inspection["unisolatable_hits"]
            else f"Profile declares isolation.mode='{isolation_mode}' (no verified safe isolation path)."
        )
        steps.append(
            StepRecord(
                step_id="ISOLATION_PREFLIGHT",
                phase="Environment & Isolation",
                title="Verify test configuration & data isolation",
                expected="App supports isolated portable directory, env-var override, or CLI data-dir flag strictly inside temporary work directory.",
                actual=f"Cannot safely isolate test configuration without risking real user data: {reason_detail}",
                status="UNVERIFIED",
                reason_code="ISOLATION_UNAVAILABLE",
                evidence={
                    "isolation_mode": isolation_mode,
                    "doc_unisolatable_hits": doc_inspection["unisolatable_hits"],
                },
            )
        )
        return finalize_result()

    # Resolve active isolated data directory & runtime env/args
    active_env: Dict[str, str] = {}
    if isolation_mode == "portable_dir":
        active_data_dir = active_app_dir / rel_data
        if rel_data not in preserve_paths:
            preserve_paths.append(rel_data)
    elif isolation_mode == "env_var":
        env_var_name = str(isolation_cfg.get("env_var", "")).strip()
        if not env_var_name:
            steps.append(
                StepRecord(
                    step_id="ISOLATION_PREFLIGHT",
                    phase="Environment & Isolation",
                    title="Verify test configuration & data isolation",
                    expected="isolation.env_var must be specified for env_var isolation mode.",
                    actual="Missing isolation.env_var name; cannot isolate.",
                    status="UNVERIFIED",
                    reason_code="ISOLATION_UNAVAILABLE",
                )
            )
            return finalize_result()
        active_data_dir = (work_dir / "isolated-data").resolve()
        active_data_dir.mkdir(parents=True, exist_ok=True)
        active_env[env_var_name] = str(active_data_dir)
    elif isolation_mode == "cli_flag":
        active_data_dir = (work_dir / "isolated-data").resolve()
        active_data_dir.mkdir(parents=True, exist_ok=True)
    else:
        steps.append(
            StepRecord(
                step_id="ISOLATION_PREFLIGHT",
                phase="Environment & Isolation",
                title="Verify test configuration & data isolation",
                expected="Supported isolation mode: portable_dir, env_var, or cli_flag.",
                actual=f"Unsupported isolation mode '{isolation_mode}'.",
                status="UNVERIFIED",
                reason_code="ISOLATION_UNAVAILABLE",
            )
        )
        return finalize_result()

    safe_ok, safe_msg = check_host_safety_outside_workdir(active_data_dir, work_dir)
    if not safe_ok:
        steps.append(
            StepRecord(
                step_id="ISOLATION_PREFLIGHT",
                phase="Environment & Isolation",
                title="Verify test configuration & data isolation",
                expected="Isolated data directory must remain strictly inside temporary work directory.",
                actual=safe_msg,
                status="UNVERIFIED",
                reason_code="ISOLATION_UNAVAILABLE",
                evidence={"active_data_dir": str(active_data_dir), "work_dir": str(work_dir)},
            )
        )
        return finalize_result()

    steps.append(
        StepRecord(
            step_id="ISOLATION_PREFLIGHT",
            phase="Environment & Isolation",
            title="Verify test configuration & data isolation",
            expected="Declared data path within the temporary workspace; application must be trusted.",
            actual=f"Declared path verified (mode={isolation_mode}, data_dir={active_data_dir}). {safe_msg}",
            status="PASS",
        )
    )

    # --- STEP 5: Windows Platform Gate ---
    if effective_platform != "win32":
        steps.append(
            StepRecord(
                step_id="PLATFORM_WINDOWS_CHECK",
                phase="Environment & Isolation",
                title="Verify Windows runtime environment",
                expected="Native Windows (win32) runtime available to execute portable Windows application.",
                actual=f"Current platform is '{effective_platform}', not Windows ('win32'). Cannot launch Windows portable app.",
                status="UNVERIFIED",
                reason_code="NON_WINDOWS_ENV",
                evidence={"platform": effective_platform},
            )
        )
        return finalize_result()

    steps.append(
        StepRecord(
            step_id="PLATFORM_WINDOWS_CHECK",
            phase="Environment & Isolation",
            title="Verify Windows runtime environment",
            expected="Native Windows (win32) runtime available.",
            actual=(f"Test-only platform override ({effective_platform}); actual host {platform.platform()}."
                    if simulate_platform and simulate_platform != sys.platform
                    else f"Confirmed Windows runtime ({platform.platform()})."),
            status="UNVERIFIED" if simulate_platform and simulate_platform != sys.platform else "PASS",
            reason_code="SIMULATED_PLATFORM" if simulate_platform and simulate_platform != sys.platform else "",
        )
    )

    commands = profile.get("commands", {})

    def build_vars(app_dir: Path, data_dir: Path) -> Dict[str, str]:
        return {
            "app_dir": str(app_dir),
            "data_dir": str(data_dir),
            "record_1_id": synth_rec_1_id,
            "record_1_text": synth_rec_1_text,
            "record_2_id": synth_rec_2_id,
            "record_2_text": synth_rec_2_text,
            "setting_key": synth_setting_key,
            "setting_value": synth_setting_val,
            "new_setting_key": synth_new_setting_key,
            "new_setting_value": synth_new_setting_val,
        }

    def run_profile_cmd(cmd_key: str, app_dir: Path, data_dir: Path, env_map: Dict[str, str]) -> Dict[str, Any]:
        def validate_paths() -> None:
            app_child(work_dir, app_dir.relative_to(work_dir).as_posix())
            app_child(work_dir, data_dir.relative_to(work_dir).as_posix())
            reject_linked_tree(data_dir)
        try:
            validate_paths()
        except (OSError, ValueError) as exc:
            steps.append(StepRecord("RUNTIME_PATH_GUARD", "Environment & Isolation",
                                    "Check runtime data path", "Workspace paths only", str(exc),
                                    "FAIL", "ISOLATED_PATH_INVALID"))
            return {"launch_error": str(exc), "returncode": -1, "stdout": "", "stderr": "", "argv": []}
        tpl = commands.get(cmd_key)
        if not tpl:
            return {
                "launch_error": f"Command '{cmd_key}' not defined in profile.",
                "returncode": -1,
                "stdout": "",
                "stderr": "",
                "argv": [],
            }
        argv = format_command_template(tpl, build_vars(app_dir, data_dir))
        result = run_app_command(argv, cwd=app_dir, extra_env=env_map, timeout_seconds=timeout_seconds)
        try:
            validate_paths()
        except (OSError, ValueError) as exc:
            steps.append(StepRecord("RUNTIME_PATH_GUARD", "Environment & Isolation",
                                    "Recheck runtime data path", "Workspace paths only", str(exc),
                                    "FAIL", "ISOLATED_PATH_INVALID"))
            result["launch_error"] = str(exc)
            result["returncode"] = -1
        return result

    # --- STEP 6: Launch old version & verify version ---
    res = run_profile_cmd("version", active_app_dir, active_data_dir, active_env)
    if res["launch_error"]:
        steps.append(
            StepRecord(
                step_id="OLD_LAUNCH_AND_VERSION",
                phase="Old Version Baseline",
                title="Launch old version and verify reported version",
                expected=f"Old version launches cleanly and reports version '{expected_old_ver}'.",
                actual=f"Unable to launch old version: {res['launch_error']}",
                status="UNVERIFIED",
                reason_code="APP_LAUNCH_FAILED",
                evidence=res,
            )
        )
        return finalize_result()

    observed_versions["old"] = res["stdout"]
    if res["returncode"] != 0:
        steps.append(
            StepRecord(
                step_id="OLD_LAUNCH_AND_VERSION",
                phase="Old Version Baseline",
                title="Launch old version and verify reported version",
                expected=f"Exit code 0 and exact version '{expected_old_ver}'.",
                actual=f"Process exited with code {res['returncode']}: {res['stderr'] or res['stdout']}",
                status="UNVERIFIED",
                reason_code="APP_LAUNCH_FAILED",
                evidence=res,
            )
        )
        return finalize_result()
    if not version_matches(res["stdout"], expected_old_ver):
        steps.append(
            StepRecord(
                step_id="OLD_LAUNCH_AND_VERSION",
                phase="Old Version Baseline",
                title="Launch old version and verify reported version",
                expected=f"Reported version equals '{expected_old_ver}'.",
                actual=f"Reported '{res['stdout']}' (expected '{expected_old_ver}').",
                status="FAIL",
                reason_code="OLD_VERSION_MISMATCH",
                evidence=res,
            )
        )
        return finalize_result()

    steps.append(
        StepRecord(
            step_id="OLD_LAUNCH_AND_VERSION",
            phase="Old Version Baseline",
            title="Launch old version and verify reported version",
            expected=f"Exit code 0 and version '{expected_old_ver}'.",
            actual=f"Exit code 0; reported '{res['stdout']}'.",
            status="PASS",
        )
    )

    # --- STEP 7: Create synthetic record & modify setting via normal entry point ---
    res_add = run_profile_cmd("create_record_1", active_app_dir, active_data_dir, active_env)
    if res_add["launch_error"] or res_add["returncode"] != 0:
        steps.append(
            StepRecord(
                step_id="OLD_CREATE_SYNTHETIC_RECORD",
                phase="Old Version Baseline",
                title="Create synthetic test record via old version entry point",
                expected=f"Synthetic record '{synth_rec_1_id}' created cleanly (exit 0).",
                actual=f"Failed (exit {res_add['returncode']}): {res_add['launch_error'] or res_add['stderr'] or res_add['stdout']}",
                status="FAIL",
                reason_code="OLD_WRITE_RECORD_FAILED",
                evidence=res_add,
            )
        )
        return finalize_result()
    steps.append(
        StepRecord(
            step_id="OLD_CREATE_SYNTHETIC_RECORD",
            phase="Old Version Baseline",
            title="Create synthetic test record via old version entry point",
            expected=f"Synthetic record '{synth_rec_1_id}' written via app entry point.",
            actual=f"Exit code 0; output: {res_add['stdout'] or '(ok)'}",
            status="PASS",
        )
    )

    res_cfg = run_profile_cmd("set_setting", active_app_dir, active_data_dir, active_env)
    if res_cfg["launch_error"] or res_cfg["returncode"] != 0:
        steps.append(
            StepRecord(
                step_id="OLD_MODIFY_SETTING",
                phase="Old Version Baseline",
                title="Modify test setting via old version entry point",
                expected=f"Setting {synth_setting_key}={synth_setting_val} saved cleanly (exit 0).",
                actual=f"Failed (exit {res_cfg['returncode']}): {res_cfg['launch_error'] or res_cfg['stderr'] or res_cfg['stdout']}",
                status="FAIL",
                reason_code="OLD_WRITE_SETTING_FAILED",
                evidence=res_cfg,
            )
        )
        return finalize_result()
    steps.append(
        StepRecord(
            step_id="OLD_MODIFY_SETTING",
            phase="Old Version Baseline",
            title="Modify test setting via old version entry point",
            expected=f"Setting {synth_setting_key}={synth_setting_val} saved via app entry point.",
            actual=f"Exit code 0; output: {res_cfg['stdout'] or '(ok)'}",
            status="PASS",
        )
    )

    # --- STEP 8: Restart old version & confirm persistence ---
    res_rec_restart = run_profile_cmd("read_records", active_app_dir, active_data_dir, active_env)
    old_rec_ok = (
        not res_rec_restart["launch_error"]
        and res_rec_restart["returncode"] == 0
        and record_matches(res_rec_restart["stdout"], synth_rec_1_id, synth_rec_1_text)
    )
    if not old_rec_ok:
        steps.append(
            StepRecord(
                step_id="OLD_RESTART_VERIFY_RECORD",
                phase="Old Version Baseline",
                title="Restart old version and confirm synthetic record persists",
                expected=f"Fresh process reads back '{synth_rec_1_id}' and '{synth_rec_1_text}'.",
                actual=f"Exit {res_rec_restart['returncode']}; output: {res_rec_restart['stdout'] or res_rec_restart['stderr']}",
                status="FAIL",
                reason_code="OLD_RECORD_NOT_PERSISTED",
                evidence=res_rec_restart,
            )
        )
        return finalize_result()
    steps.append(
        StepRecord(
            step_id="OLD_RESTART_VERIFY_RECORD",
            phase="Old Version Baseline",
            title="Restart old version and confirm synthetic record persists",
            expected=f"Fresh process reads back '{synth_rec_1_id}' and '{synth_rec_1_text}'.",
            actual=f"Confirmed after restart: found '{synth_rec_1_id}'.",
            status="PASS",
        )
    )

    res_cfg_restart = run_profile_cmd("read_setting", active_app_dir, active_data_dir, active_env)
    old_cfg_ok = (
        not res_cfg_restart["launch_error"]
        and res_cfg_restart["returncode"] == 0
        and setting_matches(res_cfg_restart["stdout"], synth_setting_key, synth_setting_val)
    )
    if not old_cfg_ok:
        steps.append(
            StepRecord(
                step_id="OLD_RESTART_VERIFY_SETTING",
                phase="Old Version Baseline",
                title="Restart old version and confirm setting persists",
                expected=f"Fresh process reads back {synth_setting_key}={synth_setting_val}.",
                actual=f"Exit {res_cfg_restart['returncode']}; output: {res_cfg_restart['stdout'] or res_cfg_restart['stderr']}",
                status="FAIL",
                reason_code="OLD_SETTING_NOT_PERSISTED",
                evidence=res_cfg_restart,
            )
        )
        return finalize_result()
    steps.append(
        StepRecord(
            step_id="OLD_RESTART_VERIFY_SETTING",
            phase="Old Version Baseline",
            title="Restart old version and confirm setting persists",
            expected=f"Fresh process reads back {synth_setting_key}={synth_setting_val}.",
            actual=f"Confirmed after restart: '{res_cfg_restart['stdout']}'.",
            status="PASS",
        )
    )

    # --- STEP 9: Backup pre-upgrade test data ---
    pre_upgrade_snapshot = snapshot_directory(active_data_dir)
    if not pre_upgrade_snapshot:
        steps.append(
            StepRecord(
                step_id="BACKUP_PRE_UPGRADE_DATA",
                phase="Pre-Upgrade Backup",
                title="Back up pre-upgrade isolated test data",
                expected="Isolated data directory contains persisted files and is copied to backup folder.",
                actual=f"Isolated data directory '{active_data_dir}' is empty — app did not persist files inside isolated directory.",
                status="FAIL",
                reason_code="ISOLATED_DATA_DIR_EMPTY",
                evidence={"active_data_dir": str(active_data_dir)},
            )
        )
        return finalize_result()

    try:
        app_child(work_dir, "backups/pre-upgrade-data")
        if backup_dir.exists():
            raise ValueError("Backup directory must be new.")
        reject_linked_tree(active_data_dir)
        shutil.copytree(active_data_dir, backup_dir)
    except (OSError, ValueError) as exc:
        steps.append(StepRecord("BACKUP_PRE_UPGRADE_DATA", "Pre-Upgrade Backup",
                                "Create independent backup", "Fresh backup path",
                                str(exc), "FAIL", "BACKUP_FAILED"))
        return finalize_result()
    backup_snapshot = snapshot_directory(backup_dir)
    if backup_snapshot != pre_upgrade_snapshot:
        steps.append(
            StepRecord(
                step_id="BACKUP_PRE_UPGRADE_DATA",
                phase="Pre-Upgrade Backup",
                title="Back up pre-upgrade isolated test data",
                expected="Backup file hashes match source isolated data directory.",
                actual="Backup manifest mismatch!",
                status="FAIL",
                reason_code="BACKUP_HASH_MISMATCH",
                evidence={"diff": diff_snapshots(pre_upgrade_snapshot, backup_snapshot)},
            )
        )
        return finalize_result()

    steps.append(
        StepRecord(
            step_id="BACKUP_PRE_UPGRADE_DATA",
            phase="Pre-Upgrade Backup",
            title="Back up pre-upgrade isolated test data",
            expected="Copy isolated data directory to backup folder with matching SHA-256 hashes.",
            actual=f"Backed up {len(backup_snapshot)} file(s) with verified SHA-256 manifest: {', '.join(sorted(backup_snapshot.keys()))}.",
            status="PASS",
        )
    )

    # --- STEP 10: Stage new ZIP, inspect new package docs & isolation BEFORE upgrade/launch ---
    skip_new_execution = False
    upgraded_app_dir = active_app_dir
    upgraded_data_dir = active_data_dir
    try:
        verify_package_unchanged("new", new_zip)
        staging_dir = app_child(work_dir, "_upgrade_staging")
        if staging_dir.exists():
            raise ValueError("Upgrade staging directory must be new.")
        extracted_new = safe_extract_zip(new_zip, staging_dir, strip_single_root=strip_single_root)
    except Exception as exc:
        steps.append(
            StepRecord(
                step_id="UPGRADE_APPLY",
                phase="Upgrade Execution",
                title=f"Upgrade portable app using documented method ({upgrade_method})",
                expected="New release ZIP extracts safely and upgrades app.",
                actual=f"Upgrade staging failed: {exc}",
                status="FAIL",
                reason_code="UPGRADE_APPLY_FAILED",
                evidence={"method": upgrade_method, "error": str(exc)},
            )
        )
        return finalize_result()

    new_doc_inspection = inspect_docs_in_dir(staging_dir)
    new_iso_ok, new_iso_msg = verify_new_package_isolation(
        staged_new_dir=staging_dir,
        new_doc_info=new_doc_inspection,
        isolation_mode=isolation_mode,
        isolation_cfg=isolation_cfg,
        commands=commands,
    )
    if not new_iso_ok:
        shutil.rmtree(staging_dir, ignore_errors=True)
        skip_new_execution = True
        steps.append(
            StepRecord(
                step_id="NEW_ISOLATION_CHECK",
                phase="Post-Upgrade Verification",
                title="Inspect new package documentation and verify current isolation configuration before launching new version",
                expected=f"New package docs confirm support for current isolation mode '{isolation_mode}' without unisolatable host storage.",
                actual=f"Skipped new version execution: {new_iso_msg}",
                status="UNVERIFIED",
                reason_code="NEW_ISOLATION_UNVERIFIED",
                evidence={
                    "isolation_mode": isolation_mode,
                    "isolation_config": isolation_cfg,
                    "new_documentation": _public_doc_summary(new_doc_inspection),
                },
            )
        )
    else:
        steps.append(
            StepRecord(
                step_id="NEW_ISOLATION_CHECK",
                phase="Post-Upgrade Verification",
                title="Inspect new package documentation and verify current isolation configuration before launching new version",
                expected=f"New package docs confirm support for current isolation mode '{isolation_mode}'.",
                actual=new_iso_msg,
                status="PASS",
            )
        )
        try:
            upgrade_info = apply_documented_upgrade(
                new_zip=new_zip,
                active_app_dir=active_app_dir,
                work_dir=work_dir,
                method=upgrade_method,
                preserve_rel_paths=preserve_paths,
                strip_single_root=strip_single_root,
                pre_staged=(staging_dir, extracted_new),
            )
            upgraded_app_dir = Path(upgrade_info["target_app_dir"]).resolve()
            if isolation_mode == "portable_dir":
                upgraded_data_dir = app_child(upgraded_app_dir, rel_data)
            else:
                upgraded_data_dir = active_data_dir
            steps.append(
                StepRecord(
                    step_id="UPGRADE_APPLY",
                    phase="Upgrade Execution",
                    title=f"Upgrade portable app using documented method ({upgrade_method})",
                    expected="New release ZIP applied according to project docs while preserving isolated data.",
                    actual=f"Applied {len(upgrade_info.get('copied_files', []))} new file(s) via '{upgrade_method}'.",
                    status="PASS",
                )
            )
        except Exception as exc:
            shutil.rmtree(staging_dir, ignore_errors=True)
            steps.append(
                StepRecord(
                    step_id="UPGRADE_APPLY",
                    phase="Upgrade Execution",
                    title=f"Upgrade portable app using documented method ({upgrade_method})",
                    expected="New release ZIP extracts safely and upgrades app.",
                    actual=f"Upgrade failed: {exc}",
                    status="FAIL",
                    reason_code="UPGRADE_APPLY_FAILED",
                    evidence={"method": upgrade_method, "error": str(exc)},
                )
            )
            steps.append(StepRecord("ROLLBACK_AFTER_INTERRUPTED_UPGRADE", "Rollback Verification",
                                    "Restore after interrupted upgrade", "Independent rollback after incomplete application copy",
                                    "Backup retained; automatic recovery not attempted. Independent recovery remains unverified.",
                                    "UNVERIFIED", "INTERRUPTED_UPGRADE_ROLLBACK_UNVERIFIED"))
            return finalize_result()

    # --- STEP 11: Verify new version launches & reports expected version ---
    if not skip_new_execution:
        res_new_ver = run_profile_cmd("version", upgraded_app_dir, upgraded_data_dir, active_env)
        if res_new_ver["launch_error"]:
            steps.append(
                StepRecord(
                    step_id="NEW_LAUNCH_AND_VERSION",
                    phase="Post-Upgrade Verification",
                    title="Launch new version and verify reported version",
                    expected=f"Upgraded app launches cleanly and reports version '{expected_new_ver}'.",
                    actual=f"Unable to launch upgraded app: {res_new_ver['launch_error']}",
                    status="UNVERIFIED",
                    reason_code="APP_LAUNCH_FAILED",
                    evidence=res_new_ver,
                )
            )
            # Continue to rollback check below so user still knows if backup recovers!
        else:
            observed_versions["new"] = res_new_ver["stdout"]
            if res_new_ver["returncode"] != 0 or (not version_matches(res_new_ver["stdout"], expected_new_ver)):
                steps.append(
                    StepRecord(
                        step_id="NEW_LAUNCH_AND_VERSION",
                        phase="Post-Upgrade Verification",
                        title="Launch new version and verify reported version",
                        expected=f"Exit code 0 and exact version '{expected_new_ver}'.",
                        actual=f"Exit {res_new_ver['returncode']}; reported '{res_new_ver['stdout']}' (stderr: {res_new_ver['stderr']}).",
                        status="FAIL",
                        reason_code="NEW_VERSION_MISMATCH",
                        evidence=res_new_ver,
                    )
                )
            else:
                steps.append(
                    StepRecord(
                        step_id="NEW_LAUNCH_AND_VERSION",
                        phase="Post-Upgrade Verification",
                        title="Launch new version and verify reported version",
                        expected=f"Exit code 0 and version '{expected_new_ver}'.",
                        actual=f"Exit code 0; reported '{res_new_ver['stdout']}'.",
                        status="PASS",
                    )
                )

            # --- STEP 12: Verify new version reads original record & setting ---
            res_new_rec = run_profile_cmd("read_records", upgraded_app_dir, upgraded_data_dir, active_env)
            post_read_snapshot = snapshot_directory(upgraded_data_dir) if not res_new_rec["launch_error"] else {}
            new_rec_ok = (
                not res_new_rec["launch_error"]
                and res_new_rec["returncode"] == 0
                and record_matches(res_new_rec["stdout"], synth_rec_1_id, synth_rec_1_text)
            )
            if not new_rec_ok:
                steps.append(
                    StepRecord(
                        step_id="NEW_VERIFY_OLD_RECORD",
                        phase="Post-Upgrade Verification",
                        title="Verify new version reads pre-upgrade synthetic record",
                        expected=f"New version reads back pre-upgrade record '{synth_rec_1_id}' ('{synth_rec_1_text}').",
                        actual=(
                            f"Old synthetic record '{synth_rec_1_id}' NOT found after upgrade! "
                            f"Exit {res_new_rec['returncode']}; stdout={res_new_rec['stdout']!r}"
                        ),
                        status="FAIL",
                        reason_code="DATA_LOSS_AFTER_UPGRADE",
                        evidence={
                            "command": res_new_rec,
                            "expected_record_id": synth_rec_1_id,
                            "expected_record_text": synth_rec_1_text,
                            "data_dir_diff_vs_pre_upgrade": diff_snapshots(pre_upgrade_snapshot, post_read_snapshot),
                        },
                    )
                )
            else:
                steps.append(
                    StepRecord(
                        step_id="NEW_VERIFY_OLD_RECORD",
                        phase="Post-Upgrade Verification",
                        title="Verify new version reads pre-upgrade synthetic record",
                        expected=f"New version reads back pre-upgrade record '{synth_rec_1_id}'.",
                        actual=f"Pre-upgrade record '{synth_rec_1_id}' preserved and readable in new version.",
                        status="PASS",
                    )
                )

            res_new_cfg = run_profile_cmd("read_setting", upgraded_app_dir, upgraded_data_dir, active_env)
            new_cfg_ok = (
                not res_new_cfg["launch_error"]
                and res_new_cfg["returncode"] == 0
                and setting_matches(res_new_cfg["stdout"], synth_setting_key, synth_setting_val)
            )
            if not new_cfg_ok:
                steps.append(
                    StepRecord(
                        step_id="NEW_VERIFY_OLD_SETTING",
                        phase="Post-Upgrade Verification",
                        title="Verify new version preserves pre-upgrade setting",
                        expected=f"New version reads back {synth_setting_key}={synth_setting_val}.",
                        actual=(
                            f"Pre-upgrade setting {synth_setting_key}={synth_setting_val} lost or altered! "
                            f"Exit {res_new_cfg['returncode']}; stdout={res_new_cfg['stdout']!r}"
                        ),
                        status="FAIL",
                        reason_code="SETTING_LOSS_AFTER_UPGRADE",
                        evidence={
                            "command": res_new_cfg,
                            "expected_key": synth_setting_key,
                            "expected_value": synth_setting_val,
                        },
                    )
                )
            else:
                steps.append(
                    StepRecord(
                        step_id="NEW_VERIFY_OLD_SETTING",
                        phase="Post-Upgrade Verification",
                        title="Verify new version preserves pre-upgrade setting",
                        expected=f"New version reads back {synth_setting_key}={synth_setting_val}.",
                        actual=f"Pre-upgrade setting preserved: '{res_new_cfg['stdout']}'.",
                        status="PASS",
                    )
                )

            # --- STEP 13: New version write + fresh-process re-read of old record, old setting, new record, new setting ---
            res_new_add = run_profile_cmd("create_record_2", upgraded_app_dir, upgraded_data_dir, active_env)
            has_new_setting_cmds = ("set_new_setting" in commands and "read_new_setting" in commands)
            res_ns_set: Optional[Dict[str, Any]] = None
            if has_new_setting_cmds:
                res_ns_set = run_profile_cmd("set_new_setting", upgraded_app_dir, upgraded_data_dir, active_env)

            # After ALL new writes complete, spawn fresh processes to re-read old record, new record, old setting, and new setting!
            res_post_records = run_profile_cmd("read_records", upgraded_app_dir, upgraded_data_dir, active_env)
            res_post_old_setting = run_profile_cmd("read_setting", upgraded_app_dir, upgraded_data_dir, active_env)
            res_post_new_setting: Optional[Dict[str, Any]] = None
            if has_new_setting_cmds:
                res_post_new_setting = run_profile_cmd("read_new_setting", upgraded_app_dir, upgraded_data_dir, active_env)

            writes_ok = (
                not res_new_add["launch_error"]
                and res_new_add["returncode"] == 0
                and (
                    not has_new_setting_cmds
                    or (res_ns_set is not None and not res_ns_set["launch_error"] and res_ns_set["returncode"] == 0)
                )
            )
            old_rec_retained = (
                not res_post_records["launch_error"]
                and res_post_records["returncode"] == 0
                and record_matches(res_post_records["stdout"], synth_rec_1_id, synth_rec_1_text)
            )
            new_rec_persisted = (
                not res_post_records["launch_error"]
                and res_post_records["returncode"] == 0
                and record_matches(res_post_records["stdout"], synth_rec_2_id, synth_rec_2_text)
            )
            expected_old_setting_after = (
                synth_new_setting_val
                if (has_new_setting_cmds and synth_new_setting_key == synth_setting_key)
                else synth_setting_val
            )
            old_setting_retained = (
                not res_post_old_setting["launch_error"]
                and res_post_old_setting["returncode"] == 0
                and setting_matches(res_post_old_setting["stdout"], synth_setting_key, expected_old_setting_after)
            )
            new_setting_persisted = (
                not has_new_setting_cmds
                or (
                    res_post_new_setting is not None
                    and not res_post_new_setting["launch_error"]
                    and res_post_new_setting["returncode"] == 0
                    and setting_matches(res_post_new_setting["stdout"], synth_new_setting_key, synth_new_setting_val)
                )
            )

            new_write_ok = (
                writes_ok
                and old_rec_retained
                and new_rec_persisted
                and old_setting_retained
                and new_setting_persisted
            )
            if not new_write_ok:
                lost_old_after_write = (
                    writes_ok
                    and new_rec_persisted
                    and new_setting_persisted
                    and (not old_rec_retained or not old_setting_retained)
                )
                reason_code = "OLD_DATA_LOST_AFTER_NEW_WRITE" if lost_old_after_write else "NEW_WRITE_FAILED"
                steps.append(
                    StepRecord(
                        step_id="NEW_WRITE_AND_VERIFY",
                        phase="Post-Upgrade Verification",
                        title="Create new record & modify setting in new version, then re-read old & new data",
                        expected=(
                            f"Fresh processes read back old record '{synth_rec_1_id}', old setting "
                            f"'{synth_setting_key}={expected_old_setting_after}', new record '{synth_rec_2_id}', "
                            + (
                                f"and new setting '{synth_new_setting_key}={synth_new_setting_val}'."
                                if has_new_setting_cmds
                                else "."
                            )
                        ),
                        actual=(
                            f"Post-write verification failed: old_record_retained={old_rec_retained}, "
                            f"old_setting_retained={old_setting_retained} (stdout={res_post_old_setting['stdout']!r}), "
                            f"new_record_persisted={new_rec_persisted}, new_setting_persisted={new_setting_persisted}."
                        ),
                        status="FAIL",
                        reason_code=reason_code,
                        evidence={
                            "create_record_2": res_new_add,
                            "set_new_setting": res_ns_set,
                            "read_records_after_writes": res_post_records,
                            "read_old_setting_after_writes": res_post_old_setting,
                            "read_new_setting_after_writes": res_post_new_setting,
                            "old_record_retained": old_rec_retained,
                            "old_setting_retained": old_setting_retained,
                            "new_record_persisted": new_rec_persisted,
                            "new_setting_persisted": new_setting_persisted,
                        },
                    )
                )
            else:
                steps.append(
                    StepRecord(
                        step_id="NEW_WRITE_AND_VERIFY",
                        phase="Post-Upgrade Verification",
                        title="Create new record & modify setting in new version, then re-read old & new data",
                        expected=(
                            f"Fresh processes read back old record '{synth_rec_1_id}', old setting "
                            f"'{synth_setting_key}={expected_old_setting_after}', new record '{synth_rec_2_id}', "
                            + (
                                f"and new setting '{synth_new_setting_key}={synth_new_setting_val}'."
                                if has_new_setting_cmds
                                else "."
                            )
                        ),
                        actual=(
                            f"Confirmed via fresh processes: retained old '{synth_rec_1_id}' & "
                            f"'{synth_setting_key}={expected_old_setting_after}', persisted new '{synth_rec_2_id}'"
                            + (
                                f" & '{synth_new_setting_key}={synth_new_setting_val}'."
                                if has_new_setting_cmds
                                else "."
                            )
                        ),
                        status="PASS",
                    )
                )

    # --- STEP 14: Independent-directory rollback using pre-upgrade backup ---
    try:
        app_child(work_dir, "rollback-old")
        if rollback_app_dir.exists():
            raise ValueError("Rollback directory must be new.")
        verify_package_unchanged("old", old_zip)
        safe_extract_zip(old_zip, rollback_app_dir, strip_single_root=strip_single_root)

        rollback_env: Dict[str, str] = {}
        if isolation_mode == "portable_dir":
            rollback_data_dir = app_child(rollback_app_dir, rel_data)
        elif isolation_mode == "env_var":
            rollback_data_dir = (work_dir / "rollback-data").resolve()
            rollback_env[str(isolation_cfg["env_var"])] = str(rollback_data_dir)
        else:
            rollback_data_dir = (work_dir / "rollback-data").resolve()

        reject_linked_tree(backup_dir)
        if snapshot_directory(backup_dir) != backup_snapshot:
            raise RuntimeError("Pre-upgrade backup has changed.")
        reject_linked_tree(rollback_data_dir)
        if not is_path_within(rollback_data_dir, rollback_app_dir if isolation_mode == "portable_dir" else work_dir):
            raise ValueError("Rollback data directory escapes its workspace.")
        if rollback_data_dir.exists():
            shutil.rmtree(rollback_data_dir)
        shutil.copytree(backup_dir, rollback_data_dir)
        restored_snapshot = snapshot_directory(rollback_data_dir)
        if restored_snapshot != backup_snapshot:
            raise RuntimeError("Restored rollback data hashes do not match pre-upgrade backup.")

        steps.append(
            StepRecord(
                step_id="ROLLBACK_RESTORE_INDEPENDENT_DIR",
                phase="Rollback Verification",
                title="Restore old version and pre-upgrade backup into independent directory",
                expected="Old ZIP extracted into a separate directory and pre-upgrade backup restored with matching hashes.",
                actual=f"Restored old version into {rollback_app_dir} and {len(restored_snapshot)} backup file(s) into {rollback_data_dir}.",
                status="PASS",
            )
        )
    except Exception as exc:
        steps.append(
            StepRecord(
                step_id="ROLLBACK_RESTORE_INDEPENDENT_DIR",
                phase="Rollback Verification",
                title="Restore old version and pre-upgrade backup into independent directory",
                expected="Clean independent rollback restore.",
                actual=f"Rollback restore failed: {exc}",
                status="FAIL",
                reason_code="ROLLBACK_RESTORE_FAILED",
                evidence={"error": str(exc)},
            )
        )
        return finalize_result()

    # Launch rolled-back old version & verify version, original record, original setting, no post-upgrade leak
    res_rb_ver = run_profile_cmd("version", rollback_app_dir, rollback_data_dir, rollback_env)
    if res_rb_ver["launch_error"] or res_rb_ver["returncode"] != 0:
        steps.append(
            StepRecord(
                step_id="ROLLBACK_LAUNCH_AND_VERSION",
                phase="Rollback Verification",
                title="Verify rolled-back old version launches and reports old version",
                expected=f"Exit code 0 and version '{expected_old_ver}'.",
                actual=f"Failed to launch rolled-back old version: {res_rb_ver['launch_error'] or res_rb_ver['stderr']}",
                status="FAIL",
                reason_code="ROLLBACK_LAUNCH_FAILED",
                evidence=res_rb_ver,
            )
        )
        return finalize_result()

    observed_versions["rollback"] = res_rb_ver["stdout"]
    if not version_matches(res_rb_ver["stdout"], expected_old_ver):
        steps.append(
            StepRecord(
                step_id="ROLLBACK_LAUNCH_AND_VERSION",
                phase="Rollback Verification",
                title="Verify rolled-back old version launches and reports old version",
                expected=f"Reported version equals '{expected_old_ver}'.",
                actual=f"Reported '{res_rb_ver['stdout']}' (expected '{expected_old_ver}').",
                status="FAIL",
                reason_code="ROLLBACK_VERSION_MISMATCH",
                evidence=res_rb_ver,
            )
        )
    else:
        steps.append(
            StepRecord(
                step_id="ROLLBACK_LAUNCH_AND_VERSION",
                phase="Rollback Verification",
                title="Verify rolled-back old version launches and reports old version",
                expected=f"Exit code 0 and version '{expected_old_ver}'.",
                actual=f"Exit code 0; reported '{res_rb_ver['stdout']}'.",
                status="PASS",
            )
        )

    res_rb_rec = run_profile_cmd("read_records", rollback_app_dir, rollback_data_dir, rollback_env)
    rb_has_rec1 = (
        res_rb_rec["returncode"] == 0
        and record_matches(res_rb_rec["stdout"], synth_rec_1_id, synth_rec_1_text)
    )
    rb_leaks_rec2 = not record_absent(res_rb_rec["stdout"], synth_rec_2_id)
    if not rb_has_rec1 or rb_leaks_rec2:
        steps.append(
            StepRecord(
                step_id="ROLLBACK_VERIFY_RECORD",
                phase="Rollback Verification",
                title="Verify rolled-back old version restores original record cleanly",
                expected=f"Original record '{synth_rec_1_id}' present; post-upgrade record '{synth_rec_2_id}' absent.",
                actual=f"has_rec1={rb_has_rec1}, leaks_post_upgrade_rec2={rb_leaks_rec2}; stdout={res_rb_rec['stdout']!r}",
                status="FAIL",
                reason_code="ROLLBACK_RECORD_MISMATCH",
                evidence=res_rb_rec,
            )
        )
    else:
        steps.append(
            StepRecord(
                step_id="ROLLBACK_VERIFY_RECORD",
                phase="Rollback Verification",
                title="Verify rolled-back old version restores original record cleanly",
                expected=f"Original record '{synth_rec_1_id}' present; post-upgrade record '{synth_rec_2_id}' absent.",
                actual=f"Restored '{synth_rec_1_id}' cleanly with zero post-upgrade data leakage.",
                status="PASS",
            )
        )

    res_rb_cfg = run_profile_cmd("read_setting", rollback_app_dir, rollback_data_dir, rollback_env)
    rb_cfg_ok = res_rb_cfg["returncode"] == 0 and setting_matches(res_rb_cfg["stdout"], synth_setting_key, synth_setting_val)
    if not rb_cfg_ok:
        steps.append(
            StepRecord(
                step_id="ROLLBACK_VERIFY_SETTING",
                phase="Rollback Verification",
                title="Verify rolled-back old version restores original setting",
                expected=f"Original setting {synth_setting_key}={synth_setting_val} restored.",
                actual=f"Setting mismatch! Exit {res_rb_cfg['returncode']}; stdout={res_rb_cfg['stdout']!r}",
                status="FAIL",
                reason_code="ROLLBACK_SETTING_MISMATCH",
                evidence=res_rb_cfg,
            )
        )
    else:
        steps.append(
            StepRecord(
                step_id="ROLLBACK_VERIFY_SETTING",
                phase="Rollback Verification",
                title="Verify rolled-back old version restores original setting",
                expected=f"Original setting {synth_setting_key}={synth_setting_val} restored.",
                actual=f"Confirmed restored setting: '{res_rb_cfg['stdout']}'.",
                status="PASS",
            )
        )

    return finalize_result()


def _sanitize_obj(obj: Any, work_dir: Path) -> Any:
    if isinstance(obj, str):
        return sanitize_text_paths(obj, work_dir)
    if isinstance(obj, list):
        return [_sanitize_obj(x, work_dir) for x in obj]
    if isinstance(obj, dict):
        return {k: _sanitize_obj(v, work_dir) for k, v in obj.items()}
    return obj


def render_markdown_report(result: Dict[str, Any]) -> str:
    verdict = result["verdict"]
    verdict_zh = {"PASS": "通过 (PASS)", "FAIL": "失败 (FAIL)", "UNVERIFIED": "未验证 (UNVERIFIED)"}.get(
        verdict, verdict
    )
    env = result["environment"]
    exp_v = result["expected_versions"]
    obs_v = result["observed_versions"]
    pkgs = result["packages"]
    docs = result["documentation"]
    steps = result["steps"]

    lines: List[str] = []
    lines.append(f"# Windows 免安装软件升级与回滚验收报告 — {result['app_name']}")
    lines.append("")
    lines.append(f"- **最终结论 (Verdict)**: `{verdict}` — {verdict_zh}")
    lines.append(f"- **执行时间**: `{result['generated_at_local']}` (`{result['generated_at_utc']}`)")
    lines.append(
        f"- **目标版本**: `{exp_v.get('old') or '未提供'}` → `{exp_v.get('new') or '未提供'}`"
    )
    lines.append(
        f"- **实测版本**: 旧版 `{obs_v.get('old') or '未验证'}` / 新版 `{obs_v.get('new') or '未验证'}` / 回滚旧版 `{obs_v.get('rollback') or '未验证'}`"
    )
    lines.append(f"- **运行环境**: `{env.get('os')}` | Python `{env.get('python')}` | PowerShell `{env.get('powershell')}`")
    lines.append(
        f"- **临时解压目录**: `{env.get('work_dir')}`"
        + ("（含中文与空格路径）" if env.get("work_dir_has_non_ascii_and_spaces") else "")
    )
    lines.append(
        f"- **隔离策略**: `{result['isolation']['mode']}` — {result['isolation']['host_data_policy']}"
    )
    lines.append("")

    lines.append("## 1. 安装包来源与官方校验值")
    lines.append("")
    lines.append("| 角色 | 来源类型 | 来源路径 / URL | 官方校验值 (SHA-256) | 实测校验值 (SHA-256) | 校验结果 |")
    lines.append("|---|---|---|---|---|---|")
    for role in ("old", "new"):
        p = pkgs[role]
        src_disp = f"`{p['source']}`" if p["source"] else "`(未提供)`"
        exp_sha = f"`{p['expected_sha256']}`" if p.get("expected_sha256") else "未提供"
        act_sha = f"`{p['actual_sha256']}`" if p.get("actual_sha256") else "未计算"
        lines.append(
            f"| `{role}` | `{p['source_type']}` | {src_disp} | {exp_sha} | {act_sha} | `{p['checksum_status']}` |"
        )
    lines.append("")

    lines.append("## 2. 项目文档解析摘要")
    lines.append("")
    inspected = docs.get("files_inspected") or []
    lines.append(f"- **已读取文档**: {', '.join(f'`{f}`' for f in inspected) if inspected else '无（未进入解压阶段或未内置文档）'}")
    lines.append(f"- **升级方式**: `{result['upgrade']['method']}`（保留路径: `{', '.join(result['upgrade'].get('preserve_paths') or []) or '独立数据目录'}`）")
    if docs.get("unisolatable_hits"):
        lines.append("- **文档隔离风险命中**:")
        for hit in docs["unisolatable_hits"]:
            lines.append(f"  - `{hit}`")
    lines.append("")

    lines.append("## 3. 验收步骤明细")
    lines.append("")
    lines.append("| Step ID | 阶段 | 测试步骤 | 预期结果 | 实测结果 | 状态 |")
    lines.append("|---|---|---|---|---|---|")
    for s in steps:
        exp_cell = str(s["expected"]).replace("|", "\\|").replace("\n", " ")
        act_cell = str(s["actual"]).replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| `{s['step_id']}` | {s['phase']} | {s['title']} | {exp_cell} | {act_cell} | **{s['status']}** |"
        )
    lines.append("")

    problem_steps = [s for s in steps if s["status"] in {"FAIL", "UNVERIFIED"}]
    lines.append("## 4. 失败证据与未验证项说明")
    lines.append("")
    if not problem_steps:
        lines.append("本次验收无失败项或未验证项；所有升级保留与独立目录回滚检查均已实测通过。")
    else:
        for s in problem_steps:
            lines.append(f"### `{s['step_id']}` — {s['title']} (`{s['status']}`)")
            lines.append("")
            if s.get("reason_code"):
                lines.append(f"- **归类原因**: `{s['reason_code']}`")
            lines.append(f"- **预期结果**: {s['expected']}")
            lines.append(f"- **实测结果**: {s['actual']}")
            if s.get("evidence"):
                lines.append("- **证据详情**:")
                lines.append("```json")
                lines.append(json.dumps(s["evidence"], ensure_ascii=False, indent=2))
                lines.append("```")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def cmd_inspect(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="win-portable-inspect-") as tmp:
        tmp_path = Path(tmp)
        src = args.zip
        if is_url(src):
            ok, msg = validate_trusted_github_release_url(src)
            if not ok:
                print(json.dumps({"error": msg, "trusted": False}, ensure_ascii=False, indent=2))
                return 2
            zip_path = download_trusted_github_asset(src, tmp_path / "dl")
        else:
            zip_path = Path(src).resolve()
            if not zip_path.is_file():
                print(json.dumps({"error": f"File not found: {src}"}, ensure_ascii=False, indent=2))
                return 2

        extract_dir = tmp_path / "extracted"
        files = safe_extract_zip(zip_path, extract_dir, strip_single_root=not args.no_strip_root)
        docs = _public_doc_summary(inspect_docs_in_dir(extract_dir))
        executables = [f for f in files if f.lower().endswith((".exe", ".cmd", ".bat", ".ps1"))]
        out = {
            "zip_name": zip_path.name,
            "sha256": sha256_file(zip_path),
            "file_count": len(files),
            "executables": executables,
            "documentation": docs,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0


def cmd_verify_checksum(args: argparse.Namespace) -> int:
    target = Path(args.file).resolve()
    if not target.is_file():
        print(json.dumps({"status": "UNVERIFIED", "error": f"File not found: {args.file}"}, ensure_ascii=False))
        return 2
    actual = sha256_file(target)
    expected = args.expected.strip().lower() if args.expected else None
    if not expected and args.checksum_file:
        with tempfile.TemporaryDirectory(prefix="win-portable-cs-") as tmp:
            mapping, _ = load_checksums(args.checksum_file, Path(tmp))
            expected = mapping.get(target.name.lower()) or mapping.get("*")
    if not expected:
        print(json.dumps({"status": "NOT_PROVIDED", "file": target.name, "actual_sha256": actual}, ensure_ascii=False))
        return 0
    matched = actual == expected
    print(
        json.dumps(
            {
                "status": "VERIFIED" if matched else "MISMATCH",
                "file": target.name,
                "expected_sha256": expected,
                "actual_sha256": actual,
            },
            ensure_ascii=False,
        )
    )
    return 0 if matched else 1


def cmd_render_report(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    md = render_markdown_report(data)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
    else:
        sys.stdout.write(md)
    return 0


def _build_profile_load_error_result(
    profile_path: str,
    error_message: str,
    expected_format: str,
    work_dir_override: Optional[str],
    simulate_platform: Optional[str],
    sanitize_paths: bool,
) -> Dict[str, Any]:
    effective_platform = simulate_platform or sys.platform
    work_dir = Path(work_dir_override).resolve() if work_dir_override else Path.cwd()
    step = StepRecord(
        step_id="PROFILE_VALIDATION",
        phase="Configuration & Profile",
        title="Load and validate verification profile JSON",
        expected=f"Valid verification profile file ({expected_format}).",
        actual=error_message,
        status="FAIL",
        reason_code="INVALID_PROFILE_PARAMETER",
        evidence={
            "field": "profile",
            "profile_path": profile_path,
            "expected_format": expected_format,
            "error": error_message,
        },
    )
    result: Dict[str, Any] = {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "generated_at_local": local_now_iso(),
        "app_name": "Invalid Verification Profile",
        "verdict": "FAIL",
        "expected_versions": {"old": "", "new": ""},
        "observed_versions": {"old": None, "new": None, "rollback": None},
        "environment": {
            "platform": sys.platform,
            "simulated_platform": simulate_platform,
            "os": platform.platform(),
            "python": platform.python_version(),
            "powershell": get_powershell_version() if effective_platform == "win32" else "N/A (non-Windows)",
            "work_dir": str(work_dir),
            "work_dir_has_non_ascii_and_spaces": (
                any(ord(ch) > 127 for ch in str(work_dir)) and (" " in str(work_dir))
            ),
            "auto_created_workdir": False,
        },
        "isolation": {
            "mode": "unknown",
            "config": {},
            "host_data_policy": "Profile validation failed before extraction or execution.",
        },
        "upgrade": {"method": "unknown", "preserve_paths": []},
        "packages": {
            "old": dataclasses.asdict(PackageProvenance(role="old", source="", source_type="missing")),
            "new": dataclasses.asdict(PackageProvenance(role="new", source="", source_type="missing")),
        },
        "documentation": {"files_inspected": [], "unisolatable_hits": [], "hints": {}},
        "new_documentation": {"files_inspected": [], "unisolatable_hits": [], "hints": {}},
        "synthetic_data": {},
        "steps": [dataclasses.asdict(step)],
    }
    if sanitize_paths:
        result = _sanitize_obj(result, work_dir)
    return result


def cmd_run(args: argparse.Namespace) -> int:
    p_path = Path(args.profile)
    if not p_path.is_file():
        result = _build_profile_load_error_result(
            profile_path=str(args.profile),
            error_message=f"Invalid profile parameter 'profile': file not found ({args.profile}); expected existing UTF-8 JSON object file.",
            expected_format="existing UTF-8 JSON object file",
            work_dir_override=args.work_dir,
            simulate_platform=args.simulate_platform,
            sanitize_paths=args.sanitize_paths,
        )
    else:
        try:
            profile = json.loads(p_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            result = _build_profile_load_error_result(
                profile_path=str(args.profile),
                error_message=f"Invalid profile parameter 'profile': failed to parse JSON ({exc}); expected valid UTF-8 JSON object ({{...}}).",
                expected_format="valid UTF-8 JSON object ({...})",
                work_dir_override=args.work_dir,
                simulate_platform=args.simulate_platform,
                sanitize_paths=args.sanitize_paths,
            )
        else:
            result = execute_verification(
                profile=profile,
                old_zip_override=args.old_zip,
                new_zip_override=args.new_zip,
                old_sha256_override=args.old_sha256,
                new_sha256_override=args.new_sha256,
                checksum_file_override=args.checksum_file,
                require_checksum=args.require_checksum,
                work_dir_override=args.work_dir,
                simulate_platform=args.simulate_platform,
                sanitize_paths=args.sanitize_paths,
            )

    if args.json_out:
        jp = Path(args.json_out)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    md = render_markdown_report(result)
    if args.report:
        rp = Path(args.report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(md, encoding="utf-8")
    else:
        sys.stdout.write(md)

    verdict = result["verdict"]
    if verdict == "PASS":
        return 0
    if verdict == "FAIL":
        return 1
    return 2  # UNVERIFIED


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_portable_upgrade.py",
        description="Verify Windows portable ZIP upgrade, data retention, and independent-directory rollback.",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_run = sub.add_parser("run", help="Run full upgrade + rollback verification from a JSON profile.")
    p_run.add_argument("--profile", required=True, help="Path to verification profile JSON.")
    p_run.add_argument("--old-zip", default=None, help="Override old ZIP path or trusted GitHub Release URL.")
    p_run.add_argument("--new-zip", default=None, help="Override new ZIP path or trusted GitHub Release URL.")
    p_run.add_argument("--old-sha256", default=None, help="Expected SHA-256 for old ZIP.")
    p_run.add_argument("--new-sha256", default=None, help="Expected SHA-256 for new ZIP.")
    p_run.add_argument("--checksum-file", default=None, help="Path or trusted GitHub Release URL to SHA256SUMS.")
    p_run.add_argument("--require-checksum", action="store_true", help="Fail if official checksum is missing.")
    p_run.add_argument("--work-dir", default=None, help="Temporary working directory (supports Unicode & spaces).")
    p_run.add_argument("--report", default=None, help="Output Markdown report file path.")
    p_run.add_argument("--json-out", default=None, help="Output structured JSON result path.")
    p_run.add_argument("--sanitize-paths", action="store_true", help="Replace host user/temp prefixes in output.")
    p_run.add_argument("--simulate-platform", default=None, help=argparse.SUPPRESS)
    p_run.set_defaults(func=cmd_run)

    p_ins = sub.add_parser("inspect", help="Safely inspect a portable ZIP and scan its docs.")
    p_ins.add_argument("--zip", required=True, help="Local ZIP path or trusted GitHub Release URL.")
    p_ins.add_argument("--no-strip-root", action="store_true", help="Do not strip a single wrapper root folder.")
    p_ins.set_defaults(func=cmd_inspect)

    p_cs = sub.add_parser("verify-checksum", help="Compute and optionally verify SHA-256 of a package.")
    p_cs.add_argument("--file", required=True, help="Local file path.")
    p_cs.add_argument("--expected", default=None, help="Expected 64-char SHA-256 hex digest.")
    p_cs.add_argument("--checksum-file", default=None, help="SHA256SUMS path or trusted GitHub Release URL.")
    p_cs.set_defaults(func=cmd_verify_checksum)

    p_rep = sub.add_parser("render-report", help="Render Markdown acceptance report from JSON result.")
    p_rep.add_argument("--input", required=True, help="Input JSON file.")
    p_rep.add_argument("--output", default=None, help="Output Markdown file (stdout if omitted).")
    p_rep.set_defaults(func=cmd_render_report)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    # Ensure UTF-8 stdout/stderr on Windows consoles
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
