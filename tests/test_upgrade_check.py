#!/usr/bin/env python3
"""Automated test suite for windows-portable-upgrade-check-skill.

Covers deterministic sample ZIP generation, trusted GitHub Release URL checks,
SHA-256 checksum verification, Zip Slip protection, all three acceptance
scenarios (PASS, FAIL data loss, UNVERIFIED missing/unisolatable/non-Windows/
launch-failed), Chinese + spaces extraction paths, and PowerShell wrappers.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_SCRIPTS = REPO_ROOT / "skills" / "windows-portable-upgrade-check" / "scripts"
ENGINE_PY = SKILL_SCRIPTS / "verify_portable_upgrade.py"
WRAPPER_PS1 = SKILL_SCRIPTS / "Invoke-PortableUpgradeCheck.ps1"
INSTALL_PS1 = REPO_ROOT / "scripts" / "install-skill.ps1"
SAMPLE_BUILDER_DIR = REPO_ROOT / "examples" / "sample-app"

sys.path.insert(0, str(SKILL_SCRIPTS))
sys.path.insert(0, str(SAMPLE_BUILDER_DIR))

import build_sample_zips  # noqa: E402
import verify_portable_upgrade as engine  # noqa: E402


class TestPortableUpgradeCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_obj = tempfile.TemporaryDirectory(prefix="wpuc-tests-")
        cls.tmp_root = Path(cls._tmp_obj.name)
        cls.sample_dir = cls.tmp_root / "samples"
        cls.sample_summary = build_sample_zips.build_all_samples(cls.sample_dir)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_obj.cleanup()

    def test_deterministic_sample_zip_reproducibility(self) -> None:
        second_dir = self.tmp_root / "samples-repeat"
        second_summary = build_sample_zips.build_all_samples(second_dir)
        self.assertEqual(self.sample_summary["zips"], second_summary["zips"])
        self.assertEqual(len(self.sample_summary["zips"]), 4)

    def test_trusted_github_release_url_validation(self) -> None:
        ok, _ = engine.validate_trusted_github_release_url(
            "https://github.com/owner/repo/releases/download/v1.0.0/app-1.0.0-win.zip"
        )
        self.assertTrue(ok)

        bad_urls = [
            "http://github.com/owner/repo/releases/download/v1.0.0/app.zip",
            "https://evil.example.com/owner/repo/releases/download/v1.0.0/app.zip",
            "https://github.com/owner/repo/archive/refs/heads/main.zip",
            "https://user:pass@github.com/owner/repo/releases/download/v1.0.0/app.zip",
            "file:///C:/Windows/System32/cmd.exe",
        ]
        for url in bad_urls:
            valid, _ = engine.validate_trusted_github_release_url(url)
            self.assertFalse(valid, f"Expected URL to be rejected: {url}")

    def test_zip_slip_traversal_blocked(self) -> None:
        evil_zip = self.tmp_root / "zipslip.zip"
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("../escaped.txt", "malicious")
        with self.assertRaises(ValueError):
            engine.safe_extract_zip(evil_zip, self.tmp_root / "extract-target")

    def test_checksum_mismatch_fails_before_extraction(self) -> None:
        profile = json.loads((self.sample_dir / "profile-ok.json").read_text(encoding="utf-8"))
        result = engine.execute_verification(
            profile=profile,
            old_sha256_override="0" * 64,
            work_dir_override=str(self.tmp_root / "run-bad-sha"),
        )
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["packages"]["old"]["checksum_status"], "MISMATCH")
        step_ids = [s["step_id"] for s in result["steps"]]
        self.assertNotIn("EXTRACT_OLD_SAFE", step_ids)

    def test_untrusted_download_url_fails_fast(self) -> None:
        profile = json.loads((self.sample_dir / "profile-ok.json").read_text(encoding="utf-8"))
        result = engine.execute_verification(
            profile=profile,
            old_zip_override="https://untrusted.example.org/app-1.0.0.zip",
            work_dir_override=str(self.tmp_root / "run-untrusted-url"),
        )
        self.assertEqual(result["verdict"], "FAIL")
        failed = [s for s in result["steps"] if s["status"] == "FAIL"]
        self.assertEqual(failed[0]["reason_code"], "UNTRUSTED_DOWNLOAD_SOURCE")

    def test_non_windows_host_marks_unverified(self) -> None:
        profile = json.loads((self.sample_dir / "profile-ok.json").read_text(encoding="utf-8"))
        result = engine.execute_verification(
            profile=profile,
            work_dir_override=str(self.tmp_root / "run-non-win"),
            simulate_platform="linux",
        )
        self.assertEqual(result["verdict"], "UNVERIFIED")
        unv = [s for s in result["steps"] if s["status"] == "UNVERIFIED"]
        self.assertEqual(unv[0]["reason_code"], "NON_WINDOWS_ENV")

    def test_scenario_3a_missing_old_zip_marks_unverified(self) -> None:
        profile = json.loads((self.sample_dir / "profile-missing-old.json").read_text(encoding="utf-8"))
        result = engine.execute_verification(
            profile=profile,
            work_dir_override=str(self.tmp_root / "run-missing-old"),
        )
        self.assertEqual(result["verdict"], "UNVERIFIED")
        reasons = [s["reason_code"] for s in result["steps"] if s["status"] == "UNVERIFIED"]
        self.assertIn("MISSING_OLD_PACKAGE", reasons)

    def test_scenario_3b_unisolatable_config_marks_unverified(self) -> None:
        profile = json.loads((self.sample_dir / "profile-unisolatable.json").read_text(encoding="utf-8"))
        result = engine.execute_verification(
            profile=profile,
            work_dir_override=str(self.tmp_root / "run-unisolatable"),
        )
        self.assertEqual(result["verdict"], "UNVERIFIED")
        reasons = [s["reason_code"] for s in result["steps"] if s["status"] == "UNVERIFIED"]
        self.assertIn("ISOLATION_UNAVAILABLE", reasons)
        # Ensure we never launched the app
        step_ids = [s["step_id"] for s in result["steps"]]
        self.assertNotIn("OLD_LAUNCH_AND_VERSION", step_ids)
        self.assertTrue(result["documentation"]["unisolatable_hits"])

    @unittest.skipUnless(sys.platform == "win32", "Windows-only native portable app execution")
    def test_scenario_1_healthy_upgrade_and_rollback_with_chinese_and_spaces_path(self) -> None:
        cn_work_dir = self.tmp_root / "便携软件升级验收 中文 空格" / "场景一 正常升级"
        profile_path = self.sample_dir / "profile-ok.json"
        report_path = cn_work_dir / "report-ok.md"
        json_path = cn_work_dir / "result-ok.json"

        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(WRAPPER_PS1),
                "-Profile",
                str(profile_path),
                "-WorkDir",
                str(cn_work_dir),
                "-Report",
                str(report_path),
                "-JsonOut",
                str(json_path),
            ],
            capture_output=True,
            timeout=90,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Expected exit 0 (PASS), got {proc.returncode}.\nSTDOUT:\n{engine.decode_windows_output(proc.stdout)}\nSTDERR:\n{engine.decode_windows_output(proc.stderr)}",
        )
        data = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(data["verdict"], "PASS")
        self.assertTrue(data["environment"]["work_dir_has_non_ascii_and_spaces"])
        self.assertIn("1.0.0", data["observed_versions"]["old"])
        self.assertIn("1.1.0", data["observed_versions"]["new"])
        self.assertIn("1.0.0", data["observed_versions"]["rollback"])
        self.assertEqual(data["packages"]["old"]["checksum_status"], "VERIFIED")
        self.assertEqual(data["packages"]["new"]["checksum_status"], "VERIFIED")
        md = report_path.read_text(encoding="utf-8")
        self.assertIn("含中文与空格路径", md)
        self.assertIn("ROLLBACK_VERIFY_RECORD", md)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only native portable app execution")
    def test_scenario_1_env_var_isolation_mode(self) -> None:
        profile = json.loads((self.sample_dir / "profile-ok.json").read_text(encoding="utf-8"))
        profile["isolation"] = {"mode": "env_var", "env_var": "PORTABLE_NOTES_DATA_DIR"}
        profile["upgrade"] = {"method": "overlay_extract", "preserve_paths": []}
        result = engine.execute_verification(
            profile=profile,
            work_dir_override=str(self.tmp_root / "run-env-var-isolation"),
        )
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(result["isolation"]["mode"], "env_var")

    @unittest.skipUnless(sys.platform == "win32", "Windows-only native portable app execution")
    def test_scenario_2_dataloss_regression_fails_with_exact_step_and_evidence(self) -> None:
        profile = json.loads((self.sample_dir / "profile-dataloss.json").read_text(encoding="utf-8"))
        result = engine.execute_verification(
            profile=profile,
            work_dir_override=str(self.tmp_root / "run-dataloss"),
        )
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("1.1.0", result["observed_versions"]["new"])

        steps_by_id = {s["step_id"]: s for s in result["steps"]}
        self.assertEqual(steps_by_id["NEW_LAUNCH_AND_VERSION"]["status"], "PASS")
        self.assertEqual(steps_by_id["NEW_VERIFY_OLD_RECORD"]["status"], "FAIL")
        self.assertEqual(steps_by_id["NEW_VERIFY_OLD_RECORD"]["reason_code"], "DATA_LOSS_AFTER_UPGRADE")
        self.assertIn("data_dir_diff_vs_pre_upgrade", steps_by_id["NEW_VERIFY_OLD_RECORD"]["evidence"])
        self.assertEqual(steps_by_id["NEW_VERIFY_OLD_SETTING"]["status"], "PASS")
        # Independent rollback should still recover original record!
        self.assertEqual(steps_by_id["ROLLBACK_VERIFY_RECORD"]["status"], "PASS")
        self.assertEqual(steps_by_id["ROLLBACK_VERIFY_SETTING"]["status"], "PASS")

    @unittest.skipUnless(sys.platform == "win32", "Windows-only native portable app execution")
    def test_unlaunchable_binary_marks_unverified(self) -> None:
        profile = json.loads((self.sample_dir / "profile-ok.json").read_text(encoding="utf-8"))
        profile["commands"]["version"] = ["{app_dir}\\NonExistentApp.exe", "--version"]
        result = engine.execute_verification(
            profile=profile,
            work_dir_override=str(self.tmp_root / "run-unlaunchable"),
        )
        self.assertEqual(result["verdict"], "UNVERIFIED")
        steps_by_id = {s["step_id"]: s for s in result["steps"]}
        self.assertEqual(steps_by_id["OLD_LAUNCH_AND_VERSION"]["status"], "UNVERIFIED")
        self.assertEqual(steps_by_id["OLD_LAUNCH_AND_VERSION"]["reason_code"], "APP_LAUNCH_FAILED")

    def test_inspect_and_verify_checksum_cli_subcommands(self) -> None:
        old_zip = self.sample_dir / "portable-notes-1.0.0-win.zip"
        cs_file = self.sample_dir / "SHA256SUMS.txt"

        p1 = subprocess.run(
            [sys.executable, str(ENGINE_PY), "inspect", "--zip", str(old_zip)],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(p1.returncode, 0)
        inspected = json.loads(engine.decode_windows_output(p1.stdout))
        self.assertIn("PortableNotes.cmd", inspected["executables"])
        self.assertIn("README.md", inspected["documentation"]["files_inspected"])

        p2 = subprocess.run(
            [
                sys.executable,
                str(ENGINE_PY),
                "verify-checksum",
                "--file",
                str(old_zip),
                "--checksum-file",
                str(cs_file),
            ],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(p2.returncode, 0)
        cs_out = json.loads(engine.decode_windows_output(p2.stdout))
        self.assertEqual(cs_out["status"], "VERIFIED")

    @unittest.skipUnless(sys.platform == "win32", "Windows PowerShell installer test")
    def test_install_skill_script_custom_target(self) -> None:
        custom_dest = self.tmp_root / "installed-skill-target" / "windows-portable-upgrade-check"
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(INSTALL_PS1),
                "-Target",
                "custom",
                "-Destination",
                str(custom_dest),
                "-Force",
            ],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, engine.decode_windows_output(proc.stderr))
        self.assertTrue((custom_dest / "SKILL.md").is_file())
        self.assertTrue((custom_dest / "scripts" / "verify_portable_upgrade.py").is_file())
        self.assertTrue((custom_dest / "references" / "report-template.md").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
