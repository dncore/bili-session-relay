# Bilibili Web 会话维护 · 开发中

这是一个**独立重写的 B 站网页会话维护原型**。它不是原插件仓库的 Fork，不包含原播放解析脚本。目标是维护独立的 B 站网页会话并交给播放器使用；不复制日常 Chrome 的登录凭证。

> 尚未完成真实账号轮换、PotPlayer 回写与播放验证。**不能直接替代现有插件。** 当前是本地草稿，未公开推送。

## 感谢原作者

感谢 **chen310** 在 [BilibiliPotPlayer](https://github.com/chen310/BilibiliPotPlayer) 为 PotPlayer 和 B 站用户所做的工作。该项目是兼容目标的背景，不作为本仓库实现来源；致谢不表示原作者认可本原型。

## 范围与验证

本项目重写会话检查、刷新和同步边界，不包含播放解析、清晰度、弹幕或 PotPlayer 播放器实现。现有离线状态测试与 DPAPI 验证不代表真实站点换票已经成功。

[净室范围说明](docs/CLEAN-ROOM.md) · [Web 接口公开资料](https://github.com/pskdje/bilibili-API-collect/blob/main/docs/login/cookie_refresh.md)

## 运行原型

Windows 上准备 Chrome、Python 3.9+ 和 `requirements-dev.txt`；凭证通过当前登录用户 DPAPI 加密。

```powershell
python -m relay.cli login --base "$env:LOCALAPPDATA\BiliSessionRelay" --profile main
python -m relay.cli check --base "$env:LOCALAPPDATA\BiliSessionRelay" --profile main
python tests\test_state.py
```

`login` 打开专用浏览器配置，不要把 Chrome 用户目录、Cookie 或令牌写入项目。
