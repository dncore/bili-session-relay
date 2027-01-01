"""Install / remove the Bilibili Browser PotPlayer extension (user-level only).

The extension itself is the clean-room AngelScript in potplayer/Media/PlayParse.
This module copies it next to PotPlayer's other MediaPlayParse extensions,
writes a machine-local "Bilibili Browser.json" that tells the script which
loopback page to open and how to start the transient local page service, and
enables the extension in the per-user PotPlayer settings (HKCU only).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows import
    winreg = None

BROWSER_AS = "MediaPlayParse - Bilibili Browser.as"
BROWSER_JS = "Bilibili Browser.js"
BROWSER_CONFIG = "Bilibili Browser.json"
REG_KEY = r"Software\DAUM\PotPlayerMini64\ExtensionSection"
REG_VALUE = "MediaPlayParse"
POSITIONS_KEY = r"Software\DAUM\PotPlayerMini64\Positions"
POSITIONS_VALUE = "CastListNavUrl"
METADATA_NAME = "browser-plugin.json"
DEFAULT_BROWSE_PORT = 47292
BROWSE_MAX_LIFETIME = 86400
WATCH_PROCESS = "PotPlayerMini64.exe"


def _require_winreg():
    if os.name != "nt" or winreg is None:
        raise RuntimeError("Windows registry is required")
    return winreg


def bundle_dir():
    """Folder in this repository that holds the extension sources."""
    return Path(__file__).resolve().parents[1] / "potplayer" / "Media" / "PlayParse"


def extension_dir(config):
    """PotPlayer folder that holds Bilibili_Config.json (and the extensions)."""
    if config is None:
        raise ValueError("PotPlayer Bilibili_Config.json was not found")
    return Path(config).resolve().parent


def _read_reg(reg_key, name):
    reg = _require_winreg()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, reg_key, 0, reg.KEY_READ) as key:
            value, kind = reg.QueryValueEx(key, name)
    except FileNotFoundError:
        return None, None
    return value if isinstance(value, str) else None, kind


def _write_reg(reg_key, name, value, kind):
    reg = _require_winreg()
    with reg.CreateKey(reg.HKEY_CURRENT_USER, reg_key) as key:
        reg.SetValueEx(key, name, 0, kind, value)


def _delete_reg(reg_key, name):
    reg = _require_winreg()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, reg_key, 0, reg.KEY_SET_VALUE) as key:
            reg.DeleteValue(key, name)
    except FileNotFoundError:
        pass


def _items(value):
    if not value:
        return []
    return [part.strip() for part in value.split("/") if part.strip()]


def build_settings(*, port, python_exe, ensure_script):
    """Contents of the machine-local Bilibili Browser.json read by the script."""
    exe = str(Path(python_exe).expanduser().resolve())
    script = str(Path(ensure_script).expanduser().resolve())
    if '"' in exe or '"' in script:
        raise ValueError("Paths cannot contain quotes")
    return {
        "url": "http://127.0.0.1:%d/" % int(port),
        "ensure_exe": exe,
        "ensure_args": '"%s" --port %d --max-lifetime %d --watch-process %s' % (script, int(port), BROWSE_MAX_LIFETIME, WATCH_PROCESS),
    }


def _atomic_write(path, text):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp-%d" % os.getpid())
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _read_metadata(base):
    path = Path(base) / METADATA_NAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def install_browser(base, config, *, python_exe=None, ensure_script=None, port=DEFAULT_BROWSE_PORT,
                    ext_dir=None, reg_key=REG_KEY, source_dir=None, positions_key=POSITIONS_KEY):
    """Copy the extension, write its local config and enable it for this user."""
    target = Path(ext_dir) if ext_dir is not None else extension_dir(config)
    if not target.is_dir():
        raise FileNotFoundError("PotPlayer extension folder not found")
    source = Path(source_dir) if source_dir is not None else bundle_dir()
    for name in (BROWSER_AS, BROWSER_JS):
        if not (source / name).is_file():
            raise FileNotFoundError("Extension source missing: " + name)
    if python_exe is None:
        python_exe = _windowless_python()
    if ensure_script is None:
        ensure_script = Path(__file__).resolve().parents[1] / "tools" / "browse_ensure.py"
    if not Path(ensure_script).is_file():
        raise FileNotFoundError("Browse ensure script not found")

    registry_before, registry_kind = _read_reg(reg_key, REG_VALUE)
    # Baseline = whatever the extension list was without our entry. Storing
    # that makes install idempotent and lets uninstall restore the previous
    # extension list exactly.
    baseline_items = [item for item in _items(registry_before) if item != BROWSER_AS]
    baseline = "/".join(baseline_items) if baseline_items else None
    baseline_kind = registry_kind if registry_kind is not None else 1  # REG_SZ

    for name in (BROWSER_AS, BROWSER_JS):
        data = (source / name).read_bytes()
        staged = target / (name + ".tmp-%d" % os.getpid())
        staged.write_bytes(data)
        os.replace(staged, target / name)

    settings = build_settings(port=port, python_exe=python_exe, ensure_script=ensure_script)
    _atomic_write(target / BROWSER_CONFIG, json.dumps(settings, ensure_ascii=False, indent=2) + "\n")

    new_value = "/".join(baseline_items + [BROWSER_AS])
    if new_value != (registry_before or ""):
        _write_reg(reg_key, REG_VALUE, new_value, baseline_kind)

    # PotPlayer remembers the list window address in Positions\CastListNavUrl and
    # reuses it when restoring the window at startup, so point it at our page.
    previous = _read_metadata(base)
    pos_before, pos_kind = _read_reg(positions_key, POSITIONS_VALUE)
    if previous is not None and "castlist_before" in previous:
        cast_before = previous.get("castlist_before")
        cast_kind = previous.get("castlist_kind") or pos_kind or 1
    else:
        cast_before = pos_before
        cast_kind = pos_kind if pos_kind is not None else 1
    _write_reg(positions_key, POSITIONS_VALUE, settings["url"], 1)

    metadata = {
        "ext_dir": str(target),
        "castlist_before": cast_before,
        "castlist_kind": cast_kind,
        "files": [BROWSER_AS, BROWSER_JS, BROWSER_CONFIG],
        "registry_key": reg_key,
        "positions_key": positions_key,
        "registry_value": REG_VALUE,
        "registry_value_before": baseline,
        "registry_value_kind": baseline_kind,
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    Path(base).mkdir(parents=True, exist_ok=True)
    _atomic_write(Path(base) / METADATA_NAME, json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    return {
        "state": "browser-installed",
        "ext_dir": str(target),
        "url": settings["url"],
        "registry": "updated" if new_value != (registry_before or "") else "unchanged",
    }


def uninstall_browser(base, *, ext_dir=None, reg_key=None, source_dir=None):
    """Remove the extension files and restore the previous extension list."""
    metadata = _read_metadata(base)
    if metadata is None:
        return {"state": "browser-not-installed"}
    target = Path(ext_dir) if ext_dir is not None else Path(str(metadata.get("ext_dir") or ""))
    key = reg_key if reg_key is not None else str(metadata.get("registry_key") or REG_KEY)
    for name in metadata.get("files") or [BROWSER_AS, BROWSER_JS, BROWSER_CONFIG]:
        path = target / Path(str(name)).name
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    before = metadata.get("registry_value_before")
    kind = metadata.get("registry_value_kind")
    if before is None:
        _delete_reg(key, REG_VALUE)
    else:
        _write_reg(key, REG_VALUE, str(before), kind if kind is not None else 1)
    pos_key = str(metadata.get("positions_key") or POSITIONS_KEY)
    cast_before = metadata.get("castlist_before")
    if cast_before is None:
        _delete_reg(pos_key, POSITIONS_VALUE)
    else:
        _write_reg(pos_key, POSITIONS_VALUE, str(cast_before), metadata.get("castlist_kind") or 1)
    try:
        (Path(base) / METADATA_NAME).unlink()
    except FileNotFoundError:
        pass
    return {"state": "browser-uninstalled", "ext_dir": str(target), "registry": "restored" if before else "removed"}


def _windowless_python():
    import sys
    exe = sys.executable
    if os.name == "nt":
        candidate = Path(exe).with_name("pythonw.exe")
        if candidate.is_file():
            return str(candidate)
    return exe
