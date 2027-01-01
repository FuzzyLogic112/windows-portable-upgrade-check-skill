# Synthetic Sample Portable App (`PortableNotes`)

本目录包含可重复构建的微型 Windows 免安装样例生成器 `build_sample_zips.py`，用于在不触碰本机真实软件和真实用户数据的前提下，端到端演示并回归测试三类核心升级验收场景。

## 构建样例包

```powershell
python examples\sample-app\build_sample_zips.py --output-dir examples\sample-app\dist
```

构建脚本使用固定 ZIP 时间戳（`2026-01-01 00:00:00`）与排序文件表，确保重复构建产出**完全一致的 SHA-256 校验值**。

## 产物清单

| 文件 | 版本 | 用途 |
|---|---|---|
| `portable-notes-1.0.0-win.zip` | `1.0.0` | 旧版基线免安装包，将记录和设置保存在同目录 `data/`（或 `PORTABLE_NOTES_DATA_DIR`） |
| `portable-notes-1.1.0-win.zip` | `1.1.0` | 正常新版免安装包，完整保留 `v1.0.0` 记录与设置，并支持新增写入 |
| `portable-notes-1.1.0-dataloss-win.zip` | `1.1.0` | 故障回归样例：新版能正常启动且保留设置，但切换至 `records_v2.json` 未迁移旧 `records.json`，导致旧记录丢失 |
| `portable-notes-1.0.0-unisolatable-win.zip` | `1.0.0` | 不可隔离样例：文档声明固定写入 `%APPDATA%\PortableNotesUnsafe` 且不支持隔离开关，触发安全门禁标记 `UNVERIFIED` |
| `SHA256SUMS.txt` | — | 官方格式 SHA-256 校验清单 |
| `profile-*.json` | — | 对应各场景的可直接运行配置 |

## 手动运行样例验收（含中文与空格路径）

```powershell
# 1. 正常升级 + 独立目录回滚（使用含中文和空格的临时解压目录）
powershell -NoProfile -ExecutionPolicy Bypass `
  -File skills\windows-portable-upgrade-check\scripts\Invoke-PortableUpgradeCheck.ps1 `
  -Profile examples\sample-app\dist\profile-ok.json `
  -WorkDir "$env:TEMP\便携软件升级验收 中文 空格\run-ok" `
  -Report examples\sample-app\dist\report-ok.md

# 2. 新版可启动但旧记录丢失（预期返回退出码 1 / FAIL，并定位 NEW_VERIFY_OLD_RECORD）
python skills\windows-portable-upgrade-check\scripts\verify_portable_upgrade.py run `
  --profile examples\sample-app\dist\profile-dataloss.json `
  --report examples\sample-app\dist\report-dataloss.md

# 3A. 缺少旧版 ZIP（预期返回退出码 2 / UNVERIFIED）
python skills\windows-portable-upgrade-check\scripts\verify_portable_upgrade.py run `
  --profile examples\sample-app\dist\profile-missing-old.json `
  --report examples\sample-app\dist\report-missing-old.md

# 3B. 无法隔离测试配置（预期返回退出码 2 / UNVERIFIED，且绝不触碰 %APPDATA%）
python skills\windows-portable-upgrade-check\scripts\verify_portable_upgrade.py run `
  --profile examples\sample-app\dist\profile-unisolatable.json `
  --report examples\sample-app\dist\report-unisolatable.md
```
