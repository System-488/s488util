"""Tests for the view file, the pages and the describer: uv run python -m unittest discover tests"""
import os
import re
import shutil
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

os.environ["XDG_CACHE_HOME"] = CACHE = tempfile.mkdtemp()

from s488util import check, describe, pages, viewfile  # noqa: E402
from test_check import TOP, tetra  # noqa: E402

ITEM = """system488: 1
kind: assembly
title: A <b>bold</b> gripper
status: draft
group: grippers
prints:
  - { title: Frame, stl: [stl/frame.stl] }
"""
VIEW = """system488: 1
from: [-1, -1, 1]
axes: { y: Forward }
pieces:
  # in place
  - { id: frame, label: Frame, group: Body, stl: assembly/frame.stl, colour: "#e8c547" }
  - { id: arm, label: Arm, note: Turns, stl: assembly/arm.stl, explode: [0, 0, 5], show: ghost }
  - id: pins
    label: Pins
    hardware: true
    stl: assembly/pins.stl
"""


def tearDownModule():
    shutil.rmtree(CACHE, ignore_errors=True)


class Links(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.links, self.ids = [], []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if k in ("href", "src"):
                self.links.append(v)
            elif k == "data-piece":
                self.ids.append(v)


class Case(unittest.TestCase):
    def repo(self, item=ITEM, view: str | None = VIEW, files=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = (Path(tmp.name) / "repo").resolve()
        a = "parts/a/"
        data = {"system488.yaml": TOP, a + "system488.yaml": item, a + "README.md": "# A\n\n[Design](DESIGN.md), [file](stl/frame.stl), [gone](https://example.org).\n",
                a + "DESIGN.md": "# Design\n\nWhy.\n", a + "stl/frame.stl": tetra(), **{a + f"assembly/{n}.stl": tetra() for n in ("frame", "arm", "pins")}}
        if view:
            data[a + "view.yaml"] = view
        for name, d in {**data, **(files or {})}.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(d if isinstance(d, bytes) else d.encode())
        return root

    def load(self, root):
        return next(i for i in check.load(root).items if i.path == "parts/a")


SUMMARY = ITEM.replace("status", "summary: Holds things & more.\nstatus")


class View(Case):
    def bad(self, text, view=VIEW, item=SUMMARY, files=None):
        errors = self.load(self.repo(item, view, files)).errors
        self.assertTrue(any(text in e for e in errors), errors)

    def test_good(self):
        it = self.load(self.repo(SUMMARY))
        self.assertEqual((it.errors, it.warnings), ([], []))
        self.assertEqual([p["id"] for p in it.data["pieces"]], ["frame", "arm", "pins"])
        self.assertEqual(it.data["view"], [-1, -1, 1])

    def test_json(self):
        root = self.repo(SUMMARY, None, {"parts/a/view.json": '{"system488": 1, "pieces": [{"id": "f", "label": "F", "stl": "assembly/arm.stl"}]}'})
        self.assertEqual(self.load(root).errors, [])

    def test_mistakes(self):
        self.bad("needs `system488: 1`", VIEW.replace("system488: 1", "system488: 2"))
        self.bad("needs `pieces`", "system488: 1\n")
        self.bad("`show` must be", VIEW.replace("ghost", "[ghost]"))
        self.bad("`explode` must be", VIEW.replace("[0, 0, 5]", "[0, 0]"))
        self.bad("`explode` must be", VIEW.replace("[0, 0, 5]", "[0, 0, 0]"))
        self.bad("`from` must be", VIEW.replace("[-1, -1, 1]", "[0, 0, 1]"))
        self.bad("`axes`", VIEW.replace("{ y: Forward }", "[y]"))
        self.bad("needs `stl`", VIEW.replace("    stl: assembly/pins.stl\n", ""))
        self.bad("outside the repository", VIEW.replace("assembly/pins.stl", "../../../pins.stl"))
        self.bad("can't be read", VIEW + "  - {")
        self.bad("take `pieces` out", item=SUMMARY + "pieces: [{ id: x, label: X, stl: assembly/arm.stl }]\n")
        self.bad("both view.yaml and view.json", files={"parts/a/view.json": "{}"})
        self.bad("has no 3D view", item="system488: 1\nkind: technique\ntitle: T\nsummary: S\n")

    def test_start_from_system488_yaml(self):
        pieces = VIEW[VIEW.index("pieces:"):]
        root = self.repo(SUMMARY + "view: [1, 1, 1]\n" + pieces + "tags: [x]\n", None)
        before = self.load(root)
        self.assertEqual([e for e in before.errors if "show" not in e], [])
        viewfile.start(before)
        after = self.load(root)
        self.assertEqual(after.errors, [])
        self.assertEqual(after.data, before.data)
        self.assertIn("# in place", (after.dir / "view.yaml").read_text())
        self.assertEqual((after.dir / "system488.yaml").read_text(), SUMMARY + "tags: [x]\n")

    def test_start_from_files(self):
        root = self.repo(SUMMARY, None)
        viewfile.start(self.load(root))
        it = self.load(root)
        self.assertEqual(it.errors, [])
        self.assertEqual([p["id"] for p in it.data["pieces"]], ["arm", "frame", "pins"])


class Pages(Case):
    def build(self, root):
        out = root.parent / "out"
        pages.build(check.load(root), out)
        for page in out.rglob("*.html"):
            for link in Links(page.read_text()).links:
                if not re.match(r"https?:|#", link):
                    self.assertTrue((page.parent / link.split("#")[0]).is_file(), f"{page.relative_to(out)} links to {link}")
        return out

    def test_pages(self):
        out = self.build(self.repo(SUMMARY))
        page = (out / "parts/a/index.html").read_text()
        self.assertIn("A &lt;b&gt;bold&lt;/b&gt; gripper", page)
        self.assertNotIn("<b>bold", page)
        self.assertEqual(Links(page).ids, ["frame", "arm", "pins"])
        self.assertIn('id="model"', page)
        self.assertIn("Forward", page)
        for heading in ("Body", "Print", "Buy"):
            self.assertIn(f'<th colspan="2">{heading}</th>', page)
        self.assertIn('href="design.html"', page)
        self.assertTrue((out / "parts/a/a.zip").is_file())

    def test_prints_side_by_side(self):
        out = self.build(self.repo(SUMMARY.replace("assembly", "part").replace("group: grippers", "group: frames"), None))
        self.assertEqual(Links((out / "parts/a/index.html").read_text()).ids, ["print0"])

    def test_keeps_other_folders(self):
        root = self.repo(SUMMARY)
        with self.assertRaises(SystemExit):
            pages.build(check.load(root), root / "parts")
        self.assertTrue((root / "parts/a/system488.yaml").is_file())

    def test_no_pages_with_errors(self):
        root = self.repo(ITEM)      # no summary
        with self.assertRaises(SystemExit):
            pages.build(check.load(root), root.parent / "out")


class Describe(Case):
    def client(self, reply, stop="end_turn"):
        asked = []

        def parse(**kw):
            asked.append(kw)
            return SimpleNamespace(stop_reason=stop, parsed_output=SimpleNamespace(model_dump=lambda: reply))
        c = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))
        return c, asked

    REPLY = {"summary": 'Holds "things": one\nof them.', "readme": "",
             "notes": [{"id": "frame", "note": "Goes # first: at the back"}, {"id": "arm", "note": "Not asked for"}, {"id": "pins", "note": "Hold it"}]}

    def test_only_what_is_missing(self):
        root = self.repo(ITEM)
        c, asked = self.client(self.REPLY)
        self.assertEqual(describe.describe(self.load(root), client=c), ["summary", "note on frame", "note on pins"])
        it = self.load(root)
        self.assertEqual(it.errors, [])
        self.assertEqual(it.data["summary"], 'Holds "things": one of them.')
        self.assertEqual([p["note"] for p in it.data["pieces"]], ["Goes # first: at the back", "Turns", "Hold it"])
        self.assertIn("# in place", (it.dir / "view.yaml").read_text())
        self.assertEqual(asked[0]["messages"][0]["content"][0]["type"], "image")
        self.assertEqual(describe.describe(it, client=c), [])
        self.assertEqual(len(asked), 1)

    def test_rewrite(self):
        root = self.repo(SUMMARY.replace("summary: Holds things & more.", "summary: >\n  Holds things\n  and more."))
        describe.describe(self.load(root), rewrite=True, client=self.client(self.REPLY)[0])
        it = self.load(root)
        self.assertEqual(it.data["summary"], 'Holds "things": one of them.')
        self.assertEqual(it.data["pieces"][1]["note"], "Not asked for")
        self.assertIn("[Design]", it.body)

    def test_refused(self):
        root = self.repo(ITEM)
        before = (root / "parts/a/system488.yaml").read_text()
        with self.assertRaises(SystemExit):
            describe.describe(self.load(root), client=self.client(self.REPLY, "refusal")[0])
        self.assertEqual((root / "parts/a/system488.yaml").read_text(), before)


if __name__ == "__main__":
    unittest.main()
