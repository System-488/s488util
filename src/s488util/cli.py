"""The s488 command."""
import argparse
import sys
from pathlib import Path

from . import __version__, check


def package(folder: Path, meshes=True) -> check.Package:
    if not folder.is_dir():
        sys.exit(f"no folder called {folder}")
    return check.load(folder, meshes=meshes)


def chosen(pkg: check.Package, names: list[str]) -> list[check.Item]:
    """The items named by folder or by the end of it, or all of them."""
    if not names:
        return pkg.items
    out = []
    for n in names:
        path = (pkg.root / n).resolve()
        found = [i for i in pkg.items if i.dir == path] or [i for i in pkg.items if i.dir == Path(n).resolve()] or [i for i in pkg.items if i.slug == n]
        if not found:
            sys.exit(f"no item called {n}. There are: " + ", ".join(i.path for i in pkg.items))
        out += found
    return out


def main():
    a = argparse.ArgumentParser(prog="s488", description="Tools for System 488 repositories. Run them in the repository's top folder.")
    a.add_argument("--version", action="version", version=__version__)
    a.add_argument("-C", dest="folder", type=Path, default=Path("."), metavar="FOLDER", help="the repository, if it isn't this folder")
    sub = a.add_subparsers(dest="command", required=True)

    c = sub.add_parser("check", help="say whether system488.org can import the repository, and what to fix")
    c.add_argument("--json", action="store_true", help="the same report for programs")
    c.add_argument("--quiet", action="store_true", help="only the items with something to say")

    c = sub.add_parser("pages", help="make a web page with a 3D view for each item")
    c.add_argument("-o", "--out", type=Path, help="where to put them (default: _site in the repository)")
    c.add_argument("--serve", nargs="?", type=int, const=4488, metavar="PORT", help="then show them at http://127.0.0.1:PORT (4488)")

    c = sub.add_parser("view", help="start an item's view.yaml, which describes its 3D view")
    c.add_argument("items", nargs="+")

    c = sub.add_parser("render", help="make the STL files again from the OpenSCAD sources")
    c.add_argument("items", nargs="*")
    c.add_argument("--check", action="store_true", help="change nothing; say which files differ from their sources")

    c = sub.add_parser("describe", help="write missing descriptions with Claude (needs an API key)")
    c.add_argument("items", nargs="*")
    c.add_argument("--rewrite", action="store_true", help="write the summary and notes again even where there are some")

    c = sub.add_parser("site", help="for system488.org itself: import the repositories in repos.yaml")
    s = c.add_subparsers(dest="site_command", required=True)
    s.add_parser("import", help="import the versions in repos.lock.yaml").add_argument(
        "--working", action="store_true", help="import the `local` folders as they are now, commits or not")
    s.add_parser("update", help="move to the newest version of all or some, and import").add_argument("names", nargs="*")
    s.add_parser("private", help="warn about the repositories visitors can't open")
    args = a.parse_args()

    if args.command == "site":
        from . import importer
        return importer.run(args.folder, args.site_command, getattr(args, "working", False), getattr(args, "names", []))
    if args.command == "check":
        pkg = package(args.folder)
        print(check.as_json(pkg) if args.json else check.report(pkg, args.quiet))
        sys.exit(0 if pkg.ok else 1)
    if args.command == "pages":
        from . import pages
        return pages.build(package(args.folder), args.out, args.serve)

    pkg = package(args.folder, meshes=False)
    if pkg.errors:
        sys.exit("\n".join(pkg.errors))
    items = chosen(pkg, args.items)
    if args.command == "view":
        from . import viewfile
        for it in items:
            print("wrote", viewfile.start(it).relative_to(pkg.root))
    elif args.command == "render":
        from . import render
        sys.exit(1 if render.render(items, pkg.root, args.check) else 0)
    elif args.command == "describe":
        from . import describe
        for it in items:
            if it.kind in ("part", "assembly", "build", "bought"):
                print(f"{it.path}: " + (", ".join(describe.describe(it, args.rewrite)) or "nothing missing"), flush=True)


if __name__ == "__main__":
    main()
