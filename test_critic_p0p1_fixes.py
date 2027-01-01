#!/usr/bin/env python3
"""Critic P0/P1 fixes (2026-12-30) regression contracts.

P0: voucher draft storage keyed by account+workspace+client — the
resume banner/draft must never leak across workspaces or clients
(screenshot 06 showed "Resume Typed entry" in a second workspace).
P1: labelled workspace/client switchers, profile pill synced to the
active workspace, account security out of the connectors modal,
second-workspace 0-credits explanation before/at creation, connector
artefact naming matching the served file (.exe vs dev .zip), mobile
topbar truncation + SHA overflow, sync masters disabled until a
company is registered, Zoho human labels/help links (no fake OAuth).

Run: python3 -m unittest test_critic_p0p1_fixes -v
"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
APP = (ROOT / "web/static/js/app.js").read_text()
AI = (ROOT / "web/static/js/ai.js").read_text()
INDEX = (ROOT / "web/static/index.html").read_text()
POLISH = (ROOT / "web/static/css/polish.css").read_text()
CONNECTOR_PAGE = (ROOT / "web/static/connector.html").read_text()


class TestDraftScope(unittest.TestCase):
    def test_key_function_scopes_by_workspace_and_client(self):
        m = re.search(r"function draftStorageKey\(scope\) \{.*?\n  \}",
                      APP, re.S)
        self.assertIsNotNone(m)
        script = (
            "function currentDraftScope(){return{email:'a@firm.in',"
            "workspace:'ws1',client:'Acme'};}\n" + m.group(0) + "\n"
            "const base={email:'a@firm.in',workspace:'ws1',client:'Acme'};"
            "console.log(JSON.stringify([draftStorageKey(base),"
            "draftStorageKey({...base,workspace:'ws2'}),"
            "draftStorageKey({...base,client:'Beta'}),"
            "draftStorageKey({...base,client:''}),"
            "draftStorageKey(base)]));")
        out = subprocess.run(["node", "-e", script], capture_output=True,
                             text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        keys = json.loads(out.stdout)
        self.assertEqual(len(set(keys[:4])), 4,
                         f"workspace/client must change the key: {keys}")
        self.assertEqual(keys[0], keys[4], "same scope, same key")
        self.assertIn("ws1", keys[0])
        self.assertIn("Acme", keys[0])

    def test_legacy_email_only_key_never_read(self):
        # Legacy key may only be deleted, never resumed.
        self.assertNotIn("getItem(`tallybridge_draft_${email}`)", APP)
        self.assertIn("purgeLegacyDraftKey", APP)
        self.assertIn("removeItem(`tallybridge_draft_${email}`)", APP)

    def test_payload_scope_validated_and_banner_scoped(self):
        self.assertIn("scope: { email: scope.email", APP)
        self.assertIn("!sameDraftScope(parsed.scope, scope)", APP)
        self.assertIn("sameDraftScope(state._draftScope, scope)", APP)
        self.assertIn("Drafts never carry across workspaces or clients", APP)

    def test_typed_entry_claims_scope_and_saves(self):
        self.assertIn("claimDraftScope", AI)
        self.assertIn("saveDraftState", AI)
        self.assertIn("state._draftScope = currentDraftScope()", APP)

    def test_client_switch_reevaluates_banner(self):
        self.assertIn("state.account.selected_client = sel.value", APP)
        self.assertRegex(APP, r"echoClient\(\);\s*\n\s*// Resume banner")


class TestSwitchersAndProfile(unittest.TestCase):
    def test_switchers_labelled_and_labels_never_hidden(self):
        self.assertIn('class="tb-switch-label">Workspace<', INDEX)
        self.assertIn('class="tb-switch-label">Client<', INDEX)
        self.assertIn(".tb-switch-label{display:block!important", POLISH)

    def test_profile_pill_synced_to_active_workspace(self):
        self.assertIn('id="userWorkspaceLabel"', INDEX)
        self.assertIn("syncProfilePillWorkspace", APP)
        self.assertIn("Active workspace: ${wsName}", APP)
        self.assertIn("active workspace ${wsName}", APP)


class TestAccountPanelSplit(unittest.TestCase):
    def test_security_not_rendered_in_connectors_modal(self):
        self.assertIn("const connectorsHtml =", APP)
        self.assertIn("const securityHtml =", APP)
        self.assertIn("section === 'connector' ? connectorsHtml", APP)
        self.assertIn("section === 'security' ? securityHtml", APP)
        # Connectors block itself contains no security markup.
        block = APP.split("const connectorsHtml =")[1].split(
            "const securityHtml =")[0]
        self.assertNotIn("Account security", block)
        self.assertNotIn("changePassword", block)

    def test_titles_per_section(self):
        self.assertIn("connector: 'Connectors'", APP)
        self.assertIn("security: 'Account security'", APP)


class TestSecondWorkspaceCredits(unittest.TestCase):
    def test_explained_before_creation(self):
        self.assertIn("Create an additional workspace?", APP)
        self.assertIn("starts at 0 credits", APP)
        self.assertIn("once per mailbox", APP)
        self.assertIn("not shared between workspaces", APP)
        self.assertIn("+ New workspace", APP)
        self.assertIn("(starts at 0 credits)", APP)

    def test_explained_at_creation_and_in_zero_state(self):
        self.assertIn("tb_workspace_notice", APP)
        self.assertIn("additional workspaces start at 0", APP)
        self.assertIn("This workspace has 0 credits", APP)


class TestConnectorArtefact(unittest.TestCase):
    def test_labels_follow_served_filename(self):
        self.assertIn("function connectorArtefact(info)", APP)
        self.assertIn("endsWith('.exe')", APP)
        self.assertIn("Developer bundle (.zip)", APP)
        self.assertIn("needs Python 3.11+", APP)
        # No unconditional .exe promise in static markup/cards.
        self.assertNotIn("Connector app (.exe)", APP)
        self.assertNotIn("Download connector (.exe)</a>", INDEX)
        self.assertNotIn(">Download TallyBridge Connector (.exe)</a>",
                         CONNECTOR_PAGE)
        self.assertIn("developer bundle (.zip), not a standalone .exe yet",
                      CONNECTOR_PAGE)

    def test_bundle_info_is_honest_dev_zip(self):
        from connector_agent.bundle import bundle_info
        info = bundle_info("https://example.invalid")
        self.assertTrue(info["filename"].endswith(".zip"))
        self.assertIn("-dev", info["filename"])
        self.assertFalse(info["signed"])
        self.assertIn("developer bundle", info["note"].lower())

    def test_sha_wraps(self):
        self.assertIn(".tb-sha", POLISH)
        self.assertIn("word-break:break-all", POLISH)
        self.assertRegex(CONNECTOR_PAGE, r'id="bundleInfo"[^>]*\bwrap-anywhere\b')

    def test_sync_masters_disabled_until_company(self):
        self.assertIn("btn.disabled = !hasCompany", APP)
        self.assertIn("Sync is disabled until a company is registered", APP)
        self.assertIn("hasCompany ? '' : ' disabled", APP)


class TestZohoHumanLabels(unittest.TestCase):
    def test_describe_labels_are_human(self):
        from connectors.zoho import ZohoBooksConnector
        creds = ZohoBooksConnector().describe()["credentials"]
        labels = {c["name"]: c["label"] for c in creds}
        self.assertEqual(labels["refresh_token"],
                         "Refresh token (recommended)")
        self.assertEqual(labels["client_id"], "Client ID")
        self.assertEqual(labels["organization_id"], "Organisation ID")
        for c in creds:
            self.assertNotEqual(c["label"], c["name"])
            self.assertTrue(c["help"], c["name"])
            self.assertNotIn("list_companies()", c["help"])

    def test_help_links_and_no_fake_oauth(self):
        self.assertIn("No one-click Zoho sign-in here", APP)
        self.assertIn("https://api-console.zoho.in/", APP)
        self.assertIn("https://www.zoho.com/books/api/v3/", APP)
        self.assertIn("humanLabel(c)", APP)
        # Field rendering must not use the raw slot name as the label.
        self.assertNotIn("escapeHtml(c.name) + (c.required", APP)


class TestMobileTopbar(unittest.TestCase):
    def test_topbar_wraps_switchers_full_row(self):
        self.assertIn("@media (max-width:760px)", POLISH)
        self.assertIn(".tb-client-switch{flex:1 1 42%", POLISH)
        self.assertIn("flex-wrap:wrap!important", POLISH)


if __name__ == "__main__":
    unittest.main()
