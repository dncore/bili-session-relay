# Bilibili Session Relay

在 B 站网页点击原版 PotPlayer 悬浮按钮时，**先按需检查和续期专用 B 站会话，再把已确认的 Cookie 同步给 PotPlayer 的 B 站解析插件，最后启动 PotPlayer 播放**。PotPlayer 的播放、SVP4 Pro 插帧保持原样。

本项目不常驻、不轮询、不创建计划任务。专用无头 Chrome 只在一次点击触发的几秒内运行，操作完成后立即关闭。

## 它解决什么问题

上游 `chen310/BilibiliPotPlayer` 的 PotPlayer 插件从本地 `Bilibili_Config.json` 的 `cookie` 字段读取登录态。这个 Cookie 是复制出来的独立会话：不经常从 PotPlayer 播放 B 站时，它可能逐渐失效，网页版日常登录不会替这份副本续期。

本项目的做法是：**把续期放到每次外播的入口处**。不播放时不打扰系统；一旦点击播放，就先确认专用会话、必要时按 B 站网页流程换票，再写配置、启动播放器。

它不是：

- 不是播放器，也不解析视频清晰度或媒体地址；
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
  │    ├─ refresh=false：读取当前 Cookie
  │    └─ refresh=true：挑战 → 换票 → 确认 → 提交
  ├─ 原子写入 Bilibili_Config.json 的 cookie 字段
  └─ 确认且同步成功后启动 PotPlayerMini64.exe <原播放地址>
       └─ 上游 Bilibili 插件解析 → PotPlayer 播放 → SVP4 Pro 插帧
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

专用 Chrome 用户目录是 `%LOCALAPPDATA%\BiliSessionRelay\chromium`，与日常 Chrome 完全分开。正常点击时用无头模式临时启动，操作结束后关闭；需要扫码时才打开可见窗口。

续期逻辑在 `relay/state.py` 和 `relay/browser_api.py`：

- 打开 B 站 `cookie/info`，只有拿到明确的 `code=0` 和布尔值 `refresh` 才算有效判断。
- `refresh=false`：核对当前浏览器账号和已保存记录一致后，读取最新 Cookie 快照和过期时间，更新本地记录并同步配置。
- `refresh=true`：在官方 B 站页面用官方 WASM 助手生成挑战页地址 → 打开 `/correspond/1/...` 读取一次性挑战 → **先把 in-flight intent 持久化为 pending** → 用 `csrf`、`refresh_csrf`、`refresh_token` 等字段请求交换 → 把新 `refresh_token` 写入专用浏览器的 `localStorage.ac_time_value` → 读取新 Cookie 快照 → 用旧 token 确认 → 只有服务端确认成功且新旧 Cookie/账号匹配，才提交新记录并递增 `generation`。
- 如果响应丢失或中途中断，pending 保留；下一次点击只核对专用浏览器实际状态和本地记录，不会盲目重发换票。失败或状态不明时不会把半套 Cookie 交给 PotPlayer。
- 登录记录不存在、已失效或被撤销时：命令入口会弹窗询问，选择“是”后打开专用 Chrome 窗口扫码，成功后自动继续同步和播放；选择“否”则不启动播放器。终端里可用 `login --relogin` 明确重登。
- 快速连点由跨进程互斥量串行化，防止两个进程同时写 Chrome 配置或同时换票。

### 4. Cookie 如何进入 PotPlayer

浏览器点击入口本身不向 PotPlayer 传 Cookie。续期成功或状态为 `current` 后，`relay/potplayer.py` 读取 PotPlayer 的 `Bilibili_Config.json`：

- 默认自动查找 `%ProgramFiles%\DAUM\PotPlayer\Extension\Media\PlayParse\Bilibili_Config.json`，也支持 `%ProgramFiles(x86)%`、环境变量 `BILI_POTPLAYER_CONFIG` 或 `--config`；
- 只替换唯一一个 `"cookie"` 字段，校验更新前后其它配置完全一致，不重写其它设置；
- 首次修改前把原始文件备份到 `%LOCALAPPDATA%\BiliSessionRelay\backups\Bilibili_Config.initial.json`；
- 先写临时文件再原子替换；`cookie` 不变时不写盘，返回 `unchanged`。

只有结果同时满足“会话已确认”和 `sync` 为 `updated` 或 `unchanged`，才会启动 PotPlayer。配置不存在、格式不支持、写盘失败或续期不明确时，一律不启动，避免拿过期 Cookie 播放。

启动目标同样可配置：默认 `%ProgramFiles%\DAUM\PotPlayer\PotPlayerMini64.exe`，也支持 `%ProgramFiles(x86)%` 或环境变量 `BILI_POTPLAYER_EXE`。启动使用参数数组且不经过 shell。

### 5. 凭证、日志和运行痕迹

- `%LOCALAPPDATA%\BiliSessionRelay\credentials.vault`：当前 Windows 用户 DPAPI 加密的会话存档，保存账号、Cookie 快照、`refresh_token`、pending intent 和 generation；目录 ACL 限制给当前用户和 SYSTEM。
- `%LOCALAPPDATA%\BiliSessionRelay\chromium`：专用 Chrome 用户目录（自有 Cookie 和 `localStorage`），不是日常 Chrome。
- `%LOCALAPPDATA%\BiliSessionRelay\backups`：首次同步前的配置备份、显式重登前的加密存档备份。
- `%LOCALAPPDATA%\BiliSessionRelay\logs\on-demand.log`：只记录时间、退出码、状态、generation、sync、是否启动，不记录 URL、Cookie 或令牌。
- `Bilibili_Config.json`：上游插件要求它包含明文 Cookie，这是本地敏感文件；仓库、日志和 README 都不包含真实凭证。

### 6. 为什么没有常驻任务

本项目不安装 Windows 计划任务，不注册开机启动项，不启动后台守护进程，也没有定时器、轮询或低频检查。`open-url` 每次只做一件事：按需检查/续期当前会话，然后退出。即使专用 Chrome 在检查时短暂运行，也在操作结束后关闭（手动登录窗口在扫码完成后关闭）。

## 安装教程

### 前置条件

- Windows 10/11，已安装 Google Chrome；默认在 `C:\Program Files\Google\Chrome\Application\chrome.exe`，其它位置可用环境变量 `BILI_BROWSER_PATH` 指定。
- Python 3.9 或更高版本，终端可用 `python --version` 检查。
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

会打开一个使用专用 Chrome 用户目录的窗口。请在**这个窗口**里扫码登录 B 站，不要在日常 Chrome 窗口操作。登录成功后窗口自动关闭，会话写入 DPAPI 存档，并把 Cookie 同步到 PotPlayer 的 `Bilibili_Config.json`。成功输出应类似：

```json
{"exit": 0, "state": "ready", "generation": 0, "sync": "updated"}
```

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

### 5. 验证并开始使用

```powershell
.\.venv\Scripts\python.exe -m relay.cli status
```

预期包含 `"state": "authenticated"`、`"token_present": true`、`"cookie_present": true`；`"refresh"` 为浏览器返回的当前布尔值。

如果 Chrome 当前已经打开并在使用旧的协议处理器，**完全退出 Chrome 后重新打开**，再进入 B 站页面，点击原来的 PotPlayer 悬浮按钮。你会先看到几秒钟的会话检查/同步延迟，然后 PotPlayer 打开视频。第一次点击后可以查看运行记录：

```powershell
Get-Content -LiteralPath "$env:LOCALAPPDATA\BiliSessionRelay\logs\on-demand.log" -Tail 10
```

正常应看到 `"exit": 0`、`"state": "ready"`、`"launched": true`。

### 6. 升级或移动仓库后重新注册入口

如果仓库目录、`.venv` 或入口脚本位置发生变化，重新运行 `install-handler` 即可。重装会保留首次安装前备份的用户级协议设置，不会覆盖原始备份。

## 日常使用与故障排查

| 现象 / 输出 | 处理 |
| --- | --- |
| 点击按钮后直接打开 PotPlayer，没有几秒检查延迟 | 检查 `install-handler` 是否成功、上面注册表命令是否指向 `tools\potplayer_handler.py`；完全退出并重开 Chrome。 |
| 弹窗提示需要重新登录 | 点击“是”，在专用 Chrome 窗口扫码，完成后会自动继续播放；或在终端运行 `login --relogin`。 |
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

### 手动诊断命令

```powershell
# 查看当前专用浏览器登录状态
.\.venv\Scripts\python.exe -m relay.cli status

# 手动执行一次状态检查/续期/配置同步；正常点击时入口已内部执行，不是定时任务
.\.venv\Scripts\python.exe -m relay.cli maintain

# 已登录但只重新导出已确认的 Cookie 到配置
.\.venv\Scripts\python.exe -m relay.cli export

# 显式重新扫码，旧加密存档先备份
.\.venv\Scripts\python.exe -m relay.cli login --relogin
```

常用参数：`--config <Bilibili_Config.json 路径>` 指定配置文件；`--base <目录>` 使用隔离的数据目录（诊断/测试）；`--no-sync` 只检查会话，不写 PotPlayer 配置。`maintain`/`export` 这些手动命令保留用于诊断，**不需要也不应该为它们设置计划任务**。

## 卸载和回滚

```powershell
.\.venv\Scripts\python.exe -m relay.cli uninstall-handler
```

这会恢复安装前备份的用户级 `potplayer` 协议设置；如果安装前没有用户级覆盖，则删除 HKCU 覆盖，点击 `potplayer://` 回到原 HKLM 的 PotPlayer 直接入口。卸载命令不会删除会话存档、配置备份或 PotPlayer 插件。

如需彻底清除本项目数据，可在确认不再需要时手动删除 `%LOCALAPPDATA%\BiliSessionRelay`（其中含登录存档、专用 Chrome 目录、备份和日志）；删除前请确认不要影响其它 PotPlayer 配置。

## 边界与已知限制

- **按需续期的边界**：只有点击播放时才检查续期。长期完全没有播放请求时，服务端可能让刷新令牌本身失效，此时只能重新扫码；本工具不宣称永不失效，也没有后台保活。
- **PotPlayer 正在运行时的配置加载**：上游插件把配置读入 PotPlayer 进程，上游 README 也提示修改配置文件后可能需要重启 PotPlayer 才生效。本项目在启动 PotPlayer 前已写好配置；如果 PotPlayer 当时已经打开且仍提示未登录，请完全退出 PotPlayer 后再点一次。
- **上游插件接口变化**：接口或插件格式变化可能导致续期或同步失败；本项目不会伪造成功状态，会停止启动并给出错误状态。
- **明文配置**：`Bilibili_Config.json` 是上游插件要求的本地敏感明文文件；本项目的加密存档不能替代它。请不要公开真实 Cookie。
- **责任边界**：上游插件负责 B 站解析、清晰度选择和播放；SVP4 Pro 负责插帧；本仓库只负责按需会话维护、协议入口和设置同步。

## 验证记录与测试

- 离线测试（2026-12-20）：43 个测试通过，覆盖续期状态机、待确认与丢响应恢复、配置原子写入与备份、URL 校验与域名防伪、启动顺序、非 B 站转发、跨线程互斥及 HKCU 备份与恢复。
- 本机实测：专用会话 `status` 返回 `authenticated / refresh=false`；实际挑战页返回 200 和 32 字节一次性挑战；`pythonw` 协议入口在真实会话下用无害替身播放器验证“检查 → 同步 → 启动”；用户级临时测试协议验证了系统传递参数；系统协议查询确认 `potplayer` 指向本项目入口。此前同一环境已验证同步后的配置能让 PotPlayer 打开 B 站测试投稿，SVP 日志显示 1080p 25 fps → 60 fps。
- **尚未实际触发**：B 站服务端当时始终返回 `refresh=false`，因此真正到期时的在线换票未在本机真实发生；完整状态机由离线测试覆盖。上游插件对正在运行中的 PotPlayer 是否即时重读配置也受其自身限制。

## 感谢原作者

感谢 **chen310** 的 [BilibiliPotPlayer](https://github.com/chen310/BilibiliPotPlayer)，为本项目提供了兼容目标的背景。致谢不表示原作者认可本项目。

Web 接口流程参考社区 [bilibili-API-collect 的 Cookie 刷新说明](https://github.com/pskdje/bilibili-API-collect/blob/main/docs/login/cookie_refresh.md)；挑战在当前官方站点页面上由 B 站自己的 WASM 脚本计算。详见 [净室范围](docs/CLEAN-ROOM.md)。
