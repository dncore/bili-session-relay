# Bilibili Browser — 独立 PotPlayer 插件（PoC）

利用 PotPlayer 内置的「直播/VOD 列表」WebView2 窗口，直接在 PotPlayer 里浏览 B 站网页（首页 / 动态 / 搜索），点击视频链接即开始播放。

这是概念验证（PoC）。它**不修改**上游 `MediaPlayParse - Bilibili.as`，也不依赖 `bili-session-relay` 的协议入口。

## 文件

| 文件 | 说明 |
| --- | --- |
| `Media/PlayParse/MediaPlayParse - Bilibili Browser.as` | AngelScript 扩展：提供浏览地址、向页面注入桥接脚本 |
| `Media/PlayParse/Bilibili Browser.js` | 注入 WebView2 页面的点击桥接脚本 |
| `test/bilibili_browser.test.mjs` | 桥接脚本的离线 Node 单测（不需要 PotPlayer） |

## 工作原理

1. `GetBroadcastListUrl()` 返回三个入口地址（首页 / 动态 / 搜索），作为「直播/VOD 列表」窗口的地址。
2. `GetBroadcastListScript()` 读取同目录的 `Bilibili Browser.js`，PotPlayer 将其注入每个新文档（WebView2 的 `AddScriptToExecuteOnDocumentCreated`）。
3. 脚本在捕获阶段监听 `click`：命中视频链接（`www.bilibili.com/video/BV…` 或 `av…`、`/bangumi/play/ep…` 或 `ss…`、`live.bilibili.com/<房间号>`）时，把 URL 规范化（去掉 `trackid` 等参数，只保留 `p=` 页码），然后
   `chrome.webview.postMessage({ type: "potPlayer.video-click", url })`，并阻止页面自己的跳转。
4. PotPlayer 按该 URL 播放，交给现有的 `MediaPlayParse - Bilibili.as` 解析。
5. 修饰键点击（Ctrl / Shift / Alt / 中键）、按钮内的点击、非视频链接不拦截；700 ms 内同一 URL 只发一次。

## 安装（PoC，手动）

1. 把 `Media/PlayParse/` 下的两个文件复制到 `%ProgramFiles%\DAUM\PotPlayer\Extension\Media\PlayParse\`。
2. 启用扩展：把 `MediaPlayParse - Bilibili Browser.as` 追加到注册表的斜杠列表中

   ```powershell
   $k = 'HKCU:\Software\DAUM\PotPlayerMini64\ExtensionSection'
   $v = (Get-ItemProperty $k).MediaPlayParse
   if ($v -notlike '*Bilibili Browser*') {
     Set-ItemProperty $k -Name MediaPlayParse -Value ($v + '/MediaPlayParse - Bilibili Browser.as')
   }
   ```

   （也可在 PotPlayer `F5 → 扩展功能 → 媒体播放列表/项目` 里勾选同名项。）
3. 重启 PotPlayer。
4. 按 `F8` 打开「直播/VOD 列表」→ 显示 B 站首页 → 点击任意视频即可播放。

### 卸载

删除那两个文件，并从 `ExtensionSection\MediaPlayParse` 的值里去掉 `/MediaPlayParse - Bilibili Browser.as`。

## 已验证（2027-01-01，PotPlayer 26.10.21 / 1.7.23172，隐藏桌面隔离实例）

| 项 | 结果 |
| --- | --- |
| 脚本注入 | 首页 / t.bilibili.com / search.bilibili.com 上 `window.__biliBrowserBridge === true` |
| 首页点击视频 | 页面不跳转并发送 `potPlayer.video-click`；PotPlayer 标题变为该视频，WASAPI `state=1 peak=0.6` |
| 搜索页点击视频 | 同上，正常播放 |
| URL 规范化 | `…/video/BV1xx411c7XX?trackid=…` → `…/video/BV1xx411c7XX` |
| 滚动加载更多 | 首页滚轮下滑：视频链接 18 → 32 → 48 → 65 → 81 |
| 启用本插件后的普通播放 | `/new <视频 URL>` 仍正常（4.62s 出声） |
| 离线单测 | `node potplayer/test/bilibili_browser.test.mjs` 13 项通过 |

## 已知限制

- **没有走续期**：点击直接交回 PotPlayer，用的是 PotPlayer 启动时读到的 `Bilibili_Config.json`，没有经过 `bili-session-relay` 的按需续期。
- **WebView2 是独立会话**：浏览窗口有自己的 Cookie 存储（未登录），看不到需要登录的内容。
- `GetBroadcastListUrl()` 提供了三个地址，实测启动时只加载了第一个（首页）。
- 依赖 PotPlayer 未公开的内部行为（「直播/VOD 列表」、`potPlayer.video-click`），升级可能失效。

## 后续方向

- 点击 → 先走 relay 续期 / 同步 Cookie → 再播放。
- 把「直播/VOD 列表」做成可切换 首页 / 动态 / 搜索 的入口。
- 在 WebView2 里复用 relay 的登录态。
