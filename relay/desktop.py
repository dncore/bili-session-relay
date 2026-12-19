"""Small, local Windows feedback helpers used by the protocol entrypoint."""
from __future__ import annotations

import ctypes
import os
import sys

TITLE = "Bilibili Session Relay"
_SILENT_STATES = {"login-declined", "login-cancelled"}


def _message(text, style):
    if os.name != "nt":
        if sys.stderr is not None:
            print(text, file=sys.stderr, flush=True)
        return 1
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    function = user32.MessageBoxW
    function.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    return int(function(None, str(text), TITLE, int(style)))


def confirm_login():
    text = (
        "B 站专用会话需要重新登录。\n\n"
        "点击“是”会打开专用 Chrome 窗口；请在该窗口扫码登录。\n"
        "登录成功后会自动继续播放，原 Chrome 日常窗口不会受影响。"
    )
    return _message(text, 0x24 | 0x10000) == 6  # MB_YESNO | MB_ICONQUESTION | MB_SETFOREGROUND


def show_error_for(status):
    state = str(status.get("state") or "internal-error")
    if state in _SILENT_STATES:
        return
    sync = status.get("sync")
    if state == "sync-failed":
        if sync == "config-not-found":
            text = "找不到 PotPlayer 的 Bilibili_Config.json，本次没有启动 PotPlayer。\n\n请确认已安装 BilibiliPotPlayer 插件，或使用 --config 指定配置文件。"
        elif sync == "disabled":
            text = "当前调用禁用了 Cookie 同步，无法保证 B 站会话有效，本次没有启动 PotPlayer。"
        else:
            text = "写入 PotPlayer 的 Bilibili_Config.json 失败，本次没有启动 PotPlayer。\n\n请检查文件权限或插件安装目录。"
    elif state in {"login-required", "expired", "authorization-revoked"}:
        text = "B 站专用会话已失效，本次没有启动 PotPlayer。\n\n请在终端运行 relay.cli login --relogin 重新扫码，或再次点击播放按钮并在提示时登录。"
    elif state == "busy":
        text = "另一个 B 站播放请求正在检查会话，请稍后再点击一次。"
    elif state in {"pending", "unconfirmed", "rotation-refused", "identity-mismatch", "verify-confirmed"}:
        text = "B 站会话正在续期或上次续期尚未确认，本次没有启动 PotPlayer。\n\n请稍后再试一次；如果持续出现，可运行 relay.cli status 查看状态。"
    elif state == "status-unconfirmed":
        text = "无法确认 B 站登录状态（网络或接口异常），本次没有启动 PotPlayer。请检查网络后重试。"
    elif state == "browser-unavailable":
        text = "无法启动专用 Chrome，本次没有启动 PotPlayer。\n\n请确认 Chrome 已安装，或设置 BILI_BROWSER_PATH。"
    elif state == "playwright-missing":
        text = "缺少 Playwright 运行环境。\n\n请在项目目录执行 .venv\\Scripts\\python.exe -m pip install -r requirements-dev.txt。"
    elif state == "player-unavailable":
        text = "找不到 PotPlayerMini64.exe，无法启动播放。\n\n请确认 PotPlayer 安装位置，或设置 BILI_POTPLAYER_EXE。"
    elif state == "login-incomplete":
        text = "登录尚未完成，本次没有启动 PotPlayer。请重新点击播放按钮并完成扫码登录。"
    elif state == "invalid-vault":
        text = "本地会话存档无法读取，本次没有启动 PotPlayer。\n\n请保留 %LOCALAPPDATA%\\BiliSessionRelay 并重新登录。"
    elif state == "storage-unavailable":
        text = "无法访问或保护本地会话目录，本次没有启动 PotPlayer。请检查 %LOCALAPPDATA%\\BiliSessionRelay 的权限。"
    elif state == "unsupported-url":
        text = "无法识别的播放地址，本次没有启动 PotPlayer。请从 B 站页面重新点击 PotPlayer 按钮。"
    else:
        text = "按需续期或启动播放时发生错误，本次没有启动 PotPlayer。"
    _message(text, 0x10 | 0x10000)  # MB_ICONERROR | MB_SETFOREGROUND
