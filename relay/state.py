"""Finite state machine for one Bilibili web session owner (clean-room design).

Browser transport stays outside this module. Inputs are fresh values read from
the same dedicated Chromium context before and after the network operation.
There is no generic retry: a lost or ambiguous reply is reconciled only from
that context and never issues a new credential exchange.
"""

from __future__ import annotations
from typing import Any
from .protocol import activation, confirmed_rotation, error_code, needs_rotation, uid, safe_record

AUTH_CODES = {-101, -111, 86095}


class StateError(ValueError):
    pass


class Engine:
    def __init__(self, vault, profile: str, *, clock=__import__("time").time):
        self.vault, self.profile, self.clock = vault, profile, clock

    def save(self, record: dict[str, Any]):
        self.vault.put(self.profile, safe_record(self.profile, record))

    def start(self, account: str, jar: dict[str, Any], refresh_token: str, expiry: float, status: dict) -> dict[str, Any]:
        if uid(jar["header"]) != account or not refresh_token:
            raise StateError("Not the same owned web account")
        n = needs_rotation(status)
        if n is None:
            raise StateError("A successful status decision is required")
        existing = self.vault.read(self.profile)
        if existing is not None:
            raise StateError("A record already exists; never replace a possibly rotated grant")
        record = {"profile":self.profile,"account":account,"jar":jar,"refresh_token":refresh_token,"expires":float(expiry),"generation":0,"pending":None,"verified":True,"observed_at":int(self.clock())}
        self.save(record)
        return record

    def evaluate(self, check: dict[str, Any] | None) -> str:
        rec = self.vault.read(self.profile)
        if rec is None:
            return "uninitialized"
        if rec.get("pending") is not None:
            return "pending"
        n = needs_rotation(check)
        if n is False:
            return "current"
        if n is True:
            return "rotate"
        code = error_code(check)
        if code in AUTH_CODES:
            return "expired"
        return "unknown"

    def before_exchange(self, fresh: dict[str, Any], challenge: str) -> dict[str, Any]:
        """Persist the intent before any one-use operation. No I/O to server here."""
        rec = self.vault.read(self.profile)
        if rec is None or rec.get("pending") is not None:
            raise StateError("No clean active session")
        if not challenge or not isinstance(challenge,str) or len(challenge)!=32 or not challenge.isascii() or not challenge.isalnum():
            raise StateError("No usable challenge; no exchange authorized")
        if fresh.get("account") != rec["account"] or fresh.get("refresh_token") != rec["refresh_token"] or fresh.get("jar") != rec["jar"]:
            raise StateError("Browser credential state changed after planning")
        if needs_rotation(fresh.get("status")) is not True:
            raise StateError("A positive refresh decision is required at commit time")
        intent = {"phase":"exchange", "old_token":rec["refresh_token"], "old_jar":rec["jar"], "old_generation":rec["generation"], "started_at":int(self.clock())}
        rec["pending"] = intent
        self.save(rec)
        return rec

    def after_exchange(self, fresh: dict[str, Any]) -> str:
        rec = self.vault.read(self.profile)
        if rec is None or rec.get("pending") is None:
            raise StateError("No durable in-flight intent")
        p = rec["pending"]
        if p["phase"] not in {"exchange","confirm"}:
            raise StateError("Unexpected stored phase")
        if fresh.get("account") != rec["account"]:
            raise StateError("Untrusted account response")
        reason = fresh.get("exchange")
        code = error_code(reason)
        if code in AUTH_CODES:
            rec["pending"]=None;rec["verified"]=False
            self.save(rec)
            return "authorization-revoked"
        if code is not None and code != 0:
            # Conditional / unknown server errors may leave token spent. Do not discard pending.
            return "unconfirmed"
        token=fresh.get("refresh_token")
        jar=fresh.get("jar")
        if not token or not jar or token==p["old_token"]:
            return "unconfirmed"
        if uid(jar.get("header","")) != rec["account"]:
            return "unconfirmed"
        if p["phase"] == "confirm":
            if token != p["next_token"] or jar.get("pairs") != p["next_jar"]:
                return "verify-confirmed"
            return "confirm"
        p.update({"phase":"confirm","next_token":token,"next_jar":jar["pairs"]})
        self.save(rec)
        return "confirm"

    def after_confirm(self, fresh: dict[str, Any]) -> str:
        rec = self.vault.read(self.profile)
        if rec is None or not rec.get("pending"): raise StateError("Missing pending state")
        p=rec["pending"]
        if p["phase"]!="confirm":
            return "verify-exchanged"
        if not confirmed_rotation(fresh.get("confirmation")):
            if error_code(fresh.get("confirmation")) in AUTH_CODES:
                rec["generation"]=p["old_generation"]; rec["pending"]=None; rec["verified"]=False
                self.save(rec)
                return "authorization-revoked"
            return "verify-confirmed"
        if fresh.get("refresh_token") != p["next_token"] or fresh.get("jar",{}).get("pairs") != p.get("next_jar"):
            if fresh.get("account") != rec["account"]: return "verify-confirmed"
            return "unconfirmed"
        # Confirmation reply alone is inadequate: keep token/cookie current before activation.
        completed = activation(rec,fresh,fresh.get("confirmation"))
        completed["observed_at"]=int(self.clock())
        self.save(completed)
        return "ready"

    def resume(self, fresh: dict[str, Any]) -> str:
        """Resume from durable intent after dropped reply/process interruption; no new calls."""
        rec=self.vault.read(self.profile)
        if rec is None: return "uninitialized"
        if rec.get("pending") is None: return "current" if fresh.get("verification") is True else "unknown"
        p=rec["pending"]
        if fresh.get("account")!=rec["account"] or fresh.get("verification") is not True:
            return "unconfirmed"
        code=error_code(fresh.get("exchange"))
        if code in AUTH_CODES:
            rec["pending"]=None; rec["verified"]=False; self.save(rec)
            return "authorization-revoked"
        if p["phase"]=="exchange":
            changed=fresh.get("refresh_token") != p["old_token"]
            if not changed:
                return "unconfirmed"
            if p.get("phase")=="exchange":
                return self.after_exchange(fresh)
        if fresh.get("refresh_token") == p.get("next_token") and fresh.get("jar") == p.get("next_jar"):
            if confirmed_rotation(fresh.get("confirmation")):
                return self.after_confirm(fresh)
            return "verify-confirmed"
        return "unconfirmed"
