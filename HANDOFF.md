# ProjectTrack 交接

## 2026-12-01 · 项目建立及两个里程碑

`SPEC.md` 已按用户附件原样保存，SHA-256 为 `8ACE0315BB5FF0D11102D81A8C5881BDF067A82244096EC6BF8FAEEC7DB741E5`。后续开发在 `ProjectTrack` 内开展。初始工作区的本机取证报告在上一层 `probe_diagnostic_report.md`。

项目看板、Codex 和 Antigravity 探针、Chrome MV3 扩展及 WebSocket 桥接均已实现。面板只绑定 `127.0.0.1:18765`。SQLite 原文件仅作元数据比对和共享只读复制，SQLite 连接只打开临时副本。配置文件由面板首次保存时生成，记录项目、绑定和轮询参数。

## 使用入口

1. 双击 `start_hub.bat`。本机已建好 `.venv`，重新安装时脚本可寻找 Python 3.11+ 或 Codex 上已有的 Python 运行时。也可通过 `PROJECTTRACK_PYTHON` 指定解释器。
2. 在看板新建项目并添加通道。输入框接收 Codex 链接、Antigravity UUID 或 HTTPS 网页地址，Antigravity 也可从最近会话下拉框绑定。
3. 启用网页监控时，在要使用的 Chrome 配置中打开 `chrome://extensions`，开启「开发者模式」，用「加载已解压的扩展程序」选中本项目 `chrome_ext`。看板会显示桥接连接状态。验证使用了独立测试配置，日常 Chrome 配置尚未安装该扩展。
4. 在 Hub 启动控制台按 Ctrl+C 可停止服务。批处理询问是否结束时输入 Y。`start_hub.bat serve --no-open` 只运行 Hub。`start_hub.bat diag` 持续打印桌面探针摘要，`start_hub.bat diag --once` 只打印一次。修改 `data/hub_config.json` 的 `codex_stall_seconds`、`poll_seconds` 后重启可调整阈值，默认分别为 90 秒、1.5 秒。

## 实际文件

| 文件 | 职责 |
| --- | --- |
| `SPEC.md`、`HANDOFF.md` | 原始需求与交接 |
| `hub/__init__.py`、`hub/__main__.py`、`start_hub.bat`、`requirements.txt`、`.gitignore` | 运行入口、环境配置和诊断 |
| `hub/storage.py`、`hub/rollout.py`、`hub/probes.py`、`hub/windows.py` | SQLite 快照、JSONL 状态机、两款桌面探针和窗口导航 |
| `hub/config.py`、`hub/server.py`、`hub/chrome.py` | 原子配置写入、FastAPI 面板和 Chrome 中继 |
| `web/index.html`、`web/style.css`、`web/dashboard.js` | 窄条看板、状态排序、绑定和导航 |
| `chrome_ext/manifest.json`、`background.js`、`observe.js`、`targets.js` | Chrome 桥接、标签页切换和 DOM 状态观察 |
| `tests/__init__.py`、`tests/fixtures.py`、`tests/test_probes.py`、`tests/serve_fixture.py`、`tests/chrome_e2e.cjs` | 桌面数据回归、独立 Chrome 看板联调 |

## 验证与证据

- `.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v` 四项通过。覆盖源 DB/WAL/SHM 字节和 mtime 保持、固定 mtime 下 JSONL 增量、半行和并行回合、两类侧聊关联、窗口离线覆盖、URL 查询参数脱敏和配置重读。
- `.venv\Scripts\python.exe -B -m pip check` 通过。实际版本为 Python 3.12.14、FastAPI 0.165.0、Uvicorn 0.55.0、websockets 16.1.1。Python AST 与 Node JS 语法检查通过。
- `start_hub.bat diag --once` 通过，识别到 Codex 与 Antigravity 窗口，并列出 20 条摘要候选。本机只读复核各绑定一个已有主会话，各自动发现 4 个侧会话。首次采样时主状态仍在初始化。诊断只输出计数与状态，无聊天正文。
- `start_hub.bat serve --no-open` 启动后，本机访问首页返回 200，状态 API 返回 20 条 Antigravity 候选且无探针错误。随后通过 Ctrl+C 正常关闭 Uvicorn，结束批处理。
- `node tests/chrome_e2e.cjs` 两轮通过，`PLAYWRIGHT_PATH` 指向 Codex 运行时已安装的 Playwright，Chrome 为 158.0.8127.88。以独立 profile 加载真实 MV3 扩展，API 对跨源项目写入返回 403。在 430 px 看板验证项目创建、两类桌面侧聊胶囊、Antigravity 下拉、项目排序、Chrome 运行/空闲/离线、切换现有页、重开无标签页的通道、导航离开、扩展断开。浏览器页面和桌面事件用合成测试数据，测试浏览器及站点临时数据已清理。独立浏览器加载使用 Chrome 官方 DevTools 扩展测试接口。[Chrome DevTools Extensions 文档](https://chromedevtools.github.io/devtools-protocol/tot/Extensions/)

## 实现取舍与待实机复核

- 探针初始化、历史 JSONL 首次分批补读或 SQLite 临时不可用时，UI 显示「检查中」。Antigravity 的 5 秒静默判定也使用该状态，避免初始化期间误报空闲。
- Codex 的「待处理」按 SPEC 是文件停滞启发式，长思考也可能满足。Antigravity 的 WAITING 是步骤信号，尚未在真实审批弹窗上验证。两款桌面应用的真实回合样本用于关联读取，没有触发或批准动作。
- Chrome 桥接连接时由扩展切换或新建标签页。桥接断开时允许点击发出 Chrome 打开地址的请求，恢复监控需桥接重新连接。正常用户 profile 的扩展安装和在第三方真实聊天页面上的按钮覆盖范围待用户实机验证。
- Codex 使用 Deep Link 并尝试聚焦 Win32 窗口。Antigravity 优先尝试已知主/子标题前缀，再回退到首个可见窗口；所有窗口关闭时启动客户端。实际桌面 Deep Link 跳转、前台抢占与关闭后重开尚未在用户工作窗口上执行。

## 2026-12-02 · ProjectTrack V1.0 发行版

本机已完成 V1.0。发行文件为 `dist/ProjectTrack.exe`，版本 `1.0.0`，大小 26,404,802 字节，SHA-256 为 `11DC8797512C3851827543CA7654C51D95FEE6C0845AC17E7EE0734B339A7A7C`。产物为 Windows x64 GUI 单文件，当前构建未签名。程序使用系统 WebView2 Runtime。[Microsoft WebView2 部署文档](https://learn.microsoft.com/microsoft-edge/webview2/concepts/distribution)

双击 EXE 使用侧边悬浮球。发布版数据保存在 `%LOCALAPPDATA%\ProjectTrack`，现有源码模式的 `start_hub.bat serve` 和 `diag` 可继续使用。源码版已经保存的项目可按 README 迁移。Chrome 扩展固定释放到用户目录，每次启动按文件哈希同步。托盘的当前用户自启为主动开关。

### 本轮文件

| 文件 | 改动 |
| --- | --- |
| `SPEC.md`、`HANDOFF.md`、`README.md` | 累计需求、发行交接和安装图文 |
| `hub/desktop.py`、`hub/native_ball.py`、`hub/dock.py`、`hub/desktop_assets.py` | 原生悬浮球、托盘、WebView2 抽屉、DPI 工作区计算和状态绘制 |
| `hub/windows.py` | HWND 枚举、Win32 前台激活、Chrome 句柄匹配、桌面协议及进程唤醒 |
| `hub/discovery.py`、`hub/runtime.py`、`hub/config.py`、`hub/probes.py` | 跨机探测、持久化路径、扩展释放、路径覆盖和旧库兼容 |
| `hub/server.py`、`hub/chrome.py`、`hub/__main__.py`、`web/` | 本机 API、桥接标题与导航回执、桌面入口、设置和安装引导 |
| `chrome_ext/background.js`、`chrome_ext/observe.js`、`chrome_ext/manifest.json` | 标题同步、窗口及标签页激活、原地址重开、就绪检查和无报错重连 |
| `launcher.py`、`build.ps1`、`requirements*.txt`、`.gitignore`、`assets/` | 单文件构建、版本/高 DPI 清单、ICO、安装示意图和构建忽略项 |
| `tests/test_release.py`、`tests/native_smoke.py`、`tests/chrome_e2e.cjs`、`tests/serve_fixture.py` | 路径、几何、扩展、桌面壳和最终 EXE 验证 |

### 执行与结果

- `.\build.ps1 -SkipInstall` 使用 Python 3.12.14、PyInstaller 6.22.3、pywebview 6.2.1 清洁构建。构建过程的 10 项单元测试全部通过，包括保留的 4 项 SQLite/JSONL/侧聊/配置测试。PE 和载荷检查确认 x64 GUI 子系统、内置 web、Chrome 扩展及图标，个人 `hub_config.json` 未打入 EXE。
- `.\.venv\Scripts\python.exe -B -X utf8 -m tests.native_smoke --exe dist/ProjectTrack.exe` 通过。把发布 EXE 复制到带空格的独立目录，从另一工作目录启动。在 Windows 11 的 200% 缩放下验了隐藏预加载、两窗 TOOLWINDOW、悬浮球置顶、半隐藏、移入恢复、5 像素边界、拖离和拖回吸附、Esc 关闭。原生消息用精确坐标驱动，键盘测试前确认抽屉已获得焦点。隔离 LocalAppData 下实际写入配置、释放扩展与日志，退出后释放窗口、端口和 `_MEI`。
- `node tests/chrome_e2e.cjs` 通过。在独立 Chrome 158 配置开启开发者模式，Hub 启动前、停止和重启期间的扩展管理页错误计数均为 0。验证动态 Tab 标题、域名副标题、切换现有标签、离线重开地址、重连、旧探针聚合和跨源请求拒绝。
- `start_hub.bat diag --once` 成功发现本机 Codex、Antigravity 的可执行文件、数据目录和可见窗口，Antigravity 最近摘要有 20 条。本机对运行中的三个客户端做前台验证，Antigravity、Chrome Win32 辅助置顶均确认到前台，Codex 协议请求返回且 Codex 窗口确认到前台。Codex 链接内部视图的 UUID 未从客户端另行取证。
- Python 依赖一致性、JavaScript 语法、README 安装图与实机看板画面已检查。调试期发现 WinForms 的托盘属性会重建 HWND，已移除该属性写入并在预加载后重设原生工具窗样式。拖拽的最终坐标取自鼠标释放消息，避免指针在消息入队后移动造成误差。

### 取舍与验证边界

- Chrome 重开地址保留原路径、可识别的会话参数和显示参数及锚点。过滤疑似凭据和未列入持久化规则的参数。已有配置缺少原地址时使用原先保存的规范化地址。
- 跨机验证覆盖路径优先级测试和本机独立目录/配置的运行。另一台物理电脑、不同 DPI 的多屏实机组合、公司浏览器策略和跨权限进程焦点仍需相应环境验证。Windows 拒绝前台切换时，窗口保留任务栏提示或返回当前失败状态。
- 自启开关的默认状态和注册表入口已实现，测试没有切换日常账户的开机启动项。日常浏览器中的扩展安装由用户按 README 完成。
