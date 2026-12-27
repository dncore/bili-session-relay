"""Synthetic offline tests for the clean-room protocol. No real account data."""
import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.protocol import clean_jar, needs_rotation, uid
from relay.vault import Vault, CorruptStore
from relay.state import Engine, StateError

A = "98765432"
def jar(v):
    return clean_jar([
        {"name":"DedeUserID","value":A,"domain":".bilibili.com","path":"/","secure":True},
        {"name":"SESSDATA","value":v+"-session","domain":".bilibili.com","path":"/","secure":True},
        {"name":"bili_jct","value":v+"-csrf","domain":".bilibili.com","path":"/","secure":True},
        {"name":"sid","value":v+"-sid","domain":".bilibili.com","path":"/","secure":True},
    ])
def status(flag): return {"code":0,"data":{"refresh":flag}}
def snap(v="old", token="old-token", flag=False, account=A):
    return {"status":status(flag),"jar":jar(v),"token":token,"expires":1000,"account":account}

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/"vault.enc"
        self.vault=Vault(self.path, encrypt=lambda b:b[::-1], decrypt=lambda b:b[::-1])
        self.engine=Engine(self.vault, "main")
    def tearDown(self): self.tmp.cleanup()
    def started(self, flag=False):
        return self.engine.start(snap(flag=flag))
    def intent(self):
        self.started(); return self.engine.before_exchange(snap(flag=True), "c"*32)
    def test_uninitialized_and_current(self):
        self.assertEqual(self.engine.evaluate(status(False)),"uninitialized")
        self.started(); self.assertEqual(self.engine.evaluate(status(False)),"current")
        self.assertEqual(self.engine.evaluate(status(True)),"rotate")
    def test_current_browser_updates_jar_after_no_refresh(self):
        self.started(); changed=snap(flag=False); changed["jar"]=jar("site-updated")
        rec=self.engine.observe_current(changed)
        self.assertEqual(rec["generation"],0); self.assertEqual(rec["jar"],changed["jar"])
    def test_malformed_or_unavailable_status_not_a_refresh_signal(self):
        self.started()
        for bad in (None, {}, {"code":0,"data":{"refresh":"false"}}, {"code":0,"data":"x"}):
            self.assertNotEqual(self.engine.evaluate(bad),"rotate")
    def test_persist_intent_before_one_use_operation(self):
        rec=self.intent()
        self.assertEqual(rec["pending"]["phase"],"exchange")
        self.assertEqual(self.vault.read("main")["refresh_token"],"old-token")
        self.assertNotIn(b"old-session",self.path.read_bytes())
    def test_challenge_or_old_identity_required(self):
        self.started()
        for ch in ("", "x"*33, "c"*31, "c"*32+"-"):
            with self.assertRaises(StateError): self.engine.before_exchange(snap(flag=True),ch)
        with self.assertRaises(StateError): self.engine.before_exchange(snap(token="wrong",flag=True),"c"*32)
        self.assertIsNone(self.vault.read("main")["pending"])
    def test_roundtrip_requires_both_exchange_and_confirmation(self):
        self.intent(); self.assertEqual(self.engine.after_exchange(snap("new","new-token"),{"code":0}),"confirm")
        self.assertEqual(self.vault.read("main")["refresh_token"],"old-token")
        self.assertEqual(self.engine.after_confirm(snap("new","new-token"),{"code":0}),"ready")
        r=self.vault.read("main"); self.assertEqual(r["refresh_token"],"new-token");self.assertEqual(r["generation"],1);self.assertIsNone(r["pending"])
    def test_failed_confirmation_does_not_publish_and_is_retryable(self):
        self.intent(); self.engine.after_exchange(snap("new","new-token"),{"code":0})
        self.assertEqual(self.engine.after_confirm(snap("new","new-token"),{"code":-400}),"verify-confirmed")
        self.assertEqual(self.engine.resume(snap("new","new-token")),"needs-confirm")
        self.assertEqual(self.engine.after_confirm(snap("new","new-token"),{"code":0}),"ready")
    def test_lost_exchange_reply_reconciles_new_browser_pair(self):
        self.intent(); self.assertEqual(self.engine.after_exchange(snap("new","new-token"),None),"confirm")
        self.assertEqual(self.engine.after_confirm(snap("new","new-token"),{"code":0}),"ready")
    def test_lost_reply_and_unchanged_browser_stays_pending(self):
        self.intent(); self.assertEqual(self.engine.after_exchange(snap(),None),"unconfirmed")
        self.assertEqual(self.engine.resume(snap()),"unconfirmed")
    def test_wrong_account_or_half_changed_pair_not_committed(self):
        self.intent(); self.assertEqual(self.engine.after_exchange(snap("old","new-token"),{"code":0}),"unconfirmed")
        with self.assertRaises(StateError): self.engine.after_exchange(snap("new","new-token",account="11111111"),{"code":0})
        self.assertEqual(self.vault.read("main")["pending"]["phase"],"exchange")
    def test_auth_failure_does_not_claim_published(self):
        self.intent(); self.assertEqual(self.engine.after_exchange(snap(),{"code":-101}),"authorization-revoked")
        self.assertFalse(self.vault.read("main")["verified"])
    def test_existing_record_never_silently_replaced(self):
        self.started()
        with self.assertRaises(StateError): self.started()
    def test_corrupted_vault_not_overwritten(self):
        self.path.write_bytes(b"garbage")
        with self.assertRaises(CorruptStore): self.vault.put("main",{"invalid":True})
        self.assertEqual(self.path.read_bytes(),b"garbage")
    def test_safe_profile_name_and_identity(self):
        with self.assertRaises(ValueError): Engine(self.vault,"..")
        with self.assertRaises(ValueError): self.engine.start(snap(account="11111111",flag=False))

    def test_official_refresh_commits_only_matching_new_pair(self):
        self.started()
        self.engine.before_official_refresh(snap(flag=True))
        self.assertEqual(self.vault.read("main")["pending"]["phase"], "official")
        self.assertEqual(self.engine.after_official_refresh(snap("new", "new-token", flag=True)), "unconfirmed")
        self.assertEqual(self.engine.after_official_refresh(snap("new", "new-token", flag=False)), "ready")
        rec = self.vault.read("main")
        self.assertEqual(rec["refresh_token"], "new-token")
        self.assertEqual(rec["generation"], 1)
        self.assertIsNone(rec["pending"])

    def test_official_refresh_resume_and_cancel_when_unchanged(self):
        self.started()
        self.engine.before_official_refresh(snap(flag=True))
        self.assertEqual(self.engine.resume(snap(flag=True)), "unconfirmed")
        self.assertTrue(self.engine.cancel_unstarted_official(snap(flag=True)))
        self.assertIsNone(self.vault.read("main")["pending"])
        self.engine.before_official_refresh(snap(flag=True))
        self.assertEqual(self.engine.resume(snap("new", "new-token", flag=False)), "official-complete")
        self.assertEqual(self.engine.after_official_refresh(snap("new", "new-token", flag=False)), "ready")

    def test_observe_current_adopts_official_site_refresh_for_same_account(self):
        self.started()
        adopted = self.engine.observe_current(snap("new", "new-token", flag=False))
        self.assertEqual(adopted["refresh_token"], "new-token")
        self.assertEqual(adopted["generation"], 1)
        with self.assertRaises(StateError):
            self.engine.observe_current(snap("new", "another-token", flag=False))

if __name__=="__main__": unittest.main()
