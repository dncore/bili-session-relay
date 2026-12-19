"""Clean-room, interactive implementation of the Bilibili web refresh endpoints.
The transport is owned Chromium, never a daily browser profile.
"""
from __future__ import annotations
import hashlib
import json
import time
from urllib.parse import urlencode, urlsplit
from .protocol import clean_jar, error_code, uid

HOME = "https://www.bilibili.com/"
INFO = "https://passport.bilibili.com/x/passport-login/web/cookie/info"
EXCHANGE = "https://passport.bilibili.com/x/passport-login/web/cookie/refresh"
CONFIRM = "https://passport.bilibili.com/x/passport-login/web/confirm/refresh"
CHALLENGE = "https://www.bilibili.com/correspond/1/"
# Public verification key published in the community reverse-engineering note
# (bilibili-API-collect, Web Cookie refresh). Not extracted from player source.
_RSA_N = 77412408823850832535657297344502072614562320016317257338015271798553935215879259658829754601255213593431701527641885378508182559489605996920874792382758612650618957269964562907466654421611990353888918985369277127721191166191279205834292578815802372585815510125901188278702519948423046301107536922239665813201
_RSA_E = 65537


def parse_url(url: str):
    p=urlsplit(url)
    if not (p.username is None and p.password is None and p.port in {None,443} and p.scheme=="https" and p.hostname in {"www.bilibili.com","passport.bilibili.com"}):
        raise ValueError("Unexpected authentication URL")
    return p


def _query(values: dict[str, str]) -> str:
    return urlencode(values)


def challenge_file(url: str, now_ms: int) -> str:
    """Return a Bilibili correspond URL. Public-key encrypt operation is directly in the browser."""
    p=parse_url(url)
    if p.hostname!="www.bilibili.com" or p.path not in {"/","/index.html"}: raise ValueError("Challenge must use Bilibili web origin")
    return CHALLENGE


def _json(response):
    if not isinstance(response,dict) or response.get("http") != 200:
        return None
    try: obj=json.loads(response["text"])
    except (ValueError,TypeError): return None
    return obj if isinstance(obj,dict) else None


class BrowserProtocol:
    """Browser adapter exposes the two network operations, no player/session code."""
    def __init__(self, page, *, timeout_ms=30000):
        self.page,self.timeout_ms=page,timeout_ms

    def status(self):
        response=self.page.goto(INFO,wait_until="domcontentloaded",timeout=self.timeout_ms)
        if self.page.url != INFO: return None
        return self.page.evaluate("""() => {try{return JSON.parse(document.body.innerText)}catch{return null}}""")

    def go_home(self):
        r=self.page.goto(HOME,wait_until="domcontentloaded",timeout=self.timeout_ms)
        if self.page.url != HOME: raise ValueError("Home origin changed")

    def cookies(self):
        return clean_jar(self.page.context.cookies(HOME))

    def refresh_token(self):
        token=self.page.evaluate("""() => {const v=localStorage.getItem('ac_time_value');return typeof v==='string' && /^[a-zA-Z0-9_-]{20,256}$/.test(v) ? v : '';}""")
        if not isinstance(token,str): raise ValueError("Invalid token storage")
        return token

    def browser_fetch(self,url:str,values=None):
        if url not in (EXCHANGE,CONFIRM): raise ValueError("Not an allowed refresh operation")
        body=_query(values) if values is not None else None
        return self.page.evaluate("""async ([url,body]) => {try{
          const r=await fetch(url,{method:'POST',credentials:'include',redirect:'error',cache:'no-store',headers:{'Content-Type':'application/x-www-form-urlencoded'},body});
          return {http:r.status,text:await r.text()};
        }catch(_){return {http:0}}}""",[url,body])

    def challenge(self):
        # Use the owned Bilibili page rather than an HTTP client. The nonce stays memory-only.
        self.go_home()
        key={"kty":"RSA","n":base64url(_RSA_N),"e":base64url(_RSA_E),"alg":"RSA-OAEP-256","ext":True,"key_ops":["encrypt"]}
        digest=self.page.evaluate("""async ([k,m]) => {
          const key=await crypto.subtle.importKey('jwk',k,{name:'RSA-OAEP',hash:'SHA-256'},false,['encrypt']);
          const cipher=new Uint8Array(await crypto.subtle.encrypt({name:'RSA-OAEP'},key,new TextEncoder().encode(m)));
          return Array.from(cipher,b=>b.toString(16).padStart(2,'0')).join('');
        }""",[key,"refresh_"+str(int(time.time()*1000))])
        url=urlsplit(challenge_file(HOME,0))
        self.page.goto(url._replace(path=url.path+digest).geturl(),wait_until="domcontentloaded",timeout=self.timeout_ms)
        parse_url(self.page.url)
        v=self.page.locator("#1-name").all_text_contents()
        return v[0].strip() if len(v)==1 else ""

    def exchange(self,token,challenge):
        c={x["name"]:x["value"] for x in self.cookies()["pairs"]}
        return self.browser_fetch(EXCHANGE,{"csrf":c.get("bili_jct",""),"refresh_csrf":challenge,"source":"main_web","refresh_token":token})

    def confirm(self,old_token):
        c={x["name"]:x["value"] for x in self.cookies()["pairs"]}
        return self.browser_fetch(CONFIRM,{"csrf":c.get("bili_jct",""),"refresh_token":old_token})


def base64url(n:int) -> str:
    import base64
    return base64.urlsafe_b64encode(n.to_bytes((n.bit_length()+7)//8,"big")).decode("ascii").rstrip("=")
