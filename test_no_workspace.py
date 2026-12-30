import tempfile, unittest
from platform.db import PlatformDB
from platform.service import PlatformService

class NoWorkspaceTest(unittest.TestCase):
    def test_google_signin_creates_workspace_idempotent(self):
        svc = PlatformService(":memory:")
        r = svc.ensure_workspace_for_email('owner@firm.in','Owner','Owner & Co')
        self.assertTrue(r['created']); self.assertEqual(r['credit_balance'],100)
        r2 = svc.ensure_workspace_for_email('owner@firm.in','Owner','Other')
        self.assertFalse(r2['created']); self.assertEqual(r2['workspace_id'],r['workspace_id'])
        self.assertEqual(r2['credit_balance'],100)
    def test_existing_user_without_workspace(self):
        svc = PlatformService(":memory:")
        # user exists (e.g. invited/legacy) but no workspace
        import platform.service as s
        with svc.db.transaction() as conn:
            conn.execute("INSERT INTO users (id,email,display_name,status,created_at,updated_at) VALUES ('usr_x','legacy@firm.in','Legacy','active','2026-01-01','2026-01-01')")
        r = svc.ensure_workspace_for_email('legacy@firm.in','Legacy','Legacy Co')
        self.assertTrue(r['created']); self.assertEqual(r['credit_balance'],100)

if __name__=='__main__': unittest.main()
