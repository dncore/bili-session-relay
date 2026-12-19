# Bilibili Session Relay

在 B 站网页点击 PotPlayer 悬浮按钮时，**先按需检查和续期专用 B 站会话，再把已确认的 Cookie 同步到 PotPlayer 的 B 站解析插件，最后启动 PotPlayer 播放**。PotPlayer 的播放、SVP4 Pro 插帧保持原样。

本项目不常驻、不轮询、不创建计划任务。专用无头 Chrome 只在一次点击触发的几秒内运行，操作完成后立即关闭。

## 工作流程

1. 原有 Greasy Fork 脚本（`chen310/BilibiliPotPlayer` 配套脚本）仍然只发出 `potplayer://当前页面地址`。
2. 本项目通过**用户级** `HKCU\Software\Classes\potplayer` 覆盖同一个协议入口；不改 HKLM、不改浏览器脚本，也不改 PotPlayer 安装目录里的 `.as`。
3. 每次点击都按需执行：
   - 打开专用 Chrome 配置，检查 B 站会话状态；
   - `refresh=false`：同步当前 Cookie；
   - `refresh=true`：使用官方页面挑战 → 交换 Cookie / `refresh_token` → 确认 → 只有确认成功后才提交并写入配置；
   - 若会话失效或没有记录：弹窗询问后打开专用 Chrome 窗口扫码，成功后自动继续播放；
   - **只有会话已确认且 `Bilibili_Config.json` 同步成功**，才把目标地址交给 `PotPlayerMini64.exe`。续期或同步失败时不会拿过期 Cookie 强行启动播放。
4. 非 B 站 `http(s)` 地址直接转发给 PotPlayer，保持原协议兼容。
5. 连续快速点击时通过系统互斥量串行处理，避免两个进程同时写同一 Chrome 配置或换票。

## 感谢原作者

感谢 **chen310** 的 [BilibiliPotPlayer](https://github.com/chen310/BilibiliPotPlayer)，为本项目提供了兼容目标的背景。致谢不表示原作者认可本项目。
Web 接口流程参考社区 [bilibili-API-collect 的 Cookie 刷新说明](https://github.com/pskdje/bilibili-API-collect/blob/main/docs/login/cookie_refresh.md)；挑战在当前官方站点页面上由 B 站自己的 WASM 脚本计算。详见 [净室范围](docs/CLEAN-ROOM.md)。

## 已实现并在本机验证

- 专用 Chrome 配置手动扫码登录；不读取日常 Chrome 的 Cookie。
- 查询 B 站是否要求刷新；`refresh=false` 时不轮换 token。
- 需要刷新时：保存 intent → 从当前官方页面获得一次性挑战 → 交换 Cookie 和 `refresh_token` → 用旧 token 和新 Cookie 确认 → 只有确认成功才提交和同步。响应丢失时保留 pending，下一次只核对浏览器实际状态和已保存记录，不盲目重发换票。
- 加密存档使用当前 Windows 用户的 DPAPI；数据目录 ACL 限制给当前用户和 SYSTEM。
- 只替换 `Bilibili_Config.json` 的 `cookie`，保留其余文本和设置；首次修改前在用户数据目录留备份。配置采用原子写入。
- 用户级协议入口：`install-handler` 安装前完整备份已有 `HKCU\Software\Classes\potplayer`（如果有），`uninstall-handler` 可精确恢复；不改 HKLM、无需管理员。
- 无窗口协议入口使用 `.venv` 的 `pythonw.exe` 和短生命周期脚本；失败时通过本地提示框说明原因。
- **不安装 Windows 计划任务，也没有低频检查或常驻进程。**

**本机验证记录（2026-12-20）：** 专用登录态有效，`status` 返回 `authenticated / refresh=false`；实际挑战页返回 200 和 32 字节临时挑战；同步后的配置曾使 PotPlayer 实际打开 B 站测试投稿，SVP 日志显示 1080p 25 fps → 60 fps。按需入口已用真实会话 + 无害替身播放器验证 `pythonw` 协议入口的“检查 → 同步 → 启动”顺序（退出码 0、无阻塞弹窗）；HKCU 临时测试协议验证 ShellExecute 参数传递，`AssocQueryStringW` 确认 `potplayer` 指向本入口。**服务端当时返回 `refresh=false`，因此真正的一次到期轮换尚待实际触发**，其状态机、失败保持与确认边界由离线测试覆盖。

## 安装与使用

依赖 Python 3.9+、Chrome、已安装的上游 PotPlayer B 站解析插件（含 `Bilibili_Config.json`）。项目环境使用 `.venv`：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

首次使用，先登录**专用** Chrome 配置（窗口扫码成功后自动关闭、写入配置并同步）：

```powershell
.\.venv\Scripts\python.exe -m relay.cli login
```

安装用户级 `potplayer://` 协议入口（只改当前用户，备份原有用户级覆盖）：

```powershell
.\.venv\Scripts\python.exe -m relay.cli install-handler
```

安装后，在 B 站页面点击原来的 PotPlayer 悬浮按钮即可。按钮触发后会有几秒的会话检查/同步延迟，随后 PotPlayer 打开播放。

如果 Chrome 仍直接打开 PotPlayer（缓存了旧协议处理器），**完全退出并重新打开 Chrome** 后再试。如果会话已过期，点击按钮会弹出重新登录提示；选择“是”后在专用 Chrome 窗口扫码，完成后会自动继续播放。

已有失效记录时从终端明确重新登录（旧加密存档先备份）：

```powershell
.\.venv\Scripts\python.exe -m relay.cli login --relogin
```

## 诊断与卸载

手动查看登录状态（同样临时启动专用无头 Chrome）：

```powershell
.\.venv\Scripts\python.exe -m relay.cli status
```

`maintain` 保留为手动诊断命令；正常点击播放时入口内部已自动执行，**不需要也不应该设置定时任务**：

```powershell
.\.venv\Scripts\python.exe -m relay.cli maintain
```

查看最近按需运行状态（日志只含状态摘要，不含 URL、Cookie 或令牌）：

```powershell
Get-Content -LiteralPath "$env:LOCALAPPDATA\BiliSessionRelay\logs\on-demand.log" -Tail 10
```

卸载协议入口（恢复安装前备份的用户级设置；没有旧覆盖则移除 HKCU 覆盖，回落到原 HKLM 入口）：

```powershell
.\.venv\Scripts\python.exe -m relay.cli uninstall-handler
```

卸载不会删除会话数据、配置备份或 PotPlayer 插件。默认数据目录是 `%LOCALAPPDATA%\BiliSessionRelay`。

## 边界与前提

- **按需续期的边界**：只有点击播放时才检查续期，因此没有点击期间不会主动保活。如果长时间完全没有播放请求，B 站服务端使 `refresh_token` 本身失效，下一次点击只能重新扫码；本工具不承诺永不失效，也没有后台任务。
- **PotPlayer 正在运行时的配置加载**：上游插件把配置读入 PotPlayer 进程，上游 README 也说明修改配置文件后“可能都要重启 PotPlayer 才能生效”。本工具在启动 PotPlayer 前已写好配置；如果 PotPlayer 当时**已经打开**且仍提示未登录，请完全退出 PotPlayer 后再点击一次播放按钮。这是在不修改上游解析插件前提下的限制。
- `Bilibili_Config.json` 仍需以明文保存 Cookie（上游插件要求），是本地敏感文件；本项目只把加密存档放在 DPAPI 保护的 `credentials.vault`，日志不记录凭证。
- 上游插件负责解析、清晰度和媒体播放；SVP4 Pro 负责插帧。本仓库不包含解析器代码，也不修改浏览器脚本。
- 浏览器协议处理或 B 站接口变化时，可能需要更新本项目；账号被强制下线或需要额外验证时只能重新扫码。不要在仓库或日志中保存真实 Cookie。
