import json, os, sys, tempfile, threading, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent / "web"))
from voucher_selection import (RegistryCorrupt, company_registry_path, fingerprint,
                               load_completed_registry, record_completed)

def v(date="20260401", ledger="Cash A/c", ref="R1", extra=None):
    e=[{"ledger":ledger,"amount":-100},{"ledger":"Sales","amount":100}]
    if extra: e+=extra
    return {"voucher_type":"Sales","date":date,"reference":ref,"entries":e}

class Fingerprint(unittest.TestCase):
    def test_variants(self):
        base=fingerprint(v(),"Co X")
        for d in ["1/4/2026","01-Apr-2026","01/04/2026","2026-04-01","1 Apr 2026"]:
            self.assertEqual(base, fingerprint(v(date=d),"co  x"), d)
        self.assertEqual(base, fingerprint(v(ledger="Cash  A/c",ref=" r1 ",
            extra=[{"ledger":"Zero","amount":0}]),"Co X"))
    def test_different_amount_differs(self):
        x=v(); x["entries"][0]["amount"]=-101; x["entries"][1]["amount"]=101
        self.assertNotEqual(fingerprint(v(),"C"), fingerprint(x,"C"))

class Registry(unittest.TestCase):
    def test_corrupt_fails_loud(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"registry.json"; p.write_text("{broken")
            with self.assertRaises(RegistryCorrupt): load_completed_registry(p)
            p.write_text('{"nope":1}')
            with self.assertRaises(RegistryCorrupt): load_completed_registry(p)
    def test_no_eviction_and_concurrent_record(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"registry.json"
            record_completed([f"fp{i}" for i in range(6000)], path=p)
            self.assertEqual(6000, len(load_completed_registry(p)))
            ts=[threading.Thread(target=record_completed,args=([f"t{i}"],),kwargs={"path":p}) for i in range(10)]
            [t.start() for t in ts]; [t.join() for t in ts]
            fps=load_completed_registry(p)
            self.assertEqual(6010, len(fps))
    def test_company_path_shared(self):
        self.assertEqual(company_registry_path("Acme  Ltd"), company_registry_path("acme ltd"))
        self.assertNotEqual(company_registry_path("Acme"), company_registry_path("Other"))

class ServerHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.pop("TALLYBRIDGE_CLOUD_CONSENT",None)
        import server; cls.s=server
    def test_strict_bool(self):
        self.assertFalse(self.s._strict_bool("false",default=True))
        self.assertTrue(self.s._strict_bool("true"))
        self.assertTrue(self.s._strict_bool(None,default=True))
    def test_body_types(self):
        self.assertTrue(self.s._validate_body_types("/api/push",{"vouchers":"x"}))
        self.assertTrue(self.s._validate_body_types("/api/push",{"vouchers":[{"entries":"x"}]}))
        self.assertTrue(self.s._validate_body_types("/api/create_ledger",{"name":123}))
        self.assertIsNone(self.s._validate_body_types("/api/push",{"vouchers":[v()]}))
    def test_cloud_consent_provider_coherence(self):
        # Provider-bound: document cloud posts to the OpenAI/OpenRouter
        # host, so Gemini consent alone must NOT enable it (inverted
        # consent bug fixed 2026-12-30).
        for k in ("LLM_BASE_URL","OPENROUTER_BASE_URL","TALLYBRIDGE_CLOUD_CONSENT",
                  "TALLYBRIDGE_OPENAI_CONSENT"):
            os.environ.pop(k,None)
        os.environ["TALLYBRIDGE_GEMINI_CONSENT"]="1"
        try:
            self.assertFalse(self.s._cloud_admin_enabled())
            self.assertTrue(self.s._cloud_admin_enabled("gemini"))
            self.assertFalse(self.s._cloud_admin_enabled("openrouter"))
        finally: os.environ.pop("TALLYBRIDGE_GEMINI_CONSENT",None)
        os.environ["TALLYBRIDGE_CLOUD_CONSENT"]="1"
        try: self.assertTrue(self.s._cloud_admin_enabled())
        finally: os.environ.pop("TALLYBRIDGE_CLOUD_CONSENT",None)
    def test_proxy_not_local(self):
        # Fail-closed default: loopback alone is NOT local mode; only an
        # explicit TALLYBRIDGE_LOCAL=1 opt-in is, and proxy headers or
        # TALLYBRIDGE_HOSTED=1 always override it.
        class H: headers={"X-Forwarded-For":"1.2.3.4"}
        class Srv: server_address=("127.0.0.1",8080)
        h=H(); h.server=Srv(); h.client_address=("127.0.0.1",1234)
        for k in ("TALLYBRIDGE_LOCAL","TALLYBRIDGE_LOCAL_MODE","TALLYBRIDGE_HOSTED"):
            os.environ.pop(k,None)
        h.headers={}
        self.assertFalse(self.s._is_local_mode(h))  # loopback != local
        self.assertFalse(self.s._demo_auth_allowed(h))
        os.environ["TALLYBRIDGE_LOCAL"]="1"
        try:
            self.assertTrue(self.s._is_local_mode(h))
            self.assertTrue(self.s._demo_auth_allowed(h))
            h.headers={"X-Forwarded-For":"1.2.3.4"}
            self.assertFalse(self.s._is_local_mode(h))  # proxy kills local
            h.headers={}
            os.environ["TALLYBRIDGE_HOSTED"]="1"
            self.assertFalse(self.s._is_local_mode(h))  # hosted wins
            self.assertFalse(self.s._demo_auth_allowed(h))
            os.environ["ALLOW_DEMO_AUTH"]="1"
            self.assertTrue(self.s._demo_auth_allowed(h))  # explicit opt-in
        finally:
            for k in ("TALLYBRIDGE_LOCAL","TALLYBRIDGE_HOSTED","ALLOW_DEMO_AUTH"):
                os.environ.pop(k,None)

if __name__=="__main__": unittest.main()
