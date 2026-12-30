"""Keep the static GitHub Pages entry point usable in every supported language."""
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import unittest
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from landing import build


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.elements = []
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


class LandingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = build.render()
        cls.elements = Page(cls.source).elements

    def test_up_to_date(self):
        self.assertEqual(self.source, build.OUTPUT.read_text(encoding="utf-8"),
                         "Rebuild with python3 tools/landing/build.py")
        self.assertNotIn("{{", self.source)

    def test_static_japanese_and_translations(self):
        self.assertIn(("html", {"lang": "ja"}), self.elements)
        translations = json.loads(self.source.split('id="translations">', 1)[1].split("</script>", 1)[0])
        self.assertEqual(set(translations), {"ja", "zh", "en"})
        for lang, table in translations.items():
            self.assertEqual(table.keys(), translations["ja"].keys(), lang)
            for product in ("task", "monitor", "orca"):
                for part in ("title", "intro", "head", "em"):
                    self.assertTrue(table[f"{product}.{part}"], lang)
        for tag, attrs in self.elements:
            if "data-t" in attrs:
                key = attrs["data-t"]
                value = escape(translations["ja"][key], quote=False)
                self.assertRegex(self.source, rf'data-t="{re.escape(key)}"[^>]*>{re.escape(value)}</')
            if tag == "img":
                self.assertIn("alt", attrs)
            for source, dest in (("data-alt", "alt"), ("data-label", "aria-label")):
                if source in attrs:
                    self.assertEqual(attrs[dest], translations["ja"][attrs[source]])
        for product in ("task", "monitor", "orca"):
            self.assertIn(">" + translations["ja"][product + ".head"] + "</span>", self.source)

    def test_navigation_and_local_assets(self):
        ids = [attrs["id"] for _, attrs in self.elements if "id" in attrs]
        self.assertEqual(len(ids), len(set(ids)))
        pages = [a["data-page"] for _, a in self.elements if "data-page" in a]
        self.assertEqual(pages, ["task", "monitor", "orca"])
        self.assertEqual(pages, [a["data-product"] for _, a in self.elements if "data-product" in a])
        for _, attrs in self.elements:
            for field in ("href", "src"):
                url = urlsplit(attrs.get(field, ""))
                if url.scheme:
                    continue
                if url.fragment:
                    self.assertIn(url.fragment, ids)
                if url.path:
                    self.assertTrue((build.OUTPUT.parent / url.path).is_file(), url.path)
        for suffix in ("", ".zh-CN", ".en"):
            self.assertTrue((build.OUTPUT.parent / f"readme/together{suffix}.svg").is_file())
