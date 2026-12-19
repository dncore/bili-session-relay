"""Registry-safe entrypoint used by the Windows potplayer:// protocol."""
from __future__ import annotations

import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


def run():
    if len(sys.argv) != 2:
        return 2
    from relay.cli import main
    return main(["open-url", sys.argv[1], "--notify"])


def guarded_main():
    try:
        return run()
    except SystemExit:
        raise
    except Exception as exc:
        try:
            from relay.desktop import _message
            _message("协议入口发生内部错误，本次没有启动 PotPlayer。", 0x10 | 0x10000)
            logdir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "BiliSessionRelay" / "logs"
            logdir.mkdir(parents=True, exist_ok=True)
            with open(logdir / "handler-error.log", "a", encoding="utf-8") as log:
                log.write(type(exc).__name__ + "\n")
        finally:
            return 5


if __name__ == "__main__":
    raise SystemExit(guarded_main())
