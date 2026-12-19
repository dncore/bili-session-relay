# Bilibili Session Relay

为 **PotPlayer 的独立 B 站会话**做后台维护：使用专用浏览器配置里的登录态检查续期条件，按 B 站网页流程更新 Cookie，再把**已确认**的 Cookie 同步给已安装的 PotPlayer B 站解析插件。

本项目是净室重写的**会话维护和设置同步工具**，不是播放器或解析器。它不包含、不复制 `chen310/BilibiliPotPlayer` 的解析代码，也不修改其脚本；用户仍需单独安装该插件。播放、SVP 插帧仍由 PotPlayer / SVP 完成。

## 感谢原作者

感谢 **chen310** 的 [BilibiliPotPlayer](https://github.com/chen310/BilibiliPotPlayer)，为本项目提供了兼容目标的背景。致谢不表示原作者认可本项目。  
Web 接口流程参考社区 [bilibili-API-collect 的 Cookie 刷新说明](https://github.com/pskdje/bilibili-API-collect/blob/main/docs/login/cookie_refresh.md)；挑战在当前官方站点页面上由 B 站自己的 WASM 脚本计算。详见 [净室范围](docs/CLEAN-ROOM.md)。

## 已实现并在本机验证

- 用专用 Chrome 配置手动扫码登录；不读取日常 Chrome 的 Cookie。
- 查询 B 站是否要求刷新；`refresh=false` 时不轮换 token。
- 当需要刷新时：保存 intent → 从当前官方页面获得一次性挑战 → 交换 Cookie 和 `refresh_token` → 用旧 token 和新 Cookie 确认 → 确认后才提交和同步。
- 响应丢失时保留 pending，下一次只核对浏览器实际状态和已保存记录，不盲目重发换票。加密存档使用当前 Windows 用户的 DPAPI；目录 ACL 限制给当前用户和 SYSTEM。
- 只替换 `Bilibili_Config.json` 的 `cookie`，保留其余文本和设置；首次修改前在当前用户数据目录留一份备份。配置采用原子写入。
- Windows 计划任务 `BiliSessionRelay-Maintain`：登录时及每 4 小时运行一次；无窗口维护，不依赖 PotPlayer 一直开着。

**本机验证记录（2026-12-20）：** 专用登录态状态有效，`maintain` 连续返回 `ready` / `generation=0`；实际挑战页返回 200 和 32 字节临时挑战；同步后的设置使 PotPlayer 实际打开了 B 站测试投稿，SVP 日志显示 1080p 25 fps → 60 fps。真实退出/登录失效会需要重新扫码；**服务端当时返回 `refresh=false`，因此真正的一次到期轮换尚待实际触发**，其状态机、失败保持与确认边界由离线测试覆盖。

## 本机使用

依赖 Python 3.9+、Chrome 和已安装的 PotPlayer B 站插件。环境在本项目 `.venv`：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m relay.cli status
.\.venv\Scripts\python.exe -m relay.cli maintain
```

默认数据目录为 `%LOCALAPPDATA%\BiliSessionRelay`。`maintain` 会自动找到 PotPlayer 的 `Bilibili_Config.json` 并同步；也可用 `--config <路径>` 指定，或 `--no-sync` 只维护会话。

首次使用或登录过期后，打开**专用**浏览器扫码，成功后自动关闭并初始化/同步：

```powershell
.\.venv\Scripts\python.exe -m relay.cli login
```

已有失效记录时明确要求替换（旧加密存档先备份）：`login --relogin`。

安装/重新注册自动维护任务：

```powershell
pwsh -NoProfile -File .\tools\install-maintenance-task.ps1
Start-ScheduledTask -TaskName BiliSessionRelay-Maintain
Get-ScheduledTaskInfo -TaskName BiliSessionRelay-Maintain
```

卸载任务（不删除会话数据）：`Unregister-ScheduledTask -TaskName BiliSessionRelay-Maintain -Confirm:$false`。运行日志位于 `%LOCALAPPDATA%\BiliSessionRelay\logs`，仅状态摘要，不含 Cookie 或令牌。

## 边界

自动维护依赖当前 Windows 用户已登录且机器运行；关机期间无法执行，下次登录时检查。PotPlayer 在同步时已打开，可能仍使用启动时读到的设置；若当前播放报文显示未登录，应重新打开 PotPlayer 或重新从浏览器调用它。上游插件负责解析及接受设置，不包含在这个项目里。B 站接口变化、账号被强制下线或需要重新验证时，只能重新扫码。不要在仓库或日志中保存真实 Cookie；上游插件本身仍使用它所要求的明文配置格式，这是本地敏感文件。