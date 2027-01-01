"""Regression tests with generated two-version notes apps, no real user data."""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "skills/windows-portable-upgrade-check/scripts"
sys.path.insert(0, str(SCRIPT))
import verify_portable_upgrade as engine

SOURCE = '''
from pathlib import Path
import json, sys
here = Path(__file__).parent
info = json.loads((here / 'release.json').read_text())
root = here / info['data']
root.mkdir(parents=True, exist_ok=True)
a = sys.argv[1:]
def read(n):
    p = root / (n + '.json')
    return json.loads(p.read_text(encoding='utf8')) if p.exists() else {}
def write(n, p):
    (root / (n + '.json')).write_text(json.dumps(p, ensure_ascii=False), encoding='utf8')
if a[0] == '--version':
    print(info['version'])
elif a[0] == 'add-note':
    n = read('notes')
    n[a[2]] = '' if info['mode'] == 'omit_body' else a[4]
    write('notes', n)
elif a[0] == 'list-notes':
    print(json.dumps(read('notes'), ensure_ascii=False))
elif a[0] == 'set-config':
    n = read('settings')
    n[a[2]] = a[4]
    write('settings', n)
elif a[0] == 'get-config':
    print(read('settings').get(a[2], ''))
'''


class TestVerificationIntegrity(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="portable 测试 ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.old = self.root / "v1.zip"
        self.new = self.root / "v2.zip"

    def make_zip(self, target, version, data, mode="healthy", factory=False):
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("Notes/notes.py", SOURCE)
            archive.writestr("Notes/release.json", json.dumps(dict(version=version, data=data, mode=mode)))
            archive.writestr("Notes/README.md", "Portable notes demo, synthetic isolated local records.")
            archive.writestr("Notes/profiles/obsolete.txt", "old app file")
            if factory:
                archive.writestr("Notes/" + data + "/settings.json", '{"theme":"factory"}')

    def profile(self, data="data", method="replace_app_keep_data", new_version="1.1.0", mode="healthy", factory=False):
        self.make_zip(self.old, "1.0.0", data)
        self.make_zip(self.new, new_version, data, mode, factory)
        prefix = [sys.executable, "{app_dir}/notes.py"]
        def command(*args):
            return prefix + list(args)
        return {
            "old_zip": str(self.old), "new_zip": str(self.new),
            "old_version": "1.0.0", "new_version": "1.1.0",
            "isolation": {"mode": "portable_dir", "relative_data_dir": data},
            "upgrade": {"method": method, "preserve_paths": [data]},
            "synthetic_data": {"record_1_text": "升级前记录", "record_2_text": "升级后记录"},
            "commands": {
                "version": command("--version"),
                "create_record_1": command("add-note", "--id", "{record_1_id}", "--text", "{record_1_text}"),
                "create_record_2": command("add-note", "--id", "{record_2_id}", "--text", "{record_2_text}"),
                "read_records": command("list-notes"),
                "set_setting": command("set-config", "--key", "{setting_key}", "--value", "{setting_value}"),
                "read_setting": command("get-config", "--key", "{setting_key}"),
                "set_new_setting": command("set-config", "--key", "{new_setting_key}", "--value", "{new_setting_value}"),
                "read_new_setting": command("get-config", "--key", "{new_setting_key}"),
            },
        }

    def execute(self, profile, path="run", **kw):
        # Non-Windows runs use platform-independent fixture apps; reports must remain UNVERIFIED.
        return engine.execute_verification(profile, work_dir_override=str(self.root / path),
                                           simulate_platform="win32", **kw)

    def success_expectation(self, result):
        self.assertEqual(result["verdict"], "PASS" if sys.platform == "win32" else "UNVERIFIED")
        self.assertEqual([s for s in result["steps"] if s["status"] == "FAIL"], [])
        self.assertTrue(any(s["step_id"] == "ROLLBACK_VERIFY_SETTING" and s["status"] == "PASS"
                            for s in result["steps"]))

    def test_nested_preserve_all_methods_real_cli(self):
        for method in ("replace_app_keep_data", "overlay_extract", "side_by_side_copy_data"):
            with self.subTest(method=method):
                p = self.profile(data="profiles/default", method=method, factory=True)
                config = self.root / "profile.json"
                config.write_text(json.dumps(p), encoding="utf8")
                result_path = self.root / (method + ".json")
                proc = subprocess.run([sys.executable, str(SCRIPT / "verify_portable_upgrade.py"),
                                       "run", "--profile", str(config), "--work-dir", str(self.root / method),
                                       "--json-out", str(result_path), "--simulate-platform", "win32"],
                                      capture_output=True)
                result = json.loads(result_path.read_text(encoding="utf8"))
                self.success_expectation(result)
                self.assertEqual(proc.returncode, 0 if sys.platform == "win32" else 2)
                directory = "active-app-new" if method == "side_by_side_copy_data" else "active-app"
                saved = json.loads((self.root / method / directory / "profiles/default/settings.json").read_text(encoding="utf8"))
                self.assertEqual(saved["theme"], "high-contrast")

    def test_preserved_ancestor_and_similar_sibling(self):
        self.profile(data="profiles/default", factory=True)
        app = self.root / "old-app"
        engine.safe_extract_zip(self.old, app)
        note = app / "profiles/default/note.txt"
        note.parent.mkdir(parents=True)
        note.write_text("keep", encoding="utf8")
        sibling = app / "profiles/default-other/obsolete.txt"
        sibling.parent.mkdir(parents=True)
        sibling.write_text("obsolete", encoding="utf8")
        engine.apply_documented_upgrade(self.new, app, self.root, "replace_app_keep_data",
                                        ["./profiles/default/", "profiles/default/note.txt"])
        self.assertEqual(note.read_text(encoding="utf8"), "keep")
        self.assertFalse(sibling.exists())

    def test_new_body_missing_detected(self):
        result = self.execute(self.profile(mode="omit_body"))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("NEW_WRITE_FAILED", [s["reason_code"] for s in result["steps"]])

    def test_exact_record_identity_and_settings(self):
        self.assertTrue(engine.record_matches("id: correct", "id", "correct"))
        self.assertTrue(engine.record_matches('{"records":[{"id":"id","text":"correct"}]}', "id", "correct"))
        self.assertFalse(engine.record_matches("id: other\nanother: correct", "id", "correct"))
        self.assertFalse(engine.record_matches("id-extended: correct", "id", "correct"))
        self.assertFalse(engine.record_matches("id: correct\nid: wrong", "id", "correct"))
        self.assertFalse(engine.setting_matches("theme=high-contrast-old", "theme", "high-contrast"))

    def test_version_exact(self):
        result = self.execute(self.profile(new_version="11.1.0"))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("NEW_VERSION_MISMATCH", [s["reason_code"] for s in result["steps"]])
        self.assertTrue(engine.version_matches("PortableNotes 1.1.0", "1.1.0"))
        self.assertFalse(engine.version_matches("1.1.0-beta", "1.1.0"))
        self.assertFalse(engine.version_matches("1.1.00", "1.1.0"))

    def test_same_basename_downloads(self):
        p = self.profile()
        old_url = "https://github.com/example/notes/releases/download/v1.0.0/portable-windows.zip"
        new_url = "https://github.com/example/notes/releases/download/v1.1.0/portable-windows.zip"
        content = {old_url: self.old.read_bytes(), new_url: self.new.read_bytes()}
        class Transport:
            def open(self, req, timeout):
                return io.BytesIO(content[req.full_url])
        with patch.object(engine.urllib.request, "build_opener", return_value=Transport()):
            result = self.execute(p, old_zip_override=old_url, new_zip_override=new_url,
                                  old_sha256_override=hashlib.sha256(content[old_url]).hexdigest(),
                                  new_sha256_override=hashlib.sha256(content[new_url]).hexdigest())
        self.success_expectation(result)
        self.assertNotEqual(result["packages"]["old"]["resolved_path"], result["packages"]["new"]["resolved_path"])
        self.assertEqual(result["observed_versions"]["old"], "1.0.0")

    def test_package_recheck_before_use(self):
        # Mutate only the generated ZIP *after* the initial digest, and let
        # production hashing read the changed bytes on recheck. Physical file
        # identity is needed on Windows because tempfile paths can use short
        # names or other aliases while the engine resolves the package path.
        for package, change_after, reason_step in (
            ("old", 1, "CHECKSUM_OLD_RECHECK"),
            ("new", 1, "CHECKSUM_NEW_RECHECK"),
            ("old", 2, "CHECKSUM_OLD_RECHECK"),  # independent rollback extraction
        ):
            with self.subTest(package=package, change_after=change_after):
                p = self.profile()
                target = self.old if package == "old" else self.new
                expected = engine.sha256_file(target)
                original = engine.sha256_file
                count = 0
                changed = []
                def digest(path):
                    nonlocal count
                    result = original(path)
                    if Path(path).samefile(target):
                        count += 1
                        if count == change_after:
                            with zipfile.ZipFile(target, "a") as archive:
                                archive.writestr("Notes/late-change.txt", "Synthetic local package change")
                            changed.append(True)
                    return result
                with patch.object(engine, "sha256_file", side_effect=digest):
                    result = self.execute(p, path=f"run-{package}-{change_after}",
                                          **{f"{package}_sha256_override": expected})
                self.assertEqual(changed, [True], "Fixture did not modify the intended package")
                self.assertGreaterEqual(count, change_after + 1, "Expected another real digest before extraction")
                self.assertNotEqual(original(target), expected)
                self.assertEqual(result["verdict"], "FAIL")
                steps = {s["step_id"]: s for s in result["steps"]}
                self.assertEqual(steps[f"CHECKSUM_{package.upper()}_VERIFY"]["status"], "PASS")
                self.assertEqual(steps[reason_step]["reason_code"], "PACKAGE_CHANGED_AFTER_VERIFICATION")
                self.assertEqual(steps[reason_step]["status"], "FAIL")

    def test_workdir_not_reusable(self):
        p = self.profile()
        self.success_expectation(self.execute(p))
        note = self.root / "run/active-app/data/notes.json"
        before = note.read_bytes()
        result = self.execute(p)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("WORKDIR_NOT_EMPTY_OR_INVALID", [s["reason_code"] for s in result["steps"]])
        self.assertEqual(note.read_bytes(), before)

    def test_invalid_relative_configuration_is_rejected(self):
        # Reject malformed config before extraction/launch; use no external directory.
        p = self.profile()
        for i, invalid in enumerate(("", ".", str(self.root / "nonportable"))):
            p["upgrade"]["preserve_paths"] = [invalid]
            result = self.execute(p, path=f"run-{i}")
            self.assertEqual(result["verdict"], "UNVERIFIED")
            self.assertNotIn("EXTRACT_OLD_SAFE", [s["step_id"] for s in result["steps"]])

    def test_copy_interruption_preserves_preupgrade_backup(self):
        p = self.profile()
        copy2 = shutil.copy2
        def interrupted(src, dst, *args, **kwargs):
            if Path(src).parent.name == "_upgrade_staging" and Path(src).name == "release.json":
                raise OSError("Synthetic I/O interruption during upgrade")
            return copy2(src, dst, *args, **kwargs)
        with patch.object(engine.shutil, "copy2", side_effect=interrupted):
            result = self.execute(p)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("INTERRUPTED_UPGRADE_ROLLBACK_UNVERIFIED", [s["reason_code"] for s in result["steps"]])
        backup = self.root / "run/backups/pre-upgrade-data"
        self.assertEqual(json.loads((backup / "notes.json").read_text(encoding="utf8")),
                         {"SYNTH-REC-001": "升级前记录"})
        # Independent manual-recovery probe: fresh old app, restore generated backup and compare.
        restored = self.root / "manual-recovery"
        engine.safe_extract_zip(self.old, restored)
        shutil.copytree(backup, restored / "data")
        self.assertEqual(engine.snapshot_directory(backup), engine.snapshot_directory(restored / "data"))
        run = engine.run_app_command([sys.executable, str(restored / "notes.py"), "list-notes"], restored, {})
        self.assertTrue(engine.record_matches(run["stdout"], "SYNTH-REC-001", "升级前记录"))
