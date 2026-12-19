"""One-owner finite state machine for a rendered Bilibili web session."""
from __future__ import annotations
from .protocol import AUTH_FAILURE, accepted, core_fingerprint, error_code, needs_rotation, safe_record, uid

class StateError(ValueError):
    """An operation refused before or after an exchange boundary."""

class Engine:
    def __init__(self, vault, profile, *, clock=None):
        import time
        if not isinstance(profile, str) or not profile or "/" in profile or "\\" in profile or profile in {".", ".."}:
            raise ValueError("Unsafe profile name")
        self.vault, self.profile = vault, profile
        self.clock = clock or time.time

    def save(self, rec):
        self.vault.put(self.profile, safe_record(self.profile, rec))

    def read(self):
        return self.vault.read(self.profile)

    def start(self, snap):
        if self.read() is not None:
            raise StateError("A record already exists; replacement needs explicit login")
        if needs_rotation(snap.get("status")) is None:
            raise StateError("A successful authenticated status response is required")
        jar, token, account = snap.get("jar"), snap.get("token"), snap.get("account")
        if not jar or not token or not account or uid(jar["header"]) != account:
            raise StateError("Incomplete login: cookies, account and refresh token required")
        rec = {"profile": self.profile, "account": account, "jar": jar,
               "refresh_token": token, "expires": float(snap.get("expires", 0)),
               "generation": 0, "pending": None, "verified": True}
        self.save(rec)
        return rec

    def evaluate(self, status):
        rec = self.read()
        if rec is None: return "uninitialized"
        if rec.get("pending") is not None: return "pending"
        if rec.get("verified") is not True: return "login-required"
        decision = needs_rotation(status)
        if decision is False: return "current"
        if decision is True: return "rotate"
        if error_code(status) in AUTH_FAILURE: return "expired"
        return "unknown"

    def observe_current(self, snap):
        rec = self.read()
        if rec is None or rec.get('pending') is not None or rec.get('verified') is not True:
            raise StateError('No active session to refresh from the browser')
        if needs_rotation(snap.get('status')) is not False:
            raise StateError('An explicit no-refresh status is required')
        if snap.get('account') != rec['account'] or snap.get('token') != rec['refresh_token'] or not snap.get('jar'):
            raise StateError('Current browser identity does not match the confirmed record')
        rec['jar'], rec['expires'] = snap['jar'], float(snap.get('expires', 0))
        self.save(rec)
        return rec

    def before_exchange(self, snap, challenge):
        rec = self.read()
        if rec is None or rec.get("pending") is not None or rec.get("verified") is not True:
            raise StateError("No clean active session to rotate")
        if not (isinstance(challenge, str) and len(challenge) == 32 and challenge.isascii() and challenge.isalnum()):
            raise StateError("No valid one-time challenge; the refresh token was not sent")
        if needs_rotation(snap.get("status")) is not True:
            raise StateError("Bilibili did not request a refresh")
        if snap.get("account") != rec["account"] or snap.get("token") != rec["refresh_token"]:
            raise StateError("Browser identity changed since the last confirmed session")
        if snap.get("jar") is None or not snap["jar"].get("header"):
            raise StateError("Browser core cookies changed since the last confirmed session")
        rec["pending"] = {"phase": "exchange", "old_token": rec["refresh_token"],
                          "old_core": core_fingerprint(snap["jar"]),
                          "old_generation": rec["generation"], "started_at": int(self.clock())}
        self.save(rec)
        return rec

    def _snapshot_is_next(self, snap, pending, rec):
        return (snap.get("account") == rec["account"] and snap.get("jar") is not None
                and snap.get("token") == pending.get("next_token")
                and snap.get("token") != pending["old_token"]
                and core_fingerprint(snap["jar"]) == pending.get("next_core"))

    def _promote(self, rec, snap):
        pending = rec["pending"]
        pending.update({"phase": "confirm", "next_token": snap["token"],
                        "next_core": core_fingerprint(snap["jar"])})
        self.save(rec)
        return "confirm"

    def after_exchange(self, snap, reply):
        """Record the browser state; a lost reply is not a lost rotation."""
        rec = self.read()
        if rec is None or rec.get("pending") is None:
            raise StateError("No durable in-flight intent")
        pending = rec["pending"]
        if pending.get("phase") not in {"exchange", "confirm"}:
            raise StateError("Unknown pending phase")
        code = error_code(reply)
        if code in AUTH_FAILURE:
            rec["verified"] = False
            self.save(rec)
            return "authorization-revoked"
        if snap.get("status") is None or snap.get("jar") is None:
            return "unconfirmed"
        if snap.get("account") != rec["account"]:
            raise StateError("Fresh browser identity does not match the owned account")
        changed = snap.get("token") != pending["old_token"]
        core_changed = core_fingerprint(snap["jar"]) != pending["old_core"]
        if not (changed and core_changed):
            return "unconfirmed"
        if pending["phase"] == "exchange":
            return self._promote(rec, snap)
        return "confirm" if self._snapshot_is_next(snap, pending, rec) else "verify-confirmed"

    def after_confirm(self, snap, reply):
        """Commit only when the server accepted confirmation and the pair is still current."""
        rec = self.read()
        if rec is None or rec.get("pending") is None:
            raise StateError("No confirmation is pending")
        pending = rec["pending"]
        if pending.get("phase") != "confirm":
            return "verify-exchanged"
        if error_code(reply) in AUTH_FAILURE:
            rec["verified"] = False
            self.save(rec)
            return "authorization-revoked"
        if not accepted(reply) or not self._snapshot_is_next(snap, pending, rec):
            return "verify-confirmed"
        completed = {"profile": self.profile, "account": rec["account"], "jar": snap["jar"],
                     "refresh_token": snap["token"], "expires": float(snap.get("expires", 0)),
                     "generation": pending["old_generation"] + 1, "pending": None, "verified": True}
        self.save(completed)
        return "ready"

    def resume(self, snap):
        """Inspect the owned browser after interruption. Never issue an HTTP mutation."""
        rec = self.read()
        if rec is None: return "uninitialized"
        pending = rec.get("pending")
        if pending is None: return "login-required" if rec.get("verified") is not True else "current"
        if error_code(snap.get("status")) in AUTH_FAILURE or snap.get("jar") is None:
            return "authorization-revoked"
        if snap.get("account") != rec["account"]: return "unconfirmed"
        if pending["phase"] == "exchange":
            if snap.get("token") != pending["old_token"] and core_fingerprint(snap["jar"]) != pending["old_core"]:
                self._promote(rec, snap)
                return "needs-confirm"
            return "unconfirmed"
        if pending["phase"] == "confirm" and self._snapshot_is_next(snap, pending, rec):
            return "needs-confirm"
        return "unconfirmed"
