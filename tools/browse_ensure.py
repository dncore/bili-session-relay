"""Ensure the transient browse page service is running (used by the PotPlayer extension)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from relay.browse_server import BrowseServerError, DEFAULT_PORT, ensure_server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--base", type=Path, default=None)
    parser.add_argument("--idle-timeout", type=float, default=None)
    parser.add_argument("--max-lifetime", type=float, default=None, help="0 = unlimited (default when watching a process)")
    parser.add_argument("--watch-process", default="PotPlayerMini64.exe",
                        help="keep the service alive only while this process image exists (empty string disables)")
    args = parser.parse_args(argv)
    kwargs = {}
    if args.idle_timeout is not None:
        kwargs["idle_timeout"] = args.idle_timeout
    if args.watch_process:
        kwargs["watch_process"] = args.watch_process
    if args.max_lifetime is not None:
        kwargs["max_lifetime"] = args.max_lifetime
    elif args.watch_process:
        kwargs["max_lifetime"] = 0  # lifetime is decided by the watched process
    try:
        result = ensure_server(args.port, base=args.base, **kwargs)
    except (BrowseServerError, OSError, ValueError) as exc:
        if sys.stdout is not None:
            print(json.dumps({"ok": False, "state": "unavailable", "detail": str(exc)}))
        return 1
    if sys.stdout is not None:
        print(json.dumps({"ok": True, **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
