"""Make a web page with a 3D view for each item in a repository, and one that lists them.

The pages are plain files: they work from a folder, from any web server, and on GitHub
Pages. Nothing in them comes from another site.
"""
import base64
import hashlib
import os
import re
import shutil
import subprocess
import zipfile
from html import escape
from pathlib import Path
from urllib.parse import quote

from markdown_it import MarkdownIt

from . import check, pictures

WEB = Path(__file__).parent / "web"
ASSETS = ("style.css", "viewer.js", "routed-gothic.woff2", "routed-gothic-LICENSE.md", "wordmark.svg", "favicon.svg")
HEADINGS = {"build": "Robots", "assembly": "Assemblies", "part": "Parts", "technique": "Techniques", "kit": "Kits"}
MARK = "made by s488util\n"         # in the output folder, so that nothing else is ever cleared
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "s488util" / "drawings"

markdown = MarkdownIt("commonmark", {"html": False}).enable("table")


def git(root: Path, *args) -> str:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True).stdout.strip()
    except FileNotFoundError:
        return ""


def source_url(root: Path) -> str | None:
    """Where the repository is on GitHub, at the version these pages are made from."""
    if Path(git(root, "rev-parse", "--show-toplevel") or "/").resolve() != root:
        return None
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?\Z", git(root, "remote", "get-url", "origin"))
    return f"https://github.com/{m[1]}/{m[2]}" if m else None


class Builder:
    def __init__(self, pkg: check.Package, out: Path):
        self.pkg, self.out = pkg, out
        self.repo = source_url(pkg.root)
        self.items = [i for i in pkg.items if i.page]
        self.notes: list[str] = []

    # addresses
    def github(self, path: str, folder=False) -> str | None:
        return f"{self.repo}/{'tree' if folder else 'blob'}/{git(self.pkg.root, 'rev-parse', 'HEAD') or 'main'}/{quote(path)}".rstrip("/") if self.repo else None

    def address(self, it: check.Item) -> str:
        """An item's page, from another item's page."""
        return f"../..{it.page}index.html"

    def find(self, ref) -> check.Item | None:
        ref = str(ref)
        return None if check.external(ref) else next((i for i in self.pkg.items if i.path == ref.split("@")[0].strip("/")), None)

    # text
    def text(self, it: check.Item, body: str, folder: Path) -> str:
        """An item's Markdown as HTML: links to other items go to their pages, other links to
        the repository, and pictures are copied."""
        def one(m):
            bang, label, target, title = m.groups()
            if re.match(r"(https?:|mailto:|#)", target):
                return m[0]
            path, _, anchor = target.partition("#")
            p = check.inside(self.pkg.root, it.dir, path)
            if p is None or not p.exists():
                return label
            if bang:
                name = re.sub(r"[^\w.-]", "-", f"{p.stem}-{hashlib.sha256(p.read_bytes()).hexdigest()[:8]}{p.suffix.lower()}")
                shutil.copyfile(p, folder / name)
                return f"![{label}]({name}{title})"
            if p == it.dir / "DESIGN.md":
                return f"[{label}](design.html)"
            rel = p.relative_to(self.pkg.root).as_posix()
            there = next((i for i in self.items if i.dir == p or i.dir / "README.md" == p), None)
            href = self.address(there) if there else self.github("" if rel == "." else rel, p.is_dir())
            return f"[{label}]({href}{'#' + anchor if anchor else ''}{title})" if href else label

        return markdown.render(check.outside_code(body, lambda s: check.LINK.sub(one, s)))

    # pages
    def page(self, path: Path, title: str, summary: str, body: str, up: str):
        home = self.pkg.data.get("title", self.pkg.name)
        links = [f'<a href="{up}index.html">{escape(home)}</a>', '<a href="https://system488.org/">System 488</a>']
        if self.repo:
            links.append(f'<a href="{escape(self.repo)}">GitHub</a>')
        path.write_text(f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title if title == home else f"{title} | {home}")}</title>
<meta name="description" content="{escape(summary)}">
<link rel="icon" type="image/svg+xml" href="{up}assets/favicon.svg">
<link rel="stylesheet" href="{up}assets/style.css">
</head>
<body>
<div class="sheet">
<header>
<a class="brand" href="{up}index.html"><img src="{up}assets/wordmark.svg" alt="System 488" width="1481" height="306"></a>
<nav aria-label="Main">{"".join(links)}</nav>
</header>
<main>
{body}
</main>
<footer><p>{escape(home)}. Licence: {escape(str(self.pkg.data.get("licence", "")))}. Sizes are in mm.</p></footer>
</div>
</body>
</html>
""", encoding="utf-8")

    def head(self, it: check.Item) -> str:
        stamps = [s for s, on in (("Draft", it.data.get("status") == "draft"), ("Planned", it.data.get("status") == "planned"), ("Assembly", it.kind == "assembly")) if on]
        return (f'<div class="page-head">{"".join(f"<p class=stamp>{s}</p>" for s in stamps)}<h1>{escape(it.data["title"])}</h1>'
                f'<p>{escape(it.data["summary"])}</p></div>')

    def drawing(self, name: str, index: dict, alt: str, at="") -> str:
        d = index[name]
        size = f'width="{d["w"]:g}" height="{d["h"]:g}"'
        return (f'<div class="drawing" style="aspect-ratio:{d["w"]:g}/{d["h"]:g}"><span class="pic">'
                f'<img src="{at}{name}.webp" alt="{escape(alt)}" {size}><img src="{at}{name}.svg" alt="" {size}></span></div>')

    def pieces(self, it: check.Item, plan: pictures.Plan) -> str:
        """The table of pieces beside the 3D view, under their groups."""
        drawn = {pid for pid, *_ in plan.pieces}
        groups: dict[str, list] = {}
        listed = it.data.get("pieces") or []
        if plan.loose:          # its prints, side by side: named as in pictures.plan
            files = [(p, s) for p in it.data.get("prints") or [] for s in p.get("stl") or []]
            listed = [{"id": f"print{i}", "label": p["title"], "group": p.get("set"), "note": p.get("note"), "colour": pictures.LOOSE}
                      for i, (p, _) in enumerate(files)]
        for p in listed:
            groups.setdefault(p.get("group") or ("Buy" if p.get("bought") or p.get("hardware") else "Print"), []).append(p)
        rows = []
        for name, pieces in groups.items():
            rows.append(f'<tr class="group"><th colspan="2">{escape(str(name))}</th></tr>')
            for p in pieces:
                t = self.find(p["item"]) if p.get("item") else None
                label = escape(str(p["label"]))
                if t and t.page and t is not it:
                    label = f'<a href="{self.address(t)}">{label}</a>'
                note = f'<small>{escape(str(p["note"]))}</small>' if p.get("note") else ""
                there = p["id"] in drawn
                rows.append(f'<tr{f""" data-piece="{p["id"]}" """ if there else " "}><td><i class="swatch" style="background:{p.get("colour", "#c8c8c8")}"></i>{label}{note}</td>'
                            + ('<td data-show></td></tr>' if there else '<td><small>Not drawn: its model has another licence</small></td></tr>'))
        return f'<table class="pieces"><tbody>{"".join(rows)}</tbody></table>' if rows else ""

    def view(self, it: check.Item, plan: pictures.Plan, folder: Path) -> str:
        index = plan.index
        for f in plan.files:
            if f.suffix != ".mesh":
                shutil.copyfile(f, folder / f.name)
        model = base64.b64encode((plan.kept / f"{it.slug}.mesh").read_bytes()).decode()
        title = it.data["title"]
        facts = [(str(f["label"]), str(f.get("value", ""))) for f in it.data.get("facts") or []]
        if size := index[it.slug].get("size"):
            facts = [("Overall", " × ".join(f"{x:g}" for x in size) + " mm"), *[f for f in facts if f[0] != "Size"]]
        facts += [(k, v) for k, v in it.axes.items()]
        spec = "".join(f"<div><dt>{escape(a)}</dt><dd>{escape(b)}</dd></div>" for a, b in facts)
        out = f"""<section>
<div class="split wide-left" data-model="#model" data-auto data-title="{escape(title)}">
<div class="viewer">
<div class="stage">{self.drawing(it.slug, index, f"Drawing of the {title}")}</div>
<div class="viewer-tools"><span>Drag to turn</span>
<button type="button" data-do="out" aria-label="Zoom out">−</button><button type="button" data-do="in" aria-label="Zoom in">+</button><button type="button" data-do="reset">Reset view</button></div>
<div class="viewer-more" data-tools></div>
</div>
<div class="flow">{self.pieces(it, plan)}<dl class="spec">{spec}</dl></div>
</div>
</section>"""
        flat = [(f"{it.slug}-{v}", index[f"{it.slug}-{v}"]) for v in ("top", "front", "side") if f"{it.slug}-{v}" in index]
        if flat:
            total = sum(d["mm"][0] for _, d in flat)
            out += f'<section><h2>Views</h2><div class="views" style="max-width:calc({total * 3.6:g}px + 10rem)">' + "".join(
                f'<figure style="flex:{d["mm"][0]} 1 0"><div class="view">{self.drawing(n, index, f"""{title}, {d["label"].lower()} view""")}'
                f'<span class="measure up"><b>{d["mm"][1]}</b></span><span class="measure"><b>{d["mm"][0]}</b></span></div>'
                f'<figcaption>{d["label"]}</figcaption></figure>' for n, d in flat) + "</div></section>"
        self.model = f'<script type="application/octet-stream" id="model">{model}</script>\n<script src="../../assets/viewer.js"></script>'
        return out

    def downloads(self, it: check.Item, folder: Path) -> str:
        prints = it.data.get("prints") or []
        if not prints:
            return ""
        rows, files = [], {}
        for p in prints:
            links = []
            t = self.find(p["item"]) if p.get("item") else None
            for s in p.get("stl") or []:
                f = check.inside(self.pkg.root, it.dir, s)
                if files.setdefault(f.name, f) != f:
                    self.notes.append(f"{it.path}: two different files are called {f.name}, so the page only has the first")
                links.append(f'files/{quote(f.name)}')
            title = escape(str(p["title"]))
            href = self.address(t) if t and t.page else links[0] if links else None
            more = "".join(f', <a href="{h}">{i}</a>' for i, h in enumerate(links[1:], 2)) if not t else ""
            count = p.get("count", 1)
            about = ". ".join(str(x) for x in (p.get("set"), f"Print {count}" if count != 1 else None, p.get("note")) if x)
            rows.append(f'<tr><td>{f"""<a href="{href}">{title}</a>""" if href else title}{more}</td><td>{escape(about)}</td></tr>')
        out = f'<h2>Files to print</h2><table><thead><tr><th>File</th><th>Notes</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
        if files:
            (folder / "files").mkdir()
            with zipfile.ZipFile(folder / f"{it.slug}.zip", "w", zipfile.ZIP_DEFLATED) as z:
                for name, f in files.items():
                    shutil.copyfile(f, folder / "files" / name)
                    z.write(f, f"{it.slug}/{name}")
            out += f'<div class="actions"><a class="button main" href="{it.slug}.zip">Download them all</a></div>'
        return out

    def item(self, it: check.Item, plan: pictures.Plan | None):
        y, folder = it.data, self.out / it.page.strip("/")
        folder.mkdir(parents=True)
        self.model = ""
        body = [self.head(it)]
        if plan:
            body.append(self.view(it, plan, folder))
        side = [self.downloads(it, folder)]
        for name, title in (("buy", "To buy"), ("print", "To print"), ("hardware", "Also needed")):
            if y.get(name):
                rows = []
                for r in y[name]:
                    t = self.find(r["ref"]) if r.get("ref") else None
                    text = escape(str(r["item"]))
                    text = f'<a href="{self.address(t)}">{text}</a>' if t and t.page else text
                    n = r.get("count", 1)
                    rows.append(f'<li>{f"{n} × " if n != 1 else ""}{text}{f""", {escape(str(r["price"]))}""" if r.get("price") else ""}</li>')
                side.append(f'<h2>{title}</h2><ul>{"".join(rows)}</ul>')
        if (it.dir / "DESIGN.md").is_file():
            side.append('<h2>Design</h2><p><a href="design.html">What it must do, what we measured and how it was designed</a></p>')
            design = check.without_heading((it.dir / "DESIGN.md").read_text(encoding="utf-8"))
            self.page(folder / "design.html", f"{y['title']}: design", f"How the {y['title']} was designed.",
                      f'<div class="page-head"><h1>{escape(y["title"])}: design</h1><p><a href="index.html">Back to its page</a></p></div>'
                      f'<section class="flow prose">{self.text(it, design, folder)}</section>', "../../")
        if url := self.github(it.path, True):
            side.append(f'<h2>Source</h2><p><a href="{url}">Models and files on GitHub</a></p>')
        body.append(f'<section class="split"><div class="flow prose">{self.text(it, it.body, folder)}</div><div class="flow">{"".join(side)}</div></section>')
        self.page(folder / "index.html", y["title"], y["summary"], "\n".join([*body, self.model]), "../../")

    def index(self, plans: dict):
        y = self.pkg.data
        body = [f'<div class="page-head"><h1>{escape(y["title"])}</h1><p>{escape(y["summary"])}</p></div>']
        for kind, heading in HEADINGS.items():
            cards = []
            for it in (i for i in self.items if i.kind == kind):
                at = it.page.lstrip("/")
                pic = self.drawing(it.slug, plans[it.path].index, "", at) if it.path in plans else ""
                stamp = '<p class="stamp">Draft</p>' if it.data.get("status") == "draft" else ""
                cards.append(f'<a class="card" href="{at}index.html">{stamp}{pic}<h3>{escape(it.data["title"])}</h3><p>{escape(it.data["summary"])}</p></a>')
            if cards:
                body.append(f'<section><h2>{heading}</h2><div class="cards">{"".join(cards)}</div></section>')
        self.page(self.out / "index.html", y["title"], y["summary"], "\n".join(body), "")

    def run(self):
        plans = {it.path: p for it in self.items if it.kind in pictures.DRAWN
                 and (p := pictures.plan(it, CACHE, self.find, self.notes.append))}
        pictures.draw_all(list(plans.values()))
        clear(self.out)
        (self.out / "assets").mkdir()
        for name in ASSETS:
            shutil.copyfile(WEB / name, self.out / "assets" / name)
        for it in self.items:
            self.item(it, plans.get(it.path))
        self.index(plans)


def clear(out: Path):
    """Empty the output folder, if it is one we made."""
    if out.exists() and any(out.iterdir()) and not (out / ".s488").is_file():
        raise SystemExit(f"{out} has other files in it: choose another folder, or empty it yourself")
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    (out / ".s488").write_text(MARK)


def serve(out: Path, port: int):
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    print(f"http://127.0.0.1:{port}/  (Ctrl+C stops it)", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", port), partial(SimpleHTTPRequestHandler, directory=str(out))).serve_forever()
    except KeyboardInterrupt:
        pass


def build(pkg: check.Package, out: Path | None = None, port: int | None = None):
    if not pkg.ok:
        raise SystemExit(check.report(pkg, quiet=True) + "\n\nNo pages were made.")
    out = (out or pkg.root / "_site").resolve()
    b = Builder(pkg, out)
    b.run()
    for n in dict.fromkeys(b.notes):
        print("note:", n)
    print(f"{len(b.items)} pages in {out}")
    if port:
        serve(out, port)
