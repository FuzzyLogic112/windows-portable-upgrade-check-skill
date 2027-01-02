#!/usr/bin/env python3
"""Regression tests for new-package isolation gate, post-write old-data retention, and profile validation."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_SCRIPTS = REPO_ROOT / "skills" / "windows-portable-upgrade-check" / "scripts"
ENGINE_PY = SKILL_SCRIPTS / "verify_portable_upgrade.py"
WRAPPER_PS1 = SKILL_SCRIPTS / "Invoke-PortableUpgradeCheck.ps1"
SAMPLE_BUILDER_DIR = REPO_ROOT / "examples" / "sample-app"

sys.path.insert(0, str(SKILL_SCRIPTS))
sys.path.insert(0, str(SAMPLE_BUILDER_DIR))

import build_sample_zips  # noqa: E402
import verify_portable_upgrade as engine  # noqa: E402


def _build_custom_ps1_zip(
    zip_path: Path,
    version: str,
    readme_text: str,
    wipe_old_settings_on_write: bool = False,
    marker_file_on_launch: Path | None = None,
) -> str:
    app_ps1 = build_sample_zips.build_ps1_app(version, "v2_ok")
    if marker_file_on_launch is not None:
        marker_escaped = str(marker_file_on_launch).replace("'", "''")
        app_ps1 = (
            f"[System.IO.File]::WriteAllText('{marker_escaped}', 'launched', [System.Text.UTF8Encoding]::new($false))\n"
            + app_ps1
        )
    if wipe_old_settings_on_write:
        # Fault injection: set-config overwrites settings.json with ONLY the new key, wiping old settings!
        old_block = """        $existing = Read-JsonFile $settingsPath $null
        $map = @{}
        if ($null -ne $existing) {
            foreach ($prop in $existing.PSObject.Properties) {
                $map[$prop.Name] = "$($prop.Value)"
            }
        }
        $map[$key] = "$val" """
        # Match without trailing space sensitivity
        app_ps1 = app_ps1.replace(
            """        $existing = Read-JsonFile $settingsPath $null
        $map = @{}
        if ($null -ne $existing) {
            foreach ($prop in $existing.PSObject.Properties) {
                $map[$prop.Name] = "$($prop.Value)"
            }
        }
        $map[$key] = "$val\"""",
            """        $map = @{ $key = "$val" }""",
        )
        assert "$map = @{ $key =" in app_ps1, "Failed to inject settings-wipe fault"

    files = {
        "PortableNotes.cmd": build_sample_zips.LAUNCHER_CMD,
        "app/portable_notes.ps1": app_ps1,
        "VERSION": f"{version}\n",
        "README.md": readme_text,
    }
    return build_sample_zips.write_deterministic_zip(zip_path, f"PortableNotes-{version}", files)


class TestNewIsolationPostWriteAndProfileValidation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wpuc-reg-")
        self.root = Path(self._tmp.name).resolve()
        self.samples = self.root / "samples"
        build_sample_zips.build_all_samples(self.samples)
        self.base_profile = json.loads((self.samples / "profile-ok.json").read_text(encoding="utf-8"))
        # Remove checksum_file when substituting custom synthetic new_zip packages
        self.base_profile.pop("checksum_file", None)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    @unittest.skipUnless(sys.platform == "win32", "Windows-only portable ZIP execution")
    def test_new_version_drops_isolation_skips_new_execution_and_marks_unverified(self) -> None:
        """If v1.1.0 docs explicitly drop isolation or omit confirmation of current isolation, never launch v1.1.0 -> UNVERIFIED."""
        # Case A: New version explicitly declares isolation is no longer supported
        marker_a = self.root / "new_launched_a.marker"
        new_uniso_zip = self.root / "portable-notes-1.1.0-dropped-iso.zip"
        _build_custom_ps1_zip(
            new_uniso_zip,
            version="1.1.0",
            readme_text=(
                "# PortableNotes 1.1.0\n"
                "Starting in v1.1.0, all settings are hardcoded to %APPDATA%\\PortableNotes.\n"
                "No isolation support or portable directory is available.\n"
            ),
            marker_file_on_launch=marker_a,
        )
        prof_a = dict(self.base_profile, new_zip=str(new_uniso_zip))
        res_a = engine.execute_verification(prof_a, work_dir_override=str(self.root / "run-new-uniso"))
        self.assertEqual(res_a["verdict"], "UNVERIFIED", json.dumps(res_a, ensure_ascii=False, indent=2))
        self.assertFalse(marker_a.exists(), "New version binary MUST NOT be launched when new docs drop isolation!")
        self.assertIsNone(res_a["observed_versions"]["new"])
        step_ids_a = [s["step_id"] for s in res_a["steps"]]
        self.assertNotIn("NEW_LAUNCH_AND_VERSION", step_ids_a)

        # Case B: Current config uses env_var PORTABLE_NOTES_DATA_DIR, old v1.0.0 supports it,
        # but new v1.1.0 docs omit any mention of PORTABLE_NOTES_DATA_DIR (cannot confirm isolation!)
        marker_b = self.root / "new_launched_b.marker"
        new_unconfirmed_zip = self.root / "portable-notes-1.1.0-unconfirmed-env.zip"
        _build_custom_ps1_zip(
            new_unconfirmed_zip,
            version="1.1.0",
            readme_text=(
                "# PortableNotes 1.1.0\n"
                "Run `PortableNotes.cmd --version` to check version.\n"
                "General release notes without confirming env override.\n"
            ),
            marker_file_on_launch=marker_b,
        )
        prof_b = json.loads(json.dumps(self.base_profile))
        prof_b["new_zip"] = str(new_unconfirmed_zip)
        prof_b["isolation"] = {"mode": "env_var", "env_var": "PORTABLE_NOTES_DATA_DIR"}
        prof_b["upgrade"] = {"method": "overlay_extract", "preserve_paths": []}
        res_b = engine.execute_verification(prof_b, work_dir_override=str(self.root / "run-new-unconfirmed"))
        self.assertEqual(res_b["verdict"], "UNVERIFIED", json.dumps(res_b, ensure_ascii=False, indent=2))
        self.assertFalse(marker_b.exists(), "New version binary MUST NOT be launched when isolation cannot be confirmed!")
        self.assertIsNone(res_b["observed_versions"]["new"])

    @unittest.skipUnless(sys.platform == "win32", "Windows-only portable ZIP execution")
    def test_new_write_clearing_old_setting_fails_overall_acceptance(self) -> None:
        """If v1.1.0 preserves old setting on initial read, but modifying a new setting wipes old setting, verdict MUST be FAIL."""
        buggy_new_zip = self.root / "portable-notes-1.1.0-wipe-old-setting.zip"
        _build_custom_ps1_zip(
            buggy_new_zip,
            version="1.1.0",
            readme_text=build_sample_zips.build_readme("1.1.0", "v2_ok"),
            wipe_old_settings_on_write=True,
        )
        prof = dict(self.base_profile, new_zip=str(buggy_new_zip))
        res = engine.execute_verification(prof, work_dir_override=str(self.root / "run-wipe-old-setting"))
        self.assertEqual(res["verdict"], "FAIL", json.dumps(res, ensure_ascii=False, indent=2))
        steps_by_id = {s["step_id"]: s for s in res["steps"]}
        # Initial pre-write check saw the old setting
        self.assertEqual(steps_by_id["NEW_VERIFY_OLD_SETTING"]["status"], "PASS")
        # Post-write fresh-process re-read of old record + old setting + new record + new setting caught the wipe!
        self.assertEqual(steps_by_id["NEW_WRITE_AND_VERIFY"]["status"], "FAIL")

    def test_invalid_profile_timeout_seconds_reports_field_format_and_writes_failure_report(self) -> None:
        """Invalid profile parameter like timeout_seconds='30s' must report field + expected format and emit FAIL report."""
        bad_profile = dict(self.base_profile, timeout_seconds="30s")
        bad_profile_path = self.root / "profile-bad-timeout.json"
        bad_profile_path.write_text(json.dumps(bad_profile, ensure_ascii=False, indent=2), encoding="utf-8")

        report_md = self.root / "bad-timeout-report.md"
        report_json = self.root / "bad-timeout-result.json"

        proc = subprocess.run(
            [
                sys.executable,
                str(ENGINE_PY),
                "run",
                "--profile",
                str(bad_profile_path),
                "--work-dir",
                str(self.root / "run-bad-timeout"),
                "--report",
                str(report_md),
                "--json-out",
                str(report_json),
            ],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1, engine.decode_windows_output(proc.stderr))
        self.assertTrue(report_md.is_file(), "Failure Markdown report was not generated!")
        self.assertTrue(report_json.is_file(), "Failure JSON result was not generated!")

        data = json.loads(report_json.read_text(encoding="utf-8"))
        self.assertEqual(data["verdict"], "FAIL")
        prof_steps = [s for s in data["steps"] if s["status"] == "FAIL"]
        self.assertTrue(prof_steps)
        combined_text = report_md.read_text(encoding="utf-8")
        self.assertIn("FAIL", combined_text)
        self.assertIn("timeout_seconds", combined_text)
        self.assertIn("integer", combined_text.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
