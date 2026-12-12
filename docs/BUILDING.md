# 构建、安装与回退

5.5.0 的 Windows x64 完整包包含 `build/Release/AE2Claude.aex`
及同版本配套源码、脚本、预设和部署工具。另行提供的 wheel / sdist 只包含
Python 客户端，不能代替原生插件。发布附件中的验证报告区分历史实机验收与本次打包检查。

## 从源码构建原生插件

需要 Windows x64、Visual Studio 2022 C++ 工具、Python 3.12、pybind11、
vcpkg（Boost）和本地授权 Adobe AE SDK。SDK suite 要求见
[原生自动化](NATIVE_AUTOMATION.md#build-and-acceptance)；SDK 文件不进入 Git。

先按 [工程治理](PROJECT_GOVERNANCE.md) 用 `tools/bootstrap.ps1` 配置
本地 SDK 联接，再在 VS Developer Command Prompt 中设置实际依赖路径：

```bat
set PYTHON_DIR=C:\Python312
set VCPKG_INSTALLED=C:\vcpkg\installed
set PYBIND11_DIR=C:\pybind11
MSBuild src\PyShiftAE\Win\PyShiftAE.vcxproj /p:Configuration=Release /p:Platform=x64
```

唯一部署产物为 `build/Release/AE2Claude.aex`。保留构建日志、源码提交和
SHA-256；原生源码变化后重新构建，不能凭磁盘上存在 AEX 就当作当前产物。
5.5.0 已重编原生插件。加载后应显示 `native-automation-5.5`，并在
`nativeOperations` 里提供 `pixel_probe`、`audio_pcm` 和 `render_changes`。
更新客户端后也要重启仍在使用旧模块的常驻 MCP 进程。
[5.5 使用与验证](AE2Claude-5.5.md)列出了两套宿主的测试条件。

## 构建公开发布包

使用通用目录名编译 AEX（包括 Python、Boost 与 pybind11 头文件目录）。运行 `python tools/build_python_release.py --no-sources` 构建 Python 包，再用 `python tools/check_native_paths.py build/Release/AE2Claude.aex dist/<wheel文件名>` 核查原生产物。可重复传入可选参数 --private-root 指定本机工作目录；若预编译静态库中含有旧路径，也要按原版本从源码重编该依赖。

## 安装或升级

1. 保留上个版本的完整包、Python 依赖锁文件和 AEX；保存自己的工程。
2. 在新版本仓库运行 `uv sync --locked`；如使用 PinClicker，在
   `extensions/pin-clicker` 运行 `npm ci --omit=dev --no-audit --no-fund`。
3. 确保目标 AE 的 `Support Files/python312.dll` 存在，关闭目标 AE。
4. 运行 `deploy.bat`（优先已安装 Beta，否则最新受支持正式版）或 `deploy.bat "Adobe After Effects 2026"`。
   同步包括 AEX、server、bridge、`ae_native_protocol.py`、旧 CLI、scripts、presets 及 MCP 模块。
   兼容面板随同一次事务更新，固定目标为 `Support Files/Scripts/ScriptUI Panels/AE2Claude Review.jsx`，不改其他面板。UXP 开发面板单独加载。
5. 在重启前用以下命令逐文件核验，再启动 AE 并重启 MCP 客户端：

```powershell
pwsh -File tools/sync-installation.ps1 -Mode Verify -AllSupported
uv run ae2claude status
```

通过 MCP 调用 `ae_native_status`，核对插件路径与哈希，并检查
`features.nativeAutomation` 和 `native.automationRevision`。磁盘文件已复制
不代表运行中的 AE 已加载它。安装脚本识别旧 AE 产品名不等于已验证其兼容性。

## 回退

关闭 AE 和 MCP 客户端，切回保存的旧版本目录及其匹配 AEX，用该版本的
同步脚本恢复对应文件，然后重新安装该版本的锁定依赖并重启。
同步备份在 `state/backups`，它只保存被替换文件，不是完整工程或完整安装备份。
同步不会自动删除新增文件；检查新版本独有文件（如 `ae_native_protocol.py`），
根据旧版完整清单处理。再次核对哈希、版本和只读工程访问，勿混用新旧 server/AEX。

Python 安装包构建：`uv build --no-sources`。完整原生发布包还需配套源码、
脚本、预设、安装工具、依赖清单、第三方声明及 SHA-256，详见
[发布清单](RELEASE_CHECKLIST.md)。


### Windows installation failure safety

Run `deploy.bat` from an elevated terminal. Apply rejects a non-administrator
before any installed file changes. For each AE target, all changed files are
preflighted, staged on the target volume, hashed, and backed up before commit.
An in-process failure restores replaced files and removes only newly installed
files; `state/backups/.../transaction.json` records committed, rolled-back or
rollback-failed state. This is not crash-atomic across the entire file set: a
power loss or a rollback permission failure requires recovery from the journal
and backup before launching AE. Close AE before deployment.

PiPL preprocessing uses UTF-8 MSBuild Exec tasks and relative intermediate names;
space-containing and Chinese project paths are supported. C4700, C4715, C4302,
C4311 and C4286 diagnostics are build errors instead of ignored warnings.


### AE 2026（26.x）

安装器支持 `Adobe After Effects 2026`，`-AllSupported` 会检查已部署插件或
Python DLL 的 2026 安装。自定义 Adobe 产品父目录使用
`pwsh -File tools/sync-installation.ps1 -Mode Apply -Target "Adobe After Effects 2026" -AdobeRoot "D:\Adobe"`。
弹窗诊断默认识别标准 Adobe 目录中的 2023–2026 与 Beta；自定义目录需在 MCP
进程设置 `AE2CLAUDE_UI_EXE` 为实际 AfterFX.exe 的完整路径。多个 AE 实例同时运行时
诊断拒绝猜测目标；该变量可将诊断限定到一个安装。原生界面刷新仅匹配插件所在进程，
不再依赖窗口类的次版本号。

2026 真机验收：先 Verify 安装哈希，再启动正式版，设置
`AE2CLAUDE_LIVE_TEST=1`、`AE2CLAUDE_EXPECTED_AE_MAJOR=26` 后运行
`uv run python -m unittest discover -s tests -p test_live_ae27.py -v`。
该历史文件名包含 27，但主版本断言由环境变量指定；PinClicker 检查另需扩展可用。
源码回归和原生构建通过不能替代 26.x 的真实加载、工程读取和原生操作验收。
