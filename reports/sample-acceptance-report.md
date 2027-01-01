# Windows 免安装软件升级与回滚实测验收报告（v0.1.0）

本报告由 `windows-portable-upgrade-check` Skill 及内置验证引擎在真实 Windows 10 环境下直接运行生成，分别记录**实际跑过的应用升级与回滚步骤**和**脚本自动化测试结果**。全程仅使用可重复构建的合成样例 ZIP 与合成测试数据，保留本机已安装软件和真实用户数据不受影响。

## 总览摘要

| 分类 | 场景 / 测试集 | 临时解压路径 | 预期结论 | 实测结论 | 退出码 |
|---|---|---|---|---|---|
| 实际应用运行 | 场景 1：正常升级 (`1.0.0 → 1.1.0`) + 独立目录回滚 | `%TEMP%\便携软件升级验收 中文 空格\run-v0.1.0`（含中文与空格） | `PASS` | **`PASS`** | `0` |
| 实际应用运行 | 场景 2：新版可启动但旧记录丢失 (`1.0.0 → 1.1.0-dataloss`) | `%TEMP%\wpuc-demo-s2-dataloss` | `FAIL`（定位失败步骤） | **`FAIL`**（`NEW_VERIFY_OLD_RECORD`） | `1` |
| 实际应用运行 | 场景 3A：缺少旧版 ZIP 包 | `%TEMP%\wpuc-demo-s3a-missing` | `UNVERIFIED` | **`UNVERIFIED`**（`MISSING_OLD_PACKAGE`） | `2` |
| 实际应用运行 | 场景 3B：文档声明固定写入 `%APPDATA%` 无法隔离 | `%TEMP%\wpuc-demo-s3b-unisolatable` | `UNVERIFIED` | **`UNVERIFIED`**（`ISOLATION_UNAVAILABLE`） | `2` |
| 脚本自动化测试 | `python -m unittest discover -s tests -v`（14 项） | 覆盖中文+空格路径、环境变量隔离、Zip Slip、URL 白名单、校验不匹配、非 Windows 门禁等 | 14/14 `OK` | **14/14 `OK`** | `0` |

---

## 第一部分：实际应用运行步骤与实测报告（Real Application Runs）

以下四份子报告由验证引擎直接运行 `PortableNotes.cmd` 生成（开启 `--sanitize-paths` 脱敏宿主机 `%TEMP%` 前缀，完整保留中文与空格子目录名、官方与实测 SHA-256 及全部步骤明细）。

### 场景 1：正常升级 + 独立目录回滚（含中文与空格解压目录，`PASS`）

### Windows 免安装软件升级与回滚验收报告 — PortableNotes (Healthy Upgrade Demo)

- **最终结论 (Verdict)**: `PASS` — 通过 (PASS)
- **执行时间**: `2027-01-01 15:18:36 +0800` (`2027-01-01T07:18:36Z`)
- **目标版本**: `1.0.0` → `1.1.0`
- **实测版本**: 旧版 `PortableNotes 1.0.0` / 新版 `PortableNotes 1.1.0` / 回滚旧版 `PortableNotes 1.0.0`
- **运行环境**: `Windows-10-10.0.19045-SP0` | Python `3.13.7` | PowerShell `5.1.19041.7940`
- **临时解压目录**: `%TEMP%\便携软件升级验收 中文 空格\run-v0.1.0`（含中文与空格路径）
- **隔离策略**: `portable_dir` — Synthetic test data only; existing installed software and real user data preserved untouched.

#### 1. 安装包来源与官方校验值

| 角色 | 来源类型 | 来源路径 / URL | 官方校验值 (SHA-256) | 实测校验值 (SHA-256) | 校验结果 |
|---|---|---|---|---|---|
| `old` | `local` | `%TEMP%\wpuc-samples\portable-notes-1.0.0-win.zip` | `85946ab6b0db43b5dbe450e39c1eb9c0057ad3d7fe0103e39e19768f13009245` | `85946ab6b0db43b5dbe450e39c1eb9c0057ad3d7fe0103e39e19768f13009245` | `VERIFIED` |
| `new` | `local` | `%TEMP%\wpuc-samples\portable-notes-1.1.0-win.zip` | `0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99` | `0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99` | `VERIFIED` |

#### 2. 项目文档解析摘要

- **已读取文档**: `README.md`, `UPGRADE.md`
- **升级方式**: `replace_app_keep_data`（保留路径: `data`）

#### 3. 验收步骤明细

| Step ID | 阶段 | 测试步骤 | 预期结果 | 实测结果 | 状态 |
|---|---|---|---|---|---|
| `PROVENANCE_CHECKSUM_LOAD` | Provenance & Checksum | Load official checksum manifest | Official checksum file parses cleanly from local path or trusted GitHub Release URL. | Loaded 4 checksum entry(ies) from %TEMP%\wpuc-samples\SHA256SUMS.txt. | **PASS** |
| `PACKAGE_OLD_ACQUIRE` | Provenance & Checksum | Acquire old version ZIP package | Existing local ZIP file for old version. | Located local ZIP portable-notes-1.0.0-win.zip (2970 bytes). | **PASS** |
| `CHECKSUM_OLD_VERIFY` | Provenance & Checksum | Verify SHA-256 checksum (old) | SHA-256 matches official checksum 85946ab6b0db43b5dbe450e39c1eb9c0057ad3d7fe0103e39e19768f13009245. | Matched: 85946ab6b0db43b5dbe450e39c1eb9c0057ad3d7fe0103e39e19768f13009245 | **PASS** |
| `PACKAGE_NEW_ACQUIRE` | Provenance & Checksum | Acquire new version ZIP package | Existing local ZIP file for new version. | Located local ZIP portable-notes-1.1.0-win.zip (2976 bytes). | **PASS** |
| `CHECKSUM_NEW_VERIFY` | Provenance & Checksum | Verify SHA-256 checksum (new) | SHA-256 matches official checksum 0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99. | Matched: 0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99 | **PASS** |
| `EXTRACT_OLD_SAFE` | Extraction & Docs | Safely extract old ZIP into temporary directory | Archive extracts cleanly into temp work dir with zero Zip Slip traversal. | Extracted 5 file(s) into %TEMP%\便携软件升级验收 中文 空格\run-v0.1.0\active-app. | **PASS** |
| `DOC_INSPECTION` | Extraction & Docs | Inspect project documentation for launch, data dir, and upgrade method | Review project docs to confirm entry point, data isolation, and documented upgrade procedure. | Inspected 2 doc file(s): README.md, UPGRADE.md | **PASS** |
| `PLATFORM_WINDOWS_CHECK` | Environment & Isolation | Verify Windows runtime environment | Native Windows (win32) runtime available. | Confirmed Windows runtime (Windows-10-10.0.19045-SP0). | **PASS** |
| `ISOLATION_PREFLIGHT` | Environment & Isolation | Verify test configuration & data isolation | Test data isolated strictly inside temporary workspace; real host user data untouched. | Isolation verified (mode=portable_dir, data_dir=%TEMP%\便携软件升级验收 中文 空格\run-v0.1.0\active-app\data). Strictly isolated inside temporary workspace. | **PASS** |
| `OLD_LAUNCH_AND_VERSION` | Old Version Baseline | Launch old version and verify reported version | Exit code 0 and version '1.0.0'. | Exit code 0; reported 'PortableNotes 1.0.0'. | **PASS** |
| `OLD_CREATE_SYNTHETIC_RECORD` | Old Version Baseline | Create synthetic test record via old version entry point | Synthetic record 'SYNTH-REC-001' written via app entry point. | Exit code 0; output: ADDED SYNTH-REC-001 | **PASS** |
| `OLD_MODIFY_SETTING` | Old Version Baseline | Modify test setting via old version entry point | Setting theme=high-contrast saved via app entry point. | Exit code 0; output: SET theme=high-contrast | **PASS** |
| `OLD_RESTART_VERIFY_RECORD` | Old Version Baseline | Restart old version and confirm synthetic record persists | Fresh process reads back 'SYNTH-REC-001' and 'Synthetic pre-upgrade note 升级前合成测试记录'. | Confirmed after restart: found 'SYNTH-REC-001'. | **PASS** |
| `OLD_RESTART_VERIFY_SETTING` | Old Version Baseline | Restart old version and confirm setting persists | Fresh process reads back theme=high-contrast. | Confirmed after restart: 'theme=high-contrast'. | **PASS** |
| `BACKUP_PRE_UPGRADE_DATA` | Pre-Upgrade Backup | Back up pre-upgrade isolated test data | Copy isolated data directory to backup folder with matching SHA-256 hashes. | Backed up 2 file(s) with verified SHA-256 manifest: records.json, settings.json. | **PASS** |
| `UPGRADE_APPLY` | Upgrade Execution | Upgrade portable app using documented method (replace_app_keep_data) | New release ZIP applied according to project docs while preserving isolated data. | Applied 5 new file(s) via 'replace_app_keep_data'. | **PASS** |
| `NEW_LAUNCH_AND_VERSION` | Post-Upgrade Verification | Launch new version and verify reported version | Exit code 0 and version '1.1.0'. | Exit code 0; reported 'PortableNotes 1.1.0'. | **PASS** |
| `NEW_VERIFY_OLD_RECORD` | Post-Upgrade Verification | Verify new version reads pre-upgrade synthetic record | New version reads back pre-upgrade record 'SYNTH-REC-001'. | Pre-upgrade record 'SYNTH-REC-001' preserved and readable in new version. | **PASS** |
| `NEW_VERIFY_OLD_SETTING` | Post-Upgrade Verification | Verify new version preserves pre-upgrade setting | New version reads back theme=high-contrast. | Pre-upgrade setting preserved: 'theme=high-contrast'. | **PASS** |
| `NEW_WRITE_AND_VERIFY` | Post-Upgrade Verification | Create new synthetic record / modify setting in new version | New version writes and re-reads synthetic record 'SYNTH-REC-002'. | Confirmed new write 'SYNTH-REC-002' persisted cleanly in new version. | **PASS** |
| `ROLLBACK_RESTORE_INDEPENDENT_DIR` | Rollback Verification | Restore old version and pre-upgrade backup into independent directory | Old ZIP extracted into a separate directory and pre-upgrade backup restored with matching hashes. | Restored old version into %TEMP%\便携软件升级验收 中文 空格\run-v0.1.0\rollback-old and 2 backup file(s) into %TEMP%\便携软件升级验收 中文 空格\run-v0.1.0\rollback-old\data. | **PASS** |
| `ROLLBACK_LAUNCH_AND_VERSION` | Rollback Verification | Verify rolled-back old version launches and reports old version | Exit code 0 and version '1.0.0'. | Exit code 0; reported 'PortableNotes 1.0.0'. | **PASS** |
| `ROLLBACK_VERIFY_RECORD` | Rollback Verification | Verify rolled-back old version restores original record cleanly | Original record 'SYNTH-REC-001' present; post-upgrade record 'SYNTH-REC-002' absent. | Restored 'SYNTH-REC-001' cleanly with zero post-upgrade data leakage. | **PASS** |
| `ROLLBACK_VERIFY_SETTING` | Rollback Verification | Verify rolled-back old version restores original setting | Original setting theme=high-contrast restored. | Confirmed restored setting: 'theme=high-contrast'. | **PASS** |

#### 4. 失败证据与未验证项说明

本次验收无失败项或未验证项；所有升级保留与独立目录回滚检查均已实测通过。

---

### 场景 2：新版能启动但旧记录丢失（定位失败步骤并验证备份仍可回滚，`FAIL`）

### Windows 免安装软件升级与回滚验收报告 — PortableNotes (Data-Loss Regression Demo)

- **最终结论 (Verdict)**: `FAIL` — 失败 (FAIL)
- **执行时间**: `2027-01-01 15:18:48 +0800` (`2027-01-01T07:18:48Z`)
- **目标版本**: `1.0.0` → `1.1.0`
- **实测版本**: 旧版 `PortableNotes 1.0.0` / 新版 `PortableNotes 1.1.0` / 回滚旧版 `PortableNotes 1.0.0`
- **运行环境**: `Windows-10-10.0.19045-SP0` | Python `3.13.7` | PowerShell `5.1.19041.7940`
- **临时解压目录**: `%TEMP%\wpuc-demo-s2-dataloss`
- **隔离策略**: `portable_dir` — Synthetic test data only; existing installed software and real user data preserved untouched.

#### 1. 安装包来源与官方校验值

| 角色 | 来源类型 | 来源路径 / URL | 官方校验值 (SHA-256) | 实测校验值 (SHA-256) | 校验结果 |
|---|---|---|---|---|---|
| `old` | `local` | `%TEMP%\wpuc-samples\portable-notes-1.0.0-win.zip` | `85946ab6b0db43b5dbe450e39c1eb9c0057ad3d7fe0103e39e19768f13009245` | `85946ab6b0db43b5dbe450e39c1eb9c0057ad3d7fe0103e39e19768f13009245` | `VERIFIED` |
| `new` | `local` | `%TEMP%\wpuc-samples\portable-notes-1.1.0-dataloss-win.zip` | `356f36e0f92e74a5bfefa8323372b235c4f9fd0c79b62dc67e92cc8d8994950d` | `356f36e0f92e74a5bfefa8323372b235c4f9fd0c79b62dc67e92cc8d8994950d` | `VERIFIED` |

#### 2. 项目文档解析摘要

- **已读取文档**: `README.md`, `UPGRADE.md`
- **升级方式**: `replace_app_keep_data`（保留路径: `data`）

#### 3. 验收步骤明细

| Step ID | 阶段 | 测试步骤 | 预期结果 | 实测结果 | 状态 |
|---|---|---|---|---|---|
| `PROVENANCE_CHECKSUM_LOAD` | Provenance & Checksum | Load official checksum manifest | Official checksum file parses cleanly from local path or trusted GitHub Release URL. | Loaded 4 checksum entry(ies) from %TEMP%\wpuc-samples\SHA256SUMS.txt. | **PASS** |
| `PACKAGE_OLD_ACQUIRE` | Provenance & Checksum | Acquire old version ZIP package | Existing local ZIP file for old version. | Located local ZIP portable-notes-1.0.0-win.zip (2970 bytes). | **PASS** |
| `CHECKSUM_OLD_VERIFY` | Provenance & Checksum | Verify SHA-256 checksum (old) | SHA-256 matches official checksum 85946ab6b0db43b5dbe450e39c1eb9c0057ad3d7fe0103e39e19768f13009245. | Matched: 85946ab6b0db43b5dbe450e39c1eb9c0057ad3d7fe0103e39e19768f13009245 | **PASS** |
| `PACKAGE_NEW_ACQUIRE` | Provenance & Checksum | Acquire new version ZIP package | Existing local ZIP file for new version. | Located local ZIP portable-notes-1.1.0-dataloss-win.zip (2995 bytes). | **PASS** |
| `CHECKSUM_NEW_VERIFY` | Provenance & Checksum | Verify SHA-256 checksum (new) | SHA-256 matches official checksum 356f36e0f92e74a5bfefa8323372b235c4f9fd0c79b62dc67e92cc8d8994950d. | Matched: 356f36e0f92e74a5bfefa8323372b235c4f9fd0c79b62dc67e92cc8d8994950d | **PASS** |
| `EXTRACT_OLD_SAFE` | Extraction & Docs | Safely extract old ZIP into temporary directory | Archive extracts cleanly into temp work dir with zero Zip Slip traversal. | Extracted 5 file(s) into %TEMP%\wpuc-demo-s2-dataloss\active-app. | **PASS** |
| `DOC_INSPECTION` | Extraction & Docs | Inspect project documentation for launch, data dir, and upgrade method | Review project docs to confirm entry point, data isolation, and documented upgrade procedure. | Inspected 2 doc file(s): README.md, UPGRADE.md | **PASS** |
| `PLATFORM_WINDOWS_CHECK` | Environment & Isolation | Verify Windows runtime environment | Native Windows (win32) runtime available. | Confirmed Windows runtime (Windows-10-10.0.19045-SP0). | **PASS** |
| `ISOLATION_PREFLIGHT` | Environment & Isolation | Verify test configuration & data isolation | Test data isolated strictly inside temporary workspace; real host user data untouched. | Isolation verified (mode=portable_dir, data_dir=%TEMP%\wpuc-demo-s2-dataloss\active-app\data). Strictly isolated inside temporary workspace. | **PASS** |
| `OLD_LAUNCH_AND_VERSION` | Old Version Baseline | Launch old version and verify reported version | Exit code 0 and version '1.0.0'. | Exit code 0; reported 'PortableNotes 1.0.0'. | **PASS** |
| `OLD_CREATE_SYNTHETIC_RECORD` | Old Version Baseline | Create synthetic test record via old version entry point | Synthetic record 'SYNTH-REC-001' written via app entry point. | Exit code 0; output: ADDED SYNTH-REC-001 | **PASS** |
| `OLD_MODIFY_SETTING` | Old Version Baseline | Modify test setting via old version entry point | Setting theme=high-contrast saved via app entry point. | Exit code 0; output: SET theme=high-contrast | **PASS** |
| `OLD_RESTART_VERIFY_RECORD` | Old Version Baseline | Restart old version and confirm synthetic record persists | Fresh process reads back 'SYNTH-REC-001' and 'Synthetic pre-upgrade record'. | Confirmed after restart: found 'SYNTH-REC-001'. | **PASS** |
| `OLD_RESTART_VERIFY_SETTING` | Old Version Baseline | Restart old version and confirm setting persists | Fresh process reads back theme=high-contrast. | Confirmed after restart: 'theme=high-contrast'. | **PASS** |
| `BACKUP_PRE_UPGRADE_DATA` | Pre-Upgrade Backup | Back up pre-upgrade isolated test data | Copy isolated data directory to backup folder with matching SHA-256 hashes. | Backed up 2 file(s) with verified SHA-256 manifest: records.json, settings.json. | **PASS** |
| `UPGRADE_APPLY` | Upgrade Execution | Upgrade portable app using documented method (replace_app_keep_data) | New release ZIP applied according to project docs while preserving isolated data. | Applied 5 new file(s) via 'replace_app_keep_data'. | **PASS** |
| `NEW_LAUNCH_AND_VERSION` | Post-Upgrade Verification | Launch new version and verify reported version | Exit code 0 and version '1.1.0'. | Exit code 0; reported 'PortableNotes 1.1.0'. | **PASS** |
| `NEW_VERIFY_OLD_RECORD` | Post-Upgrade Verification | Verify new version reads pre-upgrade synthetic record | New version reads back pre-upgrade record 'SYNTH-REC-001' ('Synthetic pre-upgrade record'). | Old synthetic record 'SYNTH-REC-001' NOT found after upgrade! Exit 0; stdout='(no records)' | **FAIL** |
| `NEW_VERIFY_OLD_SETTING` | Post-Upgrade Verification | Verify new version preserves pre-upgrade setting | New version reads back theme=high-contrast. | Pre-upgrade setting preserved: 'theme=high-contrast'. | **PASS** |
| `NEW_WRITE_AND_VERIFY` | Post-Upgrade Verification | Create new synthetic record / modify setting in new version | New version writes and re-reads synthetic record 'SYNTH-REC-002'. | Confirmed new write 'SYNTH-REC-002' persisted cleanly in new version. | **PASS** |
| `ROLLBACK_RESTORE_INDEPENDENT_DIR` | Rollback Verification | Restore old version and pre-upgrade backup into independent directory | Old ZIP extracted into a separate directory and pre-upgrade backup restored with matching hashes. | Restored old version into %TEMP%\wpuc-demo-s2-dataloss\rollback-old and 2 backup file(s) into %TEMP%\wpuc-demo-s2-dataloss\rollback-old\data. | **PASS** |
| `ROLLBACK_LAUNCH_AND_VERSION` | Rollback Verification | Verify rolled-back old version launches and reports old version | Exit code 0 and version '1.0.0'. | Exit code 0; reported 'PortableNotes 1.0.0'. | **PASS** |
| `ROLLBACK_VERIFY_RECORD` | Rollback Verification | Verify rolled-back old version restores original record cleanly | Original record 'SYNTH-REC-001' present; post-upgrade record 'SYNTH-REC-002' absent. | Restored 'SYNTH-REC-001' cleanly with zero post-upgrade data leakage. | **PASS** |
| `ROLLBACK_VERIFY_SETTING` | Rollback Verification | Verify rolled-back old version restores original setting | Original setting theme=high-contrast restored. | Confirmed restored setting: 'theme=high-contrast'. | **PASS** |

#### 4. 失败证据与未验证项说明

##### `NEW_VERIFY_OLD_RECORD` — Verify new version reads pre-upgrade synthetic record (`FAIL`)

- **归类原因**: `DATA_LOSS_AFTER_UPGRADE`
- **预期结果**: New version reads back pre-upgrade record 'SYNTH-REC-001' ('Synthetic pre-upgrade record').
- **实测结果**: Old synthetic record 'SYNTH-REC-001' NOT found after upgrade! Exit 0; stdout='(no records)'
- **证据详情**:
```json
{
  "command": {
    "launch_error": "",
    "returncode": 0,
    "stdout": "(no records)",
    "stderr": "",
    "argv": [
      "%TEMP%\\wpuc-demo-s2-dataloss\\active-app\\PortableNotes.cmd",
      "list-notes"
    ]
  },
  "expected_record_id": "SYNTH-REC-001",
  "expected_record_text": "Synthetic pre-upgrade record",
  "data_dir_diff_vs_pre_upgrade": {
    "added": [],
    "removed": [],
    "changed": [],
    "unchanged": [
      "records.json",
      "settings.json"
    ]
  }
}
```

---

### 场景 3A：缺少旧版 ZIP 包（标记未验证，`UNVERIFIED`）

### Windows 免安装软件升级与回滚验收报告 — PortableNotes (Missing Old ZIP Demo)

- **最终结论 (Verdict)**: `UNVERIFIED` — 未验证 (UNVERIFIED)
- **执行时间**: `2027-01-01 15:18:49 +0800` (`2027-01-01T07:18:49Z`)
- **目标版本**: `1.0.0` → `1.1.0`
- **实测版本**: 旧版 `未验证` / 新版 `未验证` / 回滚旧版 `未验证`
- **运行环境**: `Windows-10-10.0.19045-SP0` | Python `3.13.7` | PowerShell `5.1.19041.7940`
- **临时解压目录**: `%TEMP%\wpuc-demo-s3a-missing`
- **隔离策略**: `portable_dir` — Synthetic test data only; existing installed software and real user data preserved untouched.

#### 1. 安装包来源与官方校验值

| 角色 | 来源类型 | 来源路径 / URL | 官方校验值 (SHA-256) | 实测校验值 (SHA-256) | 校验结果 |
|---|---|---|---|---|---|
| `old` | `missing` | `(未提供)` | 未提供 | 未计算 | `UNVERIFIED` |
| `new` | `local` | `%TEMP%\wpuc-samples\portable-notes-1.1.0-win.zip` | `0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99` | `0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99` | `VERIFIED` |

#### 2. 项目文档解析摘要

- **已读取文档**: 无（未进入解压阶段或未内置文档）
- **升级方式**: `replace_app_keep_data`（保留路径: `data`）

#### 3. 验收步骤明细

| Step ID | 阶段 | 测试步骤 | 预期结果 | 实测结果 | 状态 |
|---|---|---|---|---|---|
| `PROVENANCE_CHECKSUM_LOAD` | Provenance & Checksum | Load official checksum manifest | Official checksum file parses cleanly from local path or trusted GitHub Release URL. | Loaded 4 checksum entry(ies) from %TEMP%\wpuc-samples\SHA256SUMS.txt. | **PASS** |
| `PACKAGE_OLD_ACQUIRE` | Provenance & Checksum | Acquire old version ZIP package | A valid local ZIP or trusted GitHub Release ZIP URL for old version. | No old ZIP path or URL provided. | **UNVERIFIED** |
| `PACKAGE_NEW_ACQUIRE` | Provenance & Checksum | Acquire new version ZIP package | Existing local ZIP file for new version. | Located local ZIP portable-notes-1.1.0-win.zip (2976 bytes). | **PASS** |
| `CHECKSUM_NEW_VERIFY` | Provenance & Checksum | Verify SHA-256 checksum (new) | SHA-256 matches official checksum 0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99. | Matched: 0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99 | **PASS** |
| `EXECUTION_HALTED_PACKAGE` | Lifecycle | Upgrade & rollback execution | Both old and new verified ZIP packages must be present before execution. | Halted before extraction because required package acquisition or checksum check did not pass. | **UNVERIFIED** |

#### 4. 失败证据与未验证项说明

##### `PACKAGE_OLD_ACQUIRE` — Acquire old version ZIP package (`UNVERIFIED`)

- **归类原因**: `MISSING_OLD_PACKAGE`
- **预期结果**: A valid local ZIP or trusted GitHub Release ZIP URL for old version.
- **实测结果**: No old ZIP path or URL provided.
- **证据详情**:
```json
{
  "role": "old",
  "source": ""
}
```

##### `EXECUTION_HALTED_PACKAGE` — Upgrade & rollback execution (`UNVERIFIED`)

- **归类原因**: `PREREQUISITE_NOT_MET`
- **预期结果**: Both old and new verified ZIP packages must be present before execution.
- **实测结果**: Halted before extraction because required package acquisition or checksum check did not pass.

---

### 场景 3B：无法隔离测试配置（标记未验证，绝不启动且绝不触碰 `%APPDATA%`，`UNVERIFIED`）

### Windows 免安装软件升级与回滚验收报告 — PortableNotes (Unisolatable Config Demo)

- **最终结论 (Verdict)**: `UNVERIFIED` — 未验证 (UNVERIFIED)
- **执行时间**: `2027-01-01 15:18:55 +0800` (`2027-01-01T07:18:55Z`)
- **目标版本**: `1.0.0` → `1.1.0`
- **实测版本**: 旧版 `未验证` / 新版 `未验证` / 回滚旧版 `未验证`
- **运行环境**: `Windows-10-10.0.19045-SP0` | Python `3.13.7` | PowerShell `5.1.19041.7940`
- **临时解压目录**: `%TEMP%\wpuc-demo-s3b-unisolatable`
- **隔离策略**: `unisolatable` — Synthetic test data only; existing installed software and real user data preserved untouched.

#### 1. 安装包来源与官方校验值

| 角色 | 来源类型 | 来源路径 / URL | 官方校验值 (SHA-256) | 实测校验值 (SHA-256) | 校验结果 |
|---|---|---|---|---|---|
| `old` | `local` | `%TEMP%\wpuc-samples\portable-notes-1.0.0-unisolatable-win.zip` | `61502305af9bee2cdee6c6fbdc314c009de26a3fa98a7f5c5d4fe330efa27c49` | `61502305af9bee2cdee6c6fbdc314c009de26a3fa98a7f5c5d4fe330efa27c49` | `VERIFIED` |
| `new` | `local` | `%TEMP%\wpuc-samples\portable-notes-1.1.0-win.zip` | `0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99` | `0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99` | `VERIFIED` |

#### 2. 项目文档解析摘要

- **已读取文档**: `README.md`, `UPGRADE.md`
- **升级方式**: `replace_app_keep_data`（保留路径: `data`）
- **文档隔离风险命中**:
  - `README.md: No isolation flag, environment override, or portable mode is supported; this build cannot be isolated safely on a shared host.`

#### 3. 验收步骤明细

| Step ID | 阶段 | 测试步骤 | 预期结果 | 实测结果 | 状态 |
|---|---|---|---|---|---|
| `PROVENANCE_CHECKSUM_LOAD` | Provenance & Checksum | Load official checksum manifest | Official checksum file parses cleanly from local path or trusted GitHub Release URL. | Loaded 4 checksum entry(ies) from %TEMP%\wpuc-samples\SHA256SUMS.txt. | **PASS** |
| `PACKAGE_OLD_ACQUIRE` | Provenance & Checksum | Acquire old version ZIP package | Existing local ZIP file for old version. | Located local ZIP portable-notes-1.0.0-unisolatable-win.zip (2918 bytes). | **PASS** |
| `CHECKSUM_OLD_VERIFY` | Provenance & Checksum | Verify SHA-256 checksum (old) | SHA-256 matches official checksum 61502305af9bee2cdee6c6fbdc314c009de26a3fa98a7f5c5d4fe330efa27c49. | Matched: 61502305af9bee2cdee6c6fbdc314c009de26a3fa98a7f5c5d4fe330efa27c49 | **PASS** |
| `PACKAGE_NEW_ACQUIRE` | Provenance & Checksum | Acquire new version ZIP package | Existing local ZIP file for new version. | Located local ZIP portable-notes-1.1.0-win.zip (2976 bytes). | **PASS** |
| `CHECKSUM_NEW_VERIFY` | Provenance & Checksum | Verify SHA-256 checksum (new) | SHA-256 matches official checksum 0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99. | Matched: 0e7f5ae88caae3636c8512ae1b6ed4fa48ebfcac27682dbb008461907f24bd99 | **PASS** |
| `EXTRACT_OLD_SAFE` | Extraction & Docs | Safely extract old ZIP into temporary directory | Archive extracts cleanly into temp work dir with zero Zip Slip traversal. | Extracted 5 file(s) into %TEMP%\wpuc-demo-s3b-unisolatable\active-app. | **PASS** |
| `DOC_INSPECTION` | Extraction & Docs | Inspect project documentation for launch, data dir, and upgrade method | Review project docs to confirm entry point, data isolation, and documented upgrade procedure. | Inspected 2 doc file(s): README.md, UPGRADE.md | **PASS** |
| `PLATFORM_WINDOWS_CHECK` | Environment & Isolation | Verify Windows runtime environment | Native Windows (win32) runtime available. | Confirmed Windows runtime (Windows-10-10.0.19045-SP0). | **PASS** |
| `ISOLATION_PREFLIGHT` | Environment & Isolation | Verify test configuration & data isolation | App supports isolated portable directory, env-var override, or CLI data-dir flag strictly inside temporary work directory. | Cannot safely isolate test configuration without risking real user data: README.md: No isolation flag, environment override, or portable mode is supported; this build cannot be isolated safely on a shared host. | **UNVERIFIED** |

#### 4. 失败证据与未验证项说明

##### `ISOLATION_PREFLIGHT` — Verify test configuration & data isolation (`UNVERIFIED`)

- **归类原因**: `ISOLATION_UNAVAILABLE`
- **预期结果**: App supports isolated portable directory, env-var override, or CLI data-dir flag strictly inside temporary work directory.
- **实测结果**: Cannot safely isolate test configuration without risking real user data: README.md: No isolation flag, environment override, or portable mode is supported; this build cannot be isolated safely on a shared host.
- **证据详情**:
```json
{
  "isolation_mode": "unisolatable",
  "doc_unisolatable_hits": [
    "README.md: No isolation flag, environment override, or portable mode is supported; this build cannot be isolated safely on a shared host."
  ]
}
```

---

## 第二部分：脚本自动化测试结果（Automated Script Tests）

执行命令：

```powershell
python -m unittest discover -s tests -v
```

完整实测输出：

```text
test_checksum_mismatch_fails_before_extraction (test_upgrade_check.TestPortableUpgradeCheck.test_checksum_mismatch_fails_before_extraction) ... ok
test_deterministic_sample_zip_reproducibility (test_upgrade_check.TestPortableUpgradeCheck.test_deterministic_sample_zip_reproducibility) ... ok
test_inspect_and_verify_checksum_cli_subcommands (test_upgrade_check.TestPortableUpgradeCheck.test_inspect_and_verify_checksum_cli_subcommands) ... ok
test_install_skill_script_custom_target (test_upgrade_check.TestPortableUpgradeCheck.test_install_skill_script_custom_target) ... ok
test_non_windows_host_marks_unverified (test_upgrade_check.TestPortableUpgradeCheck.test_non_windows_host_marks_unverified) ... ok
test_scenario_1_env_var_isolation_mode (test_upgrade_check.TestPortableUpgradeCheck.test_scenario_1_env_var_isolation_mode) ... ok
test_scenario_1_healthy_upgrade_and_rollback_with_chinese_and_spaces_path (test_upgrade_check.TestPortableUpgradeCheck.test_scenario_1_healthy_upgrade_and_rollback_with_chinese_and_spaces_path) ... ok
test_scenario_2_dataloss_regression_fails_with_exact_step_and_evidence (test_upgrade_check.TestPortableUpgradeCheck.test_scenario_2_dataloss_regression_fails_with_exact_step_and_evidence) ... ok
test_scenario_3a_missing_old_zip_marks_unverified (test_upgrade_check.TestPortableUpgradeCheck.test_scenario_3a_missing_old_zip_marks_unverified) ... ok
test_scenario_3b_unisolatable_config_marks_unverified (test_upgrade_check.TestPortableUpgradeCheck.test_scenario_3b_unisolatable_config_marks_unverified) ... ok
test_trusted_github_release_url_validation (test_upgrade_check.TestPortableUpgradeCheck.test_trusted_github_release_url_validation) ... ok
test_unlaunchable_binary_marks_unverified (test_upgrade_check.TestPortableUpgradeCheck.test_unlaunchable_binary_marks_unverified) ... ok
test_untrusted_download_url_fails_fast (test_upgrade_check.TestPortableUpgradeCheck.test_untrusted_download_url_fails_fast) ... ok
test_zip_slip_traversal_blocked (test_upgrade_check.TestPortableUpgradeCheck.test_zip_slip_traversal_blocked) ... ok

----------------------------------------------------------------------
Ran 14 tests in 39.454s

OK
```
