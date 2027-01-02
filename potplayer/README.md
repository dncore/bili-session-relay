# Bilibili Browser — PotPlayer 内置 B 站列表页

在 PotPlayer 的「直播/VOD 列表」窗口（F8）里打开一个**本地列表页**：首页 / 动态 / 收藏 / 历史 / 搜索（相关视频在播放面板的「相关」页签里）。点击卡片的封面或标题时先由 `bili-session-relay` 按需续期并同步 Cookie，再交给 PotPlayer 播放（点卡片其它位置不触发播放）。列表页是窄栏深色布局，按播放器侧边窗口的宽度设计，不需要 PC 网页那种整页排版。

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
3. **列表页**（WebView2）：顶部是一排**纯图标**页签（首页 / 动态 / 收藏 / 历史），右侧是「刷新」「设置」与**账号头像**（与页签按钮同尺寸）；搜索框 + 搜索图标（按页签决定是否显示与语义）；内容不足一屏时**自动补页**（内容短于视口时继续取下一页，直到填满或到底；连续 6 页都无可见内容会停止并提示）；按 BV 号去重；收藏页先选收藏夹（chip）再列内容（分类行只在收藏页签出现）；历史带观看进度条。「相关视频」不再是顶部页签，而在播放面板里（见下）。
   - **账号卡片与退出登录**：右上角头像显示登录用户的 B 站头像（未登录为占位人像图标）。点击弹出卡片：昵称、UID、等级、会员标签、硬币数；「退出登录」→ 变为确认文案 +「取消 / 确定退出」二次确认 → `POST /api/logout`：备份加密存档、删除本机会话记录、清空 `Bilibili_Config.json` 的 `cookie` 字段、删除专用 Chrome 配置目录 → 页面刷新回到未登录状态。
   - **未登录 → 页内二维码**：打开页面时 `/api/session` 为 `login-required`（过期 / 刚退出 / 未登录）就直接覆盖显示 B 站官方登录二维码：`POST /api/login/qr` 启动服务端后台线程（专用无头 Chrome 打开官方登录页，`HeadlessQrLogin` 取二维码 PNG），页面每 0.6 秒 `GET /api/login/qr` 轮询（等待扫码 / 已扫码待确认 / 失效自动换码 / 保存中）；确认后服务端完成与 `login` 相同的保存和配置同步，页面 `location.reload()` 进入登录态。「稍后再说」可暂时收起；点视频时会话失效也会弹该浮层。
   - **卡片元数据**：作者名前显示「已关注」（`is_followed`）或「x万点赞」（`rcmd_reason.content`）；封面左下角显示播放量、弹幕数（≥1 万显示 `x.x万`，与右下角时长同款底色）；作者名后显示发布时间（24 小时内为相对时间，其余 `MM-DD` / `YYYY-MM-DD`；历史页显示最近观看时间）。
   - **UP 主主页**：点卡片中的作者名进入：顶部为返回 + 作者名 +「投稿 / 合集与系列」子页签。「投稿」为该 UP 主投稿（`/x/space/wbi/arc/search`，WBI 签名）；「合集与系列」先列该 UP 主的合集 / 系列 chip，点选后加载对应归档（`seasons_archives_list` / `/x/series/archives`），没有时提示「该作者没有合集或系列」。
   - **搜索栏语义**：首页 / 搜索结果 = 全站视频搜索；收藏 = 搜索当前收藏夹；作者主页「投稿」= 搜该 UP 主投稿；动态 / 历史 / 合集与系列归档没有站内分类搜索，搜索栏整行隐藏。
   - **切 tab 不自动刷新**：每个页签（以及每个收藏夹 / 搜索 / 作者 / 合集）各自缓存已加载列表与滚动位置；切回只重绘缓存、不发请求。刷新靠刷新按钮或页面顶部再按 Home。
   - **滚轮平滑 / 字号 / 滚动条**：`wheel` 被页面接管，**每个可滚动容器**都走同一套指数缓动（`boxScrollBy()` / `boxState()` / `scrollableAncestor()`，时间常数 70 ms）：列表（window）、面板 `#npPane` 四个页签、设置弹层 `#panel`、登录浮层 `#login`（整屏遮罩，滚轮一律吞掉不漏到列表；弹层滚到边缘后多余的滚轮才链到列表）；`Ctrl+滚轮`、拖动滚动条、键盘翻页不接管；根字号 `clamp(12.5px, 10px + 0.42vw, 18px)`、全 `rem` 布局；`scrollbar-gutter: stable` 预留滚动条槽位，刷新时页面宽度不抖。
   - **图标**：标签图标是内置的单色 SVG（`relay/browse_icons.py`，本地服务 `/icons/<name>.svg`，用 CSS mask 跟随选中态变色）；页头的小 B 站图标是 **bilibili.com 的 favicon**，首次请求时下载并缓存到 `%LOCALAPPDATA%\BiliSessionRelay\cache\icons\bili.ico`，之后一直用本地缓存（离线时回退到内置图形）。
   - **单列 / 双列**：点布局按钮切换，选择记在 localStorage（`biliBrowseCols`），下次打开保持。
   - **Home 键**：列表不在顶部时按 Home 平滑滚回顶部；**已经在顶部时再按 Home 刷新当前列表**（搜索框内按 Home 不触发）。
- **卡片点击与悬停**：卡片本身 `cursor: default`，**只有封面 `.thumb` 和标题 `.title` 可点播放**（手型光标）；鼠标在封面或标题上时给卡片加 `hot` 类，封面正中浮出圆形播放按钮 `.playbtn`（半透明黑底 + 白色播放图标，`pointer-events: none`，透明度 / 缩放 0.12 s 过渡）；移到作者名 / 时间 / 卡片空白处按钮立即隐去。`pending` / `handed` 时按钮强制隐藏，`body.busy` 时封面 / 标题光标回退默认。作者名 `a.author` 仍是独立链接（`stopPropagation` + `openAuthor`）：悬停不显示播放按钮，点击进 UP 主主页而不播放。
- **设置面板（齿轮图标）**：布局（单列 / 双列）、**时长范围**（最短–最长，分钟，留空不限）、**隐藏竖屏视频** 三项在同一面板里；改动立即生效并写入 `localStorage.biliBrowsePrefs`（WebView2 的本地存储跨次启动保留）；有筛选生效时齿轮按钮上会出现粉色小点。开启「隐藏竖屏」时列表请求带 `vertical=1`，本地服务通过 `/x/player/pagelist?bvid=` 逐条取画幅（`height > width` 视为竖屏，6 路并发，结果缓存在 `state\vertical-cache.json`）；已带 `dimension` 的「相关」列表不发额外请求。时长按秒比较，未知时长（0）不参与过滤。
- **设置面板排版**：宽度 `min(27rem, calc(100% - 1rem))`（431px 的列表窗口里 338px，原 244px；更窄的窗口最多占满可用宽度减 1rem）；基础字号 `1.08rem`（13.5px，原 11.5px），组标题 `.plabel` `1rem` 半粗（`#a6abb2`）、复选项 `1.08rem`、滑杆行 `1.02rem`、说明 `.phint` `.9rem` 且提亮到 `#949aa2`；选项文字全部 `white-space: nowrap`，长标签缩短为「窗口自动缩放（跟随主窗口）」「时长范围（分钟，留空不限）」「视频 · 播放完后」，均单行显示；四条说明精简到 26 / 26 / 44 / 49 字（原 37 / 49 / 84 / 104 字）；`max-height: calc(100vh - 6.2rem)`，431×641 的列表窗口里整块面板无需滚动，更矮时走面板内平滑滚动。
- **下拉刷新 / 点页签刷新 / 骨架屏**：列表贴顶后继续向上滚轮 → 顶部拉出刷新提示条（阻力曲线位移 + 列表轻移，橡皮筋感），同时满足「累计滚轮距离 ≥ 140、≥ 2 次滚轮事件、持续 ≥ 80 ms」即触发（一次连续滚动即可；停顿 300 ms 视为松手并弹回）；触发后提示条停顶转圈显示「正在刷新…」，第一屏走骨架屏，完成后弹簧收回并提示「已刷新」。再点一次当前高亮页签：不在顶部→平滑回顶；已在顶部→刷新。首次进入页签 / 刷新时先显示 shimmer 骨架卡片，翻页追加不显示。
- **窗口自动缩放（设置面板开关）**：记下列表窗口相对 PotPlayer 主窗口的比例（位移与宽高占比），主窗口移动 / 缩放后按比例重算并 `SetWindowPos`（等一拍让 PotPlayer 自己的平移先发生再修正尺寸），结果夹在显示器工作区内；手动拖窗口后以新位置重新取比例，主窗口缩回原尺寸列表也回到原位。开关存 `state\browse-window.json` 的 `auto_scale`，页面经 `GET/POST /api/window` 读写（手动 `browse-serve` 无窗口看护时置灰）。实测 PotPlayer 原生只跟随主窗口平移、不跟随缩放（把 `BroadcastAttachToMain2` 置 1 也一样），所以缩放由 relay 侧完成。动态页签图标为描边式四叶风车（按参考图描摹：四个半圆轮廓 D 形叶片依次转 90°，圆头描边、无填充，`stroke-width 1.5` / 24 视框）。
- **播放中面板（底部抽屉，单例）**：页面只有一个 `#np`（写在标记里，JS 只重绘它）。点卡片交给 PotPlayer 后面板**不会自动展开**：展开 / 折叠只听用户的（点条带正中的胶囊按钮 `#npGrip` 切换，选择记在 `localStorage.biliBrowseNpExpanded` —— 展开时换视频仍展开，折叠时换视频仍折叠，刷新后按记下的状态恢复；首次使用是折叠态，只剩条带 + 胶囊）；展开高度**默认 1/3 窗口**（`33.333vh`，内联 `style.height` 按 `localStorage.biliBrowseNpHeight` 的比例写 `vh`，跟随窗口缩放）；**上下拖动 `#npHandle` 条带可调高度**（18%–85%，3px 阈值区分点击与拖动，松手保存比例并提示百分比，拖动后的那次 click 在 window 捕获阶段被吞掉；胶囊聚焦时 ↑/↓ 每次 5%）；条带 `#npHandle` 展开时 `cursor: ns-resize`（折叠时 `default`），中间嵌着真正的 `<button>` 胶囊 `#npGrip`（`cursor: pointer`，内含 3.6rem × 0.3rem 的 `.np-grip-bar`，悬停变亮、`aria-expanded` 同步）—— **切换热区只有胶囊**，点条带其它位置不会切换；只手动折叠（滚列表不再自动收起）；面板展开时面板内的滚轮只滚 `#npPane` 且为**缓动平滑滚动**（`boxScrollBy` → rAF 指数缓动，时间常数 70 ms，多次滚轮目标累加，到头夹紧；换页签 / 折叠 / 在内容区按下鼠标立即停止）；刷新页面后若 `/api/play-status` 仍显示有视频在播会自动恢复面板。
  - 头部：标题 + 元数据（UP 主 · 播放 · 弹幕 · 评论 · 分区 · 发布时间）。
  - 简介：简介正文（保留换行）、话题（`dynamic` 中的 `#话题#`）、标签（`view/detail` 的 `Tags`）；话题 / 标签是按钮（`data-topic` / `data-tag`），点击即按该关键词做全站视频搜索（列表切到搜索视图、搜索框填词，面板状态与播放不受影响）。
  - 分P：单P 视频不显示分P页签；多P 视频为可收缩列表，默认只露出当前播放的 P（`P1 ▶ 标题 时长`），点它展开全部并高亮当前 P，选中某行后以 `?p=N` 再走一次续期 → 播放并收缩显示新的当前 P。
  - 评论：最热 / 最新（`reply/main` 的 `mode=3/2`）、分页「加载更多评论」、楼中楼预览 + 「共 N 条回复，点击查看」→ `reply/reply` 拉全（可继续加载更多回复）。
  - 相关（`#npTabRelated`，与 简介 / 评论 同级）：当前正在播放视频的相关推荐，`/api/feed?kind=related&bvid=…`（`archive/related`）；每行 封面+时长 / 标题 / `UP主 · 播放 · 弹幕`，页签显示「相关 N」；点一行即播放它（面板切到该视频「简介」并按新 bvid 重新拉相关）。
- **视频设置「播放完后」**（设置面板）：`暂停` 或 `自动播放下一P`。选后者时页面在播放确认后每 3.5 秒查 `/api/play-status`；`ended` 时若有下一 P 就播 `?p=page+1`，否则播当前列表的下一个视频。`ended` 由服务端估算：最近一次字幕请求时间（`danmaku-playback.json` 的 `at`）+ 该 P 时长 + 1.5 秒；需要启用弹幕，暂停 / 拖动进度会让估算失准。设置存 `state\browse-prefs.json` 的 `onEnded`。 面板同一组里还有「**自动播放关联视频**」开关（默认关闭，`state\browse-prefs.json` 的 `autoRelated`，`POST /api/settings` 的 `{"video":{"autoRelated":true}}`）：仅在「播放完后 = 自动播放下一P」且没有下一 P、当前列表也到尾时生效 —— 取 `/api/feed?kind=related&bvid=<刚播完的 bvid>` 的相关推荐，挑第一条不是当前视频、且本次连播没播过的接着播（toast「自动播放相关视频：<标题>」）；空列表 / 请求失败 / 全部播过都有对应提示；「暂停」时该开关不生效。
- **弹幕设置**（设置面板）：启用弹幕 + 字号（12–60px）/ 不透明度（0–100%）/ 显示区域（25–100%）/ 停留时间（3–20s）/ 同屏密度（20–100%）。前五项的字段写入 `Bilibili_Config.json` 的 `danmaku` 块（`enable` / `fontSize` / `opacity` / `displayArea` / `stayTime`，只改这些字段，注释与 cookie 不动，首次改动前备份 `backups\Bilibili_Config.before-style.json`），解析插件下次解析时读到新值并作为查询参数传给弹幕服务（下一次播放生效）；同屏密度存 `state\browse-prefs.json` 的 `density`，`danmaku_server` 每次 `/subtitle` 请求时读取，按比例缩放可用行数（`lane_count = (显示区域可用高度 ÷ 行高) × density`）。2026-01-02 修正：下拉刷新提示条的图标此前漏绑，显示为方块；现在 `initChrome()` 里 `setIcon(pullIcon, "refresh")`。动态图标仍像闪电是 WebView2 缓存了旧的 `/icons/dynamic.svg`，现在所有图标 URL 带 `?r=<ICON_REV>` 版本查询串强制换新。
- **封面渐变**：封面底部 50% 高度加 `linear-gradient(to top, rgba(0,0,0,.82), rgba(0,0,0,.46) 42%, transparent)`（`.thumb::after` z-index 1），`.cstats` / `.dur` 去掉半透明黑底，改为白字 + 软阴影（z-index 2）。
- **自适应骨架屏**：`showSkeleton()` 先插一张探针卡片量出当前字号 / 列数下的真实高度，再按「窗口高度 − 列表顶部」算行数，单列取行数、双列取行数×2（上限 120），窗口 resize 或切换列数时重算。
- **窗口位置 / 大小记忆**：PotPlayer 正常退出时会把列表窗口矩形写进 `Positions\BroadcastListX/Y/Width/Height` 并在下次打开时恢复（实测可用）。作为**非正常退出**（被强杀 / 崩溃）的兜底，本地页服务运行时每 0.5 秒观察「直播/VOD 列表」窗口，稳定 1.5 秒后把矩形写入 `state\browse-window.json`，下次服务启动时用它 `SetWindowPos` 还原（最小化时的 -32000 坐标会被忽略）。
4. **点击播放（含 pending 反馈）**：页面进入 pending —— 被点的卡片高亮并显示转圈遮罩，其余卡片变暗且暂时不可点（防抖），底部提示「正在确认会话…」。本地服务调用与 `potplayer://` 协议入口相同的 `maintain()`（专用无头 Chrome 查 `cookie/info` → 续期 / 换票 → 需要时写 `Bilibili_Config.json`），并启动本地弹幕助手（`prepare_danmaku`），返回 `ready` 后页面才发送 `chrome.webview.postMessage({type:'potPlayer.video-click', url})`：若 Cookie 真的变了（`sync: updated`）提示「会话已续期并同步 Cookie，已交给 PotPlayer」，否则提示「已交给 PotPlayer，等待开始播放…」。**60 秒内再次点击**（会话记录 `generation` 未变、`verified`、无 `pending`）直接复用上次结果（响应 `cached: true`，不再启动无头 Chrome）；登录 / 退出 / 失败 / 记录变化都会清掉这个缓存。Cookie 比较忽略每次页面加载都会换的 `b_lsid`，所以常规核对是 `unchanged`、不重写配置。点击之后页面还会异步请求 `GET /api/resume?bvid=<bvid>&page=<p>`：relay 用 B 站官方数据复算续播位置（`resume_point` → WBI 签名的 `/x/player/wbi/v2`，见下），`seconds > 0` 时提示「将从上次进度 2:22 继续播放」，播放确认后提示「PotPlayer 已开始播放 · 从 2:22 继续」；它只是提示，真正的起播位置由 fork 版解析插件写进 `MetaData["seek"]`。
   - **续播（B 站官方进度）**：fork 的 `MediaPlayParse - Bilibili.as` 在 `Video()` 里从同一份 `/x/player/wbi/v2` 响应读 `last_play_time`（毫秒）与 `last_play_cid`：`last_play_time > 0` 且 `last_play_cid == 当前 cid` 时写 `MetaData["seek"] = last_play_time / 1000`（PotPlayer `Extension/api.txt` 的 MediaPlayParse 元数据键，单位秒，作为初始位置生效）。已看完（负值，如 -1000）、无记录（0）、或位置属于别的分 P 时不续播。账号在其它设备上看的进度也算数。历史页签的卡片链接会带 `?p=<history.page>`，点进去直接落到上次看的那一 P。
   - **进度上报（写回账号）**：每次开始播放（`POST /api/play` 成功，或 `potplayer://` 入口启动成功）时 `relay.progress.spawn_reporter()` 在后台起一个一次性 `tools/progress_reporter.py`（pythonw）：每秒用 `WM_USER 0x5004` 读 PotPlayer 当前播放位置（毫秒），按网页版的 `POST /x/click-interface/web/heartbeat` 发心跳 —— 起播 `play_type=1`、每 15 秒 `play_type=0`、暂停 `2` / 继续 `3`、拖动进度当场补报、看完 `played_time=-1`、关闭播放器或换播放时 `play_type=4` + 最后位置。播完 / 关掉播放器后进程自行退出（无常驻）；`logs\progress.log` 每个心跳一行（含 B 站返回的 `code`）。设置面板「同步观看进度到 B 站账号」可关闭（`state\browse-prefs.json` 的 `reportProgress`）。
   - **与播放器同步的确认**：PotPlayer 的 B 站解析插件一开始播放就会向本地弹幕服务请求字幕（`/subtitle?cid=…`），弹幕服务把这次请求记到 `%LOCALAPPDATA%\BiliSessionRelay\state\danmaku-playback.json`；页面每 0.3 秒查 `/api/play-status`，看到该时间晚于本次续期时间就认为**真的开始播放了** → 提示「PotPlayer 已开始播放」，卡片左上角出现「播放中」角标，其他卡片恢复可点。
   - **回退**：如果弹幕没有启用（拿不到信号），或 12 秒内没有等到播放信号，提示「已交给 PotPlayer 播放（未确认）」并解除 pending。
5. **会话失效**：`/api/play` 返回 login-required / expired / pending 时，页面直接弹出页内登录二维码（与打开页面时的未登录浮层相同）；登录成功后页面自动刷新进入登录态，再点视频即可。`POST /api/login`（旧的 Tk 小窗路径）仍保留给命令行与兼容调用。
6. **不重启生效**：fork 的 `MediaPlayParse - Bilibili.as` 在每次解析前比较配置文件内容，变化时重读 `ConfigData`，所以新 Cookie 立即生效。

## 已验证（2027-01-02，PotPlayer 26.10.21 / 1.7.23172，隐藏桌面隔离实例 + WebView2 CDP）

| 项 | 结果 |
| --- | --- |
| 列表页加载 | WebView2 打开 `http://127.0.0.1:47292/`（标题「Bilibili 列表」）；当轮页头显示已登录文字（新版页头改为账号头像 + 账号卡片） |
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
| pending 反馈（真实 PotPlayer） | 点卡片 +0.29s 弹出「正在确认会话…」（当轮文案为「正在检查会话并同步 Cookie…」，后改为按 `sync` 区分）→ +3.11s「已交给 PotPlayer，等待开始播放…」→ +3.87s「PotPlayer 已开始播放」，卡片变为 `card playing`，`/api/play-status` 返回 `playing:true` |
| 播放确认信号 | 播放时弹幕服务收到 `/subtitle` 并写出 `state\danmaku-playback.json`；未播放时 `/api/play-status` 为 `playing:false, pending:true` |
| 自动补页 | 视口 450×1200（比 10 条卡片更高）：首屏自动补到 18 张、scrollHeight 1626 ≥ 1200，底部不再空白 |
| 设置面板 | 打开面板 → 切双列 → `#list.grid2`；最短时长填 5 → 只剩 ≥ 5 分钟的（最短 5:19）；勾选隐藏竖屏 → 重新拉取并隐藏竖屏；刷新页面后 `biliBrowsePrefs` 仍生效；恢复默认后回到 1 列、无过滤 |
| 过滤过严 | 最短时长填 100000 → 连续 6 页无可见内容后停止并提示「当前筛选条件下没有更多内容（已隐藏 108 条）」，不会死循环 |
| 竖屏判定 | 搜索「竖屏」18 条中 13 条判为竖屏；首页 18 条 0 条竖屏；首屏 18 条判定耗时 0.83 秒（之后走缓存） |
| 窗口几何兜底 | `state\browse-window.json` 记录到真实窗口矩形 [2021,191,2478,1346]（2.1 秒内）；`SetWindowPos` 同矩形调用成功；最小化坐标被忽略 |
| 离线单测 | `node potplayer/test/bilibili_browser.test.mjs` 13 项通过；relay `unittest` 249 项通过 |
| 新版列表页 UI（无头 Chrome 自动化，本轮） | 57 项检查通过（假数据：卡片标签 / 播放量与万换算 / 发布时间、头像与页签同尺寸、账号卡片、退出登录二次确认、切 tab 不重复请求、收藏夹分类行只在收藏页签、搜索栏按页签显隐与收藏夹内搜索、作者主页投稿 / 合集与系列切换 / 返回、平滑滚轮、滚动条槽位宽度一致、字号随宽度变化、单双列与时长过滤持久化、pending 交接、Home 与刷新） |
| 新版未登录流程（假数据 + 假二维码控制器） | 15 项检查通过：未登录直接显示二维码 PNG、稍后再说收起并取消、点视频遇失效重新弹浮层、已扫码文案、成功后自动刷新进入登录态、头像与账号卡片 |
| 真实账号 API 冒烟（无头 Chrome） | 20 项检查通过：首页 18 条（含「已关注 / x万点赞」标签与「x.x万」计数）、头像与账号卡片、作者主页投稿 30 条、合集与系列 9 项并切换归档、8 个收藏夹、历史、动态、相关提示、播放交接无 JS 报错；页内二维码控制器实测 2.1 秒取得官方二维码 PNG（993 字节），取消后线程退出、未写入任何会话 |
| 播放中面板 / 播放完后 / 弹幕设置 / 骨架屏自适应 / 封面渐变 / 图标版本（无头 Chrome 自动化，2027-01-02，假数据 49 项 + 回归 59 项 / 27 项） | 49 项通过：动态图标 URL 带 `?r=`、下拉提示条遮罩指向 refresh.svg、风车 SVG 为 4 段 `M12 12`；900×700 骨架 8 张且底部 ≥ 视口（1010px 宽双列 6 张、460×1200 竖窗 15 张）、到底铺满；`.thumbchip` 背景为透明且 `.thumb::after` 为 `linear-gradient`；点卡片后面板 `peek`（当轮高度 46vh=322px，随后改为 50vh）、`#np` 只有 1 个、标题 / 元数据 / 简介换行 / 话题 / 标签正确；评论最热 3 条→楼中楼 2→3 条→加载更多 4 条→最新 2 条→切回最热；分P 高亮 P1，点 P2 触发 `?p=2` 播放且面板标记 P2；把手点击折叠到只剩 22px 把手条（grip 49.6×4.1px 圆角 999px）再点展开；（当轮滚动列表会自动 collapsed，随后改为只手动折叠）；设置面板回显 暂停/30px/80%/80%/15s/100%/启用，切「自动播放下一P」、拖滑杆（36px、50%、50%、8s、40%）按合并请求写入，开关弹幕；`onEnded=pause` 时到期不自动播放，`onEnded=next` 时第 2 P（最后一 P）结束接列表下一个视频 BV1Fake00002，该视频第 1 P 结束接 `?p=2`；全程无 JS 报错、面板始终 1 个 |
| 面板第四轮：相关页签进面板 / 话题标签可点 / 展开只随用户（2027-01-02，`ui_check7` 30 项 + 回归 `ui_check` 59、`ui_check3` 54、`ui_check4` 25、`ui_check6` 29、`ui_check2` 27、`ui_check5` 12、`toast_check` 2、真实账号 `real_ui_np` 9） | 30 项通过：页头页签只剩 home / dynamic / favorites / history（`data-kind="related"` 已移除），面板页签顺序 info / pages(hidden) / comments / related；首次播放后面板是 `collapsed`、`localStorage.biliBrowseNpExpanded` 为空（不自动展开）；点把手 → `peek` 且记为 `"1"`；再播另一个视频仍 `peek` 且标题更新；折叠（记 `"0"`）后再播仍 `collapsed`；刷新后按记下的状态恢复（`peek` 与 `collapsed` 各验一次）；话题 / 标签是 `BUTTON`（4 个，`data-topic` / `data-tag`），点标签「音乐」→ 列表变「搜索结果：音乐」、搜索框 = 音乐、无高亮页签、toast「搜索：音乐」、面板仍 `peek`；点话题「话题甲」→「搜索结果：话题甲」；两次都打到了 `search/type` 且关键词正确；「相关」页签列出 3 条（标题 / `相关UP1 · 12.3万播放 · 45弹幕` / 时长 1:41 / 封面），页签显示「相关 3」、隐藏评论排序；请求为 `archive/related?bvid=BV1Fake00001`；点第 2 条 → 播放 `…/video/BV1Rel000002`，面板切到新视频「简介」且仍 `peek`，再点「相关」按新 bvid 重新请求（`…bvid=BV1Rel000002`） |
| 面板第五轮：条带 / 胶囊分工、全容器平滑滚动、卡片热区与悬停播放按钮（2027-01-02，无头 Chrome 自动化 `ui_check8` 45 项 + 回归 `ui_check` 59、`ui_check2` 27、`ui_check3` 54、`ui_check4` 25、`ui_check5` 12、`ui_check6` 29、`ui_check7` 30、`toast_check` 2、真实账号 `real_ui_np` 9，离线 `unittest` 191 + Node 13） | 45 项通过：**光标与热区** —— 展开时 `#npHandle` 为 `ns-resize`、`#npGrip` 与 `.np-grip-bar` 为 `pointer`，折叠时条带为 `default`；点条带左右两侧（距边 24px）都不切换，只有点胶囊切换且 `aria-expanded` 同步（false ↔ true），折叠时点条带无反应。**拖动** —— 从条带空白处上拖 70px 面板 233.3→303.3（过程中实时），松手后鼠标再移动不再改变高度（window 监听已移除）；从胶囊中心上拖 40px → 343.3 且不误触切换（拖后的 click 被吞）；之后普通点击胶囊仍能折叠。**平滑滚动**（每项都要求采样值逐步变化且精确落位）—— 相关页签（40 条，可滚 2502px）滚轮 240：51 → 240（26 个采样），列表 `scrollY` 保持 0；简介 200、分P（展开 14 行后）150、评论 220 同样平滑落位；在面板页签栏上滚轮 100 也平滑推动 `#npPane`（320）不漏到列表；分P 收缩态（不溢出）滚轮被吞、不动；设置弹层 `#panel`（480 高窗口，可滚 196px）滚 120 平滑落位且列表不动；登录浮层 700 高窗口下吞掉滚轮（列表停在 400），240 高窗口下（可滚 53px）平滑滚到 53 且不漏到列表；视频列表本身 `scrollY` 平滑到 200；`prefers-reduced-motion` 时直接落位（380）。**卡片** —— 静止时卡片 `default`、封面 / 标题 / 作者名 `pointer`，`.playbtn` 居中（偏差 0px）且 `opacity 0`、`pointer-events none`；悬停封面 → `card hot` 且 `opacity` 1，移到标题仍 `hot` / 1，移到作者名或时间 → `hot` 消失、`opacity` 0；悬停 / 点击卡片内边距和时间文字不播放、无 pending；点作者名进入 UP 主主页（`#authorBar` 显示该 UP 主、播放次数不变）；`body.busy` 时封面 / 标题光标为 `default`；`pending` / `handed` 卡片即使 `hot` 播放按钮 `opacity` 也是 0；点标题播放 BV1Fake00002、点封面播放 BV1Fake00001，全程无 JS 报错 |
| 设置面板排版放大（2027-01-02，无头 Chrome 自动化 `ui_check9` 21 项 + 回归 `ui_check` 59、`ui_check2` 27、`ui_check3` 54、`ui_check4` 25、`ui_check5` 12、`ui_check6` 29、`ui_check7` 30、`ui_check8` 45、`toast_check` 2、真实账号 `real_ui_np` 9，离线 `unittest` 191 + Node 13） | 21 项通过：431×641（PotPlayer 列表窗口尺寸，根字号 12.5px）下面板 338px 宽（原 244px）、左 77 / 右 415 不越界；基础字号 13.5px（原 11.5px），组标题 12.5px 半粗、复选项 13.5px、滑杆行 12.75px、说明 11.25px 且颜色 `rgb(148,154,162)`（原 `#6f7378`）；所有组标题 / 复选项 / 滑杆标签与数值 / 分段按钮单行且无水平溢出，`white-space: nowrap` 生效；面板无横向溢出；内容高 543px 无需滚动（底 613 < 641）；四条说明 26 / 26 / 44 / 49 字、最多 2 行（自动缩放可用版提示为 1 行「主窗口移动或缩放时，列表窗口按比例跟随，不超出屏幕。」）；分段按钮 / 复选框 / 关闭面板仍正常；320px 宽窗口下宽度夹到 298px、left 6 不越界且选项仍单行；431×520 窗口里面板溢出并可平滑滚动（19 → 90）；无 JS 报错 |
| 续播：B 站官方进度（2027-01-02，无头 Chrome 自动化 `ui_check10` 14 项 + 回归 `ui_check` 59、`ui_check2` 27、`ui_check3` 54、`ui_check4` 25、`ui_check5` 12、`ui_check6` 29、`ui_check7` 30、`ui_check8` 45、`ui_check9` 21、`toast_check` 2、真实账号 `real_ui_np` 9，离线 `unittest` 210 + Node 13；真实账号只读冒烟：已看 142 秒的视频 → 142、多 P 的第 1 P → 106 / 第 2 P → 0、看完的视频 → 0） | 14 项通过：点开看过一部分的视频 → `/api/resume` 以 WBI 签名请求 `/x/player/wbi/v2?aid=…&cid=9001&wts=…&w_rid=…`，toast 依次为「将从上次进度 2:22 继续播放」（142000 ms ÷ 1000）→ 播放确认后「PotPlayer 已开始播放 · 从 2:22 继续」；`potPlayer.video-click` 消息里的 url 仍是纯视频地址（位置由解析插件自己从官方响应取）；已看完的视频（`last_play_time = -1000`）与没看过的（0）不显示续播提示、确认文案无后缀；多 P 视频点第 2 P（`?p=2`）时查的是第 2 P 的 cid 9002，`last_play_cid` 是第 1 P → 不续播；历史页签的卡片点下去发的是 `…/video/BV1Fake00002?p=2`；无 JS 报错 |
| 进度上报：PotPlayer 的真实位置 → B 站网页版心跳（2027-01-03，真实账号只读 + 假位置脚本喂 `relay.progress.main`；隐藏桌面隔离的 PotPlayer 实测位置消息；无头 Chrome `ui_check11` 12 项 + 回归 `ui_check3` 54、`ui_check8` 45、`ui_check9` 21、`toast_check` 2、真实账号 `real_ui_np` 9，离线 `unittest` 249 + Node 13） | 位置来源：隐藏桌面隔离的 PotPlayer 26.10.21 播 90 秒测试音频，`WM_USER 0x5004` 每秒 +1000 ms（0 → 497 → 998 → … → 10491），`0x5002` = 90000；空闲时都是 0。开关：设置面板新增「同步观看进度到 B 站账号」勾选框（默认勾选、单行显示，431×641 下面板仍不需要滚动）；取消勾选 → 发 `{"video":{"reportProgress":false}}` → 刷新后仍未勾；重新勾上 → `true`；再切「播放完后」不会被覆盖。上报链路（真实凭据 + 真接口，临时把测试视频的位置按 1 倍速喂进去）：`begin` → `start played_time=144` → `beat played_time=159`（15 秒后）→ `end played_time=161`（窗口消失）→ `/x/player/wbi/v2` 的 `last_play_time` 从 142000 变为 161000，随后发回 142 秒那条心跳恢复为 142000。另测 `played_time=-1, play_type=4` 对已看完记录返回 `code 0` 且保持 `-1000`。离线 `unittest` 249 项（含 `tests/test_progress.py` 36 项）全部通过 |
| 自动播放关联视频开关（2027-01-03，无头 Chrome 自动化 `ui_check12` 25 项 + 回归 `ui_check3` 54、`ui_check7` 30、`ui_check8` 45、`ui_check9` 21、`ui_check11` 12、`toast_check` 2、真实账号 `real_ui_np` 9，离线 `unittest` 249 + Node 13） | 25 项通过：设置面板里新增「自动播放关联视频」勾选框，**默认不勾**（「播放完后 = 暂停」「同步观看进度 = 勾」不受影响），单行显示，431×641 下面板仍 551px、不需要滚动；`onEnded=next` 且默认关闭时，列表最后一个视频播完 → toast「已是最后一个，播放结束」、不多播任何视频、没有请求 `archive/related`；勾上后 → 发 `{"video":{"autoRelated":true}}`、toast「播完列表后会自动播放关联视频」；再播完 → 取 `archive/related?bvid=BV1Fake00002` 并自动播放 `BV1Rel000001`（toast「自动播放相关视频：相关视频 …」）、面板标题跟到该视频；该视频播完 → 用它的相关列表、跳过自己 → 播 `BV1Rel000002`；它的相关列表为空 → toast「没有可播的相关视频，播放结束」不再播；切回「播放完后 = 暂停」后即使开关还开着，播完也不播任何东西；刷新页面后开关仍为勾选；取消勾选 → 发 `{"video":{"autoRelated":false}}`、toast「已关闭自动播放关联视频」；无 JS 报错 |
| 面板第三轮：默认 1/3 高度 + 拖动调高 + 面板内平滑滚动（无头 Chrome 自动化，2027-01-02，`ui_check6` 28 项 + `ui_check4` 24 项 + `ui_check3` 53 项 + `ui_check5` 12 项 + 回归 59 / 27 / 2 项） | 28 项通过：默认展开高 233.3px（700 的 1/3，`style.height="33.333vh"`，无 localStorage）；面板内滚轮 → 滚动值 0 → 183 → 240（先缓动后落位，落位精确 = delta，`window.scrollY` 保持 0）；再滚 3×120 目标累加到 600；连续滚到底夹在 `scrollHeight−clientHeight`（2495）且列表不动；向上滚同样缓动（1529→1351→1295）；面板内向上越界不影响列表；**拖动把手**：上拖 120px → 面板 233.3→353.3（过程中 293.3 实时生效），松手后仍是 `peek`（不误折叠），`localStorage=0.5048`、`style.height=50.476vh`、提示「面板高度 50%（默认 33%）」；刷新后仍是 353.4px；上拖到顶夹在 85%（595px）、下拖到底夹在 18%（126px）；单击把手仍正常折叠 / 展开且高度不变；折叠态拖动无效；把手聚焦后 ↑ 使 126→161、↓↓ 回到 126；窗口拉到 1000 高时高度按比例变 180px（18vh）；清除 localStorage 后回到 1/3 |
| 面板第二轮修正（无头 Chrome 自动化，2027-01-02，`ui_check4` 24 项 + `ui_check3` 53 项 + `ui_check5` 12 项 + 回归 59 / 27 项） | 24 项通过：面板展开高 350px（当轮 50vh；随后改为默认 1/3 并可拖动调整）；三分P视频显示「分P 3」页签，默认收缩只露 `P1 ▶ 第一段：开场 0:30`（无列表行），点开列出 3 行且当前行高亮，再点收回；**面板内滚轮**：指针在面板内容区滚动 4×120 → `#npPane.scrollTop=480`、`window.scrollY=0`、面板仍展开；反向滚回顶部后多余滚轮被丢弃（paneTop=0、winY=0）；指针在面板表头/页签上滚动 → winY 仍为 0（修复前会带动列表）；指针在列表上滚动 → 列表滚 300、面板保持展开；再滚多次仍展开；点把手 → collapsed（top 678，视口 700），折叠后滚列表保持 collapsed 且列表正常滚动；再点把手 → 恢复 350px；切到单P视频（BV1Fake00002）→ 分P页签 `hidden`、只剩「简介 / 评论」、无任何 `.np-pages-*` 节点；从多P 的「分P」页签直接切到单P视频 → 自动落回「简介」且页签隐藏；全程无 JS 报错 |
| 下拉刷新阈值放宽（`ui_check5` 12 项） | 通过：单次刻度（-100）只探头不刷新并弹回；一次连续 3 刻度（间隔 60 ms）在 ~198 ms 触发刷新；两次刻度间隔 110 ms 在第 2 次即触发；单个超大合成滚动（单事件 -600）不触发；同帧连发 5 次不触发（dwell 0）；慢速 3 刻度（间隔 180 ms）仍算一次手势并触发；停顿 500 ms 后手势重置、新的两刻度手势触发 |
| 动态图标重制（2027-01-02，无头 Chrome + 页面实拍） | `/icons/dynamic.svg` 换成参考图同款描边风车（4 个子路径各 1 段 `A4.99 4.99` 弧，`fill="none"`、`stroke-width="1.5"`、圆头）；`ICON_REV` 递增到 `20270102-3`；页签 16.9px 下渲染正常（实拍确认），与参考图 160px 并排比对形状一致 |
| 真实账号接口冒烟（2027-01-02） | `/api/video` 返回标题 / 简介 / 分P / 9 个标签；`/api/comments?sort=hot` 20 条（总数 240），游标第 2 页 20 条无重复；`sort=new` 20 条；`/api/replies` 正常；`/api/settings` 读写成功，在 `Bilibili_Config.json` 副本上确认只改 `fontSize`/`opacity` 且注释与 cookie 原样保留 |
| 窗口自动缩放（隐藏桌面真实 PotPlayer 实例，`GeometryKeeper` + 真实 Win32 窗口钩子） | 通过：`find_main_window` 由列表窗口找到主窗口（类 `PotPlayer64`）；工作区 `[3840,1484,5760,2516]`。主窗口 1127×634、列表 431×641 起步；主窗口平移 (+100,+60) 时 PotPlayer 自己把列表同步平移（看护不再重复移动）；主窗口放大到 1427×784 后列表变为 546×793 且左偏移按比例（4420→3883，即 4420−(424/1127)×1427）；主窗口缩回 1127×634 后列表精确回到 `3996,1711,4427,2352`；关闭自动缩放后再放大主窗口，列表保持不动 |

## 已知限制

- 窗口自动缩放由 relay 的窗口看护实现（PotPlayer 原生只跟随平移、不跟随缩放）：需要本地服务在运行（即通过 PotPlayer 打开列表页），按显示器工作区夹取，不修改 PotPlayer 自己保存的窗口位置设置。

- 依赖 PotPlayer 未公开的内部行为（「直播/VOD 列表」窗口、`CastListNavUrl`、`potPlayer.video-click`、`HostExecuteProgram`），PotPlayer 升级可能失效。
- 列表页服务的生命周期跟随 PotPlayer：PotPlayer 在就活着（无时长上限），PotPlayer 退出约 5 秒后自动退出。手动运行 `relay.cli browse-serve` 时不带 `--watch-process`，按空闲 300 秒退出。
- 列表窗口的地址来自 PotPlayer 自己记住的 `CastListNavUrl`（F8 不会重新调用脚本），所以 `install-browser` 必须把它指到本地页；若服务恰好在 PotPlayer 运行期间被杀掉，重新按 F8 时页面会连不上，重启 PotPlayer 即可恢复。
- 相关视频在播放面板的「相关」页签里，针对当前播放的视频请求 `archive/related`（不再依赖「最近播放过」的 BV）。话题 / 标签的点击走本地页的全站视频搜索（B 站的独立话题页未实现）。
- 不读取 WebView2 里的 B 站 Cookie：登录态完全由 relay 的专用会话提供，页面只调用本地服务的 `/api/*`。
