# AE2Claude 5.5.0 · 从画面找到对应的修改

> 第 126 帧右侧头发有一圈白边。先看画面坐标 (882, 411) 附近，沿预合成找到对应的源帧。把可疑效果的输入、输出和差异给我看。先别改工程。

先用 `ae_trace_pixel` 查最终画面和可能参与合成的图层，再拿候选项里的图层路径、时间和局部坐标缩小范围。对可疑的效果调用 `ae_probe_pixels`，以附近一圈像素为对照。**某个效果改变了颜色，仍需结合透明度、遮挡和混合方式判断它是否导致最终画面的白边。**

## 接入

从 5.2 升级需同步更换 AEX、配套桥接文件及 MCP 客户端并重启，步骤见[构建、安装与回退](BUILDING.md)。AE 2025 默认连接 18925，Beta 默认连接 18889。先核对工程和版本。正常时 `ae_native_status` 显示 `native-automation-5.5`。未加载配套插件时，原生分析会明确报错。

- MCP 精简列表直接保留 `ae_trace_pixel`。通过 `ae_tools(query="光流")` 搜索，或按精确名称获取参数表。用 `ae_invoke(name="ae_analyze_motion",arguments={...})` 调用。展开全部工具也可直接按下表的名称调用。
- 使用环境中安装的 `ae2claude` 命令或 `python -m ae2claude_mcp.cli`。分析动作名去掉 `ae_` 前缀。不带动作时仅列目录。参数可传 JSON 文件、标准输入 `-` 或 `--options`。旧版独立脚本通过 `call get_inspection` 使用只读动作。
- Python 只读入口为 `AEBridge(port=18925).get_inspection("trace_pixel", options)`。局部恢复走带确认的 CLI 或 MCP。

```powershell
uv run --no-sync ae2claude analyze
uv run --no-sync ae2claude analyze probe_pixels --schema
uv run --no-sync ae2claude analyze color_spaces
uv run --no-sync ae2claude --port 18925 analyze trace_pixel point.json
```

`point.json` 示例。先把示例合成 ID 和坐标改成实际值。所有合成、素材和图层均使用稳定的工程 ID。帧号、效果序号、属性索引和历史条目序号从 0 开始。屏幕坐标指原始合成的像素，不受界面缩放影响。

```json
{"comp_id":101,"frame":126,"x":882,"y":411,"radius":12}
```

## 12 个工具

| 目的 | 名称 | 参数示例 |
| --- | --- | --- |
| 找出素材可能影响的合成及渲染队列项 | `ae_dependency_graph` | `{"item_id":301,"direction":"downstream"}` |
| 反查两个嵌套实例的源时间 | `ae_map_time` | `{"comp_id":101,"layer_path":[202,305],"frames":[0,12,24]}` |
| 将图层平面上的点投影到合成 | `ae_project_points` | `{"comp_id":101,"layer_path":[202],"frame":12,"points":[[0,0],[30,40]]}` |
| 对比第一个效果前后的局部 | `ae_probe_pixels` | `{"comp_id":101,"layer_id":202,"frame":12,"effect_index":0,"stage":"compare","depth":32,"roi":[10,10,50,50]}` |
| 从画面像素反查图层、预合成与效果 | `ae_trace_pixel` | `{"comp_id":101,"frame":12,"x":120,"y":80}` |
| 连续检查、追踪首帧特征点 | `ae_analyze_motion` | `{"comp_id":101,"start_frame":0,"end_frame":48,"track_points":[[120,80]],"loop":true}` |
| 检查区间是否需要重新取帧 | `ae_video_changes` | `{"comp_id":101,"ranges":[[0,23],[24,48]]}` |
| 抽取合成混音的节拍和频段 | `ae_analyze_audio` | `{"comp_id":101,"start":0,"duration":10}` |
| 列出内置 OCIO 配置及选中配置中的色彩空间 | `ae_color_spaces` | `{}` |
| 建立手调前的对照基准 | `ae_watch_properties` | `{"comp_id":101,"targets":[{"layer":202,"path":["ADBE Transform Group","ADBE Opacity"]}]}` |
| 查最近记录或按记录 ID 查详情 | `ae_edit_history` | `{"comp_id":101,"limit":10}` |
| 预检恢复一项属性 | `ae_restore_properties` | `{"receipt_id":"替换为实际的32位记录ID","indices":[0]}` |

### 从坐标到效果

1. `ae_trace_pixel` 按图层顺序列出候选项。默认最多扫描 12 个图层、5 层嵌套、12 个效果。看每项的 `layerPath`、`compTime`、`sourceFrame`、`layerPoint` 和 `effects`。局部最大变化可以指向可疑效果。检查 `limitations`，特别是非正常混合、调整层、轨道遮罩、折叠变换、变形、三维遮挡、生成内容及效果扩边。画面外扩的像素可能超出图层原始范围。没有候选不能证明该像素无来源。
2. 图层路径由外向内排列，区分同一预合成的不同实例。时间映射保留小数时间并返回源帧号，支持拉伸、倒放、时间重映射及其表达式。路径最多 24 层，一次最多 256 帧且映射总数不超过 1024。帧混合、运动模糊、时域效果可能采样多个时刻。图层投影可传 `inverse=true` 做逆算，返回的边界仅描述平面几何。非方形像素、摄像机近裁剪和折叠变换需额外核对。
3. 取样的区域格式为 `[左,上,右,下)`，不含右、下边界。读合成用合成坐标，指定图层或效果后用该图层输出坐标。检查预合成内部效果时，换用对应的子合成 ID 和它自己的整数帧。需要精确子帧时以反查返回的时间和取样为准。局部读取使用原分辨率，整帧可设 `downsample` 为 1 至 16。单次原生像素数据上限 32 MiB，过大时缩小区域或降低分辨率。效果前后尺寸不同时保留两张图并标为无法直接逐像素比较。
4. 8 位以 255 为白，16 位以 32768 为白，32 位保留浮点。统计采用直通 Alpha 的 RGBA，检查负值、超过白点、半透明和透明区残色。显示图会裁到 8 位，`save_samples=true` 可另存归一化的原始 float32 数组。低精度上游已裁掉的细节无法靠更高读取位深补回。
   查看差异时，`difference.changedPixels` 统计原始通道，`fullyTransparentChanges` 给出其中前后都透明的部分。差异图取两幅图分别正常叠在纯黑、纯白底上的最大通道差，`difference.visible` 给出范围和数量。使用 OCIO 时，图对应 `convertedDifference.visible`。该值可过滤隐藏颜色，实际镜头仍会受到混合方式、下游效果和遮挡影响。
5. 查询 `ae_color_spaces` 后，给取样请求添加 `transform`，显式指定 `source`、`destination` 和可选的内置 `config`。例如已知输入确实为 ACEScg 时可传 `{"source":"ACEScg","destination":"ACES2065-1"}`。原始统计与转换后的统计分别保留。转换仅作用于分析副本，不会从工作空间名称推断输入或更改 AE 工程色彩设置。
6. `edgeCandidates` 在样本中查找半透明的中性亮边和暗边，要求相邻的近不透明区域有足够的亮度反差。例子坐标相对取样区域。反查时还可比较 `edgeBefore` 与 `edgeAfter`，观察白边或黑边候选在哪个效果处出现。原有描边、抗锯齿和特意保留的亮边也会触发提示。判定只参考相邻像素，同色、很宽的半透明边和不同色域中的彩色溢出需要查看更大范围。

### 改前评估与改后复查

- 依赖从输入指向使用者。可选素材或合成 `item_id`，也可只传 `layer_id`，不传则扫描全图。`direction` 还支持 `upstream` 和 `both`。读取父子、素材、遮罩、图层控制、摄像机、灯光、调整层和队列关系。表达式仅解析启用的部分字面引用，不执行表达式去推断依赖。重名、动态索引和自定义代码可能遗漏。先看 `coverage.truncated`、`limitations` 和 `unresolved`。默认上限 2000 个节点和 25000 个属性，包含可能并不同时出现的图层。
- 运动检查包含起止帧，每次 2 至 512 帧。默认最长边 480 像素，受 96 MiB 帧缓存预算约束。OpenCV 计算光流、配准和透明轮廓。首帧可指定至多 16 个合成坐标，丢失特征会返回 `lostAt`。光流单位为原图像素每帧，配准和轮廓采用分析分辨率。静帧、运动反向、亮度跳变、新透明区和循环接缝只是复核线索，需结合剪辑意图判断。
- 同一段复查时把上次的 `cache.id` 放入 `since_cache`。AE 确认未失效的帧可复用，变化帧及受影响的相邻帧对重新分析。缓存损坏、换工程、会话失效、采样参数不同或 AE 无法确认有效性时重新读取。单独检查变化区间则把 `ae_video_changes` 返回的 `token` 传给后续的 `since`，每次最多 512 段。失效表示需要复查，画面仍可能相同。这项检测不涵盖音频。
- `timestampHits` 是 AE 明确判定仍有效、无需重新取样的帧数。有些修改会令 AE 把整段标为失效。桥接端会逐帧核对采样尺寸和原始像素的 SHA-256，匹配时只回传确认。这部分计入 `digestHits`，省去压缩和传输，但仍由 AE 取样。`capturedFrames` 列出实际传输像素的帧号。`changedRanges` 是在分析分辨率上对照可见像素和透明度后真正变化的帧段，首次读取时为 null。`reusedPairs` 表示省去重算的相邻帧对数量，不包含首尾接缝。细小变动可能在降采样时消失。
- 音频输入为合成单声道混音，区间单位为秒，长度 0.1 至 120 秒。输出含起音、主导频段、鼓点类型候选、节拍、乐句变化候选和最近的合成整数帧。弱节奏、变速和长静音会降低置信度。结果不会写入标记或关键帧。

## 修改记录与局部恢复

1. 在已保存的工程中执行 `ae_apply_plan` 或 `ae_edit_shot`。带稳定图层 ID 的数值赋值、曲线和锚点居中会尝试记录操作前后的数值与关键帧。记录会列出未跟踪操作和不可恢复原因。脚本、任意手工操作、新建图层、结构变化等没有全局自动撤销保证。
2. 要单独记录一次手调或外部修改，先用 `ae_watch_properties` 指定目标，操作后传 `{"comp_id":101,"baseline":"上一步返回的基准ID"}`。仅比较这两次读取，不常驻监听。时间、切线、缓动和关键帧标签会按可读取范围保存。每次最多 64 个属性，关键帧读取共用预算。已有表达式、分离维度、游移关键帧、非整数帧或不支持的值类型可能无法恢复。
3. 用 `ae_edit_history` 按 `receipt_id` 读取前后值。仅选择 `restorable=true` 的条目。先向 `ae_restore_properties` 提交 `receipt_id` 和要恢复的 `indices`。有冲突则停止，保留后来的改动。只有明确确认后，原样传回预检的 `expected`，加 `dry_run=false` 和 `confirm=true`。CLI 改用 `--apply --confirm`，不要在 JSON 中嵌入这两个开关。
4. 同一撤销组内逐项写入并回读。失败时尝试恢复已尝试写入的属性，检查 `outcome` 与 `rollbackVerified`。出现部分完成、通信中断或记录失败，先重新读取工程，不要直接重放。局部恢复不会替代工程备份，也不会自动保存工程。

## 查看报告

默认返回的 `reviewPage` 是单文件离线复核页，打开后可切换前后画面和差异。以下面板使用同一份 `reviewPacket`，最多显示 3 张缩略图和 100 行摘要，完整数据以工具返回值为准。报告始终标记为待确认。阅读报告不会切换合成、移动播放头或写入批准状态。

- **AE 2025 和 Beta 的兼容入口**　完整安装后在「窗口」菜单找 AE2Claude Review，点「最新报告」读取默认预览目录，或点击「打开报告」选择本次返回的 JSON。也可选择报告目录，再按「刷新」查看最新一份。备用入口是在「文件 → 脚本 → 运行脚本文件」选择 [AE2Claude Review](../extensions/review-scriptui/AE2Claude%20Review.jsx)。目录可能含其他工程的报告，请先核对合成 ID 和时间。
- **Beta 27.1 的 UXP 面板**　按 [Adobe 公测说明](https://blog.developer.adobe.com/en/publish/2026/11/uxp-plugin-support-comes-to-after-effects-public-beta-now-open)和[开发工具指引](https://developer.adobe.com/uxp/guides/how-to/developer-tools/)启用开发模式，启动兼容的 After Effects。第一次在 Developer Workspace 选择 Add Plugin，指向[面板清单](../extensions/uxp-review/manifest.json)，再点 Load。若重启宿主后面板未加载，在工具里重新点 Load 即可。已使用 Adobe UXP Developer Tools 2.4 与 AE Beta 27.1x71 验证开发加载。本地 CCX 由 Adobe 工具生成，未通过交易市场分发。
- 在「AE2Claude 镜头复核」点击「打开报告」，选取返回的 JSON。用「处理前」「处理后」「差异」切换画面。选择「目录」后按文件更新时间浏览该目录的复核报告，点「上一份」「下一份」翻页，点「刷新」回到最新报告。面板只请求对所选文件或目录的访问权。
- 预览、分析缓存和报告默认位于系统临时目录的 `ae2claude_previews`，可通过 `AE2CLAUDE_PREVIEW_ROOT` 指定专用目录。工具会定期清理生成超过 24 小时的托管临时文件。长期保留时请另存报告。CLI 的 `--no-panel` 跳过生成面板报告，不取消分析取帧。
- 历史和基准默认放在用户主目录下的 `.ae2claude/history`，可通过 `AE2CLAUDE_HISTORY_ROOT` 更改。内容可能包含本地工程路径、名称和数值，跨会话保留。按项目设置独立目录，勿将记录和预览随发行包提交。面板本地读文件，调用 MCP 时选取的图像和分析结果会交给调用方。

## 复现验证

先在项目根目录执行 `uv sync --locked --group test`，再运行 `uv run --no-sync python -m pytest tests -q` 和 `bun tests/uxp_review55.cjs`。实机用例默认跳过。下列命令需要专用的干净空白 AE，示例目标为 AE 2025。Beta 改用 18889 和主版本 27。先确保没有其他任务占用该宿主。

```powershell
$env:AE2CLAUDE_PORT = "18925"
$env:AE2CLAUDE_EXPECTED_AE_MAJOR = "25"
$env:AE2CLAUDE_55_LIVE = "1"
uv run --no-sync python -m pytest tests/test_inspection55_live.py -s -q
$env:AE2CLAUDE_55_PRECISION_LIVE = "1"
uv run --no-sync python -m pytest tests/test_precision55_live.py -s -q
$env:AE2CLAUDE_55_PANEL_LIVE = "1"
$env:AE2CLAUDE_55_PANEL_INSTALLED = "1"
uv run --no-sync python -m pytest tests/test_scriptui55_live.py -s -q
```

实测场景会生成独立的临时工程和节拍音频，检查效果、反查、相机投影、时间映射、缓存、属性冲突和保存重开后的恢复。兼容面板测试在隐藏窗口中读取报告。可将 `AE2CLAUDE_55_PANEL_PACKETS` 设为实际报告的目录列表。JS 模拟测试也可追加这些 JSON 文件作为参数。技术检查不包含正常速度播放和人工画面确认。
