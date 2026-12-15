import os
import unittest
from pathlib import Path
from playwright.sync_api import sync_playwright
from store import games, country, Notice, inspect_cart, add


class Tests(unittest.TestCase):
    def test_country(self):
        names = {"Germany": "DE"}
        self.assertEqual(country("Country: Russian Federation", {"Russian Federation": "RU"}), "RU")
        self.assertEqual(country("Country:\nGermany", names), "DE")
        with self.assertRaises(Notice):
            country("Currency: EUR", names)

    def test_browser(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
            page = browser.new_page()
            page.route("**/*", lambda route: route.abort())
            page.set_default_timeout(3000)
            page.set_content("""<select aria-label="Store Country">
                <option>Germany</option></select>""")
            self.assertIn("есть", inspect_cart(page, ["Germany"]))
            page.set_content("""<div class="game_area_purchase_game">
                <div class="game_purchase_price">$1</div>
                <div class="btn_addtocart"><button onclick="this.innerText='Added'">
                Add to Cart</button></div></div>""")
            add(page)
            self.assertEqual(page.locator("button").inner_text(), "Added")
            if os.getenv("SEARCH_HTML"):
                page = browser.new_page(java_script_enabled=False)
                page.route("**/*", lambda route: route.abort())
                page.set_content(Path(os.environ["SEARCH_HTML"]).read_text(encoding="utf8"),
                                 wait_until="domcontentloaded")
                results = games(page, 3)
                self.assertEqual(len(results), 3)
                print([x["price"] for _, x in results])
            browser.close()
