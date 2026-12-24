"""Make a repository's STL files again from its OpenSCAD sources.

For each piece and print that has a `model`, it exports the STL named beside it:

    model: { scad: src/tray.scad, set: { part: print, $fn: 64 } }

`set` gives values to variables in the source. This runs the repository's OpenSCAD
files, so use it on your own or on ones you have read. Needs OpenSCAD 2026 or later;
set OPENSCAD if it isn't found.
"""
import json
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import check

OPENSCAD = os.environ.get("OPENSCAD") or shutil.which("openscad") or "/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD"


def jobs(item: check.Item) -> dict[Path, tuple[Path, dict]]:
    """The STL files an item says how to make: {file: (source, values)}."""
    out = {}
    for p in (item.data.get("pieces") or []) + (item.data.get("prints") or []):
        stl, model = p.get("stl"), p.get("model") or {}
        if stl and "scad" in model:
            out[item.dir / (stl if isinstance(stl, str) else stl[0])] = item.dir / model["scad"], model.get("set") or {}
    return out


def export(out: Path, scad: Path, values: dict) -> tuple[bool, list[str]]:
    out.parent.mkdir(parents=True, exist_ok=True)
    defs = [x for k, v in values.items() for x in ("-D", f"{k}={json.dumps(v)}")]
    r = subprocess.run([OPENSCAD, "--backend=manifold", "--export-format=binstl", "-o", str(out), *defs, str(scad)],
                       capture_output=True, text=True)
    return r.returncode == 0, [line for line in r.stderr.splitlines() if line.startswith(("ERROR", "WARNING"))]


def measures(path: Path) -> np.ndarray:
    """A shape's corners, area and volume. They don't depend on how it is cut into triangles."""
    t = check.read_stl(path)
    cross = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    return np.array([*t.reshape(-1, 3).min(0), *t.reshape(-1, 3).max(0), np.linalg.norm(cross, axis=1).sum() / 2,
                     np.einsum("ij,ij->i", t[:, 0], cross).sum() / 6])


def same(a: Path, b: Path) -> bool:
    """Whether two STL files are the same shape, to 0.01 mm and 0.1 %."""
    x, y = measures(a), measures(b)
    return bool(np.allclose(x[:6], y[:6], atol=0.01, rtol=0) and np.allclose(x[6:], y[6:], rtol=1e-3, atol=0.01))


def render(items: list[check.Item], root: Path, compare=False) -> int:
    """Export every STL of these items; with `compare`, change nothing and say which
    committed files differ from what their sources make. Returns how many are wrong."""
    work = [(out, scad, values) for it in items for out, (scad, values) in jobs(it).items()]

    def one(job):
        out, scad, values = job
        name = out.resolve().relative_to(root)
        with tempfile.TemporaryDirectory() as tmp:
            made = Path(tmp) / "made.stl"
            ok, noise = export(made, scad, values)
            if not ok or not made.exists():
                return "FAILED", name, noise
            if compare:
                return ("ok" if out.exists() and same(made, out) else "DIFFERS"), name, noise
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(made, out)
        return "made", name, noise

    bad = 0
    with ThreadPoolExecutor(max(1, (os.cpu_count() or 2) - 2)) as pool:
        for state, name, noise in pool.map(one, work):
            bad += state in ("FAILED", "DIFFERS")
            if state != "ok" or noise:
                print("\n".join([f"{state:<8} {name}", *(f"           {n}" for n in noise)]), flush=True)
    print(f"{len(work)} files, {bad} wrong" if compare else f"{len(work)} files, {bad} failed")
    return bad
