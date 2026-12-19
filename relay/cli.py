"""Explicit local dedicated-profile prototype. No daily browser data or installation."""
from pathlib import Path
import argparse, os
from .protocol import needs_rotation, uid
from .state import Engine
from .vault import Vault
from .dpapi import _crypt
from .browser_api import BrowserProtocol

def vault_at(base):
    base.mkdir(parents=True, exist_ok=True)
    return Vault(base/"credentials.vault",encrypt=lambda b:_crypt(b,encrypt=True,scope="user"),decrypt=lambda b:_crypt(b,encrypt=False,scope="user"))

def context(pw, base, visible):
    exe=os.environ.get("BILI_BROWSER_PATH",r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    if not Path(exe).is_file(): raise FileNotFoundError("Chrome not found")
    return pw.chromium.launch_persistent_context(str(base/"chromium"),executable_path=exe,headless=not visible,
      args=["--no-first-run","--disable-extensions","--disable-sync","--disable-background-networking","--no-default-browser-check"])

def state_for(api):
    status=api.status(); api.go_home()
    return {"status":status,"jar":api.cookies(),"refresh_token":api.refresh_token()}

def login(pw, base):
    ctx=context(pw,base,True)
    try:
        ctx.pages[0].goto("https://www.bilibili.com/",wait_until="domcontentloaded",timeout=45000)
        print("专用 B 站窗口已打开；在此扫码。登录后按 Enter 结束，Ctrl+C 取消。",flush=True)
        try: input()
        except EOFError: return False
    finally: ctx.close()
    return True

def check(pw,base,engine):
    ctx=context(pw,base,False)
    try:
        api=BrowserProtocol(ctx.pages[0]); first=state_for(api)
        if engine.vault.read(engine.profile) is None:
            status,jar,token=first["status"],first["jar"],first["refresh_token"]
            if needs_rotation(status) is None or not token: return 3,"login-required-or-unknown"
            expires=next((x.get("expires") or 0 for x in ctx.pages[0].context.cookies("https://www.bilibili.com/") if x["name"]=="SESSDATA"),0)
            engine.start(uid(jar["header"]),jar,token,expires,status); return 0,"initialized"
        decision=engine.evaluate(first["status"])
        if decision!="rotate": return (0 if decision=="current" else 3),decision
        challenge=api.challenge(); before=state_for(api); before["account"]=uid(before["jar"]["header"])
        engine.before_exchange(before,challenge)
        reply=api.exchange(before["refresh_token"],challenge); api.go_home(); after=state_for(api)
        after.update({"account":uid(after["jar"]["header"]),"verification":needs_rotation(after["status"]) is not None,"exchange":reply})
        phase=engine.after_exchange(after)
        if phase!="confirm": return 2,phase
        stored=engine.vault.read(engine.profile)["pending"]
        if after["jar"]["pairs"]!=stored["next_jar"] or after["refresh_token"]!=stored["next_token"]: return 2,"verify-confirmed"
        after["confirmation"]=api.confirm(stored["old_token"]); result=engine.after_confirm(after)
        return (0 if result=="ready" else 2),result
    finally: ctx.close()

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument("mode",choices=["login","check"]); ap.add_argument("--base",type=Path,required=True); ap.add_argument("--profile",default="main")
    args=ap.parse_args(argv); base=args.base.resolve()
    if base==base.anchor or base.is_file(): raise SystemExit("Give a dedicated directory")
    engine=Engine(vault_at(base),args.profile)
    from playwright.sync_api import sync_playwright,Error
    try:
        with sync_playwright() as pw:
            if args.mode=="login":
                if not login(pw,base): return 2
                return check(pw,base,engine)[0]
            return check(pw,base,engine)[0]
    except Error: return 4

if __name__=="__main__": raise SystemExit(main())
