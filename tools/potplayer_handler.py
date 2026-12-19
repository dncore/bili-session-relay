"""Entry script invoked by the registered potplayer:// protocol handler."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from relay.launcher import guarded_main

if __name__ == "__main__":
    raise SystemExit(guarded_main())
