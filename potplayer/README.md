# Bilibili Browser — PotPlayer 内置 B 站列表页

在 PotPlayer 的「直播/VOD 列表」窗口（F8）里打开一个**本地列表页**：首页 / 动态 / 收藏 / 历史 / 相关 / 搜索。点击卡片时先由 `bili-session-relay` 按需续期并同步 Cookie，再交给 PotPlayer 播放。列表页是窄栏深色布局，按播放器侧边窗口的宽度设计，不需要 PC 网页那种整页排版。

## 文件

| 文件 | 说明 |
| --- | --- |
| `Media/PlayParse/MediaPlayParse - Bilibili Browser.as` | AngelScript 扩展：读取本机配置、按需拉起本地页服务、返回列表页地址、向页面注入桥接脚本 |
| `Media/PlayParse/Bilibili Browser.js` | 注入 WebView2 页面的点击桥接（保留给 bilibili.com 原页；本地页自己发送消息） |
| `test/bilibili_browser.test.mjs` | 桥接脚本的离线 Node 单测（不需要 PotPlayer） |

本地页服务与页面本体在 `bili-session-relay` 仓库：`relay/browse_server.py`、`relay/browse_page.html`（`relay.cli browse-serve`，默认 `127.0.0.1:47292`）。

## 安装

在 `bili-session-relay` 仓库根目录执行（venv 目录是 `.venv`）：

```powershell
.\.venv\Scripts\python.exe -m relay.cli install-browser
```

它会：

1. 把 `.as` 和 `Bilibili Browser.js` 复制到 PotPlayer 的 `Extension\Media\PlayParse`（与 `Bilibili_Config.json` 同目录）；
2. 写入本机专用的 `Bilibili Browser.json`：本地页地址 `http://127.0.0.1:47292/`，以及用哪个 pythonw 运行 `tools/browse_ensure.py`；
3. 在 `HKCU\Software\DAUM\PotPlayerMini64\ExtensionSection\MediaPlayParse` 的值里追加（只追加一次）`MediaPlayParse - Bilibili Browser.as`；
4. 把 `HKCU\...\PotPlayerMini64\Positions\CastListNavUrl` 指向本地页（PotPlayer 启动时恢复列表窗口用的是这个记住的地址）。

原值（扩展列表、CastListNavUrl）都记录在 `%LOCALAPPDATA%\BiliSessionRelay\browser-plugin.json`，供卸载还原。**重启 PotPlayer** 后按 **F8** 即可看到列表页。

## 卸载

```powershell
.\.venv\Scripts\python.exe -m relay.cli uninstall-browser
```

删除复制的三个文件，并恢复安装前的扩展列表与 CastListNavUrl。

## 工作原理

1. **预热**：PotPlayer 启动时 `OnInitialize()` 起一个后台线程探测本地页服务，未运行就用 `HostExecuteProgram` 执行 `pythonw tools/browse_ensure.py`（它启动 `browse-serve`，等 `/health` 就绪后退出）。`OnInitialize` 最多等该线程 2 秒，保证启动时恢复的列表窗口能立刻连上。服务带 `--watch-process PotPlayerMini64.exe`：**只要 PotPlayer 在，服务就保持存活**（没有时长上限，面板关着也不会被空闲回收）；PotPlayer 退出后约 5 秒内自动退出。
2. **打开面板**：本机 PotPlayer 26.10.21 的「直播/VOD 列表」窗口（F8）打开时直接加载 `HKCU\...\PotPlayerMini64\Positions\CastListNavUrl` 里记住的地址（实测 F8 不会回调 `GetBroadcastListUrl()`，所以 `install-browser` 把这个值指向本地页）。`GetBroadcastListUrl()` 仍保留同样地址并在 `/health` 不通时调用 `browse_ensure.py`，作为其它入口的兜底。
3. **列表页**（WebView2）：顶部标签「首页 / 动态 / 收藏 / 历史 / 相关」+ 搜索框 + 刷新；滚动到底自动加载下一页；收藏页先选收藏夹（chip）再列内容；历史带观看进度条；相关使用最近一次播放的 BV 号（存在 WebView2 的 localStorage）。
4. **点击播放**：页面 `POST /api/play` → 本地服务调用与 `potplayer://` 协议入口相同的 `maintain()`（专用无头 Chrome 查 `cookie/info` → 续期 / 换票 → 写 `Bilibili_Config.json`）→ 返回 `ready` 后页面才发送 `chrome.webview.postMessage({type:'potPlayer.video-click', url})`，PotPlayer 打开视频。
5. **会话失效**：`/api/play` 返回 login-required / expired / pending 时，页面提示「扫码登录」→ `POST /api/login` 走 relay 的二维码小窗 → 登录成功后自动重试播放。
6. **不重启生效**：fork 的 `MediaPlayParse - Bilibili.as` 在每次解析前比较配置文件内容，变化时重读 `ConfigData`，所以新 Cookie 立即生效。

## 已验证（2027-01-02，PotPlayer 26.10.21 / 1.7.23172，隐藏桌面隔离实例 + WebView2 CDP）

| 项 | 结果 |
| --- | --- |
| 列表页加载 | WebView2 打开 `http://127.0.0.1:47292/`（标题「Bilibili 列表」），页头显示已登录 |
| 首页 / 动态 / 历史 / 收藏 / 相关 / 搜索 | 10 / 20 / 19 / 8 个收藏夹 + 20 / 40 / 17 条（单次请求） |
| 点击卡片 | `POST /api/play` 返回 `state=ready, sync=updated` → PotPlayer 标题变为该视频 → 播放器建立 8 条 CDN 连接 |
| Cookie 同步 | 点击后 `Bilibili_Config.json` 的修改时间随之更新 |
| 预热 | PotPlayer 启动（面板隐藏）后端口 47292 已处于监听 |
| 滚动加载 | 列表页 10 → 40 张卡片（无 JS 报错） |
| 生命周期 | PotPlayer 退出后约 5 秒，`browse-serve` 自动退出、47292 释放（`--max-lifetime 0 --watch-process PotPlayerMini64.exe`） |
| F8 路径 | 面板隐藏启动后在 PotPlayer 运行中按 F8（隐藏桌面内注入）→ 窗口打开并加载本地页 → 点击卡片 → 出声（WASAPI state=1 peak≈0.3–0.77） |
| 离线单测 | `node potplayer/test/bilibili_browser.test.mjs` 13 项通过；relay `unittest` 105 项通过 |

## 已知限制

- 依赖 PotPlayer 未公开的内部行为（「直播/VOD 列表」窗口、`CastListNavUrl`、`potPlayer.video-click`、`HostExecuteProgram`），PotPlayer 升级可能失效。
- 列表页服务的生命周期跟随 PotPlayer：PotPlayer 在就活着（无时长上限），PotPlayer 退出约 5 秒后自动退出。手动运行 `relay.cli browse-serve` 时不带 `--watch-process`，按空闲 300 秒退出。
- 列表窗口的地址来自 PotPlayer 自己记住的 `CastListNavUrl`（F8 不会重新调用脚本），所以 `install-browser` 必须把它指到本地页；若服务恰好在 PotPlayer 运行期间被杀掉，重新按 F8 时页面会连不上，重启 PotPlayer 即可恢复。
- 相关推荐依赖「最近播放过」：先用本页播放一个视频，再点「相关」。
- 不读取 WebView2 里的 B 站 Cookie：登录态完全由 relay 的专用会话提供，页面只调用本地服务的 `/api/*`。
