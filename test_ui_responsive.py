"""Responsive topbar regression tests (2026-12-24).

Somit reported the UI looked zoomed in and the top-right profile could
not be seen properly. Root cause: .nav-right had a fixed ~1146px
min-content width with no shrink/wrap above 900px, so overflow-x:clip
cut the profile off even at 1440px; at <=900px the profile sat last in
a nowrap horizontal-scroll strip. These dependency-free checks pin the
structural fix; viewport behaviour was verified in a real browser at
320/375/390/768/1024/1280/1440 (profile fully visible, no page-level
horizontal overflow at every width).
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).parent
HTML = (ROOT / "web/static/index.html").read_text(encoding="utf-8")
CSS = (ROOT / "web/static/css/style.css").read_text(encoding="utf-8")
LAYER = CSS.split("Responsive topbar fix (2026-12-24)", 1)[1]


class TestSharedPages(unittest.TestCase):
    def test_all_pages_use_the_shared_bundle(self):
        for path in (ROOT / "web/static").rglob("*.html"):
            with self.subTest(page=path.name):
                page = path.read_text(encoding="utf-8")
                self.assertIn('name="viewport"', page)
                self.assertIn('/static/js/theme.js', page)
                self.assertEqual(page.count('/static/css/global.css'), 1)
                self.assertNotRegex(page, r'<style\b|\sstyle\s*=')
                ids = re.findall(r'\sid="([^"]+)"', page)
                self.assertEqual(len(ids), len(set(ids)))

    def test_entry_picker_and_review_are_accessible(self):
        for element in ('browseDocuments', 'btnCameraSnap', 'btnNlDraft'):
            self.assertRegex(HTML, rf'<button [^>]*id="{element}"')
        self.assertIn('aria-controls="aiEngineCard"', HTML)
        self.assertIn('id="reviewTitle"', HTML)
        self.assertNotIn('>bank_statement.pdf</span>', HTML)


class TestProfilePlacement(unittest.TestCase):
    def test_profile_outside_nav_right(self):
        header = HTML.split("</header>", 1)[0]
        nav_right_close = header.rindex("</div>", 0, header.index('id="userMenuWrap"'))
        # profile wrap is a direct header child after .nav-right closes
        self.assertIn('class="user-menu-wrap hidden" id="userMenuWrap"', header)
        self.assertGreater(header.index('id="userMenuWrap"'), nav_right_close)
        self.assertEqual(HTML.count('id="userMenuWrap"'), 1)
        self.assertEqual(HTML.count('id="userProfilePill"'), 1)

    def test_viewport_meta_present(self):
        self.assertIn('name="viewport" content="width=device-width, initial-scale=1.0"', HTML)


class TestTopbarShrinks(unittest.TestCase):
    def test_nav_right_can_shrink_and_wrap_on_mobile(self):
        self.assertIn(".nav-right{flex:1 1 auto;min-width:0", LAYER)
        self.assertIn("flex-wrap:wrap;justify-content:flex-start;overflow:visible", LAYER)
        # the old nowrap scroll strip must not be reintroduced in this layer
        self.assertNotIn("overflow-x:auto;width:100%", LAYER)

    def test_profile_pinned_top_right_on_mobile(self):
        self.assertIn(".user-menu-wrap{order:2;margin-left:auto}", LAYER)
        self.assertIn(".nav-left{order:1", LAYER)
        self.assertIn(".nav-right{order:3", LAYER)

    def test_profile_tappable_and_dropdown_fits_320(self):
        self.assertIn(".user-profile-pill{min-width:44px;min-height:44px", LAYER)
        self.assertIn("width:min(260px,calc(100vw - 24px))", LAYER)

    def test_labels_collapse_before_clipping(self):
        for bp in ("1500px", "1380px", "1240px", "1120px", "1024px", "900px", "480px"):
            self.assertIn(f"@media (max-width:{bp})", LAYER)
        self.assertIn(".user-email{display:none}", LAYER)
        self.assertIn(".tally-status-card{flex:0 1 auto;min-width:0}", LAYER)

    def test_no_fixed_min_width_tally_card_in_layer(self):
        self.assertIsNone(re.search(r"\.tally-status-card\{[^}]*min-width:(?!0)", LAYER))

    def test_ios_focus_zoom_guard(self):
        self.assertIn(".main-content input,.main-content select,.main-content textarea", LAYER)
        self.assertIn("font-size:16px", LAYER)

    def test_mobile_chrome_compact_sticky_drawer(self):
        # critic round 1: stacked chrome ate 44-60% of phone screens
        self.assertIn('id="btnMobileNav"', HTML)
        self.assertIn(".tb-sidebar.tb-nav-open{display:block;position:fixed", CSS)
        self.assertIn(".top-nav{position:sticky;top:0", CSS)
        self.assertIn(".tally-short{display:inline", CSS)
        self.assertIn(".tb-sidebar .tb-nav-item{width:100%;min-height:48px", CSS)

    def test_grids_and_tables_do_not_widen_page(self):
        self.assertIn(".tb-two-col>*,.tb-hero>*", LAYER)
        self.assertIn(".tb-table-wrap,.results-table-wrap{overflow-x:auto;max-width:100%", LAYER)


if __name__ == "__main__":
    unittest.main()
