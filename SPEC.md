# SPEC: Local Multi-Project AI Session Monitor (AI Task Hub)

## 1. 目标与核心交互
构建一个运行在本机 Windows 上的轻量级桌面监控面板，按 **Project（项目） -> Session（主通道 + 自动挂载的侧边对话）** 两层结构监测 Chrome 网页、Codex 桌面端、Antigravity 独立端的对话运行状态，消除多线推进时人工切窗口轮询的认知负担。

### 核心交互流
1. 用户创建 **Project**（如“项目一”、“项目二”）。
2. 在 Project 下添加监控通道：
   - **粘贴单输入框自动识别**：
     - `codex://threads/<UUID>` -> 绑定 **Codex 主对话**（自动发现并挂载其所有持久化 Side Chat）。
     - `https://...` -> 绑定 **Chrome 网页对话**。
     - 36 位 `<UUID>` -> 绑定 **Antigravity 主对话**（自动发现并挂载其所有 Side Question）。
   - **Antigravity 快捷点选**：UI 提供下拉列表（读取 `conversation_summaries.db` 最近 20 条主会话的 `title` 与 `workspace_uris`），支持免手抄 UUID 一键绑定。
3. **项目级状态聚合与排序**（从上到下按需要人工介入的紧急度排序）：
   - 🔴 `NEED_ACTION`（疑似卡审批 / 等待输入）：置顶高亮。
   - 🟡 `IDLE`（项目下所有在线会话均已跑完静默，等待用户推进下一步）：次优高亮。
   - 🟢 `RUNNING`（项目下至少有一个主对话或侧边对话正在运行，无需打扰）：排在下方。
   - ⚪ `OFFLINE`（对应软件窗口或浏览器标签页已关闭）：置灰折叠，点击可一键重开。
4. **侧边对话不污染主列表**：Codex 的 Side Chat 与 Antigravity 的 Side Question 不单独建卡片，直接作为所属主通道卡片右侧的动态状态胶囊展示（如 `主线: IDLE | 侧边×1: RUNNING`）；只要侧边在跑，该通道整体即视为 `RUNNING`。
5. **一键跳转**：点击任意会话卡片，直接置顶激活对应桌面窗口或切换 Chrome 标签页。

---

## 2. 技术栈与目录结构
- **后端与本地探针**：Python 3.11+（`FastAPI`, `uvicorn`, `websockets`, 原生 `sqlite3`, `ctypes` Win32 API；尽量少引入重型依赖）。
- **监控面板前端**：原生 HTML + CSS + Vanilla JS（或轻量单文件架构），由 FastAPI 静态托管在 `http://127.0.0.1:18765`，提供启动脚本通过 `chrome.exe --app=http://127.0.0.1:18765` 以独立窄条桌面窗口运行。
- **Chrome 桥接端**：Manifest V3 无界面后台扩展（位于 `chrome_ext/`），通过 `ws://127.0.0.1:18765/ws/chrome` 与本地 Hub 通信。
- **配置持久化**：本地 `data/hub_config.json` 保存项目与绑定的通道列表（严禁采集或存储任何对话正文与凭据）。

---

## 3. 本机实测约束与各端探针规范（严格遵守）

### 3.1 全局安全铁律：活跃 SQLite 临时快照读取
Codex 与 Antigravity 的数据库均处于活跃 WAL 模式，直接 `mode=ro` 连接原库仍会触发 `-shm` 共享内存更新。
- 探针轮询（默认每 1.5s）时，先对原 `.sqlite`/`.db` 及同名 `-wal` 执行 `os.stat()` 比对 `(st_size, st_mtime_ns)`。
- 仅当元数据变化（或每 10s 兜底刷新一次关联表）时，将 `<db>`、`<db>-wal`、`<db>-shm` 复制到 `%TEMP%\ai_task_hub_snap\<probe_name>\` 下，以 `file:...?mode=ro` 查询后释放连接，严禁阻塞原客户端。

### 3.2 Codex 探针规范（MSIX 桌面端 `ChatGPT.exe`）
1. **数据路径**：
   - 状态库：`%USERPROFILE%\.codex\state_5.sqlite`
   - 主会话查询：`SELECT id, rollout_path, cwd, title, archived FROM threads WHERE id = ?`
   - 侧边对话自动发现：`SELECT id, rollout_path, title FROM threads WHERE attached_thread_parent_id = ? AND archived = 0`（**必须校验 `Path(rollout_path).is_file()` 存在后再纳入监控**；严禁使用 `thread_spawn_edges`，该表实测为 subagent 而非侧聊）。
2. **JSONL 增量状态机（严禁依赖文件 `mtime`）**：
   - Windows 下活跃写入的 `rollout-*.jsonl` 其 `mtime` 会长时间停留在创建时刻，**必须按文件字节长度 `st_size` 与读取偏移量 `offset` 增量读取完整行**，且解析时忽略大体积正文字段。
   - 维护每个线程的活跃回合集合 `active_turns: set[str]`：
     - 读到 `type == "event_msg"` 且 `payload.type == "task_started"`：将 `turn_id` 加入 `active_turns`，状态为 `RUNNING`，更新 `last_activity_ts`。
     - 读到 `payload.type in ("task_complete", "turn_aborted")`：从 `active_turns` 移除对应 `turn_id`（兼容新建 Side Chat 首部继承的 `turn_aborted`）。当 `active_turns` 为空时，状态切为 `IDLE`。
     - 读到其他新增记录（工具调用/输出/token计数）时刷新 `last_activity_ts`。
   - **疑似卡审批检测（`NEED_ACTION`）**：若 `active_turns` 非空，但文件字节大小连续超过 90 秒（可配置）无任何增长，将该会话标为 `NEED_ACTION`（提示可能卡在人工 Approve 或等待输入），一旦恢复增长立即切回 `RUNNING`。
3. **OFFLINE 与跳转唤醒**：
   - 用 `ctypes.windll.user32.EnumWindows` 查找归属 `ChatGPT.exe`、类名 `Chrome_WidgetWin_1` 且 `IsWindowVisible(hwnd)` 为真的顶层窗口（最小化 `IsIconic` 仍视为在线）。无可见顶层窗口时标为 `OFFLINE`。
   - 点击跳转：调用 `os.startfile(f"codex://threads/{main_uuid}")` 触发协议切回目标主线程，并对 HWND 执行 `ShowWindowAsync(SW_RESTORE)` + `SetForegroundWindow`（失败回退 `FlashWindowEx`）。

### 3.3 Antigravity 探针规范（独立 Electron 端 `2.37.0`）
1. **数据路径**（注：本客户端无 VS Code `state.vscdb`，不支持 VSIX）：
   - 摘要与父子库：`%USERPROFILE%\.gemini\antigravity\conversation_summaries.db`
   - 会话轨迹库：`%USERPROFILE%\.gemini\antigravity\conversations\<UUID>.db`
   - 辅助日志：`%USERPROFILE%\.gemini\antigravity\brain\<UUID>\.system_generated\logs\transcript.jsonl`
   - 面板布局参考：`%APPDATA%\Antigravity\app_storage.json`（`aux-pane-v2-session`）
2. **主对话与 Side Question 状态判定**：
   - **主对话**：查询 `conversation_summaries` 表的 `status`、`not_fully_idle`、`step_count`，结合主 `<UUID>.db` 中 `SELECT idx, step_type, status FROM steps ORDER BY idx DESC LIMIT 1` 及 `transcript.jsonl` 字节增长：
     - `conversation_summaries.status` 含 `RUNNING` / `BUSY` / `CANCELING` 或 `not_fully_idle != 0`，或最新 `steps.status IN (1, 2, 8)`（PENDING / RUNNING / GENERATING） -> `RUNNING`。
     - 最新 `steps.status == 9`（WAITING）且持续超过 5 秒 -> `NEED_ACTION`。
     - 其余情况（如 `IDLE` 且最新步骤为 `3=DONE` / `6=CANCELED` / `7=ERROR` / `12=INTERRUPTED`）经 5 秒静默防抖后 -> `IDLE`。
   - **Side Question 自动发现**：查 `conversation_parents` 表 `SELECT conversation_id FROM conversation_parents WHERE parent_id = ?`（注意：子会话在 `conversation_summaries` 主表中无记录，必须查 `conversation_parents` 并直接读各自 `<child_UUID>.db` 的 `trajectory_meta.trajectory_type == 22` 与 `steps` 表）。结合 `app_storage.json` 的 `aux-pane-v2-session` 标记当前打开的侧边 Tab。
3. **OFFLINE 与跳转唤醒（注意窗口标题陷阱）**：
   - Antigravity 顶层窗口标题为当前聚焦会话的截断标题（约 28 字符），用户在窗内切换标签会导致窗口标题改变。因此：**只要 `Antigravity.exe` 存在任意可见的 `Chrome_WidgetWin_1` 顶层窗口，即视为在线（绝不能因标题不匹配误判为 `OFFLINE`）；仅当所有可见顶层窗口均关闭时才标为 `OFFLINE`。**
   - 点击跳转：若处于在线态，优先匹配窗口标题前缀（去掉末尾省略号后与主/子会话 `title` 比对）找到目标 HWND，若未命中或仅有一个窗口则取首个可见 HWND，执行 `ShowWindowAsync(SW_RESTORE)` + `SetForegroundWindow`（回退 `FlashWindowEx`）；若处于 `OFFLINE`，启动 `%LOCALAPPDATA%\Programs\antigravity\Antigravity.exe`。

### 3.4 Chrome 网页探针规范（`chrome_ext/`）
1. 纯后台扩展（`permissions: ["tabs", "scripting"]`, `host_permissions: ["<all_urls>"]`），无 Popup 负担。
2. `background.js` 维护与 `ws://127.0.0.1:18765/ws/chrome` 的自动重连 WebSocket，接收监控 URL 列表（去除 `#hash` 与无关 query 做核心路径匹配）。
3. 匹配到 Tab 后：调用 `chrome.tabs.update(tabId, { autoDiscardable: false })` 防止后台休眠，注入轻量 Content Script：
   - 用 `MutationObserver` 监听 DOM 文本变化 + 检测常见停止生成按钮（`aria-label` / `data-testid` 含 stop/cancel 等）。
   - 有按钮或字符流持续变化立即上报 `RUNNING`；按钮消失且连续 10 秒无 DOM 变更上报 `IDLE`。
4. 监听 `tabs.onRemoved`、URL 跳离及 WebSocket 断连，立即置为 `OFFLINE`。
5. 点击面板跳转：若在线则 `chrome.tabs.update(tabId, { active: true })` + `chrome.windows.update(windowId, { focused: true })`；若 `OFFLINE` 则调用 `chrome.tabs.create({ url })` 重新打开并自动恢复监听。

---

## 4. 分阶段交付里程碑（Milestones）
- **Milestone 1（核心桌面闭环）**：完成后端 Hub、SQLite 安全快照模块、Codex 探针、Antigravity 探针、Win32 窗口控制、紧凑型窄条 Web 看板 UI、以及一键启动脚本 `start_hub.bat`（含一个命令行诊断子命令方便实时打印探针状态流）。
- **Milestone 2（Chrome 网页接入）**：完成 `chrome_ext/` 扩展代码与后端 WebSocket 对接，并在界面验证完整三端联动与点击跳转。

## 5. V1.0 桌面发行版（2026-12-02）

本节更新前述桌面展示、跳转、安装路径和扩展交付。项目聚合优先级、SQLite 临时只读快照、Codex 按字节偏移读取 JSONL、侧聊关联与探针阈值继续沿用。

- **原生窗口**。悬浮球和托盘由 Win32 创建，预加载抽屉由系统 WebView2 渲染。悬浮球约 56×56，显示最高优先级和待处理/空闲项目数。鼠标位移超过 5 个物理像素才进入拖拽。按当前显示器工作区在 40 像素内吸附左右侧，静置 2.5 秒后动画缩至约 18 像素可见，移入即展开。球和抽屉隐藏任务栏及 Alt+Tab 入口，抽屉约 420×620 并使用原生 DWM 圆角和阴影。点击球、收起键、Esc、失焦或跳转成功可收起。托盘可切换、重置、打开设置、可选 `HKCU Run` 自启与退出。
- **导航**。卡片主体提供跳转提示。Chrome 独立上报网页标题与窗口几何，域名显示为副标题。扩展切换/打开标签后确认窗口，Win32 按标题和几何匹配本地 HWND。现有 Codex 协议跳转及 Antigravity 标题匹配仍有效。用户主动跳转时可依次尝试直接前台 API、输入线程连接与配对 ALT 回退，Windows 仍拒绝时保留失败提示。网页比较地址与重开地址分开，重开时保留原路径、可识别的会话/显示参数与安全锚点。
- **路径**。手动覆盖优先，安装程序按发现的运行进程、协议、安装注册表、开始菜单和默认位置查找。数据目录使用有效 `CODEX_HOME` 或用户主目录 .codex，按 Antigravity 桌面、IDE、CLI 的可读摘要库顺序回退。缺少客户端时给出状态说明。设置支持本地浏览和 Codex 停滞时间修改。
- **发行**。冻结模式写入 `%LOCALAPPDATA%\ProjectTrack`，扩展资源在该目录独立释放并按哈希更新。源代码保留 `serve`、`diag`，支持显式配置覆盖。扩展启动、掉线和 Hub 重启均静默重试，用就绪检查避免向尚未启动的 WebSocket 发起连接。看板提供复制扩展页地址、定位固定扩展目录和拖拽说明。
- **验收**。产出无控制台的 x64 单文件 `dist\ProjectTrack.exe`、应用图标、构建脚本及中文使用说明。验证保留探针回归，覆盖路径优先级、磁吸边界、实际 Chrome 连接和重开、单文件移至独立位置后启动及退出清理。
