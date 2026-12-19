"""Bilibili public Web renewal contract: observed endpoints, not player parsing."""

from __future__ import annotations

from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Any, Mapping, Protocol
import json
import re
import os
from pathlib import Path
import time

REMOTE_AUTH = {-101, -111, 86095}
ORIGIN = "https://www.bilibili.com"


def canonical_pairs(raw_cookie: str) -> dict[str, str]:
    triples = {}
    for item in raw_cookie.split(";"):
        k, sep, v = item.strip().partition("=")
        if not sep or not k or k in triples:
            raise ValueError("Malformed or ambiguous cookie record")
        triples[k] = v
    return triples


def uid(raw: str) -> str:
    pairs = canonical_pairs(raw)
    value = canonical_pairs(raw).get("DedeUserID", "")
    if not re.fullmatch(r"[0-9]{3,24}", value):
        raise ValueError("No account identity")
    return value


def stamp_seconds(value: float) -> float:
    """Treat browser timestamps in seconds, if present; never use this for refresh decisions."""
    return float(max(0, value))


def clean_jar(jar: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted((x for x in jar if x.get("name")), key=lambda x:x["name"])
    if len({x["name"] for x in ordered}) != len(ordered):
        raise ValueError("More than one cookie with the same name")
    # The reuse surface is a fresh, isolated browser jar: never a partial identity.
    return {"pairs": [{k:x[k] for k in ("name","value","domain","path","secure") if k in x} for x in ordered],
            "header": "; ".join(f"{x['name']}={x['value']}" for x in ordered)}


def valid_identity(jar: Mapping[str, Any], account: str) -> bool:
    pairs = {x["name"]:x["value"] for x in jar["pairs"]}
    return pairs.get("DedeUserID")==account and bool(pairs.get("SESSDATA")) and bool(pairs.get("bili_jct")) and bool(account)


def error_code(payload: Any) -> int | None:
    if not isinstance(payload,dict):
        return None
    code=payload.get("code")
    return code if type(code) is int else None


def needs_rotation(payload: Any) -> bool | None:
    """Return only when the server made an explicit decision. Never infer from dates."""
    code=error_code(payload)
    if code != 0:
        return None
    data=payload.get("data")
    if not isinstance(data,dict):
        return None
    f=data.get("refresh")
    return f if type(f) is bool else None


def confirmed_rotation(payload: Any) -> bool:
    return error_code(payload) == 0


def safe_record(profile: str, raw: Mapping[str, Any]) -> dict[str, Any]:
    """Accept only an internally produced record with bounded public field names."""
    allow={"profile","account","jar","refresh_token","expires","generation","pending","verified"}
    if "/" in profile or "\\" in profile or profile in ("", ".", "..") or len(profile) > 72:
        raise ValueError("Unsafe profile name")
    if not isinstance(raw,dict) or not {"account","jar","refresh_token","generation","verified"} <= set(raw):
        raise ValueError("Incomplete state record")
    account=str(raw["account"])
    account_check=uid(raw["jar"].get("header",""))
    if account != account_check or not valid_identity(raw["jar"],account):
        raise ValueError("Account does not match retained credential set")
    if type(raw["generation"]) is not int or not 0<=raw["generation"]<=2_147_483_647:
        raise ValueError("Invalid generation")
    state="pending" if raw.get("pending") is not None else "verified"
    if state=="verified" and raw["verified"] is not True:
        raise ValueError("Unconfirmed session cannot be published")
    if state=="pending" and not raw["verified"] in {True,False}:
        raise ValueError("Malformed pending flag")
    return {"profile":profile, "account":account, "jar":raw["jar"], "refresh_token":str(raw["refresh_token"]),
            "expires":stamp_seconds(raw.get("expires",0)), "generation":raw["generation"],
            "pending":raw.get("pending"), "verified":raw["verified"]}


def activation(prev: Mapping[str, Any], now: dict[str, Any], confirm_reply: Any) -> dict[str, Any]:
    """State transition after the confirmation server accepts the generation and its old token."""
    if not confirmed_rotation(confirm_reply):
        raise RuntimeError("Confirmation not accepted")
    p=prev["pending"]
    if p is None or p.get("phase")!="confirm" or p.get("next_token")!=now["refresh_token"] or not confirmed_rotation(now.get("confirmation")):
        raise RuntimeError("Do not promote an incomplete transaction")
    if now["account"]!=prev["account"] or uid(now["jar"]["header"])!=prev["account"]:
        raise RuntimeError("Different account from initial grant")
    return {"profile":prev["profile"], "account":prev["account"], "jar":now["jar"], "refresh_token":now["refresh_token"],
            "expires":now["expires"], "generation":prev["generation"]+1, "pending":None, "verified":True}
