# ProjectTrack

Windows 桌面的 AI 会话看板。把 Codex、Antigravity 和 Chrome 的对话按项目放在一起。屏幕侧边的悬浮球显示待处理、空闲和运行状态，点开即可查看主会话及自动发现的侧聊，点击卡片回到目标窗口或标签页。

## 双击运行

1. 下载 `ProjectTrack.exe`，放在固定位置后双击。当前发行包适用于 Windows 10/11 x64，使用系统的 Microsoft Edge WebView2 Runtime。若系统提示缺少组件，可安装微软提供的 Evergreen Runtime。[WebView2 下载页](https://developer.microsoft.com/microsoft-edge/webview2/)
2. 在屏幕侧边点开悬浮球。创建项目后，粘贴 Codex 的 `codex://threads/<UUID>` 链接、Antigravity 会话 UUID 或 Chrome 的 HTTPS 地址。Antigravity 也可从最近会话中选取。
3. 拖动悬浮球可改位置，靠近左右边缘会自动吸附。贴边时会缩成状态条，鼠标移入即展开。按 `Esc`、点击看板上的收起按钮或切回目标会话都可收起看板。
4. 右键点击系统托盘的 ProjectTrack 图标，可以重置悬浮球、打开路径设置、启用开机自启或退出。Codex 或 Antigravity 未自动找到时，在设置里浏览或填写实际目录。

## Chrome 扩展拖拽安装

![Chrome 扩展安装三步图](assets/chrome-install.png)

1. 看板点击 **复制 chrome://extensions**，粘贴到 Chrome 地址栏，打开右上角 **开发者模式**。
2. 看板点击 **打开插件目录**。资源管理器会选中 `chrome_ext`，把整个文件夹拖到 Chrome 扩展页。也可点击 Chrome 扩展页的 **加载已解压的扩展程序**，选择同一目录。电脑上有多个 Chrome 配置时，请在平时使用的那个配置里安装。[Chrome 官方加载说明](https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world#load-unpacked)
3. 看板显示 **Chrome 已连接** 后即可监控网页。扩展固定在 `%LOCALAPPDATA%\ProjectTrack\chrome_ext`。升级后若 Chrome 仍使用旧代码，在扩展页点该扩展的重新加载按钮。

## 数据和状态

配置、日志和扩展放在 `%LOCALAPPDATA%\ProjectTrack`。如需沿用源码版的项目，可在退出程序后把原有的 `data\hub_config.json` 复制到该目录的 `data` 子目录。SQLite 原数据库通过临时只读快照查询。Chrome 标题只用于本机看板，监控不保存聊天正文或登录凭据。

Codex 的红色「待处理」由回合中长时间没有新增记录触发，可能对应审批、等待输入或较长的思考。Antigravity 的待处理取决于本机可读取的步骤状态。Chrome 网页状态取决于页面的生成按钮和变化信号。

## 源码与构建

- 本地服务用 `start_hub.bat serve`，单次探针诊断用 `start_hub.bat diag --once`。
- 运行 `powershell -NoProfile -File build.ps1` 会安装构建依赖、执行单元测试并生成 `dist\ProjectTrack.exe`。
- 发行时上传该 EXE 即可。工作目录中的配置、日志和测试资料单独留在本地。
