"""Owner-only local storage for a rotating web credential. No persisted tokens in logs."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any, Callable

SCHEMA = 1


class CorruptStore(ValueError):
    """No token is overwritten if the existing store cannot be read."""


class Vault:
    """A JSON record under a caller-supplied encryption adapter.

    `encrypt` and `decrypt` are required deliberate dependencies. For Windows the CLI
    supplies current-user DPAPI from relay.dpapi. Unit tests inject a stand-in.
    """
    def __init__(self, path: Path, *, encrypt: Callable[[bytes], bytes], decrypt: Callable[[bytes], bytes]):
        if not callable(encrypt) or not callable(decrypt):
            raise TypeError("Credential encryption and decryption adapters are required")
        self.path, self.encrypt, self.decrypt = path, encrypt, decrypt
        if os.name == "nt" and path.exists():
            import stat
            if getattr(os.lstat(path), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise CorruptStore("Refusing a reparse-point credential path")

    def _rows(self) -> dict[str, Any]:
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return {}
        if not raw.startswith(b"BSR1!"):
            raise CorruptStore("Unsupported or unencrypted credential record")
        try:
            payload = json.loads(self.decrypt(raw[5:]).decode("utf-8"))
            if payload.get("schema") != SCHEMA or not isinstance(payload.get("sessions"), dict):
                raise ValueError
            return payload["sessions"]
        except (ValueError, TypeError, KeyError, AttributeError):
            raise CorruptStore("Credential record failed integrity decoding") from None

    def read(self, profile: str) -> dict[str, Any] | None:
        row = self._rows().get(profile)
        if row is None:
            return None
        if not isinstance(row, dict) or not {"account", "jar", "refresh_token"} <= set(row):
            raise CorruptStore("Session shape unexpected")
        # Caller decides whether active or pending. Never provide a hidden default.
        return dict(row)

    def put(self, profile: str, record: dict[str, Any]) -> None:
        records = self._rows()  # Decode before overwriting a damaged/cross-version store.
        records[profile] = dict(record)
        payload = json.dumps({"schema": SCHEMA, "sessions": records}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        encrypted = b"BSR1!" + self.encrypt(payload)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, staged = tempfile.mkstemp(prefix=self.path.name+".", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(encrypted)
                out.flush()
                os.fsync(out.fileno())
            os.replace(staged, self.path)
        finally:
            if os.path.exists(staged):
                os.unlink(staged)

    def remove(self, profile):
        """Explicit operator reset; callers should back up the vault first."""
        records = self._rows()
        if profile in records:
            del records[profile]
            payload = json.dumps({"schema": SCHEMA, "sessions": records}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            encrypted = b"BSR1!" + self.encrypt(payload)
            fd, staged = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=self.path.parent)
            try:
                with os.fdopen(fd, "wb") as out:
                    out.write(encrypted); out.flush(); os.fsync(out.fileno())
                os.replace(staged, self.path)
            finally:
                if os.path.exists(staged): os.unlink(staged)