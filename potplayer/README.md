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
3. **列表页**（WebView2）：顶部是一排**纯图标**按钮（首页 / 动态 / 收藏 / 历史 / 相关），右侧是「设置」与「刷新」；搜索框 + 搜索图标；内容不足一屏时**自动补页**（内容短于视口时继续取下一页，直到填满或到底；连续 6 页都无可见内容会停止并提示）；按 BV 号去重；收藏页先选收藏夹（chip）再列内容；历史带观看进度条；相关使用最近一次播放的 BV 号（存在 WebView2 的 localStorage）。
   - **图标**：标签图标是内置的单色 SVG（`relay/browse_icons.py`，本地服务 `/icons/<name>.svg`，用 CSS mask 跟随选中态变色）；页头的小 B 站图标是 **bilibili.com 的 favicon**，首次请求时下载并缓存到 `%LOCALAPPDATA%\BiliSessionRelay\cache\icons\bili.ico`，之后一直用本地缓存（离线时回退到内置图形）。
   - **单列 / 双列**：点布局按钮切换，选择记在 localStorage（`biliBrowseCols`），下次打开保持。
   - **Home 键**：列表不在顶部时按 Home 回到顶部（浏览器默认行为）；**已经在顶部时再按 Home 刷新当前列表**（搜索框内按 Home 不触发）。
- **设置面板（齿轮图标）**：布局（单列 / 双列）、**时长范围**（最短–最长，分钟，留空不限）、**隐藏竖屏视频** 三项在同一面板里；改动立即生效并写入 `localStorage.biliBrowsePrefs`（WebView2 的本地存储跨次启动保留）；有筛选生效时齿轮按钮上会出现粉色小点。开启「隐藏竖屏」时列表请求带 `vertical=1`，本地服务通过 `/x/player/pagelist?bvid=` 逐条取画幅（`height > width` 视为竖屏，6 路并发，结果缓存在 `state\vertical-cache.json`）；已带 `dimension` 的「相关」列表不发额外请求。时长按秒比较，未知时长（0）不参与过滤。
- **窗口位置 / 大小记忆**：PotPlayer 正常退出时会把列表窗口矩形写进 `Positions\BroadcastListX/Y/Width/Height` 并在下次打开时恢复（实测可用）。作为**非正常退出**（被强杀 / 崩溃）的兜底，本地页服务运行时每 0.5 秒观察「直播/VOD 列表」窗口，稳定 1.5 秒后把矩形写入 `state\browse-window.json`，下次服务启动时用它 `SetWindowPos` 还原（最小化时的 -32000 坐标会被忽略）。
4. **点击播放（含 pending 反馈）**：页面进入 pending —— 被点的卡片高亮并显示转圈遮罩，其余卡片变暗且暂时不可点（防抖），底部提示「正在检查会话并同步 Cookie…」。本地服务调用与 `potplayer://` 协议入口相同的 `maintain()`（专用无头 Chrome 查 `cookie/info` → 续期 / 换票 → 写 `Bilibili_Config.json`），并启动本地弹幕助手（`prepare_danmaku`），返回 `ready` 后页面才发送 `chrome.webview.postMessage({type:'potPlayer.video-click', url})`，卡片变为「已交给 PotPlayer，等待开始播放…」。
   - **与播放器同步的确认**：PotPlayer 的 B 站解析插件一开始播放就会向本地弹幕服务请求字幕（`/subtitle?cid=…`），弹幕服务把这次请求记到 `%LOCALAPPDATA%\BiliSessionRelay\state\danmaku-playback.json`；页面每 0.3 秒查 `/api/play-status`，看到该时间晚于本次续期时间就认为**真的开始播放了** → 提示「PotPlayer 已开始播放」，卡片左上角出现「播放中」角标，其他卡片恢复可点。
   - **回退**：如果弹幕没有启用（拿不到信号），或 12 秒内没有等到播放信号，提示「已交给 PotPlayer 播放（未确认）」并解除 pending。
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
| 图标工具栏 | 5 个标签按钮 textContent 为空（纯图标）；`/icons/home.svg` 200 `image/svg+xml`，`/icons/bili` 200 `image/x-icon`（B 站 favicon，4286 字节，缓存到本机） |
| 单列 → 双列 | 点布局按钮后 `#list.grid2` 生效并写入 localStorage，刷新页面后仍为双列 |
| Home 键 | 滚动到 210px 时按 Home → 回到顶部（不刷新，卡片数不变）；在顶部再按 Home → 提示「已刷新」，列表重置为 10 张 |
| pending 反馈（真实 PotPlayer） | 点卡片 +0.29s「正在检查会话并同步 Cookie…」→ +3.11s「已交给 PotPlayer，等待开始播放…」→ +3.87s「PotPlayer 已开始播放」，卡片变为 `card playing`，`/api/play-status` 返回 `playing:true` |
| 播放确认信号 | 播放时弹幕服务收到 `/subtitle` 并写出 `state\danmaku-playback.json`；未播放时 `/api/play-status` 为 `playing:false, pending:true` |
| 自动补页 | 视口 450×1200（比 10 条卡片更高）：首屏自动补到 18 张、scrollHeight 1626 ≥ 1200，底部不再空白 |
| 设置面板 | 打开面板 → 切双列 → `#list.grid2`；最短时长填 5 → 只剩 ≥ 5 分钟的（最短 5:19）；勾选隐藏竖屏 → 重新拉取并隐藏竖屏；刷新页面后 `biliBrowsePrefs` 仍生效；恢复默认后回到 1 列、无过滤 |
| 过滤过严 | 最短时长填 100000 → 连续 6 页无可见内容后停止并提示「当前筛选条件下没有更多内容（已隐藏 108 条）」，不会死循环 |
| 竖屏判定 | 搜索「竖屏」18 条中 13 条判为竖屏；首页 18 条 0 条竖屏；首屏 18 条判定耗时 0.83 秒（之后走缓存） |
| 窗口几何兜底 | `state\browse-window.json` 记录到真实窗口矩形 [2021,191,2478,1346]（2.1 秒内）；`SetWindowPos` 同矩形调用成功；最小化坐标被忽略 |
| 离线单测 | `node potplayer/test/bilibili_browser.test.mjs` 13 项通过；relay `unittest` 123 项通过 |

## 已知限制

- 依赖 PotPlayer 未公开的内部行为（「直播/VOD 列表」窗口、`CastListNavUrl`、`potPlayer.video-click`、`HostExecuteProgram`），PotPlayer 升级可能失效。
- 列表页服务的生命周期跟随 PotPlayer：PotPlayer 在就活着（无时长上限），PotPlayer 退出约 5 秒后自动退出。手动运行 `relay.cli browse-serve` 时不带 `--watch-process`，按空闲 300 秒退出。
- 列表窗口的地址来自 PotPlayer 自己记住的 `CastListNavUrl`（F8 不会重新调用脚本），所以 `install-browser` 必须把它指到本地页；若服务恰好在 PotPlayer 运行期间被杀掉，重新按 F8 时页面会连不上，重启 PotPlayer 即可恢复。
- 相关推荐依赖「最近播放过」：先用本页播放一个视频，再点「相关」。
- 不读取 WebView2 里的 B 站 Cookie：登录态完全由 relay 的专用会话提供，页面只调用本地服务的 `/api/*`。
