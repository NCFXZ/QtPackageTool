# 1.1.0 之前的功能与验收阶段记录（历史）

当前正式验收与发布状态见 [1.1.0 验收记录](VALIDATION_1.1.0.md)。本文保留早期候选、测试计数及当时暂不构建的决定；用户随后已授权构建和发布，以下不是当前待办清单。

更新于 2026-11-28。本文记录当前源码新增能力，不改变已公开的 `v1.0.0` 安装包、标签或既有验收结论。

## 合并审查方案源码验收

2026-11-28：保留 Claude 的现有页面布局，实施安全、异常边界、构建兼容、项目配置和分发策略增强。两套 Python 环境源码完整回归各 **335/335**，主界面布局 **240**、更新状态 **140**、新增对话框与长预设 **960** 状态通过；本轮重新运行三套 Qt/MinGW 的真实工程矩阵 **48/48**。TS/QM 为 **658** 个完整词条。

证据、功能清单和真实环境缺口统一见 [PROGRESS.md](../PROGRESS.md)。按用户最新要求，本轮不构建最终分发包；曾启动的独立候选构建已经停止，未完成目录及隔离验收草稿已清除。没有启动本轮安装、更新或 Sandbox。下面的候选安装包、编译版和相关输入摘要均属于此前基础增强阶段，不能替代当前源码的分发验收。

## 基础增强阶段结论（历史）

- 本轮新增能力已接入桌面界面和命令行，真实 Windows 项目验收覆盖 Qt 6.5.3 / MinGW 11.2 x64、Qt 5.15.2 / MinGW 8.1 x64、Qt 5.15.2 / MinGW 8.1 x86，共 **48 个不同的套件/场景组合通过，无跳过**：基础矩阵 42 项，追加真实插件加载 6 项。
- 构建成功的项目均在只含发布目录与 Windows 系统目录的受控 PATH 下独立启动并退出 `0`。这些是开发机上的源码验收，不代表新安装版或无开发工具的干净 Windows 已通过。
- Qt 4、静态 Qt、clang-cl、ARM64、旧版 MSVC 的兼容逻辑有合成回归，尚无本轮真实对应工具链/硬件构建结论。不能将“检测到套件”解释为全部 Qt 版本、平台和模块均已认证。
- 完整源码回归：`.venv` 与锁定分发 Python 3.11.18 / Expat 2.10.0 环境各 **236 条全部通过**（`logs/feature-regression-final-venv.txt`、`logs/feature-regression-final-runtime311.txt`）；分发环境 `pip check` 也通过。本轮修复新测试未释放控件导致后续主题测试受垃圾回收影响的问题，没有修改第三方样式管理器或靠重试规避。
- UI 源码矩阵已有 **229 条译文、240 个布局组合、140 个更新状态**检查通过。高级选项对话框另有中英文、深浅主题和缩放专项；最终 UI 汇总由主验收更新。
- 新增功能的完整 Nuitka standalone 与 Inno 7 候选安装包均已生成，编译 CLI 与原生 GUI 验收通过；**安装器未执行，也未发布**。候选版本元数据仍为 1.0.0，不能与已公开的旧 1.0.0 安装包混用验收结论。

## 功能实现与证据映射

| 功能 | 当前实现 | 验证与边界 |
| --- | --- | --- |
| Qt 能力识别 | `toolchains/capabilities.py` 被动读取 Qt 版本、架构、编译器、静态/共享、目标平台、工具和模块；明确选中后才可主动执行有超时的工具探测 | CMake-only、Qt 4、静态、未知元数据、条件 CMake 代码、旧 MSVC 等反例回归；本机 8 套 Windows Qt 可识别，Android/Wasm 不混入桌面列表 |
| 构建/部署要求分离 | CMake 套件可不含 qmake；静态 Qt 与 Qt 4 可采用独立部署路径；已有 EXE 无需配对编译器 | 合成 CMake-only/静态安装、真实 Qt 5/6 已有 EXE 部署；静态/Qt 4 后端尚无真实完整构建 |
| 环境预检 | `build/preflight.py` 汇总工具、ABI、架构、模式、输出写入/空间、路径与资源冲突 | EXE 主 Qt 版本和 Core 的 Debug/Release 导入需匹配；release-only Qt 可构建 Debug 应用；仅读取目标时不要求部署工具或模式 DLL |
| 多目标 CMake | 读取 File API 并选择主程序及辅助 EXE，多个 EXE 共同部署 | 三套真实工具链均验证 `probe.exe` 与 `helper.exe` 构建、发布、启动 |
| qmake SUBDIRS | 使用求值后的递归 Makefile 与项目元数据，支持选择多个可执行目标，保留求值后的插件目录 | 三套真实工具链的两子项目构建、发布、启动通过；各自另完成 Release/Debug 插件与主程序工程，`plugins/widgets/*.dll` 保留且主程序实际使用 QPluginLoader 加载并验证插件对象 |
| Presets 与构建参数 | 由 CMake 自身解释 Presets，支持额外 CMake/qmake 参数与工具链文件；保持本轮独立构建目录 | 三套真实工具链均验证 Preset 的缓存变量生效；已修复 Preset 使用 Ninja 时未发现 Qt 随附 Ninja 的环境问题 |
| 项目安装规则 | `cmake --install` 在本轮 staging 中执行，发布完整安装树 | 三套工具链均验证 `bin/probe.exe` 与 `share/config.txt` 保留、程序启动通过；不执行用户项目安装器 |
| 依赖诊断 | PE 普通/延迟导入分析，限定目录中的第三方 DLL 补齐，架构和同名冲突检查，WebEngine helper/资源/locales 专项 | 必需 EXE、显式插件、QML 必需插件及其普通依赖缺失为错误；未确认使用的可选插件或延迟依赖缺失为警告。真实 Quick 工程覆盖可选 SQL 插件缺少外部数据库库的场景 |
| 试运行 | `deployment/smoke.py` 清理 Qt/QML/开发工具路径，限时观察并管理本次进程树，记录输出、退出码和插件诊断 | 三套工具链实际启动 Widgets、Quick/QML、Core 程序；进程存活仅表示观察期内未退出，不证明全部业务功能、图形后端或硬件功能 |
| 失败现场与报告 | 可保留本轮构建目录及 `.qt-diagnostics`；发布 JSON/HTML 报告、文件大小、SHA-256、来源、命令和诊断，并处理敏感字段 | 三套工具链的故意编译失败均保留失败报告；正常发布报告存在，ZIP 内容与 CRC 通过；报告不代表软件所有功能已验收 |
| 阶段活动提醒 | 保留进程树取消，新增阶段耗时与无输出提醒 | 有界等待与取消回归；无输出不会自动判定大型链接任务失败 |
| CLI 与批量矩阵 | `app/cli.py` 提供 kits、inspect-kit、preflight、targets、build、deploy、batch、artifact；最多展开 256 个任务，顺序运行 | CLI 参数、矩阵展开、路径解析、错误与取消合约回归；真实验收通过 CLI 的 `run_job` 调用同一 QtCompiler 流程 |
| ZIP / Inno 输出 | `deployment/artifacts.py` 生成便携 ZIP 或用户项目按用户安装的 Inno 包，避免覆盖已有产物 | 三套工具链均生成真实 ZIP 与 Inno EXE；ZIP CRC 和文件存在性通过。本轮没有执行生成的用户项目安装器，安装/升级/卸载需另做验收 |
| SDK/原生平台后端 | `build/platforms.py` 提供 Android、WebAssembly、Linux、macOS CLI 后端及宿主/SDK 预检 | 流程与合成回归已实现；Android/浏览器/其他系统设备实测尚未完成，当前桌面 UI 保持 Windows 项目流程 |

界面入口包括「选择项目」（`.exe` 只部署）、「产物格式」、「高级选项」（内含「读取项目目标」）和「项目打包」页的「打包前检查」（即环境预检）。本段之后的 UI 矩阵数字早于 2026-11-28 的界面整理，整理后的界面由源码回归覆盖，矩阵需重跑。项目高级配置随会话恢复；切换到其他项目会清除旧项目的目标、Preset 和工具链配置。过期的后台预检结果不会在用户换项目、改选项或开始构建后弹出旧报告。

## 真实 Windows 项目矩阵

验收脚本为 `packaging/verify_project_features.py`，每次生成新的可信小工程，全部输入、输出和日志位于独立 `logs/features-*` 目录，保留旧包及用户工程。脚本生成 Inno 安装包但不执行安装。

| 场景 | 每套数量 | Qt 6.5.3 / MinGW 11.2 x64 | Qt 5.15.2 / MinGW 8.1 x64 | Qt 5.15.2 / MinGW 8.1 x86 |
| --- | ---: | --- | --- | --- |
| qmake Core Release/Debug | 2 | 通过 | 通过 | 通过 |
| CMake Core Release/Debug | 2 | 通过 | 通过 | 通过 |
| CMake 多 EXE | 1 | 通过 | 通过 | 通过 |
| qmake SUBDIRS 多 EXE | 1 | 通过 | 通过 | 通过 |
| CMake Preset + 完整 install 树 | 1 | 通过 | 通过 | 通过 |
| Widgets 构建/部署/启动 | 1 | 通过 | 通过 | 通过 |
| Quick/QML 资源、模块部署与启动 | 1 | 通过 | 通过 | 通过 |
| CMake/qmake 仅配置并读取目标 | 2 | 通过 | 通过 | 通过 |
| 故意编译失败，保留诊断现场 | 1 | 通过预期失败验收 | 通过预期失败验收 | 通过预期失败验收 |
| 已有 EXE 无编译器部署 + ZIP | 1 | 通过 | 通过 | 通过 |
| 真实 Inno 安装包生成 | 1 | 通过，未安装 | 通过，未安装 | 通过，未安装 |
| qmake 自建插件 Release/Debug，实际加载 | 2 | 通过 | 通过 | 通过 |
| 合计 | **16** | **16/16** | **16/16** | **16/16** |

证据文件：

- Qt 6.5.3 x64 的 14 项：`logs/features-20261128-115030-caa4ea/result.json`。
- Qt 5.15.2 x86 的 14 项：`logs/features-20261128-115050-fad3ce/result.json`。
- Qt 5.15.2 x64 的 12 项：`logs/features-20261128-114759-3a17bc/result.json`；补充 Preset/install 与 Quick/QML 的 2 项：`logs/features-20261128-115230-c2cb11/result.json`。
- 插件追加 6 项：Qt 6.5.3 x64 为 `logs/features-20261128-115653-85fed9/result.json`；Qt 5.15.2 x64 为 `logs/features-20261128-115735-782161/result.json`；Qt 5.15.2 x86 为 `logs/features-20261128-115747-a5f292/result.json`。主程序只在找到唯一部署插件、QPluginLoader 返回对象且对象名称等于预期时退出 `0`，不是将可选插件警告当作加载通过。
- 各目录还包含每项的 `.log`、内部命令日志、全新工程、发布产物和部署报告。测试故意失败时，结果文件的该场景为通过，内部构建结果为失败，两者表达的对象不同。

两项真实问题在本轮修复后重测：

1. Preset 选择 Ninja 时，Qt 随附 Ninja 不在普通 PATH。现在为配置进程加入已发现 Ninja 的目录，保持项目自身 Preset 生成器。
2. `windeployqt` 顺带复制的未使用 PostgreSQL SQL driver 缺少 `LIBPQ.dll`，普通 QtQuick 工程曾被一律判为失败。现在区分必须使用的依赖链与未确认使用的可选插件；显式选用或实际必需的插件缺依赖仍为错误。

中间失败记录 `logs/features-20261128-114529-286bfa` 仅用于上述修复的定位，不作为当前通过证据。`logs/features-20261128-114908-40a5e3` 位于并行开发的接口更新窗口，加载了旧依赖解析函数而失败，已通过新的完整进程重新验证。

受限命令执行环境曾阻止 GCC 启动已存在的 `as.exe`。最终真实矩阵在自动审批允许的常规宿主命令环境完成，没有调整 Windows 安全策略。这不等同于在全新 Windows Sandbox 中验收新增版本。

## 源码、UI 与分发分层

| 层级 | 当前状态 | 证据/补充 |
| --- | --- | --- |
| 完整源码回归与语法检查 | 两套 Python 环境各 236 条通过 | `logs/feature-regression-final-venv.txt`、`logs/feature-regression-final-runtime311.txt`；49 个源码文件 AST 语法检查通过 |
| 能力/预检专项 | 21 条通过 | `tests/test_capabilities_preflight.py`；含 Qt 4 命名及版本/bin 布局、旧 MSVC ABI、CMake-only、static、release-only Debug 等 |
| 增强编译/界面会话专项 | 11 条通过 | `tests/test_enhanced_pipeline.py`；含自定义 DESTDIR 与旧包保护。新测试先前与布局连续运行 20 条也通过 |
| UI 词条与矩阵 | 229 词条、240 布局、140 更新状态通过 | `logs/feature-ui-matrix/summary.json`；高级选项另见 `logs/build-options-ui` 与对应测试 |
| 开发机真实项目 | 48 项通过 | 上述三套 Qt/MinGW 矩阵，包含 x86 目标在 x64 工具中的完整构建、部署及启动，以及 6 项真实插件加载 |
| 新 Nuitka 候选分发 | 构建、清单及编译版 CLI/GUI 通过 | `dist/feature-candidate/candidate-validation.json`、`logs/feature-candidate-checks/result.json`；安装器未执行 |
| GUI/CLI 更新互斥门禁 | 7 条专项通过 | `tests/test_runtime_gate.py` 使用随机互斥锁并测试真实子进程，不触及生产锁；CLI 全程持有应用存在句柄，更新中拒绝新作业 |
| 新候选干净 Windows 与真实安装 | 未完成 | 既有 `docs/VALIDATION_1.0.0.md` 只对应公开 1.0.0，不自动覆盖新增能力 |
| 公开 Release | 保持 1.0.0 | 本轮没有发布或替换 GitHub Release 附件 |

## 候选分发验收

- 使用锁定 Python 3.11.18 / Expat 2.10.0 环境完整构建，Nuitka 4.4、GCC 15.2.0、Inno Setup 7；独立 helper 与 standalone 文件校验通过。
- 冻结产品输入为 `6fb9f336c51b2bed8703a163599576a1954f467611a535b3cb56f7209bf318f6`，构建完成后复验一致。
- 候选安装包：`dist/feature-candidate/QtPackageTool-Setup-x64.exe`，**63,085,028 字节**，SHA-256 为 `d61216622f2e9f12be01d757ddd4ea06f379dc2f1e1453f606feb3f89095e3ea`。
- standalone：`dist/feature-candidate/main.dist/QtPackageTool.exe`。原正式 dist 中的 **196 个文件**在构建前后完整哈希一致；原公开 Release 附件未改动。
- 系统 PATH 下的编译 CLI `--help`、`inspect-kit`、qmake SUBDIRS 目标枚举均正常返回；stdout 可重定向并解析。真实 Core 工程通过编译版 CLI 构建、ZIP CRC 和启动检查，试运行退出码为 0。
- 编译版创建可见的原生 `Qt6121QWindowIcon` 主窗口，正常关闭退出 0。测试后本应用 HKCU 设置树精确恢复，日志使用独立 QA 用户目录；检测到其他应用会话时不会触碰其设置。
- 上述检查均针对新候选；没有运行候选安装器，没有执行安装、升级、卸载或发布。干净 Windows 与真实安装仍按下节保留待验边界。

## 未验证范围

- **Qt 4、静态 Qt、clang-cl、旧 MSVC、ARM64**：只有逻辑/合成回归和兼容路径，未在本轮用真实对应环境完整构建。静态插件须由工程链接，打包器无法补入未链接插件。
- **Qt 5/6 其他版本**：能力检测按元数据与工具适配，不代表每一个小版本均已实际运行。部分模块只在特定编译器、架构或平台可用。
- **MSVC 新源码路径**：公开 1.0.0 有 Qt 6.5.3 / MSVC 19.44 验收；本轮新增源码是否重做真实 MSVC 构建需单独记录，不能沿用旧结论。
- **Qt WebEngine、多媒体、TLS、数据库和任意运行时加载库**：专项完整性/依赖诊断有合成回归，尚未逐一执行完整业务、网络、编解码、数据库或硬件场景。可选插件警告表示对应功能需要进一步验证。
- **Android**：本机有 Qt 套件，但缺少完整 Android SDK、NDK、JDK；仅核实环境预检与合成流程，未生成真 APK/AAB，也未运行设备验收。
- **WebAssembly**：本机缺少已激活的 EMSDK；仅核实预检与合成流程，未执行浏览器验收。
- **Linux/macOS**：当前宿主为 Windows，未取得对应原生构建宿主。CLI 会说明宿主要求，不将 Windows 上的预检当作原生包通过。
- **Windows 10 与其他硬件**：本轮实际宿主为 Windows 11；本轮源码的 Windows 10、ARM64 原生启动及其他机器结论仍待补充。
- **生成的用户项目安装包**：已验证生成真实 Inno EXE，没有安装、升级或卸载这些测试项目；没有改变宿主注册表、快捷方式或用户安全策略。

## 复验命令

```powershell
# 完整回归。若执行器的默认临时目录含 vcvars 不允许的特殊字符，
# 为本次进程使用仓库下的测试临时目录，不放宽生产路径安全规则。
New-Item -ItemType Directory -Force logs/test-temp | Out-Null
$env:TEMP = (Resolve-Path logs/test-temp).Path
$env:TMP = $env:TEMP
.venv/Scripts/python.exe -B -m unittest discover -s tests -v

# 每次运行创建独立 logs/features-* 目录
.venv/Scripts/python.exe -B packaging/verify_project_features.py --qt C:/Qt/6.5.3/mingw_64/bin
.venv/Scripts/python.exe -B packaging/verify_project_features.py --qt C:/Qt/5.15.2/mingw81_64/bin
.venv/Scripts/python.exe -B packaging/verify_project_features.py --qt C:/Qt/5.15.2/mingw81_32/bin
```

若缺少 Inno 编译器，脚本会明确标记该项跳过，不能把跳过项算作通过。本轮三个套件的最终证据中，该项均实际生成成功。
