"""Start an item's view.yaml, without AI: from the pieces system488.yaml has now, which
move to it, or from the item's STL files."""
import json
import re
from pathlib import Path

from . import check

COLOURS = ["#e8c547", "#4a7fd0", "#f29a00", "#3cb371", "#9b6bc4", "#c8202a", "#2aa5a0", "#8a6d4b"]
HEAD = """# How to see this in 3D. The format is packages/view-format.md in the system488-spec repository.
system488: 1
"""


def take(text: str, field: str) -> tuple[str, str]:
    """Cut a top-level field out of a YAML file, as written. Returns (it, the rest)."""
    m = re.search(rf"^{field}:.*\n(?:(?:[ \t#-].*)?\n)*", text + ("" if text.endswith("\n") else "\n"), re.M)
    return (m[0], text[:m.start()] + text[m.end():]) if m else ("", text)


def start(it: check.Item) -> Path:
    out = it.dir / "view.yaml"
    if it.view:
        raise SystemExit(f"{it.path} already has {it.view.name}")
    if it.kind not in ("part", "assembly", "build", "bought"):
        raise SystemExit(f"{it.path} is a {it.kind}, which has no 3D view")
    source = it.dir / "system488.yaml"
    pieces, rest = take(source.read_text(), "pieces")
    if it.data.get("pieces"):
        view, rest = take(rest, "view")
        out.write_text(HEAD + re.sub(r"^view:", "from:", view) + pieces)
        source.write_text(rest)
        return out
    files = sorted((it.dir / "assembly").glob("*.stl"))
    if not files:
        # Files turned for printing are not in their places, so only one on its own will do.
        files = sorted((it.dir / "stl").glob("*.stl"))
        if len(files) != 1:
            raise SystemExit(f"{it.path} needs a view.yaml only if you put its pieces, in their places, in assembly/. "
                             "Without them, its page shows its prints side by side.")
    lines = ["pieces:"]
    for i, f in enumerate(files):
        pid = re.sub(r"[^A-Za-z0-9_-]", "_", f.stem)
        label = re.sub(r"[_-]+", " ", f.stem).strip().capitalize()
        lines.append(f'  - {{ id: {json.dumps(pid)}, label: {json.dumps(label)}, stl: {f.relative_to(it.dir).as_posix()}, colour: "{COLOURS[i % len(COLOURS)]}" }}')
    out.write_text(HEAD + "\n".join(lines) + "\n")
    return out
