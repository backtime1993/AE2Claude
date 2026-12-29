# AE2Claude

**AE2Claude 5.6.0** 支持通过 Windows 命名管道直接执行脚本和传输二进制画面，可发现多个 AE 实例。原有批量处理、HTTP 和 Python 功能继续可用。[下载 Windows x64 完整包](https://github.com/backtime1993/AE2Claude/releases/download/v5.6.0/AE2Claude-5.6.0-windows-x64.zip) · [5.6 连接、预演和复核](docs/AE2Claude-5.6.md)

用中文让 **Codex、Claude Code** 等 AI 助手在 **After Effects** 里改图层、调关键帧，再对照修改前后的画面。支持 MCP、命令行和 Python。

**[5.5 画面反查与局部恢复](docs/AE2Claude-5.5.md)**　·　[快速开始](#快速开始)　·　[试改一个镜头](#试改一个镜头)　·　[文档](#文档)　·　[已公开的版本](https://github.com/backtime1993/AE2Claude/releases)

> 让 ORBIT 标题从第 0 帧开始线性淡入，到第 24 帧结束，不透明度从 20% 变到 100%。只在首尾打关键帧，另取第 12 帧检查过渡。先给我看方案。

![标题淡入示意图。第 0 帧和第 24 帧是关键帧，第 12 帧仅取样，不透明度依次为 20%、60% 和 100%。](assets/shot-review.svg)

*淡入示意图。菱形是写入的关键帧，圆点是额外检查的画面。*

## 快速开始

准备好 **Windows x64、Python 3.12 x64 和 uv**。将配套的 Windows 完整包解压到固定目录，核对客户端和 AE 原生插件来自同一版本。升级时一起更新两者。
完整包已包含 AE 原生插件。使用源码或 Python wheel 时，请另行[构建或安装插件](docs/BUILDING.md)。

### 1. 安装到指定的 AE

保存工程并关闭目标 AE。检查 AE 的 `Support Files` 目录，如果缺少 `python312.dll`，从本机 Python 3.12 安装目录复制一份。

在解压目录打开 PowerShell，先安装依赖，再按下表选择**一条**部署命令。

```powershell
uv sync --locked
```

| AE 版本和验证情况 | 部署命令 | 连接端口 |
| --- | --- | --- |
| Beta · 27.1x71 | `.\deploy.bat "Adobe After Effects (Beta)"` | `18889` |
| 2025 · 25.6.4x3 | `.\deploy.bat "Adobe After Effects 2025"` | `18925` |
| 2026 · [待实测](docs/AE2026_COMPATIBILITY.md) | `.\deploy.bat "Adobe After Effects 2026"` | `18889` |

### 2. 确认连到了正确的工程

启动目标 AE，打开一个工程和合成。Beta 与 2026 的默认端口相同，同时运行时请通过实例列表选择目标。
在刚才的 PowerShell 窗口设置对应端口，再检查连接。

```powershell
# Beta 和 2026 用 18889，AE 2025 请改成 18925
$env:AE2CLAUDE_PORT = "18889"
uv run --no-sync ae2claude status
```

返回 `"ok": true` 后，核对 `project` 和 `comp` 是否对应当前工程和合成。只用命令行或 Python 的用户可以直接查看[使用示例](docs/USAGE.md)。

分析或修改后，在 AE 的「窗口」菜单打开 **AE2Claude Review**，点击「最新报告」。Beta 27.1 还可通过 Adobe UXP Developer Tools 加载 **AE2Claude 镜头复核**，在面板内切换处理前、处理后、差异图，或按目录回看历次检查。也可以直接打开工具返回的离线网页。详见[如何复核](docs/AE2Claude-5.5.md#查看报告)。

### 同时处理两个工程

Beta 和 2025 分别使用各自的入口。需要两个 Beta 时，先正常启动第一个，在 PowerShell 7 运行 `./tools/start-second-beta.ps1`。它检查主实例，正常启动第二个编辑器并核对进程和连接。两个窗口都不会自动收起。已连接时复用，遇到端口冲突或实例归属不明时停止。第二个 Beta 使用本机端口 `19271`，不会在主实例退出后自动接管 `18889`。两个工程要用不同的文件和输出目录。

在默认 Beta 工作区使用 `ae_invoke` 调用 `ae_instances`，核对两个工程的路径、未保存状态和活动合成。再用 `ae_invoke` 调用 `ae_instance_batch`，传入所选实例完整的 `target` 和与 `ae_batch` 相同的 `operations`。每个批次独立连接，逐项核对工程路径，沿用原有权限。切换、另存或重启后先重新发现。未保存工程都显示为 `unsaved`，此时应先核对内容。普通 `ae_batch` 仍只指向默认实例。

运行 `ae2claude instances` 可列出可用实例。Python 客户端使用 `AEBridge(pid=target["pid"], expected_session=target["sessionId"])` 连接原生实例。旧版目标只有端口时使用 `AEBridge(port=target["port"], expected_session=target["sessionId"])`。长脚本仍需在写入时核对工程和图层。第二个 Beta 不使用主实例的 PinClicker 桌面辅助。

### 3. 接入 AI 助手

将 [MCP 配置模板](.mcp.json.template)中的 `ae2claude` 服务加入客户端。Codex 也可以使用仓库内的[插件入口](.codex-plugin/plugin.json)。

- **路径**　将模板中的 `<ABSOLUTE_PATH_TO_AE2CLAUDE>` 换成解压目录的绝对路径，例如 `D:/Tools/AE2Claude`。
- **端口**　客户端的 `AE2CLAUDE_PORT` 也要与上表一致。保存配置后重启客户端。

先让助手做一次只读检查。

> 告诉我当前合成的名称、帧率和时长，列出选中图层的名称和 ID。不要修改工程。

> [!TIP]
> 如果只想查看工程，把 MCP 配置中的 `AE2CLAUDE_APPROVAL_MODE` 设为 `readonly`。默认的 `auto` 允许普通写入，破坏性操作需要确认。设为 `manual` 可以要求每次写入都带确认参数。

## 试改一个镜头

在已保存的测试工程中，选中名为 **ORBIT** 的标题层。确保它覆盖第 0 至 24 帧，不透明度上没有关键帧或表达式。

1. **预检**　把页首的要求发给助手，指定使用 `ae_edit_shot`。核对目标合成、图层 ID、两个关键帧和三个取样点。
2. **执行**　确认方案后，让助手按原方案执行。工具会先备份已保存的工程，再把修改放进一个撤销组，并将工作区设为合成全长。修改留在 AE 中，方便你检查后再保存。
3. **对照**　查看修改前后的两张拼图和逐帧差异，确认回读到两个关键帧。中间帧的不透明度应为 60%。最后按正常速度播放，判断淡入节奏是否合适。

<details>
<summary>展开查看同一示例的 JSON 方案和调用方法</summary>

把 `comp_id` 和 `layer` 换成实际的合成 ID 和图层 ID，保存为 `shot.json`。帧号从 0 开始。`keys` 决定写入位置，`frames` 决定对比哪些画面。

```json
{
  "comp_id": 101,
  "frames": [0, 12, 24],
  "operations": [
    {
      "op": "curve",
      "layer": 202,
      "path": ["ADBE Transform Group", "ADBE Opacity"],
      "keys": [
        { "frame": 0, "value": 20 },
        { "frame": 24, "value": 100 }
      ]
    }
  ]
}
```

- **MCP**　将上述参数传给 `ae_edit_shot`。默认只预检。执行时保留原参数，原样传回预检结果中的 `expected`，再加上 `dry_run=false`。工程状态变化后请重新预检。
- **命令行**　`uv run --no-sync ae2claude edit-shot shot.json` 只做预检。把返回的 `expected` 加到 JSON 顶层，确认方案后才在命令末尾加 `--apply`。新开终端时，AE 2025 用户可在 `edit-shot` 前加 `--port 18925`。
- **取样**　`frames` 接受 1 至 8 个递增且不重复的整数帧号。省略后会按关键帧自动取样，没有可用关键帧时在合成内均匀取样。

</details>

> [!IMPORTANT]
> 有未保存的修改时，镜头预检默认停止。仅在同意先保存当前工程时使用 `save_current_aep=true` 或 `--save-current-aep`。遇到超时、部分完成或结果未知，请先回读工程。急停无法强制中断已进入 AE 的操作，直接重试可能重复写入。

## 更多用法

| 想做什么 | 可以这样问助手 |
| --- | --- |
| 反查白边 | 先只读检查第 126 帧坐标 (882, 411)。沿预合成查到相关图层，给我看效果前、后和差异。 |
| 估计影响 | 这张素材影响哪些总合成和渲染项？单列无法确定的表达式。 |
| 连续检查 | 逐帧看第 0 到 48 帧，跟踪左上角，标出可能的停顿和跳变。改完复查，只重取失效的帧。 |
| 对齐音乐 | 读出合成前 10 秒的节拍和乐句候选，把对应的整数帧列出来。 |
| 局部回退 | 查看刚才的修改记录，只预检恢复标题的不透明度。已经手调过的属性不要动。 |
| 检查动画 | 检查选中图层的关键帧，列出偏离合成帧网格的位置，先不要移动它们。 |
| 检查画面 | 从这个镜头均匀取 6 帧做拼图，再按原始分辨率截取片尾字幕区域。 |
| 修改包装 | 只替换标题里的年份，保留其余文字样式。先列出受影响的图层。 |
| 使用 MoBar | 查找“闪白”，说明需要选中什么、依赖哪些预设，然后检查我当前的选择。 |
| 交付前检查 | 运行 `/pv-preflight`，列出需要我复核的工程问题。 |

<details>
<summary>预览清晰度与关键帧对齐</summary>

`ae_preview_frames` 默认按区域选择模式。查看运动用 `purpose="motion"` 自动降采样，检查细节用 `purpose="detail"` 搭配原图像素坐标 `roi=[左, 上, 右, 下]`，保留完整 PNG 用 `purpose="source"`。传 `purpose=null` 可沿用手动模式。

原生批量写入关键帧时默认吸附到合成帧网格。设置 `frame_policy="strict"` 可拒绝落在两帧之间的时间点。详见[原生自动化](docs/NATIVE_AUTOMATION.md)和[多帧预览](docs/FRAME_REVIEW_AND_LIBRARY.md)。

</details>

<details>
<summary>MoBar User Panel 2 命令与选择保护</summary>

```powershell
uv run --no-sync ae2claude mobar help 闪白
uv run --no-sync ae2claude help mobar white-flash
uv run --no-sync ae2claude mobar context
```

用中文名、面板编号或英文名搜索，执行时使用精确命令名。`mobar context` 可核对合成、选中图层、属性路径和关键帧。`mobar select --help` 说明如何按 ID 设置选择。属性路径可用 match name 或从 1 开始的索引。

通过 MCP 调用 `ae_tools(query="闪白")` 查找命令，再用 `ae_invoke` 调用 `ae_mobar_white_flash`。先传 `dry_run=true` 检查选择。执行属性或关键帧命令时，必须把预检返回的 `guard` 原样传给 `expected_guard`。还可用 `expected_comp_id` 和 `expected_layer_ids` 限定目标。

`ae_mobar_help` 会列出已封装及需要手动操作的条目。Cosine 摇荡支持内置控件，Elastic 弹性依赖本机已审阅的面板预设，GrowBounds 需要对应效果。

</details>

<details>
<summary>复用 Skill 与运行只读检查</summary>

```powershell
uv run --no-sync ae2claude skills
uv run --no-sync ae2claude skill /pv-preflight --run
uv run --no-sync ae2claude skill /motion-review --run
uv run --no-sync ae2claude skill "/motion-review 检查标题出场" --offline
```

团队任务放在 `<项目>/skills/<name>/SKILL.md` 或 `<项目>/.ae2claude/skills/<name>/SKILL.md`，个人任务默认放在 `~/.ae2claude/skills`。自定义 Skill 由外部助手执行，默认只读，工具白名单为空。

MCP 通过 `ae_skills` 发现任务，使用 `ae_skill` 准备任务，使用 `ae_skill_execute` 执行获准的方案。两个内置检查可直接调用 `ae_skill_run`。详见 [Skill 协议与权限](docs/SKILLS.md)。

</details>

## 常见问题

**命令行能连上，助手却找不到 AE？** 检查客户端能否运行 `uv`、解压目录是否移动，以及 MCP 端口是否与目标 AE 一致。MCP 启动时不会自动安装依赖或打开 AE。

**从旧版本升级后连不上？** 同步更新 AE 端插件、服务文件和客户端配置。v4.4.0 使用的 `8089` 已变更。可选的 PinClicker 使用独立端口，AE 2025 用 `8925`，Beta 用 `8891`。

**AE 弹窗挡住了操作？** 用 [`ae_capture_blocked_ui`](docs/BLOCKED_UI_CAPTURE.md) 获取阻塞弹窗的完整图片。正常状态下不会截图。处理弹窗后先检查工程状态，再决定是否继续。

## 文档

| 主题 | 阅读入口 |
| --- | --- |
| 安装与升级 | [构建、安装与回退](docs/BUILDING.md) · [启动设置](docs/STARTUP.md) · [更新日志](CHANGELOG.md) |
| 5.6 新功能 | [命名管道、断线回执、跨合成检查、双开预演与闪帧溯源](docs/AE2Claude-5.6.md) |
| 分析与复核 | [12 个分析与恢复工具、兼容面板和 UXP](docs/AE2Claude-5.5.md) |
| 自动化 | [CLI、Python 与 Puppet](docs/USAGE.md) · [批量采样与关键帧](docs/NATIVE_AUTOMATION.md) · [Skill](docs/SKILLS.md) |
| 合成与输出 | [文字、形状、MOGRT 与渲染](docs/PRODUCTION.md) · [拼图、差分与 JSX 脚本库](docs/FRAME_REVIEW_AND_LIBRARY.md) |
| 开发与验证 | [测试指南](docs/TESTING.md) · [发布清单](docs/RELEASE_CHECKLIST.md) · [持续集成](https://github.com/backtime1993/AE2Claude/actions/workflows/ci.yml) |

<details>
<summary>历史版本与实机回归记录</summary>

- [5.0 改动与兼容性](docs/AE2Claude-5.0.md) · [4.5 原生能力](docs/native-automation-4.5.md) · [社区实现对照](docs/community-review-20260926.md)
- [实机回归](docs/LIVE_REGRESSIONS_20260929.md) · [Beta 批处理](docs/BETA_BATCH_INTEGRITY_20260929.md) · [长时间轴与批次依赖](docs/BETA_TIMELINE_20260929.md) · [Beta 窗口恢复](docs/WINDOW_FOCUS_20260929.md)

</details>

## 致谢与许可

原生核心基于 [PyShiftAE](https://github.com/Trentonom0r3/PyShiftAE)。本项目采用 [AGPL-3.0](LICENSE)，依赖与其他设计参考见[第三方声明](THIRD_PARTY_NOTICES.md)。
