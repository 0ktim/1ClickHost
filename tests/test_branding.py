import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


APP_FILE = Path(__file__).resolve().parents[1] / "main.py"
from oneclickhost import compat as APP


class BrandingTests(unittest.TestCase):
    def test_creator_identity_constants(self):
        self.assertEqual(APP.APP_NAME, "1ClickHost")
        self.assertEqual(APP.APP_AUTHOR, "0ktim")
        self.assertEqual(APP.APP_GITHUB, "https://github.com/0ktim")
        self.assertEqual(APP.APP_COPYRIGHT, "Copyright © 2026 0ktim")
        self.assertEqual(APP.APP_SLOGAN, "Your PC. Your Website. Your Freedom.")

    def test_shared_github_link_handler_opens_official_profile(self):
        with patch.object(APP.webbrowser, "open", return_value=True) as open_browser:
            self.assertTrue(APP.open_creator_github())
        open_browser.assert_called_once_with(APP.APP_GITHUB)

    def test_github_icon_is_created_without_extra_dependencies(self):
        icon = APP.github_icon_image("#94A3B8", 18)
        self.assertIsInstance(icon, APP.ctk.CTkImage)
        self.assertTrue((APP.ASSETS_DIR / "github-invertocat.png").is_file())

    def test_sidebar_icons_share_the_same_display_size(self):
        icons = [
            APP.navigation_icon_image(name, "#FFFFFF", size=20)
            for name in ("home", "sites", "logs", "settings")
        ]
        self.assertEqual([icon.cget("size") for icon in icons], [(20, 20)] * 4)

    def test_readme_has_creator_and_developer_section(self):
        readme = (APP_FILE.parent / "README.txt").read_text(encoding="utf-8")
        self.assertIn("### Creator & Developer", readme)
        self.assertIn("1ClickHost is created and developed by 0ktim.", readme)
        self.assertIn("[https://github.com/0ktim](https://github.com/0ktim)", readme)
        self.assertIn("Copyright © 2026 0ktim.", readme)


if __name__ == "__main__":
    unittest.main()
