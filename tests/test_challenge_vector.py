"""Offline test: Chromium WebCrypto key import only; no Bilibili request."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright
from relay.rsa import jwk
with sync_playwright() as p:
    b=p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe',headless=True)
    try:
        page=b.new_page(); page.goto("https://example.com/",wait_until="domcontentloaded",timeout=20000)
        ok=page.evaluate("async k => !!(await crypto.subtle.importKey('jwk',k,{name:'RSA-OAEP',hash:'SHA-256'},false,['encrypt']))",jwk())
        assert ok
        print('Chromium secure-origin WebCrypto public-key import passed')
    finally:b.close()
