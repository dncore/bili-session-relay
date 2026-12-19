"""Small, pure helpers for the confirmed web session exchange."""

from __future__ import annotations

import re

AUTH_FAILURE = {-101, -111, 86095}
CORE_COOKIES = ("DedeUserID", "SESSDATA", "bili_jct", "DedeUserID__ckMd5", "sid")
ACCOUNT_RE = re.compile(r"(?:^|;\s*)DedeUserID=(\d{3,24})(?:;|$)")


def clean_jar(rows):
    """Serialize exactly what the owned browser would send to the home URL.

    Playwright already filters by domain, path and secure scheme. Keep every
    cookie so optional site cookies continue to work; never turn the result into
    a glob of the whole browser's cookie database.
    """
    ordered = sorted((x for x in rows if isinstance(x, dict) and x.get("name") is not None and isinstance(x.get("value"), str)),
                     key=lambda x: (-len(x.get("path", "/")), x["name"], x.get("domain", "")))
    pairs = []
    for old in ordered:
        pair = {k: old[k] for k in ("name", "value", "domain", "path", "secure", "httpOnly", "expires") if k in old}
        pairs.append(pair)
    header = "; ".join(f"{x['name']}={x['value']}" for x in ordered)
    return {"pairs": pairs, "header": header}


def cookie_value(jar, name):
    for row in jar.get("pairs", []):
        if row.get("name") == name:
            return row.get("value", "")
    return ""


def uid(header):
    m = ACCOUNT_RE.search(header) if isinstance(header, str) else None
    if m is None:
        raise ValueError("No account identity")
    return m.group(1)


def core_fingerprint(jar):
    """Identity fields that a cookie refresh changes as a unit; optional cookies may drift."""
    return {name: cookie_value(jar, name) for name in CORE_COOKIES}


def error_code(payload):
    if not isinstance(payload, dict) or type(payload.get("code")) is not int:
        return None
    return payload["code"]


def needs_rotation(payload):
    """Return a boolean only for an explicit valid server response."""
    if error_code(payload) != 0:
        return None
    data = payload.get("data")
    if not isinstance(data, dict) or type(data.get("refresh")) is not bool:
        return None
    return data["refresh"]


def accepted(payload):
    return error_code(payload) == 0


def safe_record(profile, raw):
    if not isinstance(profile, str) or not profile or "/" in profile or "\\" in profile or profile in {".", ".."} or len(profile) > 72:
        raise ValueError("Unsafe profile name")
    if not isinstance(raw, dict) or not {"account", "jar", "refresh_token", "generation", "verified"} <= set(raw):
        raise ValueError("Incomplete state record")
    account = str(raw["account"])
    jar = raw["jar"]
    if not isinstance(jar, dict) or not isinstance(jar.get("header"), str) or not isinstance(jar.get("pairs"), list):
        raise ValueError("Invalid cookie record")
    if uid(jar["header"]) != account or not all(cookie_value(jar, k) for k in ("SESSDATA", "bili_jct", "DedeUserID")):
        raise ValueError("Account does not match cookies")
    if type(raw["generation"]) is not int or not 0 <= raw["generation"] <= 2_147_483_647:
        raise ValueError("Invalid generation")
    if raw.get("pending") is None and raw["verified"] is not True:
        raise ValueError("Only a verified session is publishable")
    if type(raw["verified"]) is not bool:
        raise ValueError("Invalid verification state")
    return {"profile": profile, "account": account, "jar": jar, "refresh_token": str(raw["refresh_token"]),
            "expires": max(0.0, float(raw.get("expires", 0))), "generation": raw["generation"],
            "pending": raw.get("pending"), "verified": raw["verified"]}
