# AE2Claude

让 AI 通过 MCP、命令行或 Python 操控 After Effects：读取工程、编辑图层与关键帧、运行 JSX、预览画面。

**当前版本：AE2Claude 5.2.0**。

## 镜头修改与验收

- 通过 MCP 调用 ae_edit_shot，指定合成 ID 和与 ae_apply_plan 相同的操作数组。默认预检，将返回的 expected 原样传回并设置 dry_run=false 执行。CLI 使用 ae2claude edit-shot 读取 JSON 方案，增加 --apply 才执行。
- 执行前复制已保存的工程。有未保存编辑时会停止，仅明确同意先保存当前工程时使用 save_current_aep 或 --save-current-aep。修改结果留在 AE 中供验收。遇到部分完成或结果未知，先回读工程，勿自动重试。
- 支持按关键帧自动取样或指定 1 至 8 个从零开始的帧号。返回前后拼图、逐帧差异、曲线关键帧回读数量及完整工作区状态。抽样和阈值差异仅供辅助判断。
- 多帧预览指定 purpose=motion 时自动选择降采样倍率，purpose=detail 配合 roi 做原尺寸局部检查，purpose=source 保留完整 PNG。省略用途时按区域自动选择，传 null 沿用原有手动模式。
- 原生批量关键帧按合成帧网格吸附，frame_policy=strict 会拒绝非整数帧。运动检查报告偏移位置。MoBar 预检返回 guard，执行时以 expected_guard 传回，关键帧和属性命令必须使用该保护。


[5.0 改动、兼容性与实测](docs/AE2Claude-5.0.md) · [Windows 最新版下载](https://github.com/backtime1993/AE2Claude/releases/latest)。
5.0 在 Windows x64、Python 3.12、AE 2025 25.6.4x3 及 Beta 27.0x63 上验收。4.x 的实机记录包括 AE 2025 25.6.4x3 和 Beta 27.0x58。
AE 2026（26.x）已加入安装目标及窗口识别；当前机器未发现正式版安装，真机加载待验证。

## 主要能力

- **工程与动画**：稳定 ID 寻址、属性批处理、原生批量关键帧和变换采样。
- **画面检查**：单帧预览、时间线拼图、修改前后像素差分。
- **自动化**：JSX 脚本库、后台任务、检查点、结构化错误与急停。
- **可复用任务**：项目/用户 Skill 发现、`/skill-name` 任务包、工具白名单及只读 PV/关键帧报告。
- **PV 制作接口**：MOGRT / Essential Graphics、形状操作器与虚线、保留样式的局部改字、关键帧插值、工程归类及渲染输出，默认先生成方案。参见[参数与使用边界](docs/PRODUCTION.md)。
- **客户端**：Codex、Claude Code 和其他 MCP 客户端；也可直接使用 CLI / Python。

## 安装与连接

1. 获取仓库，在仓库目录运行 `uv sync --locked`。
2. 完整 Windows 发布包已含 `build/Release/AE2Claude.aex`；源码用户按 [构建说明](docs/BUILDING.md) 编译。单独的 Python wheel 不包含原生插件。
3. 将 Python 3.12 的 `python312.dll` 放到 AE 的 `Support Files` 目录，关闭 AE，再运行 `deploy.bat`。默认优先 Beta，未安装 Beta 时选择最新受支持正式版；AE 2026 使用 `deploy.bat "Adobe After Effects 2026"`。
4. 重启 AE，将 [MCP 配置模板](.mcp.json.template) 中的路径改成仓库绝对路径，添加到客户端。

Codex 可安装仓库内的[单入口插件](.codex-plugin/plugin.json)。先运行 `uv sync` 安装锁定依赖；MCP 启动使用 `uv run --no-sync`，不安装依赖、不启动 AE。原生插件仍需完成上述安装。

当前源码的 AE 桥默认端口为 **18889**，PinClicker 仍为 **8891**。从旧版升级时同步更新服务文件和 MCP 配置中的 `AE2CLAUDE_PORT`；旧版 v4.4.0 发布包仍使用 8089，不要混用两版配置。

4.5.0 新增原生批量采样、素材/代理清单、关键帧缓动与空间切线读取、图层标志和混合模式控制，并修复同步渲染阻塞与本地接口网页来源校验。参见[原生能力与验证](docs/native-automation-4.5.md)及[社区实现对照](docs/community-review-20260926.md)。

## 常用命令

在仓库目录运行：

```powershell
uv run ae2claude status
uv run ae2claude capabilities
uv run ae2claude --help
```

连接后可以直接让 AI：

> 读取当前合成，列出图层；不要修改工程。
>
> 在 0、0.5、1 秒抽帧，生成时间线拼图。

普通写入默认自动执行，破坏性操作要求确认；仅查看时可在 MCP 配置中设置 `AE2CLAUDE_APPROVAL_MODE=readonly`。超时或急停不会强制终止已经进入 AE 的操作，重试前应先回读结果。

## MoBar User Panel 2

Agent 可以用中文名、面板编号或英文命令查询。运行时使用精确命令名，参数帮助会说明作用范围、模式、所需选择和外部预设。

- `ae2claude mobar help 闪白` 查找命令，`ae2claude help mobar white-flash` 显示调用示例。
- `ae2claude mobar context` 读取合成、所选图层、属性路径和所选关键帧。通过 `mobar select --help` 可按合成与图层 ID 设置选择。属性路径使用 match name 或从 1 开始的索引。
- MCP 先用 `ae_tools(query="闪白")` 查询，然后通过 `ae_invoke` 调用 `ae_mobar_white_flash`。传入 `dry_run=true` 可检查当前选择。执行属性或关键帧命令时，将预检返回的 `guard` 原样传给 `expected_guard`。传入 `expected_comp_id` 和 `expected_layer_ids` 可防止切换合成或图层后误操作。
- `ae_mobar_help` 列出已封装命令及仅适合手动操作的条目。Cosine 摇荡优先使用可用的原预设，也支持内置可调控件。Elastic 弹性使用本机已审阅的面板预设，GrowBounds 需安装对应效果。

## Skill 与 PV 检查

```powershell
uv run ae2claude skills
uv run ae2claude skill /pv-preflight --run
uv run ae2claude skill /motion-review --run
uv run ae2claude skill "/motion-review 检查标题出场" --offline
```

把团队任务放在 `<项目>/skills/<name>/SKILL.md` 或 `<项目>/.ae2claude/skills/<name>/SKILL.md`；
个人任务默认放在 `~/.ae2claude/skills`。缺省只读、空工具白名单；需要哪些工具就明确声明哪些。
MCP 客户端用 `ae_skills` → `ae_skill` → `ae_skill_execute`；两个内置检查可直接用 `ae_skill_run`。
自定义 Skill 提供给外部 Agent 执行，不会凭 Markdown 自动运行脚本或启动模型。
详情见 [Skill 协议、示例与权限边界](docs/SKILLS.md)。

## 文档

| 内容 | 入口 |
| --- | --- |
| 版本变化、升级与限制 | [CHANGELOG](CHANGELOG.md) |
| CLI / Python / Puppet 使用参考 | [使用参考](docs/USAGE.md) |
| 可复用 Skill 与只读 PV / 动画检查 | [Skill 能力系统](docs/SKILLS.md) |
| 原生批量关键帧与采样 | [原生自动化](docs/NATIVE_AUTOMATION.md) |
| 拼图、差分与 JSX 脚本库 | [多帧预览与脚本库](docs/FRAME_REVIEW_AND_LIBRARY.md) |
| 构建、安装与回退 | [构建说明](docs/BUILDING.md) |
| 跳过主页、崩溃修复提示与回退 | [启动设置](docs/STARTUP.md) |
| 9 月 29 日本机问题修复与验证 | [实机回归记录](docs/LIVE_REGRESSIONS_20260929.md) |
| Beta 第二轮批处理修复 | [199 项回归与限制](docs/BETA_BATCH_INTEGRITY_20260929.md) |
| 长时间轴、批次依赖与静态赋值修复 | [两版 AE 的 214 项回归记录](docs/BETA_TIMELINE_20260929.md) |
| Beta 激活后缩成标题栏 | [还原矩形根因与修复](docs/WINDOW_FOCUS_20260929.md) |
| 测试及发布前验收 | [测试](docs/TESTING.md) · [发布清单](docs/RELEASE_CHECKLIST.md) |

## 致谢与许可

阻塞报错排障：[`ae_capture_blocked_ui`](docs/BLOCKED_UI_CAPTURE.md) 在 AE 被模态弹窗阻塞时按需返回完整弹窗图片；正常状态不截图，无需调用 JSX 或 Computer Use 获取该类证据。

原生核心基于 [PyShiftAE](https://github.com/Trentonom0r3/PyShiftAE)，采用 [AGPL-3.0](LICENSE)。其他设计参考与依赖说明见 [第三方声明](THIRD_PARTY_NOTICES.md)。
