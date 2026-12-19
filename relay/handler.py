"""User-level Windows potplayer:// protocol registration with exact restore."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import tempfile
import time

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows import
    winreg = None

TARGET_KEY = r"Software\Classes\potplayer"
METADATA_NAME = "protocol-handler.json"


def _require_winreg():
    if os.name != "nt" or winreg is None:
        raise RuntimeError("Windows registry is required")
    return winreg


def _key_exists(key_path):
    reg = _require_winreg()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, key_path, 0, reg.KEY_READ):
            return True
    except FileNotFoundError:
        return False


def _read_command(key_path):
    reg = _require_winreg()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, key_path + r"\shell\open\command", 0, reg.KEY_READ) as key:
            value, _kind = reg.QueryValueEx(key, "")
            return value if isinstance(value, str) else None
    except OSError:
        return None


def _encode_value(data, kind):
    if isinstance(data, bytes):
        return {"encoding": "base64", "type": int(kind), "data": base64.b64encode(data).decode("ascii")}
    if isinstance(data, (list, tuple)):
        return {"encoding": "list", "type": int(kind), "data": [str(x) for x in data]}
    return {"encoding": "json", "type": int(kind), "data": data}


def _decode_value(row):
    kind = int(row["type"])
    encoding = row["encoding"]
    data = row["data"]
    if encoding == "base64":
        data = base64.b64decode(data.encode("ascii"))
    elif encoding == "list":
        data = list(data)
    return data, kind


def dump_key_tree(key_path):
    reg = _require_winreg()
    values = []
    subkeys = {}
    with reg.OpenKey(reg.HKEY_CURRENT_USER, key_path, 0, reg.KEY_READ) as key:
        index = 0
        while True:
            try:
                name, data, kind = reg.EnumValue(key, index)
            except OSError:
                break
            values.append({"name": name, **_encode_value(data, kind)})
            index += 1
        index = 0
        while True:
            try:
                name = reg.EnumKey(key, index)
            except OSError:
                break
            subkeys[name] = dump_key_tree(key_path + "\\" + name)
            index += 1
    return {"values": values, "subkeys": subkeys}


def delete_key_tree(key_path):
    reg = _require_winreg()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, key_path, 0, reg.KEY_READ) as key:
            names = []
            index = 0
            while True:
                try:
                    names.append(reg.EnumKey(key, index))
                except OSError:
                    break
                index += 1
    except FileNotFoundError:
        return
    for name in names:
        delete_key_tree(key_path + "\\" + name)
    try:
        reg.DeleteKey(reg.HKEY_CURRENT_USER, key_path)
    except FileNotFoundError:
        pass


def write_key_tree(key_path, tree):
    reg = _require_winreg()
    with reg.CreateKey(reg.HKEY_CURRENT_USER, key_path) as key:
        for row in tree.get("values", []):
            data, kind = _decode_value(row)
            reg.SetValueEx(key, row["name"], 0, kind, data)
    for name, child in tree.get("subkeys", {}).items():
        write_key_tree(key_path + "\\" + name, child)


def _atomic_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, staged = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as out:
            json.dump(payload, out, ensure_ascii=False, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(staged, path)
    finally:
        if os.path.exists(staged):
            os.unlink(staged)


def _read_metadata(base):
    path = Path(base) / METADATA_NAME
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "key_path" not in data:
        raise ValueError("Protocol handler metadata is invalid")
    return data


def install_handler(base, python_executable, entry_script, *, key_path=TARGET_KEY):
    reg = _require_winreg()
    python_path = str(Path(python_executable).expanduser().resolve())
    entry_path = str(Path(entry_script).expanduser().resolve())
    if '"' in python_path or '"' in entry_path:
        raise ValueError("Handler paths cannot contain quotes")
    if not Path(python_path).is_file():
        raise FileNotFoundError("Handler Python executable not found")
    if not Path(entry_path).is_file():
        raise FileNotFoundError("Handler entry script not found")
    base = Path(base)
    previous = _read_metadata(base)
    existed = _key_exists(key_path)
    backup_name = None
    if previous is not None and previous.get("key_path") == key_path:
        existed_before = bool(previous.get("existed_before"))
        backup_name = previous.get("backup_name")
    else:
        existed_before = existed
        if existed:
            backups = base / "backups"
            backups.mkdir(parents=True, exist_ok=True)
            backup_name = "protocol-handler-backup-%s-%s.json" % (time.strftime("%Y%m%d-%H%M%S"), os.getpid())
            _atomic_json(backups / backup_name, {"key_path": key_path, "tree": dump_key_tree(key_path)})
    command = '"%s" "%s" "%%1"' % (python_path, entry_path)
    delete_key_tree(key_path)
    with reg.CreateKey(reg.HKEY_CURRENT_USER, key_path) as key:
        reg.SetValueEx(key, "", 0, reg.REG_SZ, "URL:PotPlayer Bilibili Relay")
        reg.SetValueEx(key, "URL Protocol", 0, reg.REG_SZ, "")
    with reg.CreateKey(reg.HKEY_CURRENT_USER, key_path + r"\shell\open\command") as key:
        reg.SetValueEx(key, "", 0, reg.REG_SZ, command)
    metadata = {
        "key_path": key_path,
        "existed_before": existed_before,
        "backup_name": backup_name,
        "command": command,
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    _atomic_json(base / METADATA_NAME, metadata)
    return {
        "state": "installed",
        "key": "HKCU\\" + key_path,
        "command": command,
        "previous": "backed-up" if existed_before else "none",
        "backup": backup_name,
    }


def uninstall_handler(base, *, key_path=TARGET_KEY):
    base = Path(base)
    metadata = _read_metadata(base)
    if metadata is None:
        return {"state": "not-installed"}
    if metadata.get("key_path") != key_path:
        raise ValueError("Handler metadata belongs to a different protocol key")
    payload = None
    if metadata.get("existed_before"):
        backup_name = Path(str(metadata.get("backup_name") or "")).name
        backup_path = base / "backups" / backup_name
        if not backup_path.is_file():
            raise FileNotFoundError("Previous protocol backup is missing")
        payload = json.loads(backup_path.read_text(encoding="utf-8"))
        if payload.get("key_path") != key_path or not isinstance(payload.get("tree"), dict):
            raise ValueError("Previous protocol backup is invalid")
    delete_key_tree(key_path)
    if payload is not None:
        write_key_tree(key_path, payload["tree"])
        previous = "restored"
    else:
        previous = "removed"
    (base / METADATA_NAME).unlink()
    return {"state": "uninstalled", "key": "HKCU\\" + key_path, "previous": previous}
