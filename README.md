# Qt Package Tool

[简体中文](#简体中文) | [English](#english)

## 简体中文

一款 Windows 平台的 Qt C++ 项目编译与打包工具。选择项目和 Qt 套件后，自动完成编译，并将程序和所需的 Qt 运行依赖整理到输出目录。

### 主要功能

- 支持 qmake（`.pro`）和 CMake（`CMakeLists.txt`）项目。
- 自动识别 Qt 套件，匹配 MinGW 或 MSVC 编译工具。
- 支持 Release、Debug 构建，收集 Qt 运行库、插件和 QML 依赖。
- 支持添加额外文件、文件夹和 Qt 组件。
- 实时显示构建进度和日志，支持停止打包、复制及保存日志。
- 自动保存项目配置，支持中英文和浅深色主题。
- 支持应用内更新，优先下载有变化的文件，失败时改用完整安装包。

1.1.0 新增以下能力，下载时请核对对应 Release 版本：

- 识别 Qt 4/5/6、共享或静态套件的实际能力，分别检查构建和部署工具；CMake 套件无需同时安装 qmake。
- 一键打包前检查（不编译，检查套件、编译器、构建工具、输出目录和空间），支持只部署已有 EXE、多目标 CMake 和 qmake SUBDIRS 工程。
- 高级选项支持 CMake Presets、工具链文件、额外构建参数和 CMake 安装规则；CMake 还支持 RelWithDebInfo、MinSizeRel。
- 从指定目录补齐第三方 DLL，检查延迟加载依赖及 WebEngine 资源，并可在打包后进行限时启动观察。
- 导出 JSON/HTML 部署报告和 SHA-256 文件清单，失败时可保留构建现场；可生成 ZIP 或用户项目的 Inno 安装包。
- 提供命令行和按 Qt 套件、配置组合展开的批量构建。
- 在现有高级选项中管理命名项目配置、导出 CLI/批量任务，选择兼容编译器、重新扫描及运行 Core/Widgets/Quick 编译自检。
- 可选部署语言和组件策略、排除规则、独立 PDB 归档、官方 MSVC 运行库策略，以及用户程序和安装包签名。
- 每次任务独立保存脱敏日志，支持阶段/总时限；界面日志保持有界，完整日志可另行保存。

Qt 版本、编译器、架构和模块必须匹配。套件能被识别不代表该组合已经完成真实验收。本版本的结果与边界见 [1.1.0 验收记录](docs/VALIDATION_1.1.0.md)，历史结果见 [1.0.0 验收记录](docs/VALIDATION_1.0.0.md)。Qt 4、静态 Qt、clang-cl、旧 MSVC 和 ARM64 的兼容路径需要对应真实环境验收；已通过的 Qt 5/6 MinGW x86/x64 场景也不覆盖其他版本和 ABI。静态插件需要在项目构建时链接，打包阶段无法补入未链接的插件。

### 下载与安装

从 [GitHub Releases](https://github.com/NCFXZ/QtPackageTool/releases/latest) 下载 `QtPackageTool-Setup-x64.exe`。

支持 Windows 10/11 x64，安装版无需另行安装 Python。

编译项目还需准备：

- Qt 开发套件及匹配的 MinGW 或 MSVC 编译工具。
- CMake 项目所需的 CMake。
- 使用 MSVC 时，安装 Visual Studio 或 Build Tools 的 C++ 开发组件及 Windows SDK。

### 使用方法

1. 打开「项目配置」，选择 Qt 套件。
2. 选择项目文件、输出目录及 Release 或 Debug 模式。
3. 根据需要添加 Qt 依赖和外部文件。
4. 进入「项目打包」，点击「开始打包」。
5. 完成后点击「打开打包目录」查看结果。

打包结果保存在独立文件夹中，避免覆盖已有结果。项目额外使用的第三方 DLL、配置文件等，可通过「外部文件」添加。

在 1.1.0 中，「选择项目」也接受已有 EXE，选择后只部署、不编译；「产物格式」可选部署目录、ZIP 或安装包。复杂项目可在「高级选项」中设置 Preset、参数和启动检查，并在其中「读取项目目标」；「项目打包」页的「打包前检查」不编译，只检查套件、编译器、构建工具、输出目录和空间，并把结果写入日志。已有 EXE 仍需选择与其版本、编译器和架构匹配的 Qt 套件。第三方依赖搜索只使用明确指定的目录及所选 Qt 套件，不复制 Windows 系统 DLL 或开发用 MSVC 调试运行库。

启动观察会清理开发机的 Qt/QML 路径，记录退出码和插件诊断，并在观察期结束后关闭本次进程树。程序在观察期内存活只表示启动观察通过，不代表全部功能或干净系统兼容性已验收。

### 项目配置、工具链与诊断

「高级选项」保留原有卡片结构，提供项目配置档、工具链和分发设置入口：

- 项目配置档可保存多份命名配置，导入/导出项目 JSON、批量任务 JSON，或复制对应 CLI 命令。相对路径以配置文件目录为基准；导出的路径、资源和套件仍需在目标机器复核。保存和导出会隐藏敏感参数，`[redacted]` 占位值必须补齐后才能构建；导出文件使用新名称，避免覆盖旧配置。
- 工具链入口可切换通过架构和 ABI 检查的编译器，并重新扫描安装。MSYS2 的 GCC/MSVCRT、GCC/UCRT 和 Clang/UCRT 不按架构相同自动混配；ABI 无法确认时不自动配对。
- 深度自检会在临时目录生成小型 Core、Widgets 或 Quick 项目，实际编译、链接和启动；现阶段用于 Windows 桌面套件，Quick 自检要求 Qt 5/6。界面分别显示已识别、已配对、已构建和已启动验证，验证范围限于所测模块、Release 配置、当前主机与所选工具文件。工具或 Qt 运行库改变后旧记录失效。自检使用所选套件的运行库和离屏平台，不替代真实显示、干净 Windows 或目标设备验收。
- 第三方 DLL 目录建议只读取有限的 CMake/vcpkg/Conan 配置与现有目录，确认后才加入搜索。已有 EXE 部署不会默认扫描父目录下全部 QML；需要 QML 时请明确指定其源码目录。
- 每个构建任务的完整日志位于源码 `logs/tasks/` 或安装版 `%LOCALAPPDATA%\QtPackageTool\logs\tasks`，保存前执行敏感信息过滤。全局 `app.log` 与任务日志用途不同；日志写入失败不改变失败现场保留策略。

### 部署与分发设置

分发设置支持指定 Qt 翻译语言、关闭翻译及部分图形运行组件，并按所选 `windeployqt --help` 能力启用选项；不支持的开关会明确报错。相对排除规则作用于本次 staging，不允许删除已识别的程序入口、Qt/DLL/QML 等运行敏感文件。PDB 可单独归档并生成 SHA-256 侧车。

MSVC 运行库策略可选：

- `external`（默认）：报告目标机器需要的运行库，不把开发机已安装 CRT 当作包已自足。
- `redist`：由用户提供匹配架构/版本的官方 Redistributable，验证签名和摘要后随包保存；生成的 Inno 安装器可在目标机器安装。
- `app-local`：从匹配的 Visual Studio Redist CRT 目录复制经检查的运行库；可用 `--runtime-redist` 显式指定该目录。Debug CRT 不随包分发，早期 side-by-side CRT 使用官方 Redistributable 策略。

安装包可设置固定 AppId、发布者、图标、许可文件、界面语言和桌面快捷方式。可选 SignTool 支持证书存储区指纹或 PFX 文件、时间戳及签名复验，只处理本次项目副本和最终安装包。PFX 口令仅从运行环境的 `QTPACKAGETOOL_SIGN_PASSWORD` 读取，配置文件与界面不保存口令；可在 CI 的密钥环境中注入。实际证书、时间戳服务、真实 CRT 安装及权限行为需要单独验收。

阶段和总构建时限以秒为单位，`0` 表示不设时限；启动观察时长与 Inno 编译时限分别配置。超时和取消会终止本轮拥有的进程树；临时文件按所选保留策略处理。

### 命令行与批量构建

从仓库根目录运行 `python src/main.py --help` 查看全部命令。以下示例假设已建立 `.venv` 并安装依赖：

```powershell
# 查看套件能力；--probe 额外执行有超时的工具版本和帮助检查
.\.venv\Scripts\python.exe src/main.py inspect-kit --qt C:\Qt\6.5.3\mingw_64 --probe

# 实际编译、链接并启动生成的临时样例，不读取用户项目
.\.venv\Scripts\python.exe src/main.py inspect-kit --qt C:\Qt\6.5.3\mingw_64 --deep-probe Core --deep-probe Widgets --deep-probe Quick --timeout 120

# 预检、扫描目标和构建
.\.venv\Scripts\python.exe src/main.py preflight C:\Projects\MyApp\CMakeLists.txt --qt C:\Qt\6.5.3\mingw_64 --output C:\Output
.\.venv\Scripts\python.exe src/main.py targets C:\Projects\MyApp\CMakeLists.txt --qt C:\Qt\6.5.3\mingw_64 --output C:\Output
.\.venv\Scripts\python.exe src/main.py build C:\Projects\MyApp\CMakeLists.txt --qt C:\Qt\6.5.3\mingw_64 --output C:\Output --target MyApp --config Release --format zip --smoke-test

# 部署已有程序；原目录及显式依赖目录用于查找第三方 DLL
.\.venv\Scripts\python.exe src/main.py deploy C:\Build\MyApp.exe --qt C:\Qt\6.5.3\mingw_64 --output C:\Output --dependency-path C:\Libraries\bin

# 将已有发布目录制成安装包，需要另行安装 Inno Setup 6/7
.\.venv\Scripts\python.exe src/main.py artifact C:\Output\release --format inno --name MyApp --package-version 1.0.0
```

通过 `--preset NAME` 复用 CMake 配置，`--cmake-arg=-DFEATURE=ON` 传入额外参数，`--toolchain PATH` 指定工具链文件；`--install` 使用项目自身的安装规则。额外参数不能覆盖本次专用构建目录或重定向到其他源码目录。

常用新增选项：`--stage-timeout`、`--total-timeout`、`--installer-timeout`，以及可重复的 `--translation-language`、`--exclude`、`--installer-language`。`--no-translations` 与指定翻译语言互斥；`--archive-symbols` 归档 PDB。运行库使用 `--runtime-policy` 和 `--runtime-redist`；签名使用 `--sign-certificate` 或 `--sign-thumbprint`、可选 `--sign-tool`/`--sign-timestamp`。安装元信息与签名等 Windows 专属选项不能用于其他后端。

命名配置也可从 CLI 管理，例如 `profiles list`、`profiles import NAME --file project.json`、`profiles export NAME --file exported.json`、`profiles command NAME` 和 `profiles batch NAME --file jobs.json`。`--store PATH` 可指定独立配置库，默认使用用户数据目录。

批量任务使用 JSON，路径相对于该 JSON 文件所在目录解析。例如：

```json
{
  "defaults": {
    "project": "C:/Projects/MyApp/CMakeLists.txt",
    "output": "C:/Output",
    "options": { "output_format": "zip", "keep_failed": true }
  },
  "jobs": [
    {
      "matrix": {
        "qt": ["C:/Qt/5.15.2/mingw81_64", "C:/Qt/6.5.3/mingw_64"],
        "configuration": ["Release", "Debug"]
      }
    }
  ]
}
```

```powershell
.\.venv\Scripts\python.exe src/main.py batch .\jobs.json --report .\batch-result.json
```

任务按顺序执行，最多展开 256 项；`--fail-fast` 在首个失败后停止，Ctrl+C 取消当前任务。报告路径须为新文件，开始执行任务前就检查冲突，结果同时以 JSON 输出到 stdout。Windows 构建失败默认保留现场及诊断报告，可用 `--discard-failed` 关闭保留。

命令行还提供本地 SDK 后端；这些后端已有流程和合成回归，真实跨平台构建及设备验收须按项目补充：

| 后端 | 运行条件与输出 |
| --- | --- |
| `android` | 对应 Qt Android 套件及 SDK、NDK、JDK；Qt 6 CMake 使用套件工具链，qmake 使用原生 APK/AAB 规则，收集 APK/AAB |
| `wasm` | 对应 Qt WebAssembly 套件及已激活的 Emscripten 环境，收集 HTML、加载脚本、Wasm 和运行资源 |
| `linux` | 在 Linux 主机运行，使用工程安装规则整理原生程序并检查包外 Qt 依赖 |
| `macos` | 在 macOS 主机运行，使用安装规则和 `macdeployqt` 整理 `.app`；支持部署已有 `.app` |

通过 `--backend android`、`--backend wasm` 等选项选择。Linux/macOS 后端需要在对应系统用 Python 3.11 运行源码 CLI，并准备本机 Qt/CMake 等工具；此 CLI 路径使用标准库，不安装面向 Windows 界面的整份依赖清单。移动平台仍需相应 SDK。Windows 桌面安装包、各后端流程可用和目标设备实际运行是不同的验证范围。

### 应用更新

程序支持自动检查和下载更新，也可在「关于」页手动检查。下载完成后，点击安装按钮完成更新并重新启动程序。

自动下载可在「设置」中关闭。安装更新前，请先完成或停止当前打包任务。

### 从源码运行

需要 Windows x64 和 64 位 Python 3.11。在项目根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe src/main.py
```

源码运行支持检查和下载更新；应用内安装更新需使用安装版。

### 构建本工具的安装包

安装 Inno Setup 6 或 7，并完成上述依赖安装后执行：

```powershell
.\.venv\Scripts\python.exe packaging/build_windows.py
```

生成的安装包位于 `dist/QtPackageTool-Setup-x64.exe`。

### 许可证

本项目采用 [GPLv3 许可证](https://github.com/NCFXZ/QtPackageTool/blob/main/LICENSE)。

## English

A Windows tool for building and packaging Qt C++ projects. Select a project and a Qt kit to compile the application and collect it with the required Qt runtime dependencies in the output folder.

### Features

- Supports qmake (`.pro`) and CMake (`CMakeLists.txt`) projects.
- Automatically detects Qt kits and matches MinGW or MSVC build tools.
- Supports Release and Debug builds, collecting Qt runtime libraries, plugins, and QML dependencies.
- Includes additional files, folders, and selected Qt components.
- Shows live build progress and logs, with controls to stop packaging, copy logs, and save logs.
- Saves project settings automatically and supports English, Simplified Chinese, and light and dark themes.
- Supports in-app updates that prefer changed files and fall back to the full installer if an update fails.

Version 1.1.0 adds the following capabilities. Check the Release version when downloading:

- Capability-based recognition of Qt 4/5/6 and shared/static kits, with separate build and deployment requirements. CMake kits do not require qmake.
- A one-click setup check before packaging (no build: kit, compiler, build tools, output folder and free space), deployment of existing EXEs, multiple CMake executable targets, and qmake SUBDIRS projects.
- CMake Presets, toolchain files, additional build arguments and project install rules. CMake also supports RelWithDebInfo and MinSizeRel.
- Explicit third-party DLL search paths, delay-import diagnostics, WebEngine resource checks, and optional bounded startup observation.
- JSON/HTML deployment reports, SHA-256 file manifests, retained failure diagnostics, ZIP archives, and Inno installers for user projects.
- A CLI and sequential build matrices across Qt kits and configurations.
- Named project profiles, CLI/batch exports, compatible compiler selection, rescanning and generated Core/Widgets/Quick compile checks through the existing advanced dialogs.
- Optional translation/component deployment policies, exclusions, separate PDB archives, official MSVC runtime policies, and project/installer signing.
- Independent sanitized task logs and optional stage/total time limits, while the on-screen log stays bounded.

Qt version, compiler, architecture and module compatibility still apply. Detection is distinct from real acceptance. See [1.1.0 validation](docs/VALIDATION_1.1.0.md) for this version's results and limits, and [1.0.0 validation](docs/VALIDATION_1.0.0.md) for historical results. Qt 4, static Qt, clang-cl, legacy MSVC and ARM64 paths need corresponding real environments. Passing Qt 5/6 MinGW x86/x64 cases does not validate other versions or ABIs. Static plugins must already be linked by the project; deployment cannot add an unlinked plugin.

### Download and Installation

Download `QtPackageTool-Setup-x64.exe` from [GitHub Releases](https://github.com/NCFXZ/QtPackageTool/releases/latest).

Supports Windows 10/11 x64. The installed app does not require a separate Python installation.

To build projects, you also need:

- A Qt development kit and matching MinGW or MSVC build tools.
- CMake for CMake projects.
- For MSVC, the C++ development tools and Windows SDK from Visual Studio or Build Tools.

### Usage

1. Open **Project Setup** and select a Qt kit.
2. Select the project file, output folder, and Release or Debug mode.
3. Add Qt dependencies and external files as needed.
4. Open **Packaging** and click **Start Packaging**.
5. When finished, click **Open Package Folder** to view the result.

Each package is saved in a separate folder to avoid overwriting existing results. Add any extra third-party DLLs, configuration files, or other project files through **External Files**.

In version 1.1.0, **Project Selection** also accepts an existing EXE, which is deployed without building, and **Package Format** chooses a folder, ZIP archive or installer. For complex projects, set presets, arguments and the smoke test in **Advanced Options** and use **Read Targets** there; **Check Setup** on the **Packaging** page checks the kit, compiler, build tools, output folder and free space without building, and writes the results to the log. Existing EXEs still require a matching Qt kit. DLL resolution only uses explicit search directories and the selected Qt kit; Windows system DLLs and developer MSVC debug runtimes are not copied.

Startup observation removes developer Qt/QML environment paths, records exit codes and plugin diagnostics, and closes its owned process tree when the interval ends. Surviving that interval does not establish complete functionality or clean-machine compatibility.

### Project Profiles, Toolchains and Diagnostics

**Advanced Options** retains the existing cards and provides profile, toolchain and distribution settings:

- Save named project profiles, import/export project JSON, export batch JSON, or copy the matching CLI command. Relative paths are based on the configuration file. Review paths, resources and kit availability on the destination machine. Saved/exported sensitive arguments are redacted; replace `[redacted]` values before building. Exports require a new file path.
- Select a compiler that passes architecture/ABI checks and rescan installations. MSYS2 GCC/MSVCRT, GCC/UCRT and Clang/UCRT are not treated as interchangeable; unknown ABI combinations are not automatically paired.
- Deep checks generate temporary Core, Widgets or Quick projects and actually compile, link and start them. They currently target Windows desktop; Quick checks require Qt 5/6. Compatibility distinguishes detected, paired, build-verified and startup-verified states, scoped to the tested modules, Release configuration, host and tool files. Changes to the tools or Qt runtime invalidate old records. Checks use the selected kit's runtime paths and offscreen platform, so they do not replace display, clean-Windows or device acceptance.
- DLL folder suggestions read bounded CMake/vcpkg/Conan configuration and existing directories; only confirmed folders are added. Existing-EXE deployment does not recursively scan all QML below its parent; specify the QML source folder explicitly when needed.
- Complete task logs are written to source `logs/tasks/` or installed `%LOCALAPPDATA%\QtPackageTool\logs\tasks`, with secret filtering before persistence. These logs complement the global `app.log`. Log-write failures do not change failure-retention policy.

### Deployment and Distribution Settings

Choose Qt translation languages, disable translations or selected graphics runtime components. Available options are checked against the selected `windeployqt --help`; unsupported switches fail clearly. Relative exclusion patterns apply to this run's staging copy and cannot remove identified entry points or runtime-sensitive Qt/DLL/QML files. PDB files can be archived separately with SHA-256 sidecars.

MSVC runtime policies are:

- `external` (default): report target runtime requirements independently of the developer machine's installed CRT.
- `redist`: validate the signature/digest of a user-provided official Redistributable for the required architecture/version, bundle it, and let the generated Inno installer install it on the target.
- `app-local`: copy checked runtime files from the matching Visual Studio Redist CRT folder; `--runtime-redist` can select that folder explicitly. Debug CRT files are not distributed; early side-by-side CRT versions use the official Redistributable policy.

Installer settings include a stable AppId, publisher, icon, license file, languages and desktop shortcut. Optional SignTool integration uses a certificate-store thumbprint or PFX, timestamping and signature verification on project copies and the final installer. PFX passwords are read only from `QTPACKAGETOOL_SIGN_PASSWORD` in the process environment, suitable for CI secret injection; they are not saved in profiles or the GUI. Real certificates, timestamp services, CRT installation and permission behavior require separate acceptance.

Stage and total build limits use seconds; `0` disables a limit. Startup-observation and Inno compilation deadlines are separate settings. Timeout/cancellation terminates the run's owned process tree, and temporary files follow the selected retention policy.

### CLI and Batch Builds

Run `python src/main.py --help` from the repository root for all commands. After installing the dependencies in `.venv`, use:

```powershell
.\.venv\Scripts\python.exe src/main.py inspect-kit --qt C:\Qt\6.5.3\mingw_64 --probe
.\.venv\Scripts\python.exe src/main.py inspect-kit --qt C:\Qt\6.5.3\mingw_64 --deep-probe Core --deep-probe Widgets --deep-probe Quick --timeout 120
.\.venv\Scripts\python.exe src/main.py preflight C:\Projects\MyApp\CMakeLists.txt --qt C:\Qt\6.5.3\mingw_64 --output C:\Output
.\.venv\Scripts\python.exe src/main.py targets C:\Projects\MyApp\CMakeLists.txt --qt C:\Qt\6.5.3\mingw_64 --output C:\Output
.\.venv\Scripts\python.exe src/main.py build C:\Projects\MyApp\CMakeLists.txt --qt C:\Qt\6.5.3\mingw_64 --output C:\Output --target MyApp --config Release --format zip --smoke-test
.\.venv\Scripts\python.exe src/main.py deploy C:\Build\MyApp.exe --qt C:\Qt\6.5.3\mingw_64 --output C:\Output --dependency-path C:\Libraries\bin
.\.venv\Scripts\python.exe src/main.py artifact C:\Output\release --format inno --name MyApp --package-version 1.0.0
```

`--probe` executes bounded tool version/help checks. Use `--preset NAME`, `--cmake-arg=-DFEATURE=ON`, `--toolchain PATH` and `--install` to use project build settings. Additional arguments cannot replace the isolated build directory or redirect the source directory. Inno output requires an installed Inno Setup 6/7 compiler.

Additional options include `--stage-timeout`, `--total-timeout`, `--installer-timeout`, repeatable `--translation-language`, `--exclude` and `--installer-language`, and `--archive-symbols` for PDB archives. `--no-translations` cannot be combined with selected languages. Runtime options are `--runtime-policy`/`--runtime-redist`; signing uses `--sign-certificate` or `--sign-thumbprint`, optionally `--sign-tool`/`--sign-timestamp`. Windows-only installer/runtime/signing policies are rejected by other backends.

Manage named profiles with `profiles list`, `profiles import NAME --file project.json`, `profiles export NAME --file exported.json`, `profiles command NAME`, or `profiles batch NAME --file jobs.json`. `--store PATH` selects a separate store instead of the default user-data location.

Batch JSON contains optional `defaults` and a `jobs` array. Each job may define `matrix.qt`, `matrix.configuration` and `matrix.backend`; the Chinese example above expands to four builds. Paths are relative to the JSON file, jobs run sequentially, and expansion is limited to 256 jobs:

```powershell
.\.venv\Scripts\python.exe src/main.py batch .\jobs.json --report .\batch-result.json
```

`--fail-fast` stops after the first failure; Ctrl+C cancels the active job. Report paths must be new and are checked before running jobs; results are also emitted as JSON on stdout. Windows builds retain failed build files and diagnostics by default; use `--discard-failed` to disable retention.

The CLI also provides local-SDK backends with workflow and synthetic regression coverage. Complete builds and target-device acceptance require separate validation:

| Backend | Requirements and output |
| --- | --- |
| `android` | A matching Qt Android kit, SDK, NDK and JDK; Qt 6 CMake uses the kit toolchain, qmake uses native APK/AAB rules, and APK/AAB artifacts are collected |
| `wasm` | A matching Qt WebAssembly kit and activated Emscripten environment; collects HTML, loader scripts, Wasm and runtime resources |
| `linux` | Runs on a Linux host, stages project install rules, and checks Qt dependencies outside the package |
| `macos` | Runs on macOS, stages install rules and uses `macdeployqt` for `.app` bundles; also deploys existing `.app` bundles |

Select a backend with `--backend android`, `--backend wasm`, and so on. Linux/macOS backends run through the source CLI with Python 3.11 and native Qt/CMake tools on their corresponding hosts. This CLI path uses the standard library and does not require the Windows GUI dependency list. Mobile targets still require their SDKs. The Windows desktop package, backend workflow coverage and actual target-device acceptance are separate validation scopes.

### App Updates

The app can automatically check for and download updates. You can also check manually in **About**. Once the download finishes, click the install button to update and restart the app.

Automatic downloads can be disabled in **Settings**. Finish or stop any active packaging task before installing an update.

### Run from Source

Requires Windows x64 and 64-bit Python 3.11. Run these commands from the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe src/main.py
```

Update checks and downloads are available when running from source. In-app update installation requires the installed version.

### Build the Installer

Install Inno Setup 6 or 7 and the dependencies above, then run:

```powershell
.\.venv\Scripts\python.exe packaging/build_windows.py
```

The installer is generated at `dist/QtPackageTool-Setup-x64.exe`.

### License

This project is licensed under [GPLv3](https://github.com/NCFXZ/QtPackageTool/blob/main/LICENSE).
