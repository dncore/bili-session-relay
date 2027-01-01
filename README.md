# Bilibili Session Relay

在 B 站网页点击原版 **PotPlayer 悬浮按钮**时，自动完成：

**检查 / 续期专用 B 站会话 → 同步 Cookie 到 PotPlayer 解析插件 → 按需启动本地弹幕字幕 → 启动 PotPlayer 播放**。

PotPlayer 的播放和 SVP4 Pro 插帧保持原样；本项目不修改上游 `MediaPlayParse - Bilibili.as`，也不修改油猴脚本。

- 不常驻、不轮询、不安装计划任务：只在登录、手动诊断或点击播放时临时启动专用无头 Chrome，用完自动关闭。
- 不读取或修改日常 Chrome 的 Cookie。
- 不包含上游解析器代码（净室实现，见 [净室说明](docs/CLEAN-ROOM.md)）。

## 工作原理（简述）

1. 原版 [Greasy Fork 脚本](https://greasyfork.org/zh-CN/scripts/461800-bilibilipotplayer) 只发出 `potplayer://当前页面地址`，URL 中没有 Cookie。
2. 本项目通过当前用户级 `HKCU\Software\Classes\potplayer` 接管这个协议（不改 HKLM、不需要管理员）。
3. 每次点击：
   - 短时启动专用无头 Chrome，查询 B 站 `cookie/info`；
   - `refresh=false`：读取并同步当前 Cookie；
   - `refresh=true`：保存 pending 意图，打开 B 站官方换票页面，只核对并提交已确认的新会话；
   - 会话失效：弹出小型二维码窗口（后台无头 Chrome 加载官方登录页），扫码并确认后自动继续；
   - 把确认后的 Cookie 写入 `Bilibili_Config.json`（只改 `cookie` 字段）；
   - 如配置了本地弹幕：启动 `127.0.0.1` 上的短生命周期弹幕/字幕服务（空闲 120 秒或最长 30 分钟后自动退出）；
   - 如果已有 PotPlayer 实例，先请求关闭旧实例（超时后才强制结束），再用 `/new` 启动全新实例；
   - 把去掉 `potplayer://` 包装的真实 `https://...` 地址交给 `PotPlayerMini64.exe`。
4. 非 B 站 `http(s)` 地址直接转发给 PotPlayer。

## 前置条件

- Windows 10/11
- Google Chrome
- Python 3.9 或更高版本（建议官方发行版，自带 Tkinter；缺少 Tk 时会自动回退到可见 Chrome 窗口）
- PotPlayer
- 上游 [chen310/BilibiliPotPlayer](https://github.com/chen310/BilibiliPotPlayer) 插件：
  - 把 `Media/PlayParse` 下的 `MediaPlayParse - Bilibili.as`、`.ico`、`Bilibili_Config.json` 复制到 `%ProgramFiles%\DAUM\PotPlayer\Extension\Media\PlayParse\`；
  - 在 PotPlayer `F5 → 扩展功能 → 媒体播放列表/项目 → Bilibili → 账户设置` 中填写 `Bilibili_Config.json` 的完整路径；
  - 修改或首次安装插件后，重启 PotPlayer。
- Chrome 已安装 Tampermonkey 和原版 [Greasy Fork 脚本](https://greasyfork.org/zh-CN/scripts/461800-bilibilipotplayer)。

## 快速上手

以下命令在仓库根目录的 PowerShell 中运行。

### 1. 获取代码

```powershell
cd $HOME\github
git clone https://github.com/dncore/bili-session-relay.git
cd bili-session-relay
```

### 2. 创建环境并安装依赖

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

使用系统已安装的 Chrome，不需要执行 `playwright install`。

### 3. 首次登录专用 B 站会话

```powershell
.\.venv\Scripts\python.exe -m relay.cli login
```

- 默认弹出一个小型二维码窗口：后台专用无头 Chrome 打开 B 站官方登录页，小窗只显示官方二维码。
- 用手机 **哔哩哔哩 App** 扫码，并在手机上确认登录。
- 成功后小窗自动关闭，会话加密保存并同步到 PotPlayer 的 `Bilibili_Config.json`。
- 如需改用可见的专用 Chrome 窗口：`login --browser-window`。
- 如果专用配置里已有有效会话，`login` 会直接复用，不会弹窗。

成功输出示例：

```json
{"exit": 0, "state": "ready", "generation": 0, "sync": "updated"}
```

### 4. 安装当前用户的 `potplayer://` 协议入口

```powershell
.\.venv\Scripts\python.exe -m relay.cli install-handler
```

只写当前用户注册表并备份原有用户级覆盖，不需要管理员权限。确认入口指向本仓库：

```powershell
Get-ItemProperty 'HKCU:\Software\Classes\potplayer\shell\open\command'
```

### 5. 启用本地弹幕（可选）

```powershell
.\.venv\Scripts\python.exe -m relay.cli install-danmaku
```

- 只把 `Bilibili_Config.json` 的 `danmaku.enable` 设为 `true`、`danmaku.server` 指向 `http://127.0.0.1:47291`；其它设置（含 Cookie、字体、字号等）保持原样。
- 首次修改前自动备份到 `%LOCALAPPDATA%\BiliSessionRelay\backups\Bilibili_Config.before-danmaku.json`。
- 如 PotPlayer 已经打开，请重启它使配置生效。
- 不需要弹幕可跳过此步；之后可随时运行 `uninstall-danmaku` 恢复原设置。

### 6. 开始使用

1. 如果 Chrome 一直没关，**完全退出并重新打开 Chrome**，让它识别新的协议入口。
2. 打开任意 B 站视频页面，点击原来的 **PotPlayer 悬浮按钮**。
3. 等待几秒（会话检查、Cookie 同步、本地弹幕助手启动），PotPlayer 会自动打开视频。
4. 弹幕会随视频显示；原版插件默认可用 **Alt+H** 显示/隐藏。

> 如果 PotPlayer 之前一直开着，上游插件可能仍使用启动时读取的配置。本工具在每次 B 站点击时会自动关闭旧 PotPlayer 实例并重新打开新实例，因此无需手动退出；如果旧版本留下了“无法播放”的错误弹窗，下一次点击也会一并清理。

## 日常使用

- **正常播放**：B 站页面点 PotPlayer 按钮即可，无需手动运行任何命令。
- **会话失效时**：点击按钮会弹出“需要重新登录”，选择“是”→ 小型二维码窗口 → 手机扫码并确认 → 自动继续播放。
- **命令行走可见窗口登录**：`relay.cli login --browser-window`
- **手动查看状态**：

```powershell
.\.venv\Scripts\python.exe -m relay.cli status
```

正常应包含 `"state": "authenticated"`、`"token_present": true`、`"cookie_present": true`。

- **查看运行记录**（只记录状态，不含 URL、Cookie 或令牌）：

```powershell
Get-Content -LiteralPath "$env:LOCALAPPDATA\BiliSessionRelay\logs\on-demand.log" -Tail 10
```

正常播放应看到 `"state": "ready"`、`"launched": true`；启用弹幕后还有 `"danmaku": "started"`。

## 常用命令

| 命令 | 说明 |
| --- | --- |
| `relay.cli login` | 登录专用会话；默认小型二维码窗口 |
| `relay.cli login --browser-window` | 使用可见的专用 Chrome 窗口登录 |
| `relay.cli login --relogin` | 显式重新扫码（先备份旧加密存档） |
| `relay.cli status` | 查看专用会话登录状态 |
| `relay.cli maintain` | 手动执行一次检查/续期/同步（正常点击播放时已自动执行） |
| `relay.cli export` | 只重新导出已确认的 Cookie 到配置 |
| `relay.cli install-handler` / `uninstall-handler` | 安装/恢复用户级 `potplayer://` 协议入口 |
| `relay.cli install-danmaku` / `uninstall-danmaku` | 启用/恢复本地弹幕配置（不改 Cookie） |
| `relay.cli install-browser` / `uninstall-browser` | 安装/卸载 PotPlayer 内置 B 站列表页（见下文） |
| `relay.cli danmaku-serve` | 手动启动本地弹幕服务（直接按 `Ctrl+U` 播放时用；空闲自动退出） |
| `relay.cli browse-serve` | 手动启动本地列表页服务（默认 `http://127.0.0.1:47292/`；空闲自动退出） |

常用参数：`--config <Bilibili_Config.json 路径>`、`--base <隔离数据目录>`、`--no-sync`、`--port <弹幕端口>`。`maintain` / `export` / `danmaku-serve` 仅用于诊断或手动场景，**不需要设置为计划任务**。

## 故障排查

| 现象 | 处理 |
| --- | --- |
| 点击按钮后直接打开 PotPlayer，没有几秒检查延迟 | 检查是否已执行 `install-handler`、注册表是否指向本仓库；完全退出并重开 Chrome。 |
| 弹出“需要重新登录” | 点“是”，在小型二维码窗口用手机哔哩哔哩 App 扫码并确认；小窗无二维码时点“打开浏览器窗口”。 |
| 小窗一直显示“正在获取二维码…” | 点“打开浏览器窗口”，或运行 `relay.cli login --browser-window`。 |
| 手机扫码后长时间没有反应 | 确认已在手机 App 中点击确认登录；过期后点“刷新二维码”。 |
| 弹幕不显示 | 确认执行过 `install-danmaku`，`Bilibili_Config.json` 中 `danmaku.enable=true`、`server=http://127.0.0.1:47291`；完全重启 PotPlayer。查看日志是否有 `"danmaku": "started"`。直接按 `Ctrl+U` 播放时需先手动运行 `relay.cli danmaku-serve`。 |
| 播放一个 B 站视频时又点另一个，卡住 / 显示“服务器已关闭或地址错误” | 新版本已修复：每次点击会让旧 PotPlayer 实例正常关闭，再用 `/new` 启动新实例并传入解包后的真实 URL。旧版本若留下错误弹窗，下次点击也会自动清理；仍异常时查看日志是否 `"exit": 0`、`"launched": true`。 |
| PotPlayer 已打开但提示未登录 | 上游插件启动时读取配置；通过浏览器按钮触发时工具会自动重启 PotPlayer。若仍提示，完全退出 PotPlayer 后再点一次播放按钮。 |
| 长时间没播放，之后提示失效 | 按需模式不做后台保活，如果服务端已让刷新令牌失效，需要重新扫码（`login --relogin`）。 |
| 提示 `config-not-found` | 未找到上游插件配置，确认 `Bilibili_Config.json` 路径，或用 `--config` 指定。 |
| 提示 `player-unavailable` / `browser-unavailable` | 未找到 PotPlayer / Chrome，可分别设置环境变量 `BILI_POTPLAYER_EXE` / `BILI_BROWSER_PATH`。 |
| 提示 `busy` | 另一个播放请求正在处理会话，稍后再点一次。 |
| 提示 `pending` / `unconfirmed` | 上次续期未完成或确认响应丢失；等几秒再点一次让下一次核对；不要同时打开多个登录窗口。 |

### 启动慢 / 只有画面没声音 / 只有声音没画面

这类现象通常来自 B 站分发的 CDN 节点与 PotPlayer 的取流，而不是会话续期。仓库带一个无打扰的探测脚本：在独立的不可见桌面启动临时 PotPlayer 实例（不触碰正在用的窗口和焦点），按秒记录音频会话、进程 IO 与新建连接，结束后自动关闭。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\potplayer_probe.ps1 -Url "https://www.bilibili.com/video/BV..."
```

常用参数：`-Seconds 40`（观察时长）、`-Silence volume`（探测期间把默认输出音量临时归零，结束后恢复；默认 `mute` 为静音端点）、`-Silence none`、`-Json out.json`（保存逐秒样本）。不带 `-Url` 时会提示必填。
## 数据存放位置与隐私

全部位于当前用户目录 `%LOCALAPPDATA%\BiliSessionRelay\`：

| 路径 | 内容 |
| --- | --- |
| `credentials.vault` | 当前 Windows 用户 DPAPI 加密的会话存档（Cookie 快照、refresh token、pending 状态等） |
| `chromium\` | 专用 Chrome 配置（独立 Cookie / localStorage），与日常 Chrome 隔离 |
| `backups\` | 首次同步前的配置备份、弹幕配置备份、重新登录前的加密存档备份 |
| `cache\danmaku\` | 弹幕 XML 缓存（默认 6 小时） |
| `logs\on-demand.log` | 状态摘要日志，不含 URL、Cookie 或令牌 |
| `protocol-handler.json` | 用户级协议入口安装信息及还原依据 |

上游插件要求 `Bilibili_Config.json` 以明文保存 Cookie，这是本地敏感文件；仓库、日志和 README 均不包含任何真实凭证。请勿分享自己的配置或数据目录。

## 卸载与回滚

```powershell
# 恢复弹幕设置（保留当前 Cookie）
.\.venv\Scripts\python.exe -m relay.cli uninstall-danmaku

# 恢复用户级 potplayer 协议设置，回落到原版入口
.\.venv\Scripts\python.exe -m relay.cli uninstall-handler
```

彻底清理可手动删除 `%LOCALAPPDATA%\BiliSessionRelay`（含会话存档、专用 Chrome 配置、缓存、备份和日志）；不会删除上游 PotPlayer 插件。

## 边界与限制

- **按需续期**：只有点击播放时才检查和续期；长期完全不播放时，服务端可能使刷新令牌本身失效，下一次需要重新扫码。本工具不承诺永不失效，也没有后台保活。
- **PotPlayer 实例与配置**：通过浏览器按钮触发时，工具会关闭已有 PotPlayer 实例并用 `/new` 重新启动，确保新的 Cookie、弹幕配置和 URL 都被重新读取。手动打开 PotPlayer 或用 `Ctrl+U` 播放时，修改配置后仍需自行重启 PotPlayer。若旧实例已卡死，会在超时后被强制结束（仅限与配置的 PotPlayer 可执行文件路径完全一致的进程）。
- **弹幕范围**：仅支持 B 站点播视频 XML 弹幕；直播弹幕未实现。模式 7/8/9 的高级/脚本弹幕会跳过；轨道满时为避免重叠会跳过部分弹幕。官方 CC 字幕接口仅代理白名单内 B 站 HTTPS 域名。
- **接口变化**：B 站登录页、换票页或弹幕接口改版可能导致功能失效；项目会返回明确状态而不会伪造成功。升级代码后如协议入口位置改变，可重新运行 `install-handler`。
- **责任边界**：上游插件负责 B 站解析、清晰度与播放；SVP4 Pro 负责插帧；本项目负责按需会话维护、协议入口、配置同步和本地弹幕/字幕转换。

## PotPlayer 内置 B 站列表页（install-browser）

除了浏览器里点 `potplayer://` 按钮，还可以在 PotPlayer 的「直播/VOD 列表」窗口（**F8**）里直接逛 B 站：首页 / 动态 / 收藏 / 历史 / 相关 / 搜索，滚动到底自动加载下一页。

```powershell
.\.venv\Scripts\python.exe -m relay.cli install-browser
```

- 把 `potplayer/` 下的 AngelScript 扩展复制到 PotPlayer 的 `Extension\Media\PlayParse`，并写一份本机专用的 `Bilibili Browser.json`（本地页地址 + 启动命令）。
- 列表页由本仓库的临时本地服务提供（`127.0.0.1:47292`）。PotPlayer 启动时扩展在后台预热该服务（`--watch-process PotPlayerMini64.exe`：PotPlayer 在就存活、无时长上限，PotPlayer 退出约 5 秒后自动退出）。
- 点击列表里的卡片 → 页面调用 `POST /api/play`（卡片转圈 pending，其他卡片变暗防抖）→ 执行与 `potplayer://` 完全相同的**按需续期 + 写 `Bilibili_Config.json`** → 成功后才让 PotPlayer 播放；之后页面轮询 `/api/play-status`，等到 PotPlayer 请求弹幕字幕（= 真的开始播放）才显示「PotPlayer 已开始播放」。会话失效时页面提示「扫码登录」，扫完自动继续播放。
- 界面：顶部为纯图标标签（内置 SVG 图标 + 缓存到本机的 B 站 favicon）；齿轮「设置」面板可切换单列/双列、按**时长范围**过滤、**隐藏竖屏视频**（写入 localStorage 持久化）；内容不足一屏时自动补页；Home 键回顶部、已在顶部再按 Home 刷新；列表窗口位置/大小会被记住（PotPlayer 自身保存 + 本地服务兜底记录）。
- 不改上游解析器逻辑；fork 的解析插件在每次解析前会比较配置文件内容，变化时重读，所以续期后的 Cookie **无需重启 PotPlayer** 即生效。
- 卸载：`relay.cli uninstall-browser`（恢复扩展列表与列表窗口地址）。

详见 [potplayer/README.md](potplayer/README.md)。

## 测试与致谢

仓库包含离线测试（123 项），覆盖续期状态机、配置写入与备份、URL 校验、协议入口、PotPlayer 旧实例关闭与 `/new` 启动、弹幕/字幕转换、本地 HTTP 服务、本地列表页服务（含续期后播放接口）、B 站列表页扩展安装/卸载及轻量扫码小窗逻辑：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
```

感谢 **chen310** 的 [BilibiliPotPlayer](https://github.com/chen310/BilibiliPotPlayer)，为本项目提供了兼容目标；致谢不表示原作者认可本项目。接口流程参考 [bilibili-API-collect](https://github.com/pskdje/bilibili-API-collect/blob/main/docs/login/cookie_refresh.md) 的公开文档。详见 [净室说明](docs/CLEAN-ROOM.md)。
