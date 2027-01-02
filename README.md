# windows-portable-upgrade-check-skill

![Windows 免安装软件升级与回滚验收封面](docs/cover.png)

> 一个可安装的 **Agent Skill** + 零第三方依赖 Windows 验收引擎（Python + PowerShell）：用于实测 **Windows 免安装（Portable ZIP）软件**从旧版升级到新版后，用户数据与设置是否完整保留；并用升级前备份在**独立目录**恢复旧版，实测验证回滚是否成功。全程仅使用**合成测试数据**，不改动本机已安装软件与真实用户数据。

---

## 核心能力

1. **来源与完整性门禁**：接收两个本地 ZIP 或可信的 HTTPS GitHub Release 下载链接（`https://github.com/<owner>/<repo>/releases/download/<tag>/<asset>`）；有官方 `SHA256SUMS` / `.sha256` 校验值时强制核对并记录，同时拦截 Zip Slip 路径穿越。
2. **先读文档、再做隔离预检**：解压前与启动前先检查项目文档（`README.md` / `UPGRADE.md` 等）提取启动方式、数据目录与升级方法；仅当应用支持 `portable_dir`、`env_var` 或 `cli_flag` 安全隔离时才执行，**绝不以“临时备份还原真实 `%APPDATA%`”冒充隔离**。
3. **旧版基线 + 重启持久化验证**：在临时解压目录（实测支持含中文与空格路径）启动旧版，核对实际版本，经由应用正常入口创建一条合成记录并修改一项设置，再**重启旧版**确认确实持久化。
4. **备份 → 新版独立隔离复检 → 按文档升级 → 新版保留与新增写入四项复读**：对升级前隔离数据目录做带 SHA-256 清单的完整备份；启动新版前单独核查新版包文档与当前隔离配置（若新版明确不支持隔离或无法确认隔离则跳过新版执行并标记 `UNVERIFIED`）；升级后在新版完成新增记录与修改设置，并用新进程重新读取**旧记录、旧设置、新记录、新设置**（任一旧数据在新写入后丢失即判定整体验收 `FAIL`）。Profile 参数格式无效（如 `timeout_seconds: "30s"`）时输出具体字段与正确格式并生成失败报告。
5. **独立目录回滚验证**：在全新的兄弟目录重新解压旧版并还原升级前备份，确认运行版本回到旧版、原记录与原设置一致，且**不混入升级后新增的数据**。
6. **诚实的三态 Markdown 验收报告**：统一输出 `PASS` / `FAIL` / `UNVERIFIED`（未验证），记录两个版本、校验值、每步预期与实测结果以及失败证据；当缺少旧版包、无法隔离数据、无法启动应用或处于非 Windows 环境时，对应项明确标记为 `UNVERIFIED`。

---

### 安全边界和验收证据

- 本工具只约束测试目录及合成数据，不是 Windows Sandbox 或虚拟机，不会限制目标进程的所有资源访问。执行前必须审查应用、来源、Profile JSON 和启动命令；对于不可信或无法确认隔离机制的应用，停止本机测试，改用可丢弃 Windows VM / Sandbox。
- 每次执行使用新建的空工作目录。不同版本同名 ZIP 分开保存，解包前复核已经记录的 SHA-256。若包名相同，使用各版本独立的 `old_sha256` / `new_sha256` 提供对应官方校验值。保留路径支持嵌套相对目录，不支持绝对路径、上级目录或链接。
- 版本与记录正文按字段精确核对。非标准 CLI 输出应经已审查的适配命令整理成约定格式，详见 [Profile 规范](skills/windows-portable-upgrade-check/references/workflow-and-isolation.md)。
- 升级复制中断后保留此前的备份，并明确标记中断后恢复未验证；不可把失败后仅存在备份当作回滚成功。
- 跨平台回归中的平台覆盖是诊断，非 Windows 原生验收；只有 Windows 实际执行才允许完整 PASS。

## 近似开源项目调研与本项目补齐的缺口

开工前按开源优先原则对 GitHub 与 Agent Skills 生态进行了实查，重点核验了以下近似项目：

| 近似项目 | 许可证（实查） | 原项目定位与已有能力 | 本项目复用部分 | 本项目补齐的缺口 |
|---|---|---|---|---|
| [AhmedMedani01/package-python-exe](https://github.com/AhmedMedani01/package-python-exe) | **MIT License**（声明于仓库 `README.md` 与 `SKILL.md` frontmatter；根目录无独立 `LICENSE` 文件） | 将 Python 应用打包为 Windows 独立 `.exe`（Nuitka）与 Inno Setup 安装包的 Claude Code Skill；含单版本跨目录启动冒烟测试与静默安装/卸载自检 | 借鉴其 `skills/<skill-name>/SKILL.md` + 根目录 `README.md` 开源布局、可移植 frontmatter 字段（`name`/`description`/`license`/`compatibility`）、Windows PowerShell 执行隔离纪律与 PowerShell 一键安装体验 | 原项目聚焦**单版本编译打包与安装器构建**，缺少：① 双版本（旧 ZIP → 新 ZIP）免安装升级全链路验证；② GitHub Release 可信下载与官方 SHA-256 / Zip Slip 校验；③ 旧版正常入口写入合成数据 + 重启持久化验证；④ 升级前备份、按文档升级与新版数据/设置保留检查；⑤ 独立目录回滚还原与零泄漏验证；⑥ 标准化 `PASS`/`FAIL`/`UNVERIFIED` Markdown 验收报告与故障证据；⑦ 可重复构建的 3 场景测试 ZIP 与中文+空格路径实测 |
| [microsoft/win-dev-skills](https://github.com/microsoft/win-dev-skills) | **MIT License** | 微软官方 Windows 开发 Agent 插件仓库（实查目录包含 11 个 `windbg-*` 崩溃与内核调试技能） | 无代码复用（参考其多运行时技能目录规范） | 未覆盖 Windows 免安装 ZIP 升级兼容与备份回滚验收 |
| [ScoopInstaller/Scoop](https://github.com/ScoopInstaller/Scoop) | **Unlicense / Public Domain** | 成熟 Windows 便携命令行包管理器，支持 `persist` 持久化目录与 `scoop reset` 切版本 | 无代码复用（参考其便携应用数据目录分离理念） | 属于依赖 Manifest Bucket 的包管理器，并非面向任意免安装 ZIP 的 Agent Skill，也不提供应用入口级合成数据写入、重启复读与证据化 Markdown 验收报告 |

---

## 安装方式

本 Skill 仅使用标准 Agent Skills 结构（`skills/windows-portable-upgrade-check/`），支持 Antigravity、Claude Code、Codex、Cursor 等主流工具。

### 方式一：使用自带 PowerShell 安装脚本（推荐）

```powershell
git clone https://github.com/FuzzyLogic112/windows-portable-upgrade-check-skill.git
cd windows-portable-upgrade-check-skill

# 安装到通用跨运行时目录（%USERPROFILE%\.agents\skills\windows-portable-upgrade-check）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install-skill.ps1 -Target agents

# 或安装到 Claude Code（%USERPROFILE%\.claude\skills\...）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install-skill.ps1 -Target claude

# 或安装到 Antigravity（%USERPROFILE%\.gemini\config\skills\...）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install-skill.ps1 -Target antigravity
```

### 方式二：手动复制 Skill 目录

将仓库中的整个 `skills/windows-portable-upgrade-check/` 文件夹（包含 `SKILL.md`、`scripts/`、`references/`）复制到你的技能目录：

- 跨运行时通用：`%USERPROFILE%\.agents\skills\windows-portable-upgrade-check\`
- Claude Code：`%USERPROFILE%\.claude\skills\windows-portable-upgrade-check\`
- Antigravity：`%USERPROFILE%\.gemini\config\skills\windows-portable-upgrade-check\`
- 单仓库项目级：`<your-repo>\.claude\skills\windows-portable-upgrade-check\`

---

## 触发示例

安装后，在支持 Agent Skills 的客户端中直接发出类似指令即可触发：

- **本地双 ZIP 升级 + 回滚验收**：
  > 帮我验证 `D:\releases\MyTool-1.2.0-win.zip` 升级到 `D:\releases\MyTool-1.3.0-win.zip` 后旧数据和设置还能不能用，同时按 `SHA256SUMS.txt` 校验压缩包，并用升级前备份在独立目录实测回滚，输出 Markdown 验收报告。
- **GitHub Release 链接验收**：
  > 请用 `https://github.com/<owner>/<repo>/releases/download/v1.0.0/app-1.0.0.zip` 和 `v1.1.0` 做一次 Windows 免安装升级与回滚验收，临时目录带中文和空格，绝不要动我本机已经装好的软件和 `%APPDATA%`。
- **英文触发示例**：
  > Verify whether upgrading our Windows portable ZIP from v1.0.0 to v1.1.0 preserves user records and settings, verify official SHA-256 checksums, test rolling back into a separate directory from a pre-upgrade backup, and generate a Markdown acceptance report.

---

## 支持范围与边界

| 维度 | 支持情况 |
|---|---|
| **目标软件形态** | Windows 免安装 / 便携版 ZIP（`.exe`、`.cmd`、`.bat`、`.ps1` 启动入口） |
| **运行模式** | ① CLI / 混合型应用：通过 Profile JSON 全自动执行端到端验收；② 纯 GUI 桌面应用：脚本负责下载/校验/安全解压/文档扫描/报告渲染，Agent 按同一套隔离与重启纪律引导操作正常 UI 入口 |
| **安装包来源** | 本地 ZIP 路径，或严格匹配 `https://github.com/<owner>/<repo>/releases/download/<tag>/<asset>` 的可信 GitHub Release 下载地址 |
| **隔离模式** | `portable_dir`（同目录便携数据文件夹）、`env_var`（专用环境变量覆写数据目录）、`cli_flag`（`--data-dir` 等命令行参数隔离） |
| **升级方法** | 按目标项目文档执行：`replace_app_keep_data`、`overlay_extract`、`side_by_side_copy_data` |
| **Windows 路径兼容** | 原生支持 UTF-8 与含**中文和空格**的临时解压目录 |
| **诚实标记 `UNVERIFIED`（绝不虚报通过）** | 非 Windows 运行环境、缺少旧版或新版 ZIP、文档显示固定写入 `%APPDATA%`/注册表且无法隔离、或无法启动应用 |
| **首版（v0.1.0）不包含** | MSI / Inno Setup / NSIS 系统安装器、需要管理员权限的系统服务/内核驱动、纯图像识别自动点击 GUI 控件 |

---

## 快速复现样例与验收报告

仓库内置可重复构建的微型 Windows 免安装样例生成器 [`examples/sample-app/build_sample_zips.py`](examples/sample-app/build_sample_zips.py)（固定 ZIP 时间戳，重复构建 SHA-256 完全一致），覆盖全部 3 类验收场景：

```powershell
# 1. 构建可重复样例 ZIP、SHA256SUMS.txt 与各场景 profile JSON
python examples\sample-app\build_sample_zips.py --output-dir examples\sample-app\dist

# 2. 运行场景一（正常升级 + 独立目录回滚），并使用含中文和空格的临时解压目录
powershell -NoProfile -ExecutionPolicy Bypass `
  -File skills\windows-portable-upgrade-check\scripts\Invoke-PortableUpgradeCheck.ps1 `
  -Profile examples\sample-app\dist\profile-ok.json `
  -WorkDir "$env:TEMP\便携软件升级验收 中文 空格\run-ok" `
  -Report examples\sample-app\dist\report-ok.md

# 3. 运行场景二（新版能启动但旧记录丢失，预期退出码 1 / FAIL，并定位到 NEW_VERIFY_OLD_RECORD）
python skills\windows-portable-upgrade-check\scripts\verify_portable_upgrade.py run `
  --profile examples\sample-app\dist\profile-dataloss.json `
  --report examples\sample-app\dist\report-dataloss.md

# 4. 运行自动化脚本回归测试（14 项单元测试与 Windows 实机集成测试）
python -m unittest discover -s tests -v
```

查看完整真实运行产出的 Markdown 验收报告（含全部场景的应用实测步骤、中文与空格路径运行记录及脚本自动化测试结果）：
- **[`reports/sample-acceptance-report.md`](reports/sample-acceptance-report.md)**

---

## 仓库目录结构

```text
windows-portable-upgrade-check-skill/
├── skills/
│   └── windows-portable-upgrade-check/
│       ├── SKILL.md                                # 标准 Agent Skill 指令与安全门禁
│       ├── scripts/
│       │   ├── verify_portable_upgrade.py          # 零外部依赖核心验收与报告引擎 (Python 3.9+)
│       │   └── Invoke-PortableUpgradeCheck.ps1     # Windows PowerShell 5.1+ UTF-8/中文路径封装
│       └── references/
│           ├── workflow-and-isolation.md           # 文档解析清单、隔离策略与 Profile JSON 规范
│           └── report-template.md                  # Markdown 报告结构与三态原因码规范
├── examples/
│   └── sample-app/
│       ├── build_sample_zips.py                    # 确定性微型 Windows 免安装样例 ZIP 构建器
│       └── README.md                               # 样例构建与 3 场景手动演练说明
├── tests/
│   ├── test_upgrade_check.py                       # 基础单元与 Windows 端到端回归测试
│   └── test_verification_integrity.py               # 两版合成 ZIP、同名下载、精确匹配及中断回归
├── reports/
│   └── sample-acceptance-report.md                 # 真实 Windows 运行产出的完整验收报告
├── scripts/
│   └── install-skill.ps1                           # 一键安装 Skill 到本地客户端目录
├── docs/
│   └── cover.png                                   # 项目封面预览图
├── .gitattributes                                  # 规范换行符与 GitHub Linguist 主力语言统计
├── .gitignore
├── LICENSE                                         # MIT License
└── README.md
```

---

## 致谢与许可证

- 开源协议：[MIT License](LICENSE)
- 致谢：本仓库的 Windows Agent Skill 目录组织与 PowerShell 隔离封装风格参考了 Ahmed Medani 发布的 MIT 协议项目 [package-python-exe](https://github.com/AhmedMedani01/package-python-exe)。
