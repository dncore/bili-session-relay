"""On-demand playback orchestration: renew first, then launch PotPlayer."""
from __future__ import annotations

from .target import TargetError, bilibili_target, playback_argument

SUCCESS_SYNC = {"updated", "unchanged"}
LOGIN_STATES = {"login-required", "expired", "authorization-revoked"}


def _try_launch(launch, argument, status):
    try:
        launch(argument)
    except OSError:
        return 5, {**status, "state": "player-unavailable", "launched": False}
    return 0, {**status, "state": "ready", "mode": "bilibili", "launched": True}


def perform_open(raw, *, maintain_once, login_once, launch, ask_login=None):
    """Run the pre-play flow. Caller owns the cross-process lock for Bilibili URLs."""
    try:
        is_bili = bilibili_target(raw) is not None
        argument = playback_argument(raw)
    except TargetError:
        return 2, {"state": "unsupported-url", "launched": False}

    if not is_bili:
        try:
            launch(argument)
        except OSError:
            return 5, {"state": "player-unavailable", "launched": False}
        return 0, {"state": "forwarded", "mode": "forwarded", "launched": True}

    code, status = maintain_once()
    if code == 0 and status.get("sync") in SUCCESS_SYNC:
        return _try_launch(launch, argument, status)

    if code == 3 and status.get("state") in LOGIN_STATES and ask_login is not None and login_once is not None:
        if not ask_login(status.get("state")):
            return 3, {"state": "login-declined", "launched": False}
        code, status = login_once()
        if code == 0 and status.get("sync") in SUCCESS_SYNC:
            return _try_launch(launch, argument, status)
        if code == 0:
            return 5, {**status, "state": "sync-failed", "launched": False}
        return code, {**status, "launched": False}

    if code == 0:
        return 5, {**status, "state": "sync-failed", "launched": False}
    return code, {**status, "launched": False}
