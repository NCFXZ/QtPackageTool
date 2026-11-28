# Qt Package Tool 1.1.0 验收记录

日期：2026-11-28。源码、真实工程、最终二进制及公开发布/下载读回验收均已完成。版本标签保留发布前的冻结验收快照；本 main 记录补充发布后的结果。

## 冻结输入与环境

- 共享版本：1.1.0，发布日期 2026/11/28，仅在 `src/app/metadata.py` 维护
- 构建输入 SHA-256：`a9936a102962260b5f368696ddc2325b3fddd47f008c57a53731ff1c22b49b0b`，覆盖产品 Python、分发资源、依赖与构建/安装/helper 输入；测试、文档及日志不属于这一摘要
- 构建环境：Windows x64 Python 3.11.18、Expat 2.10.0、OpenSSL 3.5.9、Nuitka 4.4、PyQt/Qt 6.12.1；17 个锁定包匹配，`pip check` 通过
- 开发兼容环境：Python 3.11.9，此环境不用于构建分发包
- 公开 1.0.0 基线安装包：62,657,528 字节，SHA-256 `922f2b3676e59d446f2f48a2afe08a7c1b5976763023ef3b0f7dd5cad96c1ed5`；文件清单经匿名下载、GitHub digest 和本地逐字节核对
- 安装/升级/卸载写操作将在 Windows Sandbox 执行，宿主已有 1.0.0 和 HKCU 偏好不作为测试靶标

## 清理与必要修复

删除约 3.76 GiB 过时候选和旧部署输出，以及 ruff/源码/测试字节码缓存；逐路径校验工作区归属并拒绝重定向目标。保留有效结果、截图、可信测试工程、工具环境和正式升级基线。删除确认无用的导入，显式保留被其他模块使用的兼容导出；没有依据静态猜测删除动态入口或公共接口。

安全修复覆盖资源祖先链接绕过、URL 查询凭据漏滤、恶意长日志扫描放大及异常 PE 节数。实际执行参数保持原值，只处理日志、报告和导出副本。32 KiB 对抗行本机单次检查约 3.7–18.6ms，原 4,000 横线样本约 1.216s；使用硬期限子进程，不作为稳定性能基准。

界面沿用现有页面、卡片、颜色与动画。必要修复包括真实文字放大后的按钮图标/间距/文字宽度重算、字体变化后重新省略、纯文本消息、长确认框换行和原生编辑框回车误触取消。下拉支持常用键盘展开并暴露被截长项的完整可访问文本，实际选中值保持原样。

本版本还包含前阶段完成的预检、已有 EXE、多目标、Presets/安装规则、命名配置、CLI/批量、工具链能力/自检、完整日志、第三方 DLL、运行库与分发策略、报告和受控时限。动画阶段修复收起拉伸、局部布局延迟及跨页偏移；原生合成与阴影缓存减少下层重绘，保留现有分组与动画时长。历史性能样本不作为本次最终安装包 FPS 认证。

## 源码、安全、稳定性与真实工程

| 范围 | 最终结果 | 原始证据 |
| --- | --- | --- |
| 开发环境完整回归 | 452 项，184.887s；正常 440 项通过，12 项需显式 Windows QPA 的专项另跑 | `full-venv-final.txt` |
| 分发运行时完整回归 | 452 项，176.108s；440 项通过，12 项原生专项另跑 | `full-runtime31118-final.txt` |
| 安全/对抗组合 | 140/140；恶意路径、URL、配置、ZIP/JSON、PE 变异、日志和更新门禁 | `security.md`、`security-regression.txt` |
| 生产 C# 校验方法 | 实际编译 helper 与独立 probe，56/56 guard；不执行生产主入口或安装 | `updater-security-checks.json` |
| 真实 PE 解析 | 13 个 Python/Qt 5/Qt 6 x86/x64 PE 通过；96/97/65535 节边界另测 | `real-pe-samples.json` |
| 依赖在线漏洞查询 | 锁定依赖和实际构建环境全部已安装包均未报告已知漏洞 | `pip-audit.json`、`runtime-pip-audit.json` |
| 静态检查 | 无用导入/未定义名称 0 项，高置信死代码无发现；122 个 Python 文件 AST 和 diff 通过 | `ruff-final.json`、`prebuild-gate.json` |
| 真实 Qt 工程 | 三套各 16 项，共 48/48 | `core.md`，下列工程矩阵 |
| 深度自检 | Core/Widgets/Quick 共 9 模块、27 个配置/构建/启动阶段 | `deep-*.json` |
| 取消/超时/复用 | 5/5；父子 PID 均退出，失败现场保留，失败后两次成功且旧包哈希/用户哨兵不变 | `stability-*/result.json` |
| 中文/空格/`&` 路径 | 3/4；Qt 5 qmake 中文路径失败，独立原生 qmake 同样失败，ASCII 对照通过 | `path-matrix-*/result.json`、`native-qmake-controls.json` |

表中证据相对于 `logs/release-1.1.0/`。内部预期失败样本会输出错误日志，最终结果以 runner 退出码和结论为准。

实际套件：Qt 6.5.3 / MinGW 11.2 x64、Qt 5.15.2 / MinGW 8.1 x64、Qt 5.15.2 / MinGW 8.1 x86。覆盖 qmake/CMake Release/Debug、多个 EXE/SUBDIRS、真实插件加载、Presets/install、Widgets/Quick、目标读取、故意编译失败、已有 EXE、ZIP CRC 及生成用户项目 Inno 安装包。记录分别为 `logs/features-20261128-212552-41e0c9/result.json`、`logs/features-20261128-212552-92d610/result.json`、`logs/features-20261128-212804-0377f7/result.json`。

初次受限环境阻止 GCC 启动 assembler 并触发 Qt 5 DLL relocation；相同命令经授权在常规宿主重跑通过，没有改系统策略。实际 Qt 5.15.2 qmake 中文路径问题在同环境原生命令中复现，属于未通过的工具链编码场景，可使用 ASCII 工程路径或本轮已通过的 CMake 路径，不写成应用已修复。

## 翻译、视觉与输入

| 范围 | 结果 |
| --- | --- |
| TS/QM 与英文 | 715 条完整词条，编译 QM 逐项一致，格式/转换/占位符检查通过；英文目录和实际页面/对话框检查未发现确定遗漏，用户数据保留原文 |
| 主页面与更新 | 五档 100%/125%/150%/175%/200% DPI，中英、浅深、两窗口尺寸；240 布局、140 更新状态通过，关于页显示 1.1.0 |
| 二、三级对话框 | 同五档 DPI、中英、浅深、两窗口尺寸、真实 100%/125% 字号、正常/错误出现/清除，共 1,680 状态通过 |
| Windows 原生生命周期 | 实际 DPR 1/1.75/2，各 12 项，共 36/36，0 跳过；模态链、缩窗、快速取消、最小化恢复、父窗口退出、焦点和合成 IME commit |
| 下拉与确认 | 3 个原生键盘/长项测试、6 个长确认/Tab/Enter/Escape 场景通过；禁用项跳过、值往返和菜单销毁后重开通过 |
| 专项与人工审查 | 33 项 UI 专项、41 项动作宽度及既有布局/构建 UI 测试通过；第二人复核放大字体工具链及英文浅色配置档截图，无新增确定缺陷 |

检查器等待真实动画终态再取图，只比较可见同级控件；通过公开 setter 触发并断言错误显示，图标/内边距计入按钮预算。早期失败截图和中断日志保留作诊断，不作为最终结果。详见 `logs/release-1.1.0/ui.md`、`ui-independent-review.md`、`pages-release-final/summary.json`、`dialogs/dialog-summary.json`。

## 最终分发与隔离验收

两套完整回归及正式构建均退出 0。EXE SHA-256 为 `b52267dc6bdefa2c91d2938cf04c3d86e14cc9ef16b587d895a8800b24ec7ab5`，与 `standalone-build.json` 匹配；构建前后输入摘要相同。

| 正式附件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `QtPackageTool-Setup-x64.exe` | 63,681,908 | `76c705b4bacd83ce7ce043994428e9d921ff8fe31acf6f78861f52d7cb79d397` |
| `QtPackageTool-files.json` | 23,902 | `867596c8f0ee9db0dea8f32e12b02f50a49c3ef02c0a49b5be0607b3f19754f7` |
| `QtPackageTool-Update-1.0.0-to-1.1.0-x64.zip` | 25,531,401 | `817199e191b99b972951c8aedd90cd1551afd89ca4a0b0715de9afde82fa55c1` |

- 编译版 CLI **46/46**：10 份帮助、Unicode 配置档生命周期、脱敏、覆盖拒绝、含 `[redacted]` 占位值的批量任务提前拒绝、坏 schema/UTF-8/深层/超大 JSON/NaN/缺参的结构化失败。仅系统 PATH，显式任务 store，无 GUI 或宿主偏好写入；`logs/release-1.1.0/compiled-cli/result.json`
- 分发依赖/TLS：从最终目录显式加载 `_ctypes`/ffi、Expat 2.10.0、Qt 6.12.1 DLL；仅系统 PATH 的 Windows 平台插件、Qt 中文标准菜单、默认 Schannel TLS 1.3、GitHub API 和公开 1.0.0 全量/清单完整下载及 digest 通过；`bundle-prepublish.txt`。此时 1.1.0 尚未公开，发布后另验其附件

- 最终防病毒：Defender 签名 1.463.512.0、引擎 1.1.26100.4；对最终 bundle 和三个精确附件分别自定义扫描，四次退出 0、0 威胁，扫描后附件哈希不变；实时保护保持开启，没有添加排除或修改策略。`defender-final.json` 和逐目标扫描日志

Windows Sandbox（Windows 11 Enterprise x64，10.0.26100）已完成九个用户产物启动：上述三套 Qt/MinGW 各 Core/Widgets/Quick，9/9 退出 0，六个 GUI 包日志确认实际加载各自包内 `qwindows.dll`。所有输入逐文件 SHA-256 校验，来宾本地副本仅系统 PATH，没有映射开发 Qt，使用真实 Windows 平台插件。

隔离环境网络/剪贴板关闭，仅输入和 QA Python 运行时只读映射，只有独立结果目录可写。Python 只用于测试 harness，实际程序从各自分发目录启动。首轮 PowerShell 5.1 对快速退出进程的退出码采集为空，未计通过；保留原轮证据，修复保留进程句柄后用 exit0/exit7 自检并新建 Sandbox 重跑，当前 runtime/九个样包均取得明确 0 退出码。产品及正式附件没有因此改动。

第二轮已通过 12 个安装器归属和九个样包启动，但增量 fixture 的启动标记先创建后写入，检查器仅等待文件存在便可能读到空内容。生产 helper 的该案例已拒绝不安全 ZIP、完成单次全量接管、目标哈希验证及启动；仍按失败保留整轮记录。`packaging/verify_delta.py` 现永久改为在 10 秒内读到严格目标版本内容，保留最终断言，相关契约 39/39 通过；第三轮从新 Sandbox 重跑完整矩阵。该 QA 文件不属于分发构建输入，产品摘要和正式附件不变。

第三轮核心七步全部退出 0：12/12 Inno 6/7 文件归属、11/11 合成增量、5/5 精确正式全量安装、7/7 真实 1.0.0→1.1.0 更新故障，以及一轮精确正式增量。正式增量直接使用上表 ZIP 字节，实际基线 helper 等待旧 GUI 正常退出，以 delta 模式完成、没有全量回退；186 个受管文件哈希、实际 About 1.1.0、设置与用户文件保护和卸载均通过。

七个真实故障案例包含正常增量、损坏 ZIP 后单次全量接管、部分增量失败恢复、增量与全量均失败恢复旧版、真实 EXE 文件锁、用户文件碰撞两分支。故障矩阵的目标副本额外含一个 QA 文件并重新编译测试安装器；它与精确正式附件的额外正常升级测试分别记录。handoff 使用生产源码且仅把 APP_VERSION 仿真为基线版本，实际旧 GUI 退出、实际基线 helper 和新旧编译程序都参与；缓存预置并由生产摘要验证，不称作点击旧 GUI 更新按钮或在线升级。

最终编译 UI **28/28** 通过：实际 DPR 1.75，中英、浅深四种组合，各四个主页面及 Advanced/Profiles/Distribution，包含真实菜单链、Tab/Escape 返回、程序正常退出、设置恢复。28 份 UIA/PNG 只读审计和 9 张代表截图人工复核，没有确定的裁切、重叠或翻译缺陷。EXE 摘要与上文一致；UI 结果 SHA-256 为 `5fe73f38cdbaf883a73dfc4932967c27de1599a36878f7baeb6cff8e70727be0`。

早期探针暴露 Qt/QFluent 的可访问几何与实际绘制差异：视口外控件仍报可见、自绘菜单 QAction 中心偏离实际列表行、同 PID 蒙层后的同名按钮被误选。用独立原生菜单/双层窗口和旧失败档案验证后，仅修正 QA 的裁剪、实际行/DPI、原生窗口和对话框作用域；正式程序未改，未放松目标状态断言。旧失败记录保留，残留自有 GUI 均正常关闭。

组合验收显式区分两轮：核心主轮 `sandbox-20261128-223257-5aa6db` 保留 completed=false/末 UI 退出 1，前七步全部 0；独立最终 UI 轮 `sandbox-ui-20261128-230926-588a03` completed=true、两步均 0。合同 SHA 分别为 `e774baa9542ef61f34e555b568ce6b54667ffa9219d2124a11e443d364581e8e` 和 `06bcf9d7fe68239704a9e4228b4ec402c5c27cec99637d4b58744ca85d65d09a`。host validator 核对原结果摘要、全部输入和同一正式 manifest/source/EXE，严格组合通过，没有改写旧结果。证据为主轮 `results/validated-result.json` 及 `compiled-ui-visual-review.json`。

本轮编译后的约 0.77 GiB 对象文件/临时安装器，以及 1.98 GiB 早期失败重测的重复 payload 已清除。保留失败轮日志/脚本/合同、可运行分发目录、正式三附件、编译报告及成功验收的精确输入，未删除用户项目或正式 1.0.0 升级基线。所有 Sandbox 正常关闭，没有强制终止用户应用，也没有覆盖/卸载宿主既有 1.0.0。

## 公开发布与在线读回

- [GitHub v1.1.0](https://github.com/NCFXZ/QtPackageTool/releases/tag/v1.1.0) 已公开为正式 Latest；标签精确绑定测试源码提交 `358ec25de2f0e4498fd16b88e86c5bb74dd44736`
- 上传清单中的全量安装包、文件清单及增量三个附件；发布前重新核对 clean commit、源输入摘要、正式字节、GitHub digest 和远端标签，没有覆盖其他 Release
- 23:23 UTC 使用不带 Authorization 的独立连接核对 tag/latest 相同 Release ID（461931482），完整匿名下载三个附件；大小和 SHA-256 与上表及 GitHub digest 全部一致。`logs/release-1.1.0/anonymous-readback.json`
- 最终分发目录的 QtNetwork/默认 Schannel TLS 1.3 在仅系统 PATH 下再次完整下载新公开全量和清单，摘要一致；`bundle-postpublish.txt`
- 当前生产源码的更新服务实际读取公开信息：1.0.0 源码分发下载全量、带真实 1.0.0 清单/helper 的基线选择并下载增量、1.1.0 返回 current。两次下载均 ready 并由生产接口重验字节/摘要，未执行安装或改宿主设置；`production-updates.json`

正式安装、离线受控升级/回滚和以上在线下载是分别验收的结果；不将生产源码服务检查表述为点击旧编译版的在线更新按钮。发布后只补充文档，正式源码、安装包及增量的摘要不变。

## 覆盖边界

- 本轮实际构建覆盖上述三套 MinGW，主机无可配对的 MSVC 编译器；识别到 MSVC Qt 不等于通过 MSVC 构建。Qt 4、静态 Qt、clang-cl、旧 MSVC、ARM64 仍需真实工具链
- 本轮隔离系统为 Windows 11，未单独执行 Windows 10 实机验收
- Android/Wasm 缺完整 SDK，Linux/macOS 缺对应原生宿主，未进行这些平台和设备验收
- 无真实签名证书；签名仅做参数、调用及失败保护合约。WebEngine、多媒体、数据库及动态插件功能须按具体应用验证
- 合成像素滚动、中文 commit 和 Qt DPI/字号测试不替代真实触控板、IME 候选窗、跨屏 DPI、全部系统文字设置、Narrator/高对比度认证，不证明 120 FPS
- 在线查询只说明查询时未报告已知漏洞；有界对抗样本不构成穷尽输入的保证
