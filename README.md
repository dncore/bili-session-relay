# Bilibili Session Relay

在 B 站网页点击原版 PotPlayer 悬浮按钮时，**先按需检查和续期专用 B 站会话，再把已确认的 Cookie 同步给 PotPlayer 的 B 站解析插件，按需启动本地弹幕字幕助手，最后启动 PotPlayer 播放**。PotPlayer 的播放、SVP4 Pro 插帧保持原样。

本项目不常驻、不轮询、不创建计划任务。专用无头 Chrome 只在一次点击触发的几秒内运行，操作完成后立即关闭；本地弹幕助手只在一次 B 站点击期间短暂启动，空闲后自动退出。

## 它解决什么问题

上游 `chen310/BilibiliPotPlayer` 的 PotPlayer 插件从本地 `Bilibili_Config.json` 的 `cookie` 字段读取登录态。这个 Cookie 是复制出来的独立会话：不经常从 PotPlayer 播放 B 站时，它可能逐渐失效，网页版日常登录不会替这份副本续期。

本项目的做法是：**把续期放到每次外播的入口处**。不播放时不打扰系统；一旦点击播放，就先确认专用会话、必要时按 B 站网页流程换票，再写配置、启动播放器。

它不是：

- 不是播放器，也不解析视频清晰度或媒体地址；弹幕由本地转换成 ASS/SRT 字幕后交给 PotPlayer 渲染；
- 不修改上游 `MediaPlayParse - Bilibili.as`，也不修改油猴脚本；
- 不读取或修改日常 Chrome 配置里的 Cookie；
- 不提供后台保活，不承诺长时间完全不播放后仍不失效。

## 原理机制

### 总流程

```text
B 站网页上的原版 Greasy Fork 脚本
  │  发出 potplayer://当前页面地址（只含 URL，不含 Cookie）
  ▼
HKCU\Software\Classes\potplayer（当前用户级协议入口）
  │  pythonw.exe 调用 tools\potplayer_handler.py
  ▼
relay open-url
  ├─ 单实例互斥锁，校验并分类 URL
  ├─ 临时启动专用无头 Chrome（专用用户目录）
  │    ├─ refresh=false：读取当前 Cookie（若官方页面已自行换票则核对后采纳）
  │    └─ refresh=true：持久化 intent → 打开官方 correspond 页面换票/确认 → 核对提交
  ├─ 原子写入 Bilibili_Config.json 的 cookie 字段（被运行中的 PotPlayer 占用时回退为带备份的原地写）
  ├─ 如配置启用本地弹幕：启动 127.0.0.1 短生命周期字幕服务（空闲自动退出）
  └─ 确认且同步成功后启动 PotPlayerMini64.exe <原播放地址>
       ├─ 上游 Bilibili 插件解析媒体
       └─ 弹幕/字幕请求本地 /subtitle → ASS/SRT → PotPlayer 渲染 → SVP4 Pro 插帧
```

### 1. 协议入口：如何接管点击

原版 [Greasy Fork 脚本](https://greasyfork.org/zh-CN/scripts/461800-bilibilipotplayer) 只做一件事：把当前页面地址拼成 `potplayer://https://www.bilibili.com/...` 并打开。**它不在 URL 中传递 Cookie。**

`install-handler` 在 `HKCU\Software\Classes\potplayer\shell\open\command` 注册当前用户级入口，调用本仓库的 `.venv\Scripts\pythonw.exe` 和 `tools\potplayer_handler.py "%1"`。Windows 优先使用 HKCU，因此：

- 不改系统级 `HKLM\Software\Classes\potplayer`，不需要管理员权限；
- 不改 PotPlayer 安装目录、不改浏览器脚本；
- `uninstall-handler` 会恢复安装前备份的 HKCU 覆盖；若安装前没有 HKCU 覆盖，则删除覆盖并回落到原 HKLM 的 PotPlayer 直接入口。

### 2. URL 处理与安全边界

入口只接受 `http(s)` 地址，也接受外面包了一层 `potplayer://` 的地址。会修复浏览器把 `https://` 规范化成 `https//` 的情况，保留分页 `p`、时间点 `t` 等查询参数。

会被识别为 B 站目标并执行会话检查的域名：`bilibili.com` 及其子域名、`b23.tv`、`bili2233.cn`。会拒绝伪造主机、用户信息（`user@host`）、带控制字符或反斜线的地址。非 B 站 `http(s)` 地址不做会话处理，原样转发给 PotPlayer；非法协议不会启动播放器。

### 3. 按需浏览器和续期状态机

专用 Chrome 用户目录是 `%LOCALAPPDATA%\BiliSessionRelay\chromium`，与日常 Chrome 完全分开。正常点击时用无头模式临时启动，操作结束后关闭；需要登录时默认后台无头加载官方登录页，只弹一个小型二维码窗口；无法使用小窗或需要可见浏览器时回退到可见的专用窗口。

续期逻辑在 `relay/state.py` 和 `relay/browser_api.py`：

- 打开 B 站 `cookie/info`，只有拿到明确的 `code=0` 和布尔值 `refresh` 才算有效判断。
- `refresh=false`：核对当前浏览器账号和已保存记录一致后，读取最新 Cookie 快照和过期时间，更新本地记录并同步配置。如果专用浏览器里的 token 和核心 Cookie 已由 B 站官方页面自动换过一对，核对同账号且 `refresh=false` 后采纳新的一对并递增 `generation`；只换 token、Cookie 没跟着换则拒绝采纳。
- `refresh=true`：用 RSA-OAEP(SHA-256) 对 `refresh_<服务端 timestamp>` 生成官方路径 → **先把 in-flight intent 持久化为 pending** → 在专用浏览器打开官方 `/correspond/1/<path>`。当前官方页面是一个自刷新的 token-iframe 应用：它会自行请求 `/cookie/refresh`、把新 token 写入 `localStorage.ac_time_value`，随后请求 `/confirm/refresh`。本项目等待新 token 出现后重新读取 `cookie/info` 和 Cookie；只有账号匹配、token 与核心 Cookie 成对变化、且状态明确为 `refresh=false`，才提交新记录并递增 `generation`。
- 如果官方页面换票中途中断，pending 保留；下一次点击只核对专用浏览器实际状态和本地记录，不盲目重发。若确认浏览器状态完全未改变，则清除 pending 以便重试。失败或状态不明时不会把半套 Cookie 交给 PotPlayer。
- 登录记录不存在、已失效或被撤销时：命令入口会弹窗询问，选择“是”后默认弹出小型二维码窗口（后台专用无头 Chrome 加载官方登录页）；如果小窗不可用则回退到可见专用 Chrome 窗口。扫码并确认成功后自动继续同步和播放；选择“否”则不启动播放器。终端里可用 `login --relogin` 明确重登，或用 `login --browser-window` 直接走可见窗口。
- 快速连点由跨进程互斥量串行化，防止两个进程同时写 Chrome 配置或同时换票。

### 4. Cookie 如何进入 PotPlayer

浏览器点击入口本身不向 PotPlayer 传 Cookie。续期成功或状态为 `current` 后，`relay/potplayer.py` 读取 PotPlayer 的 `Bilibili_Config.json`：

- 默认自动查找 `%ProgramFiles%\DAUM\PotPlayer\Extension\Media\PlayParse\Bilibili_Config.json`，也支持 `%ProgramFiles(x86)%`、环境变量 `BILI_POTPLAYER_CONFIG` 或 `--config`；
- 只替换唯一一个 `"cookie"` 字段，校验更新前后其它配置完全一致，不重写其它设置；
- 首次修改前把原始文件备份到 `%LOCALAPPDATA%\BiliSessionRelay\backups\Bilibili_Config.initial.json`；启用弹幕前另存 `Bilibili_Config.before-danmaku.json`；
- 先写临时文件再原子替换；`cookie` 不变时不写盘，返回 `unchanged`。如果 PotPlayer 正在运行并占用了配置文件导致无法替换，则回退为带原始备份的原地写入；正在播放的旧进程可能仍使用旧配置，需要重启 PotPlayer 才读取新设置。

只有结果同时满足“会话已确认”和 `sync` 为 `updated` 或 `unchanged`，才会启动 PotPlayer。配置不存在、格式不支持、写盘失败或续期不明确时，一律不启动，避免拿过期 Cookie 播放。

启动目标同样可配置：默认 `%ProgramFiles%\DAUM\PotPlayer\PotPlayerMini64.exe`，也支持 `%ProgramFiles(x86)%` 或环境变量 `BILI_POTPLAYER_EXE`。启动使用参数数组且不经过 shell。

### 5. 本地弹幕和字幕（可选）

原版 B 站插件已经内置弹幕轨和字幕轨支持，本项目不修改它的 `.as`，而是复用它的 `Bilibili_Config.json`：

- `install-danmaku` 只把 `danmaku.enable` 设为 `true`、把 `danmaku.server` 指向 `http://127.0.0.1:47291`，并保留字体、字号、透明度、显示区域、停留时间等原设置。首次修改前备份为 `%LOCALAPPDATA%\BiliSessionRelay\backups\Bilibili_Config.before-danmaku.json`。
- 浏览器点击 `open-url` 在会话确认、Cookie 同步成功后，如果检测到配置启用的是本地弹幕服务，就临时启动 `tools/danmaku_server.py`。它只监听 `127.0.0.1`，默认空闲 120 秒或最长 30 分钟后自动退出；它不是 Windows 服务、计划任务或常驻守护进程。
- 原版插件解析视频时按原约定请求 `GET /subtitle?font=...&font_size=...&alpha=...&display_area=...&duration_marquee=...&duration_still=...&cid=<cid>`。本地服务按 `cid` 请求 B 站公开弹幕 XML（`api.bilibili.com/x/v1/dm/list.so?oid=<cid>`，失败时尝试 `comment.bilibili.com/<cid>.xml`），解析 `<d p="...">`，在同一进程内独立排版并返回 ASS 文本。请求不携带 Cookie。
- 支持普通滚动弹幕（模式 1/2/3，模式 6 按普通滚动显示）、顶部/底部固定弹幕（5/4）和颜色/字号；按屏幕宽度估算弹幕宽度并分配轨道，避免同一轨道重叠，超出可用轨道的弹幕会被丢弃以保持可读性；高级/脚本模式 7/8/9 跳过。显示区域由 `displayArea` 控制（默认保留下方 20% 给播放器界面）。
- 官方 CC 字幕也复用它原有的 `/subtitle?url=<官方字幕 JSON URL>` 约定：本地服务只允许 `*.hdslb.com`、`*.bilibili.com`、`*.bilibili.cn` 的 HTTPS 地址，把官方 JSON 字幕转换为 SRT 返回，避免成为任意 URL 代理。
- 下载的弹幕 XML 缓存到 `%LOCALAPPDATA%\BiliSessionRelay\cache\danmaku\`（默认 6 小时），避免重复点播同一视频时反复请求。
- 直接按 `Ctrl+U` 在 PotPlayer 里输入 B 站链接（不经过浏览器按钮）时，临时服务不会被 `open-url` 拉起；可以在另一个终端运行 `relay.cli danmaku-serve` 临时启动（同样空闲退出），或直接用浏览器按钮播放。

### 6. 凭证、日志和运行痕迹

- `%LOCALAPPDATA%\BiliSessionRelay\credentials.vault`：当前 Windows 用户 DPAPI 加密的会话存档，保存账号、Cookie 快照、`refresh_token`、pending intent 和 generation；目录 ACL 限制给当前用户和 SYSTEM。
- `%LOCALAPPDATA%\BiliSessionRelay\chromium`：专用 Chrome 用户目录（自有 Cookie 和 `localStorage`），不是日常 Chrome。
- `%LOCALAPPDATA%\BiliSessionRelay\backups`：首次同步前的配置备份、显式重登前的加密存档备份。
- `%LOCALAPPDATA%\BiliSessionRelay\logs\on-demand.log`：只记录时间、退出码、状态、generation、sync、是否启动，不记录 URL、Cookie 或令牌。
- `Bilibili_Config.json`：上游插件要求它包含明文 Cookie，这是本地敏感文件；仓库、日志和 README 都不包含真实凭证。

### 7. 为什么没有常驻任务

本项目不安装 Windows 计划任务，不注册开机启动项，不启动后台守护进程，也没有定时器、轮询或低频检查。`open-url` 每次只做一件事：按需检查/续期当前会话、同步配置、按需启动弹幕助手，然后退出。即使专用 Chrome 在检查时短暂运行，也在操作结束后关闭（手动登录窗口在扫码完成后关闭）；本地弹幕助手也只随一次播放请求启动，并在空闲或达到最大生命周期后自行退出。

## 安装教程

### 前置条件

- Windows 10/11，已安装 Google Chrome；默认在 `C:\Program Files\Google\Chrome\Application\chrome.exe`，其它位置可用环境变量 `BILI_BROWSER_PATH` 指定。
- Python 3.9 或更高版本（建议使用自带 Tkinter 的官方发行版）；终端可用 `python --version` 检查。缺少 Tk 时，扫码小窗会自动回退为可见的专用 Chrome 窗口。
- 已安装 PotPlayer 和上游 [chen310/BilibiliPotPlayer](https://github.com/chen310/BilibiliPotPlayer) 插件。把上游 `Media/PlayParse` 下的 `MediaPlayParse - Bilibili.as`、`MediaPlayParse - Bilibili.ico`、`Bilibili_Config.json` 放到 `%ProgramFiles%\DAUM\PotPlayer\Extension\Media\PlayParse\`，然后在 PotPlayer 的 `F5 → 扩展功能 → 媒体播放列表/项目 → Bilibili → 账户设置` 中填写该 `Bilibili_Config.json` 的完整路径。若安装或修改配置后不生效，先重启 PotPlayer。
- 已在 Chrome 安装 Tampermonkey 和原版 [Greasy Fork 脚本](https://greasyfork.org/zh-CN/scripts/461800-bilibilipotplayer)，并确认 B 站页面能显示 PotPlayer 悬浮按钮。本项目的安装不需要修改它。

### 1. 获取代码并打开终端

```powershell
cd $HOME\github
git clone https://github.com/dncore/bili-session-relay.git
cd bili-session-relay
```

如果使用 ZIP 下载，解压后在包含 `relay\cli.py` 的目录打开 PowerShell。下文命令都假设当前目录就是仓库根目录。

### 2. 创建虚拟环境并安装依赖

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

本项目使用已安装的 Chrome，不需要额外执行 `playwright install`。

### 3. 首次登录“专用”B 站会话

```powershell
.\.venv\Scripts\python.exe -m relay.cli login
```

默认会打开一个约 380×570 的**小型扫码窗口**，后台由专用无头 Chrome 加载 B 站官方登录页。窗口只显示官方页面生成的二维码，不会打开完整 Chrome 或浏览器标签页。请用手机哔哩哔哩 App 扫描这个小窗里的二维码，并在手机上确认登录；成功后小窗自动关闭，会话写入 DPAPI 存档，并把 Cookie 同步到 PotPlayer 的 `Bilibili_Config.json`。

小窗按钮说明：

- **刷新二维码**：重新加载官方登录页并获取新的二维码；二维码过期时也会自动尝试刷新。
- **打开浏览器窗口**：放弃小窗，改用旧的可见专用 Chrome 窗口完成登录（适合官方登录页风控要求可见浏览器时）。
- **取消 / 关闭小窗**：取消本次登录，不修改已有会话。

如果专用配置里已经有有效登录态，`login` 会核验后直接复用，不显示二维码小窗。成功输出应类似：

```json
{"exit": 0, "state": "ready", "generation": 0, "sync": "updated"}
```

如果希望直接使用可见的专用 Chrome 窗口（不走无头二维码小窗），可显式运行：

```powershell
.\.venv\Scripts\python.exe -m relay.cli login --browser-window
```

如果无头登录页没有出现可用二维码（例如官方页面改版或风控要求可见窗口），程序会自动关闭无头页面并回退到 `--browser-window` 的可见窗口模式。

`sync` 也可能是 `unchanged`（配置里已经是同一份 Cookie）。如果显示 `sync-failed` 且 `sync` 为 `config-not-found`，检查上游插件和 `Bilibili_Config.json` 是否已按前置条件安装；路径特殊时加 `--config "D:\你的路径\Bilibili_Config.json"`。

### 4. 安装当前用户的 `potplayer://` 协议入口

```powershell
.\.venv\Scripts\python.exe -m relay.cli install-handler
```

成功输出类似：

```json
{"exit": 0, "state": "installed", "key": "HKCU\\Software\\Classes\\potplayer", "previous": "none"}
```

这一步只写当前用户注册表并备份原有 HKCU 覆盖（如果有），不需要管理员权限。可用下面的命令确认入口指向本仓库：

```powershell
Get-ItemProperty 'HKCU:\Software\Classes\potplayer\shell\open\command'
```

### 5. 启用本地弹幕字幕（可选）

```powershell
.\.venv\Scripts\python.exe -m relay.cli install-danmaku
```

成功输出类似：

```json
{"exit": 0, "state": "danmaku-installed", "server": "http://127.0.0.1:47291", "sync": "updated"}
```

这一步只改 `Bilibili_Config.json` 的 `danmaku.enable` 和 `danmaku.server`，Cookie、字体、字号等其它设置保持原样，首次修改前会在 `%LOCALAPPDATA%\BiliSessionRelay\backups` 留下 `Bilibili_Config.before-danmaku.json`。如果 PotPlayer 已经打开，请重启 PotPlayer 让它重新读取 `danmaku.server`。如果你不需要弹幕，可以跳过这一步；之后也可随时执行 `uninstall-danmaku` 恢复原设置。

### 6. 验证并开始使用

```powershell
.\.venv\Scripts\python.exe -m relay.cli status
```

预期包含 `"state": "authenticated"`、`"token_present": true`、`"cookie_present": true`；`"refresh"` 为浏览器返回的当前布尔值。

如果 Chrome 当前已经打开并在使用旧的协议处理器，**完全退出 Chrome 后重新打开**，再进入 B 站页面，点击原来的 PotPlayer 悬浮按钮。你会先看到几秒钟的会话检查/同步延迟，然后 PotPlayer 打开视频。第一次点击后可以查看运行记录：

```powershell
Get-Content -LiteralPath "$env:LOCALAPPDATA\BiliSessionRelay\logs\on-demand.log" -Tail 10
```

正常应看到 `"exit": 0`、`"state": "ready"`、`"launched": true`；启用本地弹幕后还会出现 `"danmaku": "started"`（复用已有服务时为 `"running"`）。本地弹幕服务会在播放请求后短暂运行，空闲约 2 分钟后自动退出。

### 7. 升级或移动仓库后重新注册入口

如果仓库目录、`.venv` 或入口脚本位置发生变化，重新运行 `install-handler` 即可。重装会保留首次安装前备份的用户级协议设置，不会覆盖原始备份。

## 日常使用与故障排查

| 现象 / 输出 | 处理 |
| --- | --- |
| 点击按钮后直接打开 PotPlayer，没有几秒检查延迟 | 检查 `install-handler` 是否成功、上面注册表命令是否指向 `tools\potplayer_handler.py`；完全退出并重开 Chrome。 |
| 弹窗提示需要重新登录 | 点击“是”，默认弹出小型扫码窗口：用手机哔哩哔哩 App 扫码并在手机上确认，完成后会自动继续播放；也可在终端运行 `login --relogin`。如果小窗没有出现，程序会自动回退到可见专用 Chrome 窗口。 |
| `login-required` / `expired` / `authorization-revoked` | 专用会话已失效或被撤销，需要重新扫码；`login --relogin` 会先备份旧加密存档。 |
| `pending` / `unconfirmed` / `verify-confirmed` | 上次续期未完成或确认响应丢失。等待几秒后再次点击，让下一次按需运行核对并继续确认；不要同时打开多个登录窗口。 |
| `status-unconfirmed` | 网络或 B 站接口暂时不可用，检查网络后重试。 |
| `sync-failed` / `config-not-found` | 找不到 `Bilibili_Config.json`，确认上游插件已安装，或用 `--config` 指定。 |
| `player-unavailable` | 找不到 `PotPlayerMini64.exe`，确认安装位置或设置 `BILI_POTPLAYER_EXE`。 |
| `browser-unavailable` | 找不到 Chrome，确认路径或设置 `BILI_BROWSER_PATH`。 |
| `busy` | 另一个点击请求正在处理会话，等它完成后再点击。 |
| PotPlayer 已打开，但提示未登录 | 上游解析插件可能缓存了启动时读取的配置。完全退出 PotPlayer 后再点击一次播放按钮。 |
| 长时间没有点过播放，之后提示失效 | 按需模式不会后台保活；服务端可能已让 `refresh_token` 本身过期，需要执行一次 `login --relogin`。 |
| `refresh=false` 或 `sync=unchanged` | 正常。前者表示 B 站当前不要求轮换；后者表示配置已经是目标 Cookie，无需重写。 |
| 视频能播放但没有弹幕 | 确认已执行 `install-danmaku`，配置中 `danmaku.enable=true`、`danmaku.server=http://127.0.0.1:47291`；完全退出并重启 PotPlayer（上游插件在启动时读取配置）。查看 `on-demand.log` 是否有 `"danmaku": "started"`。直接 `Ctrl+U` 播放时需手动运行 `danmaku-serve`。 |
| 想调整弹幕字号、透明度或显示区域 | 修改 `Bilibili_Config.json` 的 `danmaku.fontSize`、`opacity`、`displayArea`、`stayTime`（0.0~1.0），保存后重启 PotPlayer。 |
| 弹幕显示不全或高级弹幕不显示 | 默认按轨道避让，轨道满时为保证可读性会跳过部分弹幕；模式 7/8/9 高级/脚本弹幕会被跳过。 |
| `danmaku: "unavailable"` | 本地 47291 端口可能被占用且没有可用备用端口，或配置启用的是本地服务但启动失败；可运行 `relay.cli danmaku-serve --port 47291` 手动启动排查。视频播放本身不会被弹幕失败阻塞。 |
| `rotation-refused` | 官方换票页面结构或时间戳不可用，或者专用浏览器当前会话已经变化；等待片刻再点一次。若持续出现，检查是否有其它程序同时操作专用会话，必要时重新扫码。 |
| 小窗中没有二维码 / 一直是“正在获取二维码…” | 点“打开浏览器窗口”，或关闭后运行 `login --browser-window`。无头模式下官方页面若触发额外风控，可见窗口更稳。 |
| 手机扫码后长时间没有反应 | 确认是在哔哩哔哩 App 中确认登录，而不是只完成扫描；过期后点“刷新二维码”。若仍无反应，点“打开浏览器窗口”重试。 |
| 小窗无法显示 / 缺少 Tk | 加 `--browser-window` 使用可见专用 Chrome；Windows 官方 Python 安装包默认包含 Tkinter。 |

### 手动诊断命令

```powershell
# 查看当前专用浏览器登录状态
.\.venv\Scripts\python.exe -m relay.cli status

# 手动执行一次状态检查/续期/配置同步；正常点击时入口已内部执行，不是定时任务
.\.venv\Scripts\python.exe -m relay.cli maintain

# 已登录但只重新导出已确认的 Cookie 到配置
.\.venv\Scripts\python.exe -m relay.cli export

# 显式重新扫码，旧加密存档先备份（默认小型二维码窗口）
.\.venv\Scripts\python.exe -m relay.cli login --relogin

# 强制使用可见的专用 Chrome 窗口扫码（不使用无头二维码小窗）
.\.venv\Scripts\python.exe -m relay.cli login --browser-window

# 手动启动本地弹幕字幕服务（直接按 Ctrl+U 播放时使用；空闲后自动退出）
.\.venv\Scripts\python.exe -m relay.cli danmaku-serve
```

常用参数：`--config <Bilibili_Config.json 路径>` 指定配置文件；`--base <目录>` 使用隔离的数据目录（诊断/测试）；`--no-sync` 只检查会话，不写 PotPlayer 配置；`--port <端口>` 指定本地弹幕服务端口。`maintain`/`export`/`danmaku-serve` 这些手动命令保留用于诊断或直接播放，**不需要也不应该为它们设置计划任务**。

## 卸载和回滚

```powershell
.\.venv\Scripts\python.exe -m relay.cli uninstall-handler
```

这会恢复安装前备份的用户级 `potplayer` 协议设置；如果安装前没有用户级覆盖，则删除 HKCU 覆盖，点击 `potplayer://` 回到原 HKLM 的 PotPlayer 直接入口。卸载命令不会删除会话存档、配置备份或 PotPlayer 插件。

只关闭并恢复弹幕配置（把 `danmaku.server` 和 `danmaku.enable` 恢复到启用前备份的值，**保留当前 Cookie**，不删除弹幕缓存）：

```powershell
.\.venv\Scripts\python.exe -m relay.cli uninstall-danmaku
```

如需彻底清除本项目数据，可在确认不再需要时手动删除 `%LOCALAPPDATA%\BiliSessionRelay`（其中含登录存档、专用 Chrome 目录、弹幕缓存、备份和日志）；删除前请确认不要影响其它 PotPlayer 配置。

## 边界与已知限制

- **按需续期的边界**：只有点击播放时才检查续期。长期完全没有播放请求时，服务端可能让刷新令牌本身失效，此时只能重新扫码；本工具不宣称永不失效，也没有后台保活。
- **PotPlayer 正在运行时的配置加载**：上游插件把配置读入 PotPlayer 进程，上游 README 也提示修改配置文件后可能需要重启 PotPlayer 才生效。本项目在启动 PotPlayer 前已写好配置；如果 PotPlayer 当时已经打开且仍提示未登录，请完全退出 PotPlayer 后再点一次。
- **官网页面的变化**：B 站现在把 `/correspond/1/<path>` 做成会自行换票和确认的 token-iframe 页面。本项目先记录 pending，再让官方页面完成操作，最后只核对并提交匹配的新 token/Cookie。如果官方页面行为再次改变，可能返回 `rotation-refused` 或 `unconfirmed`，需要更新项目；不会伪造成功状态。
- **无头扫码窗口的边界**：默认登录由后台无头专用 Chrome 打开 B 站官方登录页，再由本机 Tk 小窗显示官方二维码。二维码内容、扫码状态和手机确认全部由官方页面处理，本项目不读取或转交账号密码，也不模拟手机确认。若官方登录页改版、登录后出现额外验证或风控不接受无头浏览器，可点小窗“打开浏览器窗口”或使用 `login --browser-window`。
- **明文配置**：`Bilibili_Config.json` 是上游插件要求的本地敏感明文文件；本项目的加密存档不能替代它。请不要公开真实 Cookie。
- **弹幕范围和排版**：只支持点播视频的 B 站 XML 弹幕；直播弹幕未实现。高级/脚本模式 7/8/9 跳过；轨道满时部分弹幕会被跳过以避免重叠。弹幕只通过本地回环 HTTP 提供给 PotPlayer，Web 请求不携带账号 Cookie；官方 CC 字幕只代理白名单内 B 站 HTTPS 域名。
- **弹幕需要按需服务**：只有经过浏览器 PotPlayer 按钮触发 `open-url` 时才会自动拉起本地弹幕助手；直接 `Ctrl+U` 播放需要先手动运行 `relay.cli danmaku-serve`。弹幕助手空闲自动退出，不常驻。
- **责任边界**：上游插件负责 B 站解析、清晰度选择和播放；SVP4 Pro 负责插帧；本仓库负责按需会话维护、协议入口、设置同步和本地弹幕/字幕转换，不修改上游解析器。

## 验证记录与测试

- 离线测试（2026-12-27）：**80 个测试通过**。覆盖续期状态机（含官方页面换票 pending/提交/取消）、待确认与丢响应恢复、配置原子写入/锁文件回退与备份、URL 校验与域名防伪、启动顺序、弹幕 XML→ASS、官方字幕 JSON→SRT、本地 HTTP 接口、空闲退出、无头扫码状态分类/二维码 PNG 校验/防过期 Cookie 误判/Tk 小窗渲染（2 倍二维码 280×280）、跨线程互斥及 HKCU 备份/恢复。
- 本机实测（2026-12-27）：用 Python 3.11 重建 `.venv` 后全部测试通过；`status` 返回 `authenticated`。B 站服务端返回 `refresh=true` 时，专用浏览器打开官方 `/correspond/1/<path>` 后，观察到官方页面自行完成 `/cookie/refresh` 与 `/confirm/refresh` 并更新 token/Cookie；随后 `maintain` 按规则核对并采纳，返回 `ready`、`generation=1`、`sync=updated`。
- 本机弹幕实测：使用真实视频 `cid=137649199` 抓取公开 XML，得到 1190 条记录并转换为 854 条 ASS `Dialogue`；本地 `/subtitle` 返回 200、约 92 KB valid ASS。`pythonw` 协议入口用真实会话 + 无害替身播放器验证 `state=ready`、`launched=true`、`danmaku=started`，随后本地服务在空闲超时后自行退出；`AssocQueryStringW` 确认 `potplayer` 当前指向本项目入口。
- 本机轻量登录实测：在隔离的临时配置里启动 `relay.cli login --base <临时目录> --no-sync`，后台无头 Chrome 成功打开官方 `passport.bilibili.com/login` 并取得官方二维码 PNG（140×140）；本机 Tk 小窗正常出现（标题“B 站扫码登录 · Bilibili Session Relay”，窗口 381×571，二维码放大为 280×280）。通过窗口关闭事件取消后，进程退出码 3、输出 `login-cancelled`，窗口与无头浏览器均清理完毕。对已有有效会话的专用配置运行 `login`，会跳过二维码小窗，返回 `ready`、`generation=1`、`sync=updated`。另在隔离配置中等待真实二维码自然过期（约 185 秒）：页面文字变为“二维码失效 / 点击刷新”，状态分类为 `expired`；调用 `refresh_qr` 重新加载官方登录页后状态回到 `waiting` 并取得新的二维码 PNG。
- **验证边界**：默认登录页二维码在无头专用 Chrome 中已实测可见且可刷新；完整“手机扫描 → 手机上确认 → 登录返回”流程未在无头模式中实际用真实手机复测（这会要求再次扫码并替换当前仍有效的会话）。官方页面扫码确认以及旧可见 Chrome 窗口流程仍保留，并可通过“打开浏览器窗口”/`--browser-window` 使用。新官方换票代码分支由离线测试覆盖，且本机实际观察到官方页面完成一次换票并被 `maintain` 采纳。PotPlayer 当时正在播放用户自己的视频，未关闭它做弹幕画面目视验证；重启 PotPlayer 后生效。

## 感谢原作者

感谢 **chen310** 的 [BilibiliPotPlayer](https://github.com/chen310/BilibiliPotPlayer)，为本项目提供了兼容目标的背景。致谢不表示原作者认可本项目。

Web 接口流程参考社区 [bilibili-API-collect 的 Cookie 刷新说明](https://github.com/pskdje/bilibili-API-collect/blob/main/docs/login/cookie_refresh.md) 和当前官方 token-iframe 页面行为；弹幕/字幕接口参数兼容原版插件的 `danmaku.server` 约定，ASS/SRT 转换和排版为本项目独立实现。详见 [净室范围](docs/CLEAN-ROOM.md)。
