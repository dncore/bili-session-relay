"""Chromium transport for the web session renewal. All requests use a dedicated browser jar."""

from __future__ import annotations

import json
import re
import time
from urllib.parse import urlencode, urlsplit
from .protocol import clean_jar

HOME = "https://www.bilibili.com/"
INFO = "https://passport.bilibili.com/x/passport-login/web/cookie/info"
EXCHANGE = "https://passport.bilibili.com/x/passport-login/web/cookie/refresh"
CONFIRM = "https://passport.bilibili.com/x/passport-login/web/confirm/refresh"
CHALLENGE = "https://www.bilibili.com/correspond/1/"

# Public key used by Bilibili's current token-iframe correspond page. It is a
# public encryption key, not an account credential.
CORRESPOND_PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDLgd2OAkcGVtoE3ThUREbio0Eg
Uc/prcajMKXvkCKFCWhJYJcLkcM2DKKcSeFpD/j6Boy538YXnR6VhcuUJOhH2x71
nzPjfdTcqMz7djHum0qSZA0AyCBDABUqCrfNgCiJ00Ra7GmRj+YCK1NJEuewlb40
JNrRuoEUXpabUzGB8QIDAQAB
-----END PUBLIC KEY-----"""


def _json(reply):
    if not isinstance(reply, dict) or reply.get("http") != 200:
        return None
    try:
        value = json.loads(reply["text"])
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


class BrowserProtocol:
    def __init__(self, page, *, timeout_ms=30000):
        self.page, self.timeout_ms = page, timeout_ms

    def status(self):
        try:
            self.page.goto(INFO, wait_until="domcontentloaded", timeout=self.timeout_ms)
            if self.page.url != INFO:
                return None
            body = self.page.evaluate("() => {try {return JSON.parse(document.body.innerText)} catch(_) {return null}}")
        except Exception:
            return None
        return body if isinstance(body, dict) else None

    def go_home(self):
        r = self.page.goto(HOME, wait_until="domcontentloaded", timeout=self.timeout_ms)
        if r is None or r.status != 200:
            raise ValueError("Bilibili home unavailable")

    def cookies(self):
        return clean_jar(self.page.context.cookies(HOME))

    def expires(self):
        rows = self.page.context.cookies(HOME)
        return next((float(x.get("expires") or 0) for x in rows if x["name"] == "SESSDATA"), 0.0)

    def refresh_token(self):
        value = self.page.evaluate("() => {const v=localStorage.getItem('ac_time_value'); return typeof v==='string' && /^[a-zA-Z0-9_-]{20,256}$/.test(v) ? v : '';}")
        return value if isinstance(value, str) else ""

    def snapshot(self):
        status = self.status()
        if status is None:
            return {"status": None, "jar": None, "token": "", "expires": 0.0, "account": "", "timestamp": None}
        if status.get("code") != 0:
            return {"status": status, "jar": None, "token": "", "expires": 0.0, "account": "", "timestamp": None}
        self.go_home()
        jar = self.cookies()
        return {"status": status, "jar": jar, "token": self.refresh_token(), "expires": self.expires(), "account": _account(jar["header"]), "timestamp": (status.get("data") or {}).get("timestamp")}

    def _fetch(self, url, fields):
        if url not in (EXCHANGE, CONFIRM):
            raise ValueError("Endpoint outside the renewal allow-list")
        body = urlencode(fields)
        reply = self.page.evaluate("""async ([url, body]) => {try {
            const r = await fetch(url, {method:'POST', credentials:'include', redirect:'error', cache:'no-store', headers:{'Content-Type':'application/x-www-form-urlencoded'}, body});
            return {http:r.status, text:await r.text()};
        } catch(_) {return {http:0}}}""", [url, body])
        return _json(reply)

    def correspond_path(self, stamp):
        """Build the RSA-OAEP challenge path for the current official page."""
        if type(stamp) is not int or stamp < 10**12 or stamp > 10**14:
            return ""
        try:
            self.go_home()
            value = self.page.evaluate("""async ([pem, stamp]) => {
              try {
                const b64 = pem.replace(/-----[^-]+-----/g, '').replace(/\\s/g, '');
                const der = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
                const key = await crypto.subtle.importKey('spki', der, {name: 'RSA-OAEP', hash: 'SHA-256'}, false, ['encrypt']);
                const data = new TextEncoder().encode('refresh_' + stamp);
                const encrypted = new Uint8Array(await crypto.subtle.encrypt({name: 'RSA-OAEP'}, key, data));
                return Array.from(encrypted).map(x => x.toString(16).padStart(2, '0')).join('');
              } catch (_) { return ''; }
            }""", [CORRESPOND_PUBLIC_KEY, stamp])
        except Exception:
            return ""
        if not isinstance(value, str) or len(value) != 256 or any(ch not in "0123456789abcdef" for ch in value):
            return ""
        return value

    def official_refresh(self, path, old_token, timeout=20.0):
        """Open the official self-refreshing page and wait for its token update.

        The current Bilibili ``correspond`` page performs the exchange and
        confirmation itself inside the dedicated browser. We only wait until
        localStorage.ac_time_value changes, then let the page finish its
        follow-up requests before reading a fresh snapshot.
        """
        if not isinstance(path, str) or not re.fullmatch(r"[0-9a-f]{256}", path) or not old_token:
            return False
        try:
            reply = self.page.goto(CHALLENGE + path, wait_until="domcontentloaded", timeout=self.timeout_ms)
        except Exception:
            return False
        if reply is None or reply.status != 200:
            return False
        deadline = time.monotonic() + float(timeout)
        changed = False
        while time.monotonic() < deadline:
            try:
                token = self.refresh_token()
            except Exception:
                token = ""
            if token and token != old_token:
                changed = True
                break
            try:
                self.page.wait_for_timeout(300)
            except Exception:
                time.sleep(0.3)
        if not changed:
            return False
        try:
            self.page.wait_for_timeout(1500)
        except Exception:
            time.sleep(1.5)
        return True

    def exchange(self, old_token, challenge):
        current = self.cookies()
        csrf = _cookie(current, "bili_jct")
        if not _cookie(current, "DedeUserID") or not csrf or not old_token or not challenge:
            return None
        if self.refresh_token() != old_token:
            return None
        reply = self._fetch(EXCHANGE, {"csrf": csrf, "refresh_csrf": challenge, "source": "main_web", "refresh_token": old_token})
        if reply is not None and reply.get("code") == 0:
            token = (reply.get("data") or {}).get("refresh_token")
            if isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_-]{20,256}", token):
                setter = """token => {localStorage.setItem('ac_time_value', token); return localStorage.getItem('ac_time_value') === token;}"""
                try:
                    if self.page.evaluate(setter, token) is not True:
                        return reply
                except Exception:
                    pass
        return reply

    def confirm(self, old_token):
        current = self.cookies()
        csrf = _cookie(current, "bili_jct")
        if not _cookie(current, "DedeUserID") or not csrf or not old_token:
            return None
        return self._fetch(CONFIRM, {"csrf": csrf, "refresh_token": old_token})


def _cookie(jar, name):
    return next((x["value"] for x in jar["pairs"] if x["name"] == name), "")


def _account(header):
    m = re.search(r"(?:^|;\s*)DedeUserID=(\d{3,24})(?:;|$)", header)
    return m.group(1) if m else ""
