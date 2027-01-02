# Bilibili Session Relay

让 **PotPlayer 播放 B 站**这件事长期省心：在浏览器里点原来的 PotPlayer 悬浮按钮，或在 PotPlayer 里按 **F8** 打开内置 B 站列表页点视频 —— 都会先由本项目中继「按需」检查并续期一份**专用的 B 站会话**，把确认过的 Cookie 写进 PotPlayer 解析插件，按需拉起本地弹幕 / 字幕服务，再交给 PotPlayer 播放。

播放本身、清晰度解析和 **SVP4 Pro 插帧**保持原样：本项目不修改上游 [chen310/BilibiliPotPlayer](https://github.com/chen310/BilibiliPotPlayer) 的解析逻辑，也不修改油猴脚本。

- **不常驻、不轮询、没有计划任务**：只在登录、手动命令或一次播放请求时临时启动专用无头 Chrome 与本地助手，用完自动退出。
- 不读取、不修改你日常 Chrome 的 Cookie：专用会话在独立的 Chrome 配置里。
- 不包含上游解析器代码（净室实现，见 [docs/CLEAN-ROOM.md](docs/CLEAN-ROOM.md)）。

## 最短上手（先看这里）

**第 0 步（只需做一次，约 1 分钟）：把解析插件放进 PotPlayer。** 没有它 PotPlayer 认不出 B 站链接，后面的登录也无处写 Cookie。

1. 拿到插件文件（fork 版，修了「启动慢 / 只有画面没声音」「改完 Cookie 要重启」，并支持「按 B 站进度续播」）：`git clone https://github.com/dncore/BilibiliPotPlayer.git`，或在 GitHub 页面下载 ZIP。用得到的在 `Media\PlayParse\`：`MediaPlayParse - Bilibili.as`、`MediaPlayParse - Bilibili.ico`、`Bilibili_Config.json`。
2. 把这三个文件复制到 `%ProgramFiles%\DAUM\PotPlayer\Extension\Media\PlayParse\`（典型是 `C:\Program Files\DAUM\PotPlayer\...`，装在别处就换成你的路径）。
3. 打开 PotPlayer → `F5` → 扩展功能 → 媒体播放列表/项目 → `Bilibili` → 账户设置 → 配置文件路径填上一步那个 `Bilibili_Config.json` 的完整路径 → 确定。

**第 1 步：打开 PowerShell，把下面整段复制进去跑。**（`python` 不认就换成 `py -3`。）

```powershell
cd $HOME\github                                              # 或任何你放代码的目录
git clone https://github.com/dncore/bili-session-relay.git
cd bili-session-relay
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m relay.cli login               # 手机哔哩哔哩 App 扫小窗里的二维码并确认
.\.venv\Scripts\python.exe -m relay.cli install-handler     # 让 potplayer:// 走本项目
# —— 下面两条是可选的，想要哪个跑哪个 ——
.\.venv\Scripts\python.exe -m relay.cli install-danmaku     # 本地弹幕 / CC 字幕
.\.venv\Scripts\python.exe -m relay.cli install-browser     # PotPlayer 里按 F8 的内置 B 站列表页
```

跑完记得：**Chrome 如果一直开着，完全退出重开一次**（协议入口是启动时读的）；**PotPlayer 开着的话也重启一次**（`install-danmaku` / `install-browser` 改了它的配置）。

**第 2 步：验证。** 打开任意 B 站视频页，点原来的 **PotPlayer 悬浮按钮** → 等几秒 PotPlayer 自动打开并播放（有弹幕的话 **Alt+H** 开关）；或者直接在 PotPlayer 里按 **F8**，看到 B 站列表页就对了。也可以跑 `.\.venv\Scripts\python.exe -m relay.cli status`，看到 `"state": "authenticated"` 即会话正常。

### 只要最短的那条路

| 你的目标 | 要跑的步骤 |
| --- | --- |
| 只想让 Cookie 不过期（继续用原来的油猴按钮） | `login` → `install-handler`：2 条命令 + 扫一次码 |
| 再加本地弹幕 | 多跑一条 `install-danmaku` |
| 再要 PotPlayer 里按 F8 的 B 站列表页（首页 / 动态 / 收藏 / 历史 / 搜索，播放后的面板里有简介 / 分P / 评论 / 相关） | 多跑一条 `install-browser` |

只用 F8 列表页、不在网页上点按钮的话，Chrome 里可以不装 Tampermonkey 脚本；不想要弹幕可以不跑 `install-danmaku`。

### 第一次最容易卡住的三处

- **点了按钮没反应 / 还是老样子** → Chrome 或 PotPlayer 一直开着没重启（见上）。
- **`python` 不认** → 装 Python 3.9+ 并勾选 "Add python.exe to PATH"，或把命令里的 `python` 换成 `py -3`（`.venv\Scripts\python.exe` 那部分不变）。
- **Chrome / PotPlayer 不在默认位置** → 设环境变量 `BILI_BROWSER_PATH`（chrome.exe）、`BILI_POTPLAYER_EXE`（PotPlayerMini64.exe）、`BILI_POTPLAYER_CONFIG`（Bilibili_Config.json）。

每一步的说明、输出示例与可选项见下面的 [前置条件](#前置条件) 与 [快速上手](#快速上手)；出问题先看 [故障排查](#故障排查)。

## 它解决什么问题

上游插件配合 [Greasy Fork 上的油猴脚本](https://greasyfork.org/zh-CN/scripts/461800-bilibilipotplayer) 已经能做到「B 站网页点按钮 → PotPlayer 播放」，但有两处长期痛点：

1. **Cookie 会过期**：插件把 Cookie 以明文存在 `Bilibili_Config.json` 里。用浏览器 Cookie 播一段时间之后（尤其是隔很久没用 PotPlayer 播放），Cookie 就失效了，得手工从浏览器再复制一遍。
2. **改完 Cookie 要重启 PotPlayer**：解析插件只在启动时读一次配置。

本项目的做法：

- **接管 `potplayer://` 协议**：点按钮的瞬间先做一次**按需续期**（走 B 站官方 `cookie/info` → 换票 / 确认流程），拿到确认过的新 Cookie 才写配置、才启动 PotPlayer；
- **会话彻底失效时**弹一个小二维码窗口就地重登（后台无头 Chrome 加载官方登录页，小窗只显示官方二维码）；
- 给 PotPlayer 加了**内置 B 站列表页**（`install-browser`）：在播放器里按 F8 就能逛首页 / 动态 / 收藏 / 历史 / 搜索（「相关视频」在播放面板的「相关」页签里），点开同样先续期再播放；
- fork 的解析插件做了三处改动：**CDN 请求的 Referer 头**（解决启动慢 / 只有画面没声音）、**配置热重载**（续期后的 Cookie 不必重启 PotPlayer）和**按 B 站官方进度续播**（`MetaData["seek"]`，见下文「续播」）。

## 前置条件

需要：**Windows 10/11**、**PotPlayer**、**Google Chrome**（用系统装好的 Chrome，不需要 `playwright install`）、**Python 3.9+**（建议官网版，自带 Tkinter；缺 Tk 时会自动回退到可见 Chrome 窗口）。想在 B 站网页上点悬浮按钮，还要 Chrome 里装了 Tampermonkey 和原版 [Greasy Fork 脚本](https://greasyfork.org/zh-CN/scripts/461800-bilibilipotplayer)。

**必须做的一步：装解析插件（约 1 分钟）。** `login` 要把 Cookie 写进 `Bilibili_Config.json`，所以先让 PotPlayer 有这个文件、并在 PotPlayer 里登记它的路径：

1. 下载插件（fork 版）：`git clone https://github.com/dncore/BilibiliPotPlayer.git`，或在 GitHub 页面 Download ZIP（上游原版是 [chen310/BilibiliPotPlayer](https://github.com/chen310/BilibiliPotPlayer)）。
2. 复制 `Media\PlayParse\` 里的 `MediaPlayParse - Bilibili.as`、`MediaPlayParse - Bilibili.ico`、`Bilibili_Config.json` 到 `%ProgramFiles%\DAUM\PotPlayer\Extension\Media\PlayParse\`（PotPlayer 不在默认目录就换成实际安装目录）。
3. 打开 PotPlayer → `F5` → 扩展功能 → 媒体播放列表/项目 → `Bilibili` → 账户设置 → 配置文件路径填 `Bilibili_Config.json` 的完整路径（如 `C:\Program Files\DAUM\PotPlayer\Extension\Media\PlayParse\Bilibili_Config.json`）→ 确定。
4. （可选）`Media\UrlList\` 的 `MediaUrlList - Bilibili.as`、`MediaUrlList - Bilibili.ico` 复制到 `Extension\Media\UrlList\`，之后 PotPlayer 里按 `Ctrl+U` 的地址列表也会多出 B 站常用链接。

> fork 的 `Bilibili_Config.json` 里 `danmaku.enable` 默认是 `true`、`server` 指向上游一个旧地址。跑过 `install-danmaku` 后 `server` 会改成 `http://127.0.0.1:47291`（本地弹幕服务）；不打算用弹幕的话建议跑一下 `install-danmaku` 或把 `enable` 改成 `false`，免得 PotPlayer 去请求那个多半已失效的旧地址。

## 快速上手

这里逐步说明每一步在做什么、成功长什么样（只想照抄命令的话，最上面「最短上手」那一段就是完整命令）。以下命令都在仓库根目录的 PowerShell 中运行。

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

### 3. 首次登录专用 B 站会话

```powershell
.\.venv\Scripts\python.exe -m relay.cli login
```

- 默认弹出一个小型二维码窗口：后台专用无头 Chrome 打开 B 站官方登录页，小窗只显示官方二维码。
- 用手机 **哔哩哔哩 App** 扫码并在手机上确认登录；成功后小窗自动关闭，会话加密保存并同步到 `Bilibili_Config.json`。
- 需要可见的专用 Chrome 窗口：`login --browser-window`。
- 专用配置里已有有效会话时，`login` 会直接复用，不弹窗。

成功输出示例：

```json
{"exit": 0, "state": "ready", "generation": 0, "sync": "updated"}
```

### 4. 安装当前用户的 `potplayer://` 协议入口

```powershell
.\.venv\Scripts\python.exe -m relay.cli install-handler
```

只写当前用户注册表，并备份原有的用户级覆盖，不需要管理员权限。确认入口指向本仓库：

```powershell
Get-ItemProperty 'HKCU:\Software\Classes\potplayer\shell\open\command'
```

### 5. 启用本地弹幕（可选）

```powershell
.\.venv\Scripts\python.exe -m relay.cli install-danmaku
```

- 只把 `Bilibili_Config.json` 的 `danmaku.enable` 设为 `true`、`danmaku.server` 指向 `http://127.0.0.1:47291`，其它设置（含 Cookie、字体、字号等）保持原样；改前自动备份到 `%LOCALAPPDATA%\BiliSessionRelay\backups\`。
- 如 PotPlayer 已经打开，请重启它使配置生效。不需要弹幕可跳过；之后可随时 `uninstall-danmaku` 恢复原设置。

### 6. 安装 PotPlayer 内置 B 站列表页（可选）

```powershell
.\.venv\Scripts\python.exe -m relay.cli install-browser
```

- 复制 `potplayer/` 的扩展到 PotPlayer 的 `Extension\Media\PlayParse`，写 `Bilibili Browser.json`，在 HKCU 启用扩展，并把列表窗口地址（`Positions\CastListNavUrl`）指向 `http://127.0.0.1:47292/`。
- 原值（扩展列表、CastListNavUrl）记录在 `%LOCALAPPDATA%\BiliSessionRelay\browser-plugin.json`，`uninstall-browser` 会完整还原。
- **重启 PotPlayer** 后按 **F8** 打开「直播/VOD 列表」即可看到列表页。

### 7. 开始使用

1. 如果 Chrome 一直没开，先完全退出并重新打开 Chrome，让它识别新的协议入口。
2. 打开任意 B 站视频页面，点击原来的 **PotPlayer 悬浮按钮**；或直接在 PotPlayer 里按 **F8** 从列表页点视频。
3. 等待几秒（会话检查、Cookie 同步、本地弹幕助手启动），PotPlayer 会自动打开视频，弹幕随视频显示（原版插件默认 **Alt+H** 显示 / 隐藏）。

> 如果 PotPlayer 之前一直开着，上游插件可能仍在使用启动时读取的配置。通过浏览器按钮触发时本工具会自动关闭旧 PotPlayer 实例并用新配置重新启动；从列表页点播放时因为解析插件会热重载配置，无需重启。

## 日常使用

- **正常播放**：B 站页面点 PotPlayer 按钮，或在 F8 列表页点视频的**封面或标题**，无需手动运行命令。
- **会话失效时**：浏览器按钮路径会弹出「需要重新登录」→ 选「是」→ 小型二维码窗口 → 手机扫码并确认 → 自动继续播放；**列表页（F8）则直接在页面里显示登录二维码**，手机确认后页面自动刷新进入登录态，再点一次视频即可。已登录时点右上角头像 → 退出登录（二次确认）可主动清掉本机保存的会话。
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
| `relay.cli maintain` | 手动执行一次检查 / 续期 / 同步（正常播放时已自动执行） |
| `relay.cli export` | 只重新导出已确认的 Cookie 到配置 |
| `relay.cli install-handler` / `uninstall-handler` | 安装 / 恢复用户级 `potplayer://` 协议入口 |
| `relay.cli install-danmaku` / `uninstall-danmaku` | 启用 / 恢复本地弹幕配置（不改 Cookie） |
| `relay.cli install-browser` / `uninstall-browser` | 安装 / 卸载 PotPlayer 内置 B 站列表页 |
| `relay.cli danmaku-serve` | 手动启动本地弹幕服务（直接 `Ctrl+U` 播放时用；空闲自动退出） |
| `relay.cli browse-serve` | 手动启动本地列表页服务（默认 `http://127.0.0.1:47292/`；空闲自动退出） |

常用参数：`--config <Bilibili_Config.json 路径>`、`--base <隔离数据目录>`、`--no-sync`、`--port <端口>`、`--browse-port <端口>`、`--watch-process <进程映像名>`、`--idle-timeout` / `--max-lifetime`。`maintain` / `export` / `*-serve` 仅用于诊断或手动场景，**不需要设置为计划任务**。

## 功能一览

| 功能 | 入口 | 说明 |
| --- | --- | --- |
| 按需续期 | 播放时自动（两条路径都走） | 专用无头 Chrome 查 `cookie/info`；需要时走 B 站官方换票页，只提交服务端确认过的新会话。列表页 60 秒内重复点击复用上次核对结果（不再拉起无头 Chrome）；只变了 `b_lsid` 这类每次加载都会换的访问 id 不算 Cookie 变化 |
| 扫码重登 | `login` / 失效时自动弹出 | 小型 Tk 小窗只显示官方二维码 PNG；也可用可见 Chrome 窗口（`login --browser-window`） |
| Cookie 同步 | 播放时自动 / `export` | 只改 `Bilibili_Config.json` 的 `cookie` 字段，改前自动备份 |
| 协议入口 | `install-handler` | 用户级 `HKCU\Software\Classes\potplayer`，备份 / 可还原，不需要管理员 |
| 本地弹幕 / 字幕 | `install-danmaku` | `127.0.0.1:47291` 临时服务：B 站 XML 弹幕 → ASS、官方 CC 字幕 JSON → SRT |
| 内置 B 站列表页 | `install-browser` + F8 | `127.0.0.1:47292` 本地页：首页 / 动态 / 收藏 / 历史 / 搜索 + UP 主主页 + 播放中面板（简介 / 分P / 评论 / 相关），见下文 |
| 列表页账号 | 右上角头像 | 头像与页签按钮同尺寸；点击弹出账号卡片（昵称 / UID / 等级 / 会员 / 硬币）；「退出登录」需二次确认：先备份存档，再清除本机会话记录、PotPlayer 的 cookie 字段和专用 Chrome 配置 |
| 列表页扫码 | 未登录时自动 | 会话失效或退出登录后打开面板，直接显示 B 站官方登录二维码；手机确认后自动刷新进入登录态 |
| 列表页卡片 | 自动 | 作者名前的「已关注 / x万点赞」标签；封面左下角播放量、弹幕数（≥1 万显示 `x.x万`，与时长同样式）；作者名后显示发布时间（24 小时内显示「x小时前」这类相对时间） |
| 卡片点击与悬停 | 鼠标 | 只有**封面**和**标题**能触发播放（这两处是手型光标，卡片其余位置是默认光标、点了没反应）；鼠标停在封面或标题上时，封面正中浮出圆形播放按钮（`.card.hot` → `.playbtn`），移到作者名 / 时间 / 空白处立即隐藏；点作者名照旧进 UP 主主页（不触发播放、不显示播放按钮） |
| UP 主主页 | 点卡片作者名 | 作者投稿列表（可搜索该 UP 主的投稿）+「合集与系列」切换（合集 / 系列归档） |
| 浏览体验 | 自动 | 切 tab 走缓存不重复请求、保留滚动位置；滚轮平滑滚动；字号随窗口宽度缩放；滚动条预留槽位不抖动 |
| 下拉刷新 | 列表在顶部继续向上滚 | 顶部再向上滚并持续一小段（距离 + 事件数 + 时长三道阈值）触发刷新；带阻力位移（橡皮筋）与回弹弹簧，未达阈值松手自动弹回 |
| 点当前页签刷新 | 再点一次高亮页签 | 列表不在顶部时：平滑回到顶部；已在顶部时：刷新当前页签（页签内容走缓存，不会丢滚动位置） |
| 第一屏骨架屏 | 自动 | 首次进入页签或刷新时先显示带微光扫过的骨架卡片，数据到达后替换；**张数按实际卡片高度与可见列表区高度现算**（适配单列 / 双列、宽窄与高低窗口）；翻页追加不显示骨架 |
| 窗口自动缩放 | 设置面板开关 | 列表窗口按比例跟随 PotPlayer 主窗口的位置与大小（限制在显示器工作区内），服务端持久化；仅经 PotPlayer 打开列表页时可用 |
| 动态图标 | 页签 | 描边式四叶风车（按参考图描摹：四个「半圆 + 直径」的 D 形叶片依次旋转 90°，圆头描边、无填充）；图标 URL 带版本参数，旧缓存不会让页面继续显示上一版图标 |
| 播放中面板 | 列表底部抽屉 | 单例抽屉：高度默认是窗口的 **1/3**（**上下拖动顶部条带可调 18%–85%**，比例记在 `localStorage.biliBrowseNpHeight`，跟随窗口缩放）；**展开 / 折叠只听用户的**（点条带正中的胶囊按钮切换并记在 `localStorage.biliBrowseNpExpanded`，播放视频不再自动展开；展开时换视频仍展开，折叠时换视频仍折叠）；在面板内滚轮只滚面板自己的内容（平滑滚动）。内容：标题与元数据、简介（**话题 / 标签可点击 → 搜索该关键词**）、**可收缩的分P 列表**（单P 视频不显示分P页签；收缩时只露当前播放的那一 P）、评论（最热 / 最新、楼中楼、分页加载）、**相关**（当前播放视频的相关推荐，点一条即播放） |
| 视频设置 | 设置面板 | 「播放完后」：暂停 / 自动播放下一P（无下一P 时接当前列表下一个视频）；「自动播放关联视频」开关（**默认关闭**）：开启后列表播完接着播当前视频的相关推荐 |
| 弹幕设置 | 设置面板 | 启用弹幕、字号、不透明度、显示区域（占屏幕高度）、停留时间、同屏密度；前五项写入 `Bilibili_Config.json` 的 `danmaku` 块（下一次播放生效），密度由本地弹幕服务按行数比例实时生效 |
| 封面渐变 | 卡片 | 播放量 / 弹幕数 / 时长不再各自带半透明黑底，改为封面底部统一的黑色渐变遮罩（同 B 站官方卡片）+ 文字软阴影 |
| 旧实例回收 | 通过中继播放时自动 | 先请求旧 PotPlayer 正常关闭（超时才强杀），再 `/new` 启动全新实例，避免第二个视频打不开 |
| 播放确认 | 列表页 pending 反馈 | 页面轮询 `/api/play-status`，等到 PotPlayer 真的开始播放才显示「PotPlayer 已开始播放」 |
| 诊断 | `tools/potplayer_probe.ps1` | 在独立不可见桌面起临时实例，按秒记录音频会话 / IO / 连接（不碰正在用的窗口） |
| 续播进度 | 播放时自动（两条路径都走） | 按 **B 站官方进度**续播：解析插件从它本来就会请求的 `/x/player/wbi/v2` 里读 `last_play_time`（毫秒）与 `last_play_cid`，把位置写进 PotPlayer 的 `MetaData["seek"]`（秒）；账号在别的设备上看的进度同样生效，与 PotPlayer 自己的播放记忆无关。看完了（负值）/ 没看过（0）/ 另一分P 的位置 → 从头播。列表页会提示「将从上次进度 2:22 继续播放」
| 进度上报 | 播放时自动（两条路径都走） | 播放中把**真实播放位置**写回 B 站账号：发的是网页版同一条心跳 `POST /x/click-interface/web/heartbeat`（起点、每 15 秒、暂停 / 继续、拖动、看完 `played_time=-1`、关闭播放器各报一次）；位置取自 PotPlayer 窗口的 `WM_USER 0x5004`（毫秒）。其他设备因此能看到进度并续播。设置面板「同步观看进度到 B 站账号」可关闭 |
| 解析插件修复 | fork 仓库 | Referer 尾斜杠 + 镜像节点优先；配置变更热重载；按 B 站官方进度续播（`MetaData["seek"]`） |

## 数据存放位置与隐私

全部位于当前用户目录 `%LOCALAPPDATA%\BiliSessionRelay\`：

| 路径 | 内容 |
| --- | --- |
| `credentials.vault` | 当前 Windows 用户 DPAPI 加密的会话存档（Cookie 快照、refresh token、pending 状态等） |
| `chromium\` | 专用 Chrome 配置（独立 Cookie / localStorage），与日常 Chrome 隔离 |
| `backups\` | 首次同步前的配置备份、弹幕配置备份、重新登录 / 退出登录前的加密存档备份（`credentials.vault.before-logout-*.bin`、`Bilibili_Config.before-logout.json`） |
| `cache\danmaku\` | 弹幕 XML 缓存（默认 6 小时） |
| `cache\icons\bili.ico` | B 站 favicon 的本地缓存（列表页页头小图标；离线时回退内置图形） |
| `state\danmaku-playback.json` | 最近一次弹幕字幕请求的时间戳（列表页据此确认「已开始播放」） |
| `state\browse-window.json` | 列表窗口最后一次稳定矩形的兜底记录 |
| `state\vertical-cache.json` | 竖屏判定缓存（bvid → true / false） |
| `logs\on-demand.log` | 状态摘要日志，不含 URL、Cookie 或令牌 |
| `logs\progress.log` | 进度上报日志：每个心跳一行（事件、`played_time`、B 站返回的 `code`），不含 Cookie / 令牌 |
| `state\progress-session.json` | 当前进度上报会话的随机 token 与 bvid / page（新播放覆盖旧的，旧上报进程据此退出） |
| `protocol-handler.json` | 用户级协议入口安装信息及还原依据 |
| `browser-plugin.json` | 列表页扩展安装信息（扩展列表、CastListNavUrl 的原值） |
| `state\browse-prefs.json` | 列表页的设置：`onEnded`（pause / next）、`density`（同屏弹幕密度，0.2–1.0）、`reportProgress`（是否把播放进度同步到 B 站账号，默认 true）与 `autoRelated`（播完列表后是否自动播放关联视频，默认 false） |
| `backups\Bilibili_Config.before-style.json` | 第一次从设置面板修改弹幕样式前的配置备份 |

上游插件要求 `Bilibili_Config.json` 以明文保存 Cookie，这是本地敏感文件；仓库、日志和 README 均不包含真实凭证。请勿分享自己的配置或数据目录。

**会写到 B 站账号的数据**：进度上报就是把你正在看的位置告诉 B 站（与网页版播放器完全相同的接口与字段：`aid` / `cid` / `played_time` / `play_type` 等，带账号 Cookie）。它会让这条视频出现在账号的观看历史里、进度随账号同步。不想这样的话，在设置面板里取消勾选「同步观看进度到 B 站账号」即可（之后不再启动上报进程）。

## 故障排查

| 现象 | 处理 |
| --- | --- |
| 点击按钮后直接打开 PotPlayer，没有几秒检查延迟 | 检查是否已执行 `install-handler`、注册表是否指向本仓库；完全退出并重开 Chrome。 |
| 弹出「需要重新登录」 | 点「是」，在小型二维码窗口用手机哔哩哔哩 App 扫码并确认；小窗无二维码时点「打开浏览器窗口」。 |
| 小窗一直显示「正在获取二维码…」 | 点「打开浏览器窗口」，或运行 `relay.cli login --browser-window`。 |
| 手机扫码后长时间没反应 | 确认已在手机 App 中点击确认登录；过期后点「刷新二维码」。 |
| 弹幕不显示 | 确认执行过 `install-danmaku`，`Bilibili_Config.json` 中 `danmaku.enable=true`、`server=http://127.0.0.1:47291`；完全重启 PotPlayer。查看日志是否有 `"danmaku": "started"`。直接按 `Ctrl+U` 播放时需先手动运行 `relay.cli danmaku-serve`。 |
| 播放一个 B 站视频时又点另一个，卡住 / 「服务器已关闭或地址错误」 | 新版本已修复：每次点击先让旧 PotPlayer 实例正常关闭，再用 `/new` 启动新实例并传入解包后的真实 URL；旧版本留下的错误弹窗下一次点击也会清理。仍异常时看日志是否 `"exit": 0`、`"launched": true`。 |
| PotPlayer 已打开但提示未登录 | 通过浏览器按钮触发时会自动重启 PotPlayer；从列表页播放时配置会热重载。若仍提示，完全退出 PotPlayer 后再试一次。 |
| 长时间没播放，之后提示失效 | 按需模式不做后台保活；如果服务端已让刷新令牌失效，需要重新扫码（`login --relogin`，或直接点播放按提示扫码）。 |
| 提示 `config-not-found` | 未找到 `Bilibili_Config.json`，用 `--config` 指定或确认插件安装位置。 |
| 提示 `player-unavailable` / `browser-unavailable` | 未找到 PotPlayer / Chrome，可分别设置环境变量 `BILI_POTPLAYER_EXE` / `BILI_BROWSER_PATH`。 |
| 提示 `busy` | 另一个播放请求正在处理会话，稍后再点一次。 |
| 提示 `pending` / `unconfirmed` | 上次续期未完成或确认响应丢失；等几秒再点一次让下一次核对；不要同时开多个登录窗口。 |
| 按 F8 出来的是 bilibili.com 网页而不是本地列表页 | 运行过 `install-browser` 后需**重启 PotPlayer**；列表窗口地址存在 `HKCU\...\PotPlayerMini64\Positions\CastListNavUrl`，应为 `http://127.0.0.1:47292/`。 |
| 列表页空白 / 提示「本地服务无响应」 | 端口 47292 的本地服务没起来或被杀掉了。重启 PotPlayer（会自动预热）；或手动运行 `relay.cli browse-serve` 看报错。 |
| 列表页一打开就显示登录二维码 | 专用会话失效、已退出登录，或还没登录：用手机哔哩哔哩 App 扫码并确认，页面会自动刷新进入登录态。不想现在登录可点「稍后再说」。 |
| 二维码一直不出现 / 提示「登录遇到问题」 | 点「刷新二维码」重试；仍不行可关掉面板重按 F8，或运行 `relay.cli login --relogin`。 |
| 点了「退出登录」想恢复 | 退出后页面会回到登录二维码，重新扫码即可。退出前的加密存档备份在 `%LOCALAPPDATA%\BiliSessionRelay\backups\credentials.vault.before-logout-*.bin`（只作留档，不自动恢复）。 |
| 切回首页 / 收藏等页签，内容没变 | 设计如此：每个页签各自缓存列表和滚动位置，不会因为切页签而重新请求；点刷新按钮，或在页面顶部再按一次 Home 才会刷新。 |
| 动态 / 历史页看不到搜索栏 | 设计如此：这些页签没有站内分类搜索，搜索栏会隐藏；首页和搜索结果搜视频，收藏搜当前收藏夹，UP 主主页的「投稿」搜该 UP 主的投稿。 |
| 作者主页的「合集与系列」显示「该作者没有合集或系列」 | 该 UP 主确实没有公开的合集 / 系列，或 B 站接口未返回；「投稿」列表不受影响。 |
| 列表页点了卡片一直停在「等待开始播放…」，最后「未确认」 | PotPlayer 没有在 12 秒内开始播放（或弹幕没启用，拿不到确认信号）。看 PotPlayer 是否真的在播；弹幕未启用时会直接以「未确认」收尾。 |
| 滚到顶部继续向上滚没刷新 | 需要同时满足：继续向上滚 ≥ 140 距离、≥ 2 次滚轮事件、持续 ≥ 80 ms。一次连续滚动（约 2–3 个滚轮刻度）即可触发；滚轮停顿超过 300 ms 会重置手势。提示条显示「正在刷新…」才会刷新。 |
| 改了弹幕字号 / 不透明度 / 显示区域 / 停留时间，当前视频没变 | 这些值写在 `Bilibili_Config.json`，解析插件在下一次播放时重读配置才生效：换一个视频（或重新点一次播放）即可。同屏密度是弹幕服务实时读取的，换视频 / 重播后生效。 |
| 选了「自动播放下一P」但播完没动静 | 自动连播需要启用弹幕（服务端靠「字幕请求时刻 + 时长」估算播放结束）；PotPlayer 里暂停或拖过进度也会让估算失准。确认设置面板里已切换为「自动播放下一P」，并且播放时没有被暂停。 |
| 列表播完了怎么不接着播相关视频 | 这是单独的开关：设置面板（齿轮）→「自动播放关联视频」，**默认关闭**，要自己勾上；而且它只在「播放完后 = 自动播放下一P」时起作用，「暂停」时什么都不播。开启后要求有相关推荐可取（`/api/feed?kind=related`），相关列表为空或请求失败会提示并停下。 |
| 开了「自动播放关联视频」后连播的几个视频怎么都是同一个作者 / 来回跳 | 设计如此：只会在当前视频的相关推荐里挑，且跳过本次连播里已经播过的；手动点一次任意卡片就会重新开始算。 |
| 底部播放中面板挡住了列表 / 想把它收起来 | 点面板顶部条带**正中的胶囊按钮**（手机触控条形状的小横条）折叠成只剩条带；再点胶囊展开。只有胶囊能切换，点条带两侧没反应（条带是拖高度用的：看到 ↕ 光标就说明在拖高区）。它只受你手动控制，滚动列表不会自动收回。 |
| 播放了视频，底部只有一条小横条，面板没展开 | 设计如此：播放不再自动展开面板，展开 / 折叠只按你自己的操作来（点一下条带正中的胶囊展开，这个选择会被记住，之后换视频也保持展开）。 |
| 点卡片没反应（只点封面或标题才播放） | 设计如此：只有封面和标题是播放热区（鼠标移上去会看到手型光标，封面正中浮出播放按钮）；作者名进 UP 主主页，时间 / 空白处不响应。 |
| 面板里的「相关」在哪 | 在播放面板里，与「简介」「评论」同一排页签（原先顶部的「相关」页签已移走）。它列的是**当前正在播放的视频**的相关推荐，点一条就播它。 |
| 点开视频还是从头开始，没有续播 | 先确认 PotPlayer 里装的是 fork 版解析插件（`dncore/BilibiliPotPlayer` 的 `master`，`MediaPlayParse - Bilibili.as` 里有 `MetaData["seek"]`）并已**完全退出重开 PotPlayer**（脚本只在启动时加载）。续播只认 B 站账号自己的进度：没看过（`last_play_time = 0`）、已看完（负值，如 -1000）、或这条进度记在另一个分 P 上（`last_play_cid` ≠ 当前 cid）时都从头播，这与 B 站网页一致。多 P 视频从历史页签点进去会直接落到上次看的那一 P（链接带 `?p=N`）。 |
| 想从头重看某个已经看了一部分的视频 | 目前没有单独的「从头播放」按钮：在 PotPlayer 里拖回开头即可。 |
| 在 PotPlayer 看了很久，B 站历史里的进度没变 / 其他设备没有续播 | 先看设置面板（齿轮）里「同步观看进度到 B 站账号」是否还勾着；再看 `%LOCALAPPDATA%\BiliSessionRelay\logs\progress.log` 有没有 `start` / `beat` 记录（`code: 0` = B 站已接受）。只有经由本工具播放的才会上报（列表页点卡片，或 B 站页面点 PotPlayer 按钮）；手动在 PotPlayer 里打开的链接不经过中继，不会上报。 |
| 进度上报的比实际慢几秒 / 暂停了还显示在涨 | 心跳每 15 秒一条（与网页版一致），期间的位置变化在下一跳才写上去；暂停约 2 秒后判定为暂停、停止上报；拖进度条会当场补报一条。 |
| 点面板里的话题 / 标签 | 与 B 站网页版一致：点一下就会按该关键词搜索（列表切到全站视频搜索结果，搜索框填上关键词）。 |
| 面板里滚动滚轮没反应 / 滚到了背后的列表 | 面板展开时，指针落在面板内的滚轮只滚面板内容；如果面板内容不足一屏或已滚到头，多余的滚轮会被丢弃，不会带动背后的列表。 |
| 单P 视频看不到分P 页签 | 设计如此：只有一个分 P 的视频不显示分P页签；多 P 视频的页签默认收缩为一行「当前 P」，点它展开全部分 P。 |
| 面板里点「评论」显示加载失败 | 评论走 B 站 `reply/main` 接口，可能被风控或接口改版；面板会显示「评论加载失败：…」并提供「重试」。简介 / 分P 不受影响。 |
| 设置里的「窗口自动缩放」是灰的 | 该功能依赖 relay 的窗口看护：只有通过 PotPlayer（F8）打开的列表页才有；手动 `relay.cli browse-serve` 启动的服务不提供。 |
| 开了自动缩放，主窗口放大后列表窗口反而被往上推 | 主窗口放大后列表按比例会超出显示器工作区，被夹回工作区（贴住工作区底边 / 右边）。把主窗口缩回原尺寸，列表会回到原来的位置。 |
| 列表页底部空白 / 内容很少 | 已修：内容不足一屏会自动补页，直到填满或到底；连续 6 页没有可见内容会停下并提示「当前筛选条件下没有更多内容」。 |
| 开启「隐藏竖屏」后第一次加载慢 | 需要逐条向 B 站查画幅（6 路并发，首屏约 1 秒），结果会缓存到 `state\vertical-cache.json`，之后走缓存。 |
| 列表窗口大小 / 位置没记住 | PotPlayer 正常退出才会写回窗口矩形；被强杀时由本地服务的兜底记录（`state\browse-window.json`）在下一次启动时还原。 |
| 探测脚本用法（启动慢 / 只有画面没声音） | 见下节。 |

### 启动慢 / 只有画面没声音 / 只有声音没画面

这类现象通常来自 B 站分发的 CDN 节点与 PotPlayer 的取流（见上文 fork 修复），而不是会话续期。仓库带一个无打扰的探测脚本：在独立的不可见桌面启动临时 PotPlayer 实例（不触碰正在用的窗口和焦点），按秒记录音频会话、进程 IO 与新建连接，结束后自动关闭。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\potplayer_probe.ps1 -Url "https://www.bilibili.com/video/BV..."
```

常用参数：`-Seconds 40`（观察时长）、`-Silence volume`（探测期间把默认输出音量临时归零，结束后恢复；默认 `mute` 为静音端点）、`-Silence none`、`-Json out.json`（保存逐秒样本）。不带 `-Url` 时会提示必填。

## 边界与限制

- **按需续期**：只有点击播放时才检查和续期（列表页同一会话 60 秒内的连续点击复用上一次核对结果，不重复启动无头 Chrome）；长期完全不播放时，服务端可能让刷新令牌本身失效，下一次需要重新扫码。不承诺永不失效，也没有后台保活。
- **PotPlayer 实例与配置**：通过浏览器按钮触发时，工具会关闭已有 PotPlayer 实例并用 `/new` 重新启动，确保新的 Cookie、弹幕配置和 URL 都被重新读取。手动打开 PotPlayer 或用 `Ctrl+U` 播放时，修改配置后仍需自行重启（fork 的解析插件会热重载 Cookie 文件，但弹幕等设置仍需重启）。
- **弹幕范围**：仅支持 B 站点播视频的 XML 弹幕；直播弹幕未实现。模式 7/8/9 的高级 / 脚本弹幕会跳过；轨道满时为避免重叠会跳过部分弹幕。官方 CC 字幕接口仅代理白名单内 B 站 HTTPS 域名。
- **列表页依赖 PotPlayer 未公开的内部行为**（「直播/VOD 列表」窗口、`CastListNavUrl`、`potPlayer.video-click`、`HostExecuteProgram`），PotPlayer 升级可能失效。列表页服务的生命周期跟随 PotPlayer；若服务在 PotPlayer 运行期间被杀掉，重新按 F8 时页面会连不上，重启 PotPlayer 即可恢复。
- **播放中面板与自动连播依赖 B 站网页接口**：`view/detail`（简介 / 话题 / 标签 / 分P）、`reply/main`（最热 / 最新评论）、`reply/reply`（楼中楼）、`archive/related`（面板「相关」页签）。接口改版或风控时面板会显示「加载失败」而不是伪造内容。评论里的表情以 B 站原始文本（如 `[星星眼]`）显示，不渲染表情图片。话题 / 标签的点击走本地页的全站视频搜索（与 B 站网页版点标签跳到搜索一致；B 站的独立话题页本工具没有实现）。
- **「播放完后自动播放下一P」是时间估算**：以「弹幕请求时刻 + 该 P 时长 + 1.5 秒」判断结束，暂停、拖动进度、切换音轨等都会让估算偏离真实播放位置；未启用弹幕时拿不到字幕请求信号，自动连播不会触发；估算到期且设置为「暂停」时不做任何操作。
- **弹幕样式中的字号 / 不透明度 / 显示区域 / 停留时间写入 `Bilibili_Config.json`**：解析插件在下一次解析视频时重读配置后生效，正在播放的这一条不会中途改变；「同屏密度」由本地弹幕服务按请求读取 `state\browse-prefs.json`，改动后下一次向弹幕服务取字幕（换视频 / 重新播放）即生效。
- **窗口自动缩放是 relay 侧的实现**：PotPlayer 自身只跟随主窗口的移动，不跟随缩放（实测原生 `BroadcastAttachToMain2` 无效），所以「自动缩放」由本地服务里的窗口看护按比例 `SetWindowPos` 实现，只在本地服务运行（PotPlayer 打开列表页）时生效；它按显示器工作区夹取结果，不改变 PotPlayer 自己保存的窗口位置设置。
- **列表页的登录态**：完全由 relay 的专用会话提供（页面只调用本地服务的 `/api/*`，不读取 WebView2 里的 B 站 Cookie）。页内二维码由本地服务的后台线程启动专用无头 Chrome 打开 B 站官方登录页获得（只在登录期间存在）。「退出登录」只清除本机保存的会话（存档、PotPlayer 的 cookie 字段、专用 Chrome 配置），不会去 B 站注销其它设备上的登录。
- **作者主页与合集系列依赖 B 站网页接口**：投稿列表使用 WBI 签名（`nav` 返回的 `wbi_img` 每日轮换，本地按小时缓存），合集 / 系列使用 `polymer/web-space` 接口；接口改版时这些视图会显示「加载失败」而不是伪造内容。
- **卡片标签与计数**：首页的「已关注 / x万点赞」直接取自推荐接口的 `is_followed` / `rcmd_reason` 字段，其它列表没有等价字段时不显示；播放量 / 弹幕数 / 发布时间取各自接口字段，缺失时留空。
- **接口变化**：B 站登录页、换票页、弹幕接口或列表接口改版可能导致功能失效；项目返回明确状态而不会伪造成功。升级代码后若协议入口位置改变，可重新运行 `install-handler`。
- **责任边界**：上游插件负责 B 站解析、清晰度与播放；SVP4 Pro 负责插帧；本项目负责按需会话维护、协议入口、配置同步、本地弹幕 / 字幕转换和本地列表页。

## 卸载与回滚

```powershell
# 恢复弹幕设置（保留当前 Cookie）
.\.venv\Scripts\python.exe -m relay.cli uninstall-danmaku

# 恢复用户级 potplayer 协议设置，回落到原版入口
.\.venv\Scripts\python.exe -m relay.cli uninstall-handler

# 卸载 PotPlayer 内置 B 站列表页（恢复扩展列表与列表窗口地址）
.\.venv\Scripts\python.exe -m relay.cli uninstall-browser
```

彻底清理可手动删除 `%LOCALAPPDATA%\BiliSessionRelay`（含会话存档、专用 Chrome 配置、缓存、状态、备份和日志）；不会删除上游 PotPlayer 插件。

## 仓库结构

```text
relay/                 中继核心（Python 3.9+）
  cli.py               命令行入口（login / status / maintain / export / open-url / install-* / *-serve）
  open_flow.py         播放前编排：续期 → 弹幕 → 启动 PotPlayer
  state.py             会话状态机（pending 意图 / 换票确认 / 身份核对）
  browser_api.py       专用 Chromium 传输（cookie/info、换票页、快照）
  protocol.py          Cookie / 指纹 / 是否需要轮换等纯函数
  vault.py / dpapi.py  DPAPI 加密的本地存档
  qr_login.py          无头 Chrome + Tk 小窗扫码登录
  handler.py           用户级 potplayer:// 协议安装 / 还原
  potplayer.py         读写 Bilibili_Config.json、启动 PotPlayer
  winplayer.py         精确关闭旧 PotPlayer 实例
  danmaku.py           弹幕 XML → ASS、字幕 JSON → SRT 的转换与排版
  danmaku_server.py    47291 临时弹幕 / 字幕服务
  browse_server.py     47292 本地列表页服务（/api/feed、/api/session、/api/play、/api/play-status、/api/login、/api/login/qr、/api/logout、/icons/*）
  browse_page.html     列表页本体（单文件，无外部依赖：图标工具栏、账号卡片、页内扫码、作者主页、筛选面板）
  browse_icons.py      内置单色 SVG 图标 + B 站 favicon 缓存
  browse_window.py     列表窗口几何记忆（非正常退出兜底）
  progress.py          播放进度上报：读 PotPlayer 位置（WM_USER 0x5004）→ 发 B 站网页版心跳；一次性进程的启动与状态机
  potplayer_browser.py install-browser / uninstall-browser
  target.py / locking.py / desktop.py / launcher.py
potplayer/             PotPlayer 扩展（AngelScript + JS 桥接）、安装说明与 Node 单测
tools/                 独立入口脚本（协议入口 / 弹幕服务 / 列表页服务 / 进度上报 / 探测脚本）
tests/                 离线单测（Python unittest）
docs/CLEAN-ROOM.md     净室说明
```

## 工作原理

### 路径 A：浏览器悬浮按钮（`potplayer://`）

1. 原版油猴脚本只发出 `potplayer://当前页面地址`，URL 中没有 Cookie。
2. 本项目通过当前用户级 `HKCU\Software\Classes\potplayer` 接管这个协议（不改 HKLM、不需要管理员）。
3. 每次点击：
   - 短时启动专用无头 Chrome，查询 B 站 `cookie/info`；
   - `refresh=false`：读取并同步当前 Cookie；
   - `refresh=true`：先保存 pending 意图，再打开 B 站官方换票页面，只核对并提交已确认的新会话；
   - 会话失效：弹小型二维码窗口，扫码并确认后自动继续；
   - 把确认后的 Cookie 写入 `Bilibili_Config.json`（只改 `cookie` 字段）；
   - 如启用了本地弹幕：启动 `127.0.0.1:47291` 的临时弹幕 / 字幕服务（空闲 120 秒或最长 30 分钟后自动退出）；
   - 如果已有 PotPlayer 实例，先请求关闭旧实例（超时后才强制结束），再用 `/new` 启动全新实例；
   - 把去掉 `potplayer://` 包装的真实 `https://...` 地址交给 `PotPlayerMini64.exe`。
4. 非 B 站 `http(s)` 地址直接转发给 PotPlayer。

### 路径 B：PotPlayer 内置列表页（F8）

完整说明见 [potplayer/README.md](potplayer/README.md)。要点：

- `install-browser` 把 `potplayer/` 下的扩展复制到 PotPlayer 的 `Extension\Media\PlayParse`，写一份本机专用的 `Bilibili Browser.json`（本地页地址 + 启动命令），在 HKCU 启用扩展，并把 `Positions\CastListNavUrl` 指向本地页。
- PotPlayer 启动时扩展在后台预热 47292 服务（`--watch-process PotPlayerMini64.exe`：PotPlayer 在就存活，退出约 5 秒后自动退出）；按 F8 打开的「直播/VOD 列表」窗口加载本地页。
- 在页面上点卡片的封面或标题 → `POST /api/play` → 与路径 A 相同的续期 + 写配置 + 启动弹幕 → 成功后才让 PotPlayer 播放 → 页面轮询 `/api/play-status`，等到 PotPlayer 真的开始播放（解析插件向本地弹幕服务请求字幕的那一刻）才显示「PotPlayer 已开始播放」。
- **点击后的提示语与开销**：点卡片后先显示「正在确认会话…」。如果 60 秒内已经成功核对过、且会话记录没有变化（`generation` 相同、`verified`、无 `pending`），服务直接复用上次结果（响应带 `cached: true`，几乎瞬间完成，不再启动无头 Chrome）；否则重新走一遍 `maintain()`（本机实测一次约 2–6 秒：起一个专用无头 Chrome → `cookie/info` → 回首页取 cookie / `ac_time_value`）。返回后若 Cookie 真的变化（`sync: "updated"`，例如续期换了票或其它非易变 Cookie 变了）提示「会话已续期并同步 Cookie，已交给 PotPlayer」，否则只提示「已交给 PotPlayer，等待开始播放…」。登录 / 退出 / 核对失败 / 记录变化都会让这个 60 秒窗口立即失效；服务重启后第一次点击总是完整核对。
- **为什么以前每次都显示「同步 Cookie」**：B 站每次页面加载都会换一个 `b_lsid`（无鉴权含义的访问 id）。会话核对快照里它每次都不同，旧逻辑比较整串 Cookie 时永远不相等 → 每次都判定 `updated` 并重写 `Bilibili_Config.json`。现在比较 Cookie 时忽略 `b_lsid`（`potplayer.cookie_equivalent`），常规核对返回 `unchanged`、不写文件；`SESSDATA` / `bili_jct` / `DedeUserID` 或其它 Cookie 真变了仍算 `updated`。
- **页头**：纯图标页签（首页 / 动态 / 收藏 / 历史）+ 右侧的刷新、设置（齿轮）、账号头像。头像与页签按钮同尺寸（登录后显示 B 站头像，未登录时是占位人像图标）。原先在页头的「相关」页签已移入播放面板（与 简介 / 评论 同级）。
- **账号卡片与退出登录**：点头像弹出卡片，显示昵称、UID、等级、会员标签（如「年度大会员」）和硬币数，以及「退出登录」按钮。点「退出登录」后按钮变成确认文案 +「取消 / 确定退出」两步；确认后调用 `POST /api/logout`：备份加密存档 → 删除本机会话记录 → 清空 `Bilibili_Config.json` 的 `cookie` 字段 → 删除专用 Chrome 配置目录，然后页面刷新回到未登录状态。
- **未登录直接显示二维码**：打开列表页时若 `/api/session` 为 `login-required`（会话过期、刚退出登录、或还没登录），整页覆盖显示 B 站官方登录二维码（`POST /api/login/qr` 启动，页面每 0.6 秒 `GET /api/login/qr` 轮询状态：等待扫码 / 已扫码待确认 / 已失效自动换码 / 保存会话中）。扫码确认后服务端在同一线程里完成与 `login` 命令相同的保存与配置同步，页面 `location.reload()` 自动进入登录态。「稍后再说」可暂时收起浮层（头像按钮随时可重新打开）；点视频时若会话失效也会直接弹出该浮层。
- **卡片的播放元数据**：
  - 作者名前面的标签：首页推荐里 `is_followed=1` → 「已关注」，否则取 `rcmd_reason.content`（如「4万点赞」）。其它列表没有这类字段时不显示标签。
  - 封面左下角：播放量与弹幕数（小图标 + 数字），与右下角时长同款半透明底；≥ 1 万显示 `1.2万`，≥ 1 亿显示 `1.2亿`。
  - 作者名后的时间：发布时间（历史列表显示最近观看时间），24 小时内为「x分钟前 / x小时前 / 昨天」，同年为 `MM-DD`，跨年为 `YYYY-MM-DD`。
- **卡片点击与悬停**：卡片本身不是按钮（`.card { cursor: default }`），**只有封面 `.thumb` 和标题 `.title` 能触发播放**（这两处 `cursor: pointer`，点击调 `playItem(item)`）。鼠标进入封面或标题时给卡片加 `hot` 类，封面正中浮出圆形播放按钮 `.playbtn`（半透明黑底 + 白色播放图标，`pointer-events: none`，透明度 / 缩放 0.12 s 过渡：静止时 `opacity: 0` 且缩到 0.82，`hot` 时 1 / 1）；鼠标移到作者名、时间、或卡片内边距 / 空白处时 `hot` 被移除、按钮隐去。卡片处于 `pending` / `handed`（转圈遮罩层）时播放按钮强制隐藏；`body.busy` 时封面 / 标题的光标也回退为默认。作者名 `a.author` 仍是独立链接（`stopPropagation` + `openAuthor`）：悬停它不显示播放按钮，点击它进入 UP 主主页而不是播放。
- **UP 主主页**：点卡片里的作者名进入。顶部出现返回按钮 + 作者名 + 「投稿 / 合集与系列」两个子页签；「投稿」列出该 UP 主的投稿（`/x/space/wbi/arc/search`，带 WBI 签名），可在搜索栏搜索该 UP 主的投稿；「合集与系列」列出该 UP 主的合集与系列（`/x/polymer/web-space/seasons_series_list`），点合集 / 系列 chip 切换查看对应归档列表（`seasons_archives_list` / `/x/series/archives`），没有合集与系列时给出提示。点返回回到进入作者页之前的列表。
- **搜索栏按当前页签决定语义**：首页 / 搜索结果 → 全站视频搜索（`search/type`）；收藏 → 搜索当前收藏夹（`fav/resource/list` 的 `keyword`）；UP 主主页的「投稿」→ 搜索该 UP 主的投稿；动态 / 历史 / 合集与系列归档 → 没有对应的站内分类搜索，搜索栏整行隐藏。
- **切 tab 不自动刷新**：每个页签（以及每个收藏夹、每次搜索、每个作者页、每个合集）各自缓存已加载的列表和滚动位置。切走再切回来只重绘缓存，不发请求；只有首次进入某个视图才加载。要刷新时点刷新按钮，或滚到顶部再按 Home。列表内容不足一屏时仍会自动补页（与是否切换页签无关）。
- **收藏夹分类行**：只在该页签显示；切到其它页签（或进入作者页 / 搜索）立即隐藏。
- **滚轮平滑滚动（全项目所有可滚区域）**：`wheel` 事件由页面接管，**每个可滚动容器都走同一套指数缓动**（时间常数 70 ms，`boxScrollBy()` / `boxState()` / `boxSmoothStep()`）：视频列表（window，走 `smooth` 目标）、播放中面板的 `#npPane`（简介 / 分P / 评论 / 相关）、设置弹层 `#panel`、登录浮层 `#login`。`scrollableAncestor()` 从指针下的元素往上找第一个真的能滚的 `overflow-y: auto|scroll|overlay` 容器；能滚就 `preventDefault` 并 `boxScrollBy`，滚到边缘后弹层里多余的滚轮自然链到背后的列表；登录浮层（整屏遮罩）无论内容能不能滚都吞掉滚轮，不会漏到列表。`Ctrl+滚轮` 不拦截；滚动条拖动、键盘翻页照旧；`prefers-reduced-motion` 时直接落位。Home 键在非顶部时平滑回顶。
- **字号自适应**：根字号 `clamp(12.5px, 10px + 0.42vw, 18px)`，全部尺寸使用 `rem`；窗口越宽字号越大，同时随 Windows 显示缩放（CSS 像素本身已含系统缩放）变化。
- **滚动条不挤占宽度**：`scrollbar-gutter: stable` 始终预留滚动条槽位并配深色细滚动条，刷新 / 切页签时页面宽度不再抖动。
- **下拉刷新（顶部再向上滚）**：列表贴顶（`scrollY <= 0`）后继续向上滚轮，会像移动端下拉刷新那样把一个刷新提示条从顶边「拉」出来：位移按 `96px × (1 − e^(−raw/240))` 的阻力曲线增长（越拉越沉，橡皮筋感），下方列表同步轻微下移。要触发刷新需要同时满足：**累计滚轮距离 ≥ 140**、**手势内至少 2 次滚轮事件**、**手势持续 ≥ 80 ms**（一次连续滚轮即可：约两次滚轮刻度 / 3 次 60 ms 间隔的刻度就在 ~0.2 秒内触发；单独一次超大滚动（单事件）和同帧连发的爆发仍不会触发，防止甩一下误触）。触发后提示条停在顶部显示「正在刷新…」并转圈，页面重载第一屏（骨架屏），完成后以带回弹的弹簧曲线（`cubic-bezier(.34,1.45,.64,1)`）收回并提示「已刷新」。未达阈值时滚轮停顿 **300 ms** 即视为松手，自动弹回。列表已经向下滚动时行为不变，`Ctrl+滚轮` 不参与。
- **点当前高亮页签**：列表不在顶部时，点当前页签 = 平滑回到顶部（不刷新）；已在顶部时，再点当前页签 = 刷新当前页签（与刷新按钮、顶部按 Home 等效）。其它页签仍走缓存切换。
- **第一屏骨架屏**：进入尚未加载过的页签，或点刷新 / 下拉刷新 / 按 Home 刷新时，列表先显示若干张带微光扫过动画（shimmer）的占位卡片，数据返回后整批替换；翻页追加、筛选重绘不经骨架屏。张数不是固定值：先插入一张探针卡片量出它在当前字号 / 列数下的真实高度，再按「可见列表区高度（窗口高度 − 列表顶部）」算出需要多少行，单列取 `行数`、双列取 `行数 × 2` —— 所以高而窄、矮而宽、单列、双列都能刚好铺满；窗口尺寸变化或切换列数时若骨架还在会按新尺寸重算。系统开启「减少动画」时不播放微光。
- **窗口自动缩放（设置面板里的开关）**：PotPlayer 原生只会让列表窗口跟着主窗口**平移**，主窗口变大变小时列表窗口不会跟着变（本机 PotPlayer 26.10.21 实测；注册表里的 `BroadcastAttachToMain2` 置 1 也没有变化）。因此这一步由 relay 的窗口看护（`browse_window.py` 的 `GeometryKeeper`）完成：记下列表窗口相对主窗口的比例（位置偏移与宽高各占主窗口的几分之几），主窗口移动或缩放后按比例重算列表窗口矩形并 `SetWindowPos`（先等一拍让 PotPlayer 自己的跟随先发生，再修正尺寸，避免重复位移）；结果会夹到主窗口所在显示器的工作区内（例如主窗口最大化时列表不会被推出屏幕外）。用鼠标手动拖动 / 缩放列表窗口后会以新位置重新取比例；把主窗口缩回原尺寸，列表也回到原来的位置。开关状态存在 `state\browse-window.json` 的 `auto_scale` 字段（与窗口几何同一个文件），页面通过 `GET/POST /api/window` 读写；只有在 PotPlayer 通过 F8 打开列表页（服务带 `--watch-process`）时该开关可用，手动 `browse-serve` 时开关置灰并提示。
- **动态图标**：`/icons/dynamic.svg` 是**描边式四叶风车**（按参考图 1:1 描摹）。一条 `<path>` 里四个子路径，每个都是「从中心 (12,12) 出发到叶尖的直径 + 半径 4.99 的半圆弧回到中心」，依次朝上 / 右 / 下 / 左（顺时针回弯：上叶鼓向右、右叶鼓向下、下叶鼓向左、左叶鼓向上）；`fill="none" stroke="#000" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"`，24×24 视框里叶尖在 2.02 / 21.98，对应参考图的比例（512 画布、描边 32 px、弧半径 106.25 px、外沿 27 px 边距）。它是纯描边、靠 alpha 走 CSS mask 着色，页签里随选中态变成灰 / 白。页面引用图标时统一带 `?r=<版本>` 查询串（`ICON_REV` 常量，换图标时递增），服务端忽略查询串照常返回 SVG，并且 `/icons/<name>.svg` 的响应头是 `Cache-Control: no-store`（图标随代码变、不是随 URL 变：只要本地服务是新的，就永远取到新的；`?r=` 只是双保险）。下拉刷新提示条里的图标在 `initChrome()` 里用 `setIcon(pullIcon, "refresh")` 绑定为刷新图标。
- **播放中面板（底部抽屉，单例）**：页面上只有一个 `#np` 元素（写在 HTML 标记里，JS 的 `np` 对象只重绘它，不会再创建第二个）。
  - **开合（只听用户的）**：面板初始是收起的（底部只有一条把手）；**点卡片播放视频不再自动展开面板** —— 点把手正中的胶囊按钮是展开（`peek`）、再点是折叠（`collapsed`），这个选择会写进 `localStorage.biliBrowseNpExpanded`（`"1"` / `"0"`）。之后无论播放、换视频还是自动连播，面板都保持你上次的选择：展开着就一直展开着，折叠着就一直折叠着（`npOpen()` 只在面板还从未出现过时，按记下的偏好决定用 `peek` 还是 `collapsed`，已经显示的面板不动它的状态）。刷新页面 / 重开 PotPlayer 后若 `/api/play-status` 仍报告有视频在播，会按记下的状态恢复面板；第一次使用（没有任何记录）时是折叠态，点一下胶囊按钮就展开并被记住。展开高度默认是窗口高度的 1/3（CSS `height: 33.333vh`；`npInit()` 按 `localStorage.biliBrowseNpHeight` 里的比例用内联 `style.height = "<n>vh"` 覆盖，窗口变大变小都按比例跟随）；弹簧曲线 `.34s cubic-bezier(.22,1.25,.36,1)`。滚动视频列表不会折叠它。
  - **顶部条带与胶囊（两种操作、两套光标）**：面板顶部是一条 1.6rem 高的条带 `#npHandle`（展开时 `cursor: ns-resize`，整条都能按住上下拖动调高；折叠时它是唯一露出的部分，光标为 `default`）；条带正中嵌着一个真正的 `<button>` 胶囊 `#npGrip`（`cursor: pointer`，中间是 3.6rem × 0.3rem 的圆角横条 `.np-grip-bar`，手机底部触控条形状；悬停时胶囊底色变亮、横条变浅，聚焦有描边，`aria-expanded` 跟随展开状态）。**展开 / 折叠的热区只有这个胶囊**：点条带的其它任何位置都不会切换。
  - **高度调整（拖动条带）**：按住条带上任意位置上下拖（从胶囊上拖也一样）即可实时改变面板高度 —— 上拖变高、下拖变矮，按「拖动像素 ÷ 窗口高度」换算成比例，限 18%–85%，默认 33.3%。拖动用 `pointerdown`（条带）+ window 级 `pointermove / pointerup / pointercancel`（不用 `setPointerCapture`，这样普通点击仍然落在胶囊按钮上）。拖动阈值 3px：没超过就当点击，只有落在胶囊上才会折叠 / 展开；超过就进入缩放态（`#np.resizing`、`body.np-resizing`，取消选中与过渡，全局 `ns-resize` 光标），松开时把比例写入 `localStorage.biliBrowseNpHeight`（如 `0.5048`）并提示「面板高度 50%（默认 33%）」。拖动结束后紧跟的那次 `click` 会被 window 捕获阶段的守卫吞掉（50 ms 后自动解除），不会误触折叠，也不会误点到松手位置下面的相关视频行 / 页签。折叠状态下拖动不生效（要展开后才能调）。胶囊获得焦点时 `ArrowUp` / `ArrowDown` 也能以窗口高度的 5% 为一档调整并保存。
  - **滚动（所有可滚区域都平滑，面板内只滚面板）**：面板展开时，指针在面板内（标题、页签、内容区、把手）滚动滚轮，由页面接管后**只滚动 `#npPane`**（简介 / 分P / 评论 / 相关四个页签共用同一个 `#npPane`），不会滚动背后的视频列表、也不会触发下拉刷新；`.np-pane` 另有 `overscroll-behavior: contain`。滚动是缓动的：`boxScrollBy()` 把「当前目标 + delta」记进该容器的状态（`boxState()`，按元素存在 `WeakMap` 里；多次滚轮在目标上累加），`requestAnimationFrame` 里用与列表相同的指数缓动（时间常数 70 ms：`cur + diff × (1 − e^(−dt/70))`）逼近目标，差值 < 1px 直接落位、落位瞬间吸附防止整数卡顿；到头 / 到底夹在 `[0, scrollHeight − clientHeight]`。切换页签重绘、折叠面板、在内容区按下鼠标（拖滚动条 / 选文字）、或 `prefers-reduced-motion` 时立即停止缓动（改为直接落位）。折叠状态下把手不拦截滚轮（照常滚列表）。
  - **头部**：标题（最多两行）+ 元数据行（UP 主 · 播放 · 弹幕 · 评论 · 分区 · 发布时间）。
  - **简介 tab**：视频简介（保留换行）、**话题**（从视频 `dynamic` 字段里的 `#话题#` 解析）、**标签**（`view/detail` 的 `Tags`）。话题和标签都是可点的按钮（`button.np-chip`，带 `data-topic` / `data-tag`）：**点击即按该关键词搜索**，与 B 站网页版点话题 / 标签的语义一致 —— `npSearchFor(keyword)` 调 `switchTo(getView("search", { q: keyword }))`，列表切到全站视频搜索（`/api/feed?kind=search&q=…`）、搜索框填上关键词、顶部页签不再有高亮项，同时 toast「搜索：<关键词>」；面板本身的状态（展开 / 折叠、所在页签）不受影响，视频也继续在播。
  - **分P tab（可收缩列表）**：**没有分 P 的单个视频不显示分P页签**（`pages.length <= 1` 时页签 `hidden`；若正停在分P页签时切到单P视频，会自动回到「简介」）。有多 P 时，页签文字为「分P N」；列表默认**收缩**，只显示一行当前播放的 P（`P序号 ▶ 分段标题 时长`，带展开箭头），点这一行展开全部分 P 列表（`np.pagesOpen`，当前 P 高亮，其它行可点），再点一次或选中某一 P 后自动收缩。点某个 P 即以 `…/video/BV…?p=N` 重新走一遍续期 → 播放流程，面板随之切到该 P 并保持收缩态显示新的当前 P。
  - **评论 tab**：右上角「最热 / 最新」切换（官方 `reply/main` 接口 `mode=3 / 2`）；每条评论显示头像、昵称、IP 属地、正文、时间、点赞；有回复的评论先在灰底小框里显示预览回复，点「共 N 条回复，点击查看」拉取全部楼中楼（`reply/reply`，每页 10 条，可继续「加载更多回复」）；底部「加载更多评论」用游标翻页，到底显示总数。
  - **相关 tab**（与 简介 / 评论 同级，`#npTabRelated`）：列出**当前正在播放的视频**的相关推荐 —— `GET /api/feed?kind=related&bvid=<正在播的 bvid>`（服务端走 `archive/related`，实测 40 条）。每行是小卡片：封面缩略图 + 右下角时长、标题（最多两行）、`UP主 · x万播放 · x弹幕`；加载完成后页签文字变为「相关 N」。点任意一行直接播放该视频（`playItem({bvid, url: …/video/<bvid>})`），随后面板切到新视频的「简介」页签、相关列表按新 bvid 重新拉取（`np.related` 在换视频时清空）。加载中 / 失败（带「重试」）/ 没有相关视频都有对应提示；这个页签不显示评论的「最热 / 最新」切换。
  - **单例约束**：所有切换（换视频、点分P、自动连播）都调用同一个 `npOpen(bvid, page)` 重绘 `#np`，自动化测试断言无论播放多少次 `document.querySelectorAll('#np').length === 1`、标记里也只有一份 `id="np"`。
- **视频设置：播放完后**（设置面板）：`暂停`（默认，什么都不做，播放器停在结尾）或 `自动播放下一P`。选后者时，页面在播放确认后启动一个 3.5 秒的轻量轮询（`/api/play-status`）；当服务端报告 `ended` 时：先看当前视频有没有下一 P（`page < page_count`），有就播 `?p=page+1`；否则在**当前列表**里找正在播放的那一项，播它的下一个；都没有就提示「已是最后一个，播放结束」。`ended` 是估算值：服务端用「最近一次弹幕 / 字幕请求时间（`danmaku-playback.json` 的 `at`）+ 该 P 的时长 + 1.5 秒余量」判断，因此**需要启用弹幕**（没有弹幕就没有字幕请求信号），在 PotPlayer 里暂停或拖动进度会让估算失准。该设置存在 `state\browse-prefs.json` 的 `onEnded`。
- **自动播放关联视频**（设置面板里的开关，**默认关闭**，`state\browse-prefs.json` 的 `autoRelated`，接口 `POST /api/settings` 的 `{"video":{"autoRelated":true}}`）：只在「播放完后 = 自动播放下一P」时生效 —— 当没有下一 P、当前列表里也没有下一个视频时，若开关是开的，就用 `/api/feed?kind=related&bvid=<刚播完的 bvid>`（与面板「相关」页签同一份数据）取相关推荐，挑第一条**不是当前视频、且本次连播里还没播过**的接着播（toast「自动播放相关视频：<标题>」），面板随之切到该视频；循环防抖：本次连播播过的 bvid 记在 `watch.chain` 里，全部播过则退而取第一条可用的，没有可播的就提示「没有可播的相关视频，播放结束」。手动点任意卡片会把连播链清零。相关列表为空时提示「没有可播的相关视频，播放结束」；`/api/feed` 失败提示「相关视频加载失败，播放结束」。「播放完后 = 暂停」时这个开关不起作用（照旧什么都不播）。关着时列表末尾照旧提示「已是最后一个，播放结束」。
- **弹幕设置**（设置面板）：「启用弹幕」开关 + 五条滑杆：字号 12–60 px、不透明度 0–100%、显示区域（占屏幕高度）25–100%、停留时间 3–20 秒、同屏密度 20–100%。前四项加启用开关写进 PotPlayer 的 `Bilibili_Config.json` 的 `danmaku` 块（`enable` / `fontSize` / `opacity` / `displayArea` / `stayTime`，只改这些字段，注释与 cookie 原样保留；首次改动前备份为 `backups\Bilibili_Config.before-style.json`），解析插件在下一次播放前重读配置时生效（无需重启 PotPlayer）；解析插件把它们作为查询参数传给本地弹幕服务，由 `relay/danmaku.py` 的 `normalize_style` 校验后生成 ASS。「同屏密度」不在插件配置里，存在 `state\browse-prefs.json` 的 `density`，弹幕服务每次请求时读取并按比例缩放可用行数（`lane_count = (显示区域可用高度 ÷ 行高) × density`），越小同屏弹幕越少，实时生效。
- **封面渐变**：封面底部 50% 高度加一层 `linear-gradient(to top, rgba(0,0,0,.82), rgba(0,0,0,.46) 42%, transparent)` 的遮罩（`.thumb::after`，`z-index: 1`），播放量 / 弹幕数（`.cstats`）与时长（`.dur`）去掉原来的半透明黑底，只保留白色文字 + 软阴影，`z-index: 2` 浮在渐变之上；「播放中」角标、进度条、pending 遮罩依次在更上层。

- **设置面板排版（放大字号、加宽、不折行、说明精简）**：面板宽度 `min(27rem, calc(100% - 1rem))` —— 在 431px 宽的 PotPlayer 列表窗口里是 338px（原 244px），窗口更窄时最多占满可用宽度减 1rem，不会越界。文字整体放大：面板基础 `1.08rem`（13.5px，原 11.5px），组标题 `.plabel` 用 `1rem` 半粗（`#a6abb2`），复选项 `1.08rem`，滑杆行 `.prange` `1.02rem`，说明文字 `.phint` 用 `.9rem` 并把颜色从 `#6f7378` 提亮到 `#949aa2`。**选项文字不折行**：组标题、复选项、滑杆标签 / 数值都带 `white-space: nowrap`，长标签同步缩短（「窗口自动缩放（跟随主窗口）」「时长范围（分钟，留空不限）」「视频 · 播放完后」），加宽后全部单行显示。**说明文字精简**（括号内为原字数）：竖屏「按画幅（高 > 宽）判定；首次开启需逐条查询，稍慢。」26 字（原 37）、自动缩放「主窗口移动或缩放时，列表窗口按比例跟随，不超出屏幕。」26 字（原 49；无窗口看护时「仅通过 PotPlayer（F8）打开列表页时可用。」）、播放完后「播完接下一P，末P接列表下一个；进度按弹幕请求估算（需启用弹幕，暂停 / 拖动会失准）。」44 字（原 84）、弹幕「前四项写入 Bilibili_Config.json，下次播放生效；同屏密度实时生效（越小越少）。」49 字（原 104）。组间距略收紧（后来又加了两个开关，间距再收紧为 `#panel` gap `.42rem`、`padding` `.7rem .95rem`、`.pgroup` gap `.1rem`），`max-height` 放宽到 `calc(100vh - 6.2rem)`：在 431×641 的 PotPlayer 列表窗口里整块面板（551px，含「同步观看进度到 B 站账号」与「自动播放关联视频」两个开关）仍然不需要滚动；窗口更矮时照旧在面板内平滑滚动。
- **其它**：设置面板现含 **单列 / 双列**、**时长范围过滤**、**隐藏竖屏**、**窗口自动缩放**、**播放完后**（含「自动播放关联视频」）、**弹幕** 六组，另有「同步观看进度到 B 站账号」开关；面板本身限高可滚动（窗口较矮或底部抽屉展开时也不会被遮住：页头层级高于抽屉，抽屉高于列表）。窗口位置 / 大小记忆保持不变；点卡片播放的 pending 反馈与播放确认流程不变。
- **服务端新增接口**：`GET /api/video?bvid=`（标题 / 简介 / 话题 / 标签 / 分P / 统计）、`GET /api/resume?bvid=&page=`（B 站官方续播位置，秒，0 = 从头）、`GET /api/comments?bvid=&sort=hot|new&cursor=`（游标翻页）、`GET /api/replies?bvid=&root=&cursor=`（楼中楼，页码翻页）、`GET|POST /api/settings`（视频与弹幕设置，POST 支持部分更新：`{"video":{"onEnded":"next"}}`、`{"danmaku":{"fontSize":36,"density":0.5}}`）。`/api/play-status` 在原有字段外增加 `bvid` / `page` / `page_count` / `duration` / `started_at` / `ended`，并且 `playing` 不再有 120 秒上限（只要本次播放已收到字幕请求且未判定结束就一直为真）。

### 续播：按 B 站官方进度（不依赖 PotPlayer 的播放记忆）

B 站网页播放器「上次看到哪儿，下次从哪儿继续」读的是 `/x/player/wbi/v2` 响应里的两个字段：

| 字段 | 含义 |
| --- | --- |
| `last_play_time` | 账号在该视频上到达的位置，单位**毫秒**（实测：历史里 `progress = 142` 秒 ⇒ `142000`）；`0` = 没有观看记录；**负值**（实测 `-1000`）= 已经看完 |
| `last_play_cid` | 这个位置属于哪一个分 P 的 `cid`（多 P 视频只有一个位置，记在最后看的那一 P 上） |

这些数据存在 B 站账号里，所以在手机 / 网页 / 其它设备上看的进度也同步生效 —— 哪怕 PotPlayer 从来没播过这个视频。

**实际让 PotPlayer 跳到那个位置的是 fork 的解析插件**（[dncore/BilibiliPotPlayer](https://github.com/dncore/BilibiliPotPlayer) 的 `master`，`MediaPlayParse - Bilibili.as` 的 `Video()`）：它为了弹幕 / 字幕本来就请求 `/x/player/wbi/v2?bvid=…&cid=…`，现在从同一份响应里取 `last_play_time` 与 `last_play_cid`，当 `last_play_time > 0` 且 `last_play_cid` 等于当前 `cid` 时，把 `last_play_time / 1000`（秒）写进 `MetaData["seek"]` —— 这是 PotPlayer 自己 `Extension/api.txt` 里列出的 `MediaPlayParse` 元数据键（`seek int : start position in seconds. Used when no other start position is given`）。写的是「初始位置」，所以 PotPlayer 直接从该位置开始播，不是开播后再跳。

| 情况 | 官方判定（= 插件的 `if`） | 结果 |
| --- | --- | --- |
| 看过一部分，且就是这一 P（`last_play_time > 0` 且 `last_play_cid == cid`） | 续播 | 从 `last_play_time ÷ 1000` 秒（向下取整）开始 |
| 已看完（负值，如 `-1000`） | 不续播 | 从头 |
| 没看过（`0`） | 不续播 | 从头 |
| 多 P 视频：位置记在别的 P 上（`last_play_cid` 与当前 `cid` 不同） | 不续播 | 该 P 从头（去上次看的那一 P 才会续播） |

两条播放路径都走解析插件的 `Video()`，所以都自动生效：`potplayer://` 协议入口（relay 启动 PotPlayer 打开视频 URL）与 F8 列表页（`potPlayer.video-click` 消息打开视频 URL）。`MetaData["seek"]` 优先于 PotPlayer 自己的「记忆播放位置」。

**列表页上的提示**（只是告知，不参与跳转）：点击卡片后页面异步请求 `GET /api/resume?bvid=<bvid>&page=<p>`，relay 用同一份官方数据复算一次（`BrowseService.resume_point()` 调 `resume_seconds()`：`_video_meta()` 取 `aid` 与第 `page` 个分 P 的 `cid`，再用 WBI 签名请求 `/x/player/wbi/v2?aid=<aid>&cid=<cid>`）。`seconds > 0` 时提示「将从上次进度 2:22 继续播放」，播放确认后提示「PotPlayer 已开始播放 · 从 2:22 继续」；不续播时保持原文案。请求失败或未登录只是没有提示，不影响播放。

**历史页签的链接**：`/api/feed?kind=history` 会把 `history.page` 放进卡片链接 —— 上次看的是第 3 P 就给出 `https://www.bilibili.com/video/BV…?p=3`（与 B 站历史页一致），于是点历史卡片会直接落到那一 P 并按上面的规则续播。

### 上报：把 PotPlayer 的播放进度写回 B 站账号

续播读的是 B 站账号里的进度（`last_play_time`）；反过来，**看了多少也要写回同一个地方** —— 否则在 PotPlayer 里看过的进度别的设备看不到，进度也永远停在原地不再前进。网页版的做法是边播边发「心跳」，这里发送的是同一条接口、同一组字段：

`POST https://api.bilibili.com/x/click-interface/web/heartbeat`（表单，带账号 Cookie，`csrf` = Cookie 里的 `bili_jct`）

| 字段 | 本工具发送的值 |
| --- | --- |
| `aid` / `bvid` / `cid` | 当前视频与**当前分 P**（`view` 接口查得） |
| `mid` / `csrf` | Cookie 里的 `DedeUserID` / `bili_jct` |
| `played_time` | **当前播放位置（秒）**；`-1` 表示已看完（B 站据此把它标为已看完，下次从头播） |
| `play_type` | `1` 开始播放 · `0` 播放中 · `2` 暂停 · `3` 继续 · `4` 结束 |
| `type` / `dt` / `outer` / `web_location` / `spmid` / `from_spmid` | 网页版投稿视频的同款常量（`3` / `2` / `0` / `1315873` …） |
| `video_duration` | 该分 P 的时长（秒） |
| `realtime` / `real_played_time` | 本次播放会话开始至今的秒数（`now − start_ts`） |
| `start_ts` | 本次播放会话开始的时间戳 |
| `last_play_progress_time` / `max_play_progress_time` | 同 `played_time`（官方文档对这组字段的推算方法未公开，实测填 `played_time` 即可被接受并写入进度） |
| `session` | 每次播放一个随机 UUID 字符串 |
| `refer_url` | `https://www.bilibili.com/video/<bvid>` |

**位置从哪来（不是估算）**：正在播放的 PotPlayer 主窗口对两条窗口消息给出毫秒值 —— `WM_USER (0x0400)` + `wParam 0x5004` 返回**当前播放位置**，`0x5002` 返回**总时长**（这是社区广泛使用的 PotPlayer 控制消息，PotPlayerControl / PotPlayer-Resume 等都靠它；不是官方公开 API）。本机实测（隐藏桌面隔离的 PotPlayer 26.10.21 播一个 90 秒测试音频）：`cur` 每秒 +1000 ms（0 → 497 → 998 → … → 10491），`total` = 90000；空闲时两者为 0。因为读的是播放器自己的时钟，**暂停、拖动进度、倍速都会被如实反映**，不受「字幕请求时刻 + 时长」那种估算误差影响。

**什么时候发**（`relay/progress.py` 的 `ProgressReporter`，每秒采样一次）：

| 时机 | 发出的 `play_type` / `played_time` |
| --- | --- |
| 第一次看到位置 > 0（可能是续播起点，如 142 秒） | `1` 开始 / 当前位置 |
| 播放中每 15 秒（与网页版一致） | `0` / 当前位置 |
| 位置连续 ≥ 2 秒没动（暂停） | `2` 暂停 / 停住的位置（只发一次，暂停期间不再发） |
| 又开始动（继续播放） | `3` 继续 / 当前位置 |
| 位置比「上次上报位置 + 经过时间」多出 ≥ 4 秒（有人拖了进度条，或后退） | `0` / 新位置（当场补一条，不必等 15 秒） |
| 位置到达时长最后一秒内 | `4` 结束 / **`-1`**（已看完） |
| PotPlayer 窗口消失（关掉播放器）或换了别的视频（播放器报的总时长和这个视频对不上） | `4` 结束 / 最后看到的位置 |
| 播放器里换了另一个视频 / 又开始播放新的视频（新的上报进程接管） | `4` 结束 / 最后看到的位置，然后退出 |

**生命周期（仍然没有常驻）**：每次点播放（列表页 `POST /api/play` 成功，或 `potplayer://` 入口成功启动 PotPlayer）时，`relay.progress.spawn_reporter()` 在后台起一个一次性的 `tools/progress_reporter.py`（pythonw，无窗口）：它从 DPAPI 存档里取账号 Cookie，向 `view` 接口查 `aid` / `cid` / 时长，然后每秒读一次 PotPlayer 的位置，按上表发心跳，播放结束（看完 / 关掉播放器 / 被新的播放接管）后自行退出。它把本次会话的随机 token 写进 `state\progress-session.json`，下一个播放会覆盖这个 token —— 旧的上报进程看到 token 变了就发一条结束心跳然后退出，所以同一时刻只有一个会话在上报。`logs\progress.log` 里每个事件一行（`begin` / `start` / `beat` / `pause` / `resume` / `end` / `done`，带 `played_time` 与 B 站返回的 `code`）。

**开关**：设置面板（齿轮）里新增「**同步观看进度到 B 站账号**」，默认开；关掉后不再启动上报进程（存在 `state\browse-prefs.json` 的 `reportProgress`，接口 `POST /api/settings` 的 `{"video":{"reportProgress":false}}`）。

**本机真实账号实测**（假位置 + 真 Cookie + 真接口，只动了测试用视频的一条记录）：对一个上次停在 142 秒的视频，脚本按 1 倍速喂位置 → 日志 `start played_time=144`（开始）→ `beat played_time=159`（15 秒后）→ `end played_time=161`（窗口消失）→ 再读 `/x/player/wbi/v2`：`last_play_time` 从 `142000` 变成 `161000`；随后把 142 秒那条心跳发回去，`last_play_time` 回到 `142000`。另测：`played_time=-1, play_type=4` 对一条已看完的记录返回 `code 0` 且保持 `-1000`（已看完）。

**边界**：位置来自 PotPlayer 的窗口消息，若窗口找不到或 `SendMessageTimeout` 超时则该次不上报（不影响播放）；只有经由本工具播放的才会回报（列表页点卡片 / B 站页面点 PotPlayer 按钮），自己手动打开的链接不经过中继；暂停是「位置 2 秒没动」推出来的（首帧卡缓冲也可能被记为一次暂停，恢复后立刻补一条继续）；倍速高于约 2 倍时「超出预期」的检测会多补几条心跳（位置仍准确）。

### 会话状态机

- 存档字段：Cookie 快照（header + pairs）、refresh token、generation、pending 意图、verified。
- 只有 B 站明确返回「无需续期」（`refresh=false`）且新 token / 核心 Cookie 成对匹配时才提交；否则保持 pending，等下一次点击核对。中途失败不会伪造成功。
- 存档用 Windows 当前用户 DPAPI 加密（`credentials.vault`）。

### 本地服务与端口

| 服务 | 地址 | 生命周期 |
| --- | --- | --- |
| 弹幕 / 字幕 | `http://127.0.0.1:47291` | 随播放请求启动；空闲 120 秒或最长 30 分钟后退出；`danmaku-serve` 可手动启动 |
| 列表页 | `http://127.0.0.1:47292` | 随 PotPlayer 启动预热并 watch 它：PotPlayer 在则一直存活，退出约 5 秒后退出；手动 `browse-serve` 时按空闲 300 秒退出 |

两者都只监听回环地址 `127.0.0.1`，并校验 Host 头；列表页的 `POST` 接口还要求 `Content-Type: application/json`。

### fork 的解析插件修复

[dncore/BilibiliPotPlayer](https://github.com/dncore/BilibiliPotPlayer)（fork 自 chen310/BilibiliPotPlayer）的 `master` 上有三个提交，只改 `Media/PlayParse/MediaPlayParse - Bilibili.as`：

1. **Referer 尾斜杠 + 镜像节点优先**：PotPlayer 26.10.21 对没有尾斜杠的 `Referer: https://www.bilibili.com` 会丢掉整个 Referer 头 → mcdn 限速、新边缘节点 403 → 表现为启动很慢 / 只有画面没声音。修复：Referer 写成 `https://www.bilibili.com/`，并让 `baseUrl` / `backupUrl` 优先选择可用节点。
2. **配置热重载**：每次 `PlayitemParse` / `PlaylistParse` 前比较配置文件内容，变了就重读 `ConfigData` → 续期后的新 Cookie 无需重启 PotPlayer 即生效。
3. **按 B 站官方进度续播**：`Video()` 从 `/x/player/wbi/v2` 的响应里读 `last_play_time` / `last_play_cid`，满足「`last_play_time > 0` 且 `last_play_cid` 等于当前 `cid`」时写 `MetaData["seek"] = last_play_time / 1000`（秒）→ PotPlayer 从该位置开始播放（见上文「续播：按 B 站官方进度」）。

上游仓库未声明许可证，修改版只发布在自己的 fork 仓库中，供参考。

## 测试与致谢

仓库包含离线测试（249 项，`unittest`）与列表页桥接脚本的 Node 单测（13 项）：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
node potplayer\test\bilibili_browser.test.mjs
```

覆盖：续期状态机、配置写入与备份、URL 校验、协议入口、PotPlayer 旧实例关闭与 `/new` 启动、弹幕 / 字幕转换（含同屏密度缩放行数）、本地 HTTP 服务、本地列表页服务（feed / play / play-status 含时长与 ended 估算 / icons / session 元数据 / logout / 页内二维码接口 / 作者主页与合集系列 / WBI 签名 / `/api/window` 自动缩放开关 / `/api/video` / `/api/comments` / `/api/replies` / `/api/settings`）、列表页扩展安装 / 卸载、窗口几何记忆与自动缩放比例跟随（缩放、平移、手动拖动重锚、工作区夹取、最小化忽略、持久化）、竖屏判定、轻量扫码小窗逻辑、退出登录（存档、配置 cookie、专用配置目录）、页内二维码登录控制器、弹幕样式写入（只改指定字段、保留注释与 cookie、范围校验、备份与 unchanged）与页面设置（onEnded / density 持久化、非法值不落盘）、列表页播放流程的 60 秒核对缓存（复用、generation 变化失效、过期、失败不缓存、login/logout 清缓存、pending/unverified/missing 记录不信任、弹幕失败降级为 unavailable）与 Cookie 等价判定（仅 `b_lsid` 不同 → unchanged 且不写文件）、续播规则（`resume_seconds`：毫秒向下取整，小于 1 秒 / 0 / 负值 / 别的分 P 的 `last_play_cid` / 等于或超过时长都从头；`resume_point` 用 WBI 签名按 `aid` + 该分 P 的 `cid` 请求 `/x/player/wbi/v2`；`/api/resume` 接口 200 / 400 / 502；历史卡片链接带 `?p=N`）、进度上报（心跳表单字段；`ProgressReporter`：起播 / 每 15 秒心跳 / 暂停与继续 / 拖动立即补报 / 倍速不误判 / 看完发 -1 / 中途结束发最后位置；`run_session`：完整播放、播放器关闭、被新播放接管、换了别的视频、始终没开始、发送失败不中断；`spawn_reporter`：session token、关闭设置后不启动、无 bvid 不启动；`resolve_video` 取分 P 的 cid；`main` 串起整条链路）。

感谢 **chen310** 的 [BilibiliPotPlayer](https://github.com/chen310/BilibiliPotPlayer)，为本项目提供了兼容目标；致谢不表示原作者认可本项目。接口流程参考 [bilibili-API-collect](https://github.com/pskdje/bilibili-API-collect/blob/main/docs/login/cookie_refresh.md) 的公开文档。详见 [净室说明](docs/CLEAN-ROOM.md)。
