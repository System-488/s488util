"""Draw a repository's items, keeping what hasn't changed. drawings.py does the drawing."""
import hashlib
import json
import os
import shutil
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from . import check, drawings

OPEN_LICENCES = {"CC0-1.0"}      # a bought part's model under anything else is not copied into our drawings
DRAWN = ("part", "assembly", "build")
LOOSE = "#e8c547"                # prints side by side, for an item that has no pieces


@dataclass
class Plan:
    """What to draw for an item, and the folder that holds it once it is drawn."""
    kept: Path
    slug: str
    pieces: list            # (id, STL file, bought)
    colors: dict
    loose: bool
    how: dict

    @property
    def index(self) -> dict: return json.loads((self.kept / "index.json").read_text())

    @property
    def files(self) -> list[Path]: return [f for f in self.kept.iterdir() if f.suffix != ".json"]


def plan(it: check.Item, cache: Path, find=lambda ref: None, note=print) -> Plan | None:
    """`find` gives the item a reference points at. The folder's name changes when the
    item's models, colours or the drawing code do."""
    pieces, colors, extra = [], {}, {}
    for p in it.data.get("pieces") or []:
        model = find(p["bought"]) if p.get("bought") else None
        if model and model.licence not in OPEN_LICENCES:
            note(f"{it.path}: {p['id']} is left out of the drawing: its model is {model.licence}")
            continue
        pieces.append((p["id"], it.dir / p["stl"], bool(p.get("bought") or p.get("hardware"))))
        colors[p["id"]] = p.get("colour", drawings.GREY)
        if more := {k: p[k] for k in ("show", "explode") if p.get(k) and p[k] != "solid"}:
            extra[p["id"]] = more
    loose = not pieces and it.kind != "build"
    if loose:
        files = [s for p in it.data.get("prints") or [] for s in p.get("stl") or []]
        pieces = [(f"print{i}", it.dir / s, False) for i, s in enumerate(files)]
        colors = {pid: LOOSE for pid, *_ in pieces}
    if not pieces:
        return None
    how = dict(view=it.data.get("view"), views=it.kind != "build", width=1400 if it.kind == "build" else 1000)
    if extra:
        how["extra"] = extra
    h = hashlib.sha256(Path(drawings.__file__).read_bytes())
    h.update(json.dumps([it.slug, loose, colors, how, [(a, c) for a, _, c in pieces]]).encode())
    for _, f, _ in pieces:
        h.update(hashlib.sha256(f.read_bytes()).digest())
    return Plan(cache / h.hexdigest()[:24], it.slug, pieces, colors, loose, how)


def draw_one(p: Plan) -> str:
    """Draw one item into its folder (in its own process)."""
    part = p.kept.with_name(f"{p.kept.name}.part")      # so a stopped run never leaves half an item
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True)
    meshes = [(pid, check.read_stl(f), bought) for pid, f, bought in p.pieces]
    index = drawings.item(p.slug, drawings.side_by_side(meshes) if p.loose else meshes, p.colors, part, **p.how)
    if p.loose:
        del index[p.slug]["size"]
    (part / "index.json").write_text(json.dumps(index))
    shutil.rmtree(p.kept, ignore_errors=True)
    part.rename(p.kept)
    return p.slug


def draw_all(plans: list[Plan]):
    """Draw everything that isn't kept from before, several at once."""
    new = [p for p in plans if not (p.kept / "index.json").exists()]
    if new:
        new.sort(key=lambda p: -sum(f.stat().st_size for _, f, _ in p.pieces))      # the slowest first
        print(f"drawing {len(new)} item{'s' if len(new) > 1 else ''}", flush=True)
        if len(new) == 1:           # not worth starting another process, which compiles the drawing code again
            draw_one(new[0])
            return
        with ProcessPoolExecutor(max(1, min(8, (os.cpu_count() or 2) // 2))) as pool:
            for slug in pool.map(draw_one, new):
                print(f"  {slug}", flush=True)
