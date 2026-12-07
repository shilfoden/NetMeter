"""Generate assets/netmeter.ico used by the window, tray and PyInstaller."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from netmeter.icon import ensure_ico  # noqa: E402

target = ROOT / "assets" / "netmeter.ico"
target.unlink(missing_ok=True)
ensure_ico(target)
print(f"icon written: {target} ({target.stat().st_size} bytes)")
