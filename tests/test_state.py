"""Clean-room protocol tests: synthetic cookie values, no live Bilibili traffic."""
import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.protocol import clean_jar, needs_rotation
from relay.vault import Vault, CorruptStore
from relay.state import Engine, StateError

A = "98765432"
def jar(v):
    return clean_jar([{"name":"DedeUserID","value":A,"domain":".bilibili.com","path":"/","secure":True}, {"name":"SESSDATA","value":v+"-session","domain":".bilibili.com","path":"/","secure":True}, {"name":"bili_jct","value":v+"-csrf","domain":".bilibili.com","path":"/","secure":True}])
def fresh(v="new", t="new-token", conf=None):
    return {"account":A,"jar":jar(v),"expires":1234,"refresh_token":t,"confirmation":conf or {"code":0},"verification":True}

class ModelTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(); self.p=Path(self.t.name)/"vault.enc"
        self.v=Vault(self.p,encrypt=lambda b:b[::-1],decrypt=lambda b:b[::-1]); self.m=Engine(self.v,"main")
    def tearDown(self): self.t.cleanup()
    def new(self): return self.m.start(A,jar("old"),"old-token",1000,{"code":0,"data":{"refresh":False}})
    def intent(self):
        self.new(); a=fresh("old","old-token"); a["status"]={"code":0,"data":{"refresh":True}}; assert self.m.before_exchange(a,"c"*32)["pending"]["phase"]=="exchange"
    def test_no_rotation_if_not_due(self):
        self.new();self.assertEqual(self.m.evaluate({"code":0,"data":{"refresh":False}}),"current")
        self.assertEqual(self.m.evaluate({"code":0,"data":{"refresh":"false"}}),"unknown")
    def test_roundtrip_progresses_only_after_confirmation(self):
        self.intent();self.assertEqual(self.m.after_exchange(fresh()),"confirm")
        self.assertEqual(self.m.after_confirm(fresh(conf={"code":-400})),"verify-confirmed")
        self.assertEqual(self.m.after_confirm(fresh()),"ready")
        r=self.v.read("main");self.assertEqual(r["generation"],1);self.assertIsNone(r["pending"])
    def test_foreign_account_in_response_is_not_activated(self):
        self.intent(); a=fresh(); a["account"]="11111111"; self.assertRaises(StateError,self.m.after_exchange,a)
    def test_changed_cookies_with_next_token_are_bound_before_confirmation(self):
        self.intent(); a=fresh(); a["jar"]=jar("different"); self.assertEqual(self.m.after_exchange(a),"confirm"); self.assertEqual(self.m.after_confirm(a),"ready")
    def test_missing_reply_can_be_reconciled_without_another_exchange(self):
        self.intent();self.assertEqual(self.m.after_exchange(fresh("old","old-token")),"unconfirmed")
        self.assertEqual(self.m.after_exchange(fresh()),"confirm")
    def test_transport_exception_not_auth_revocation(self):
        self.intent();self.assertEqual(self.m.after_exchange({"account":A,"verification":True,"exchange":None}),"unconfirmed")
    def test_existing_record_cannot_be_silently_replaced(self):
        self.new()
        with self.assertRaises(StateError): self.new()
    def test_encrypted_envelope_does_not_contain_plaintext(self):
        self.new();raw=self.p.read_bytes();self.assertTrue(raw.startswith(b"BSR1!"));self.assertNotIn(b"old-session",raw)
    def test_corrupt_vault_never_overwritten(self):
        self.p.write_bytes(b"not a credential");v=Vault(self.p,encrypt=lambda b:b,decrypt=lambda b:b)
        with self.assertRaises(CorruptStore):v.put("main",{"gold":"bad"})
        self.assertEqual(self.p.read_bytes(),b"not a credential")
    def test_corrupt_pending_record_raises(self):
        self.intent();self.p.write_bytes(b"BSR1!broken")
        with self.assertRaises(CorruptStore):self.m.evaluate({"code":0,"data":{"refresh":True}})
    def test_safe_profile_name(self):
        with self.assertRaises(ValueError):Engine(self.v,"..").start(A,jar("old"),"old",1,{"code":0,"data":{"refresh":False}})

if __name__=="__main__": unittest.main()
