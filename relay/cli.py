"""Local Bilibili Web session relay. Manual login, explicit maintenance, no daemon."""
from __future__ import annotations
import argparse
import csv
import io
import json
import os
from pathlib import Path
import subprocess
import sys, shutil
import time

from .browser_api import BrowserProtocol, HOME
from .dpapi import _crypt
from .potplayer import default_config, sync_config
from .protocol import safe_record
from .state import Engine, StateError
from .vault import Vault, CorruptStore

def default_base():
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "BiliSessionRelay"

def tighten(base):
    base.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        r=subprocess.run(["whoami","/user","/fo","csv","/nh"],capture_output=True,check=True)
        sid=next(csv.reader(io.StringIO(r.stdout.decode("mbcs").strip())))[-1].strip()
        if not sid.startswith("S-1-"): raise RuntimeError("No current-user SID")
        acl=subprocess.run(["icacls",str(base),"/inheritance:r","/grant:r",f"*{sid}:(OI)(CI)F","*S-1-5-18:(OI)(CI)F","/Q"],capture_output=True)
        if acl.returncode: raise RuntimeError("Cannot restrict the dedicated directory")

def make_vault(base):
    return Vault(base/"credentials.vault",encrypt=lambda b:_crypt(b,True,"user"),decrypt=lambda b:_crypt(b,False,"user"))

def context(pw, base, visible):
    exe=os.environ.get("BILI_BROWSER_PATH",r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    if not Path(exe).is_file(): raise FileNotFoundError("Chrome not found")
    return pw.chromium.launch_persistent_context(str(base/"chromium"),executable_path=exe,headless=not visible,
        args=["--no-first-run","--disable-extensions","--disable-sync","--disable-background-networking","--no-default-browser-check"])

def login(pw, base):
    ctx=context(pw,base,True)
    try:
        page=ctx.pages[0];page.goto(HOME,wait_until="domcontentloaded",timeout=45000)
        print("专用 B 站窗口已打开；请在此扫码登录，成功后会自动关闭窗口。",flush=True)
        happy=0
        while True:
            time.sleep(2)
            try:
                names={x["name"] for x in ctx.cookies(HOME)}
                tok=page.evaluate("() => {const v=localStorage.getItem('ac_time_value');return typeof v==='string'&&/^[A-Za-z0-9_-]{20,256}$/.test(v);}")
            except Exception:
                break
            happy=happy+1 if {"SESSDATA","DedeUserID","bili_jct"}<=names and tok is True else 0
            if happy>=2: break
    finally:
        try:ctx.close()
        except Exception:pass

def export_session(base, record, config, no_sync):
    if no_sync: return "disabled"
    if not record.get("verified") or record.get("pending") is not None:
        return "not-confirmed"
    if config is None: return "config-not-found"
    try:
        return sync_config(config, record["jar"]["header"], backup_dir=base/"backups")
    except (OSError, ValueError):
        return "failed"

def finish(base, record, config, no_sync):
    sync=export_session(base,record,config,no_sync)
    state="ready" if record.get("verified") and record.get("pending") is None else "pending"
    return {"state":state,"generation":record["generation"],"sync":sync}

def confirm_now(api, engine):
    pending=engine.read()["pending"]
    reply=api.confirm(pending["old_token"])
    after=api.snapshot()
    answer=engine.after_confirm(after,reply)
    if answer=="ready": return "ready",engine.read()
    return answer,None

def maintain(pw, base, engine, config, no_sync):
    ctx=context(pw,base,False)
    try:
        api=BrowserProtocol(ctx.pages[0]); snap=api.snapshot()
        existing=engine.read()
        if existing is None:
            try: rec=engine.start(snap)
            except (StateError,ValueError): return 3,{"state":"login-required"}
            out=finish(base,rec,config,no_sync);return 0,out
        decision=engine.evaluate(snap.get("status"))
        if decision=="pending":
            resumed=engine.resume(snap)
            if resumed=="needs-confirm":
                answer,rec=confirm_now(api,engine)
                if rec is not None:
                    out=finish(base,rec,config,no_sync);return 0,out
                return 2,{"state":answer}
            return 3 if resumed=="authorization-revoked" else 2,{"state":resumed}
        if decision in {"expired","login-required"}:
            return 3,{"state":decision}
        if decision=="unknown": return 4,{"state":"status-unconfirmed"}
        if decision=="current":
            try: rec=engine.observe_current(snap)
            except StateError: return 3,{"state":"login-required"}
            out=finish(base,rec,config,no_sync);return 0,out
        # decision == rotate
        before=api.snapshot()
        challenge=api.challenge(before.get("timestamp"))
        try: engine.before_exchange(before,challenge)
        except StateError: return 2,{"state":"rotation-refused"}
        reply=api.exchange(before["token"],challenge)
        after=api.snapshot()
        try: outcome=engine.after_exchange(after,reply)
        except StateError: return 2,{"state":"identity-mismatch"}
        if outcome=="confirm":
            answer,rec=confirm_now(api,engine)
            if rec is not None:
                out=finish(base,rec,config,no_sync);return 0,out
            return 2,{"state":answer}
        return (3 if outcome=="authorization-revoked" else 2),{"state":outcome}
    finally:ctx.close()

def print_safe(status, code):
    print(json.dumps({"exit":code,**status},ensure_ascii=False),flush=True)

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode",choices=["login","status","maintain","export"])
    ap.add_argument("--base",type=Path,default=default_base())
    ap.add_argument("--profile",default="main")
    ap.add_argument("--config",type=Path,default=None,help="PotPlayer Bilibili_Config.json (auto-detected if omitted)")
    ap.add_argument("--no-sync",action="store_true"); ap.add_argument("--relogin",action="store_true")
    args=ap.parse_args(argv)
    base=args.base.expanduser().resolve()
    if base==base.anchor or base.is_file(): raise SystemExit("Specify a dedicated data directory")
    config=args.config.resolve() if args.config else default_config()
    try: tighten(base); vault=make_vault(base); engine=Engine(vault,args.profile)
    except (OSError,RuntimeError,ValueError): print_safe({"state":"storage-unavailable"},5);return 5
    if args.mode=="export":
        try: rec=engine.read()
        except CorruptStore: print_safe({"state":"invalid-vault"},5);return 5
        if rec is None:print_safe({"state":"login-required"},3);return 3
        sync=export_session(base,rec,config,args.no_sync);code=0 if sync in {"updated","unchanged","disabled"} else 5
        print_safe({"state":"ready" if rec.get("verified") else "expired","sync":sync},code);return code
    try:
        from playwright.sync_api import sync_playwright, Error as BrowserError
    except ImportError:
        print_safe({"state":"playwright-missing"},5);return 5
    try:
        with sync_playwright() as pw:
            if args.mode=="login":
                login(pw,base)
                if args.relogin and vault.path.exists():
                    backup=base/"backups"; backup.mkdir(parents=True,exist_ok=True)
                    shutil.copy2(vault.path,backup/("credentials.vault.before-relogin-"+str(int(time.time()))+".bin"))
                    vault.remove(args.profile)
            if args.mode=="status":
                ctx=context(pw,base,False)
                try:
                    s=BrowserProtocol(ctx.pages[0]).snapshot(); st=s["status"] or {}
                    data=s["status"].get("data") if isinstance(s["status"],dict) else None
                    print_safe({"state":"authenticated" if st.get("code")==0 else "not-authenticated","refresh":data.get("refresh") if isinstance(data,dict) else None,"token_present":bool(s["token"]),"cookie_present":bool(s["jar"])},0);return 0
                finally:ctx.close()
            code,star=maintain(pw,base,engine,config,args.no_sync);print_safe(star,code);return code
    except BrowserError:
        print_safe({"state":"browser-unavailable"},4);return 4
    except (CorruptStore,ValueError):
        print_safe({"state":"invalid-vault"},5);return 5

if __name__=="__main__":raise SystemExit(main())
