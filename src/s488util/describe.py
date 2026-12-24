"""Write the descriptions an item is missing, with Claude. Optional: nothing else here needs AI.

It writes the item's `summary`, a `note` for each piece, and README.md, where there
are none. With `rewrite` it writes the summary and the notes again. It changes only those
values and leaves the rest of each file as it is; look at the changes with git before you
commit them.
"""
import base64
import json
import os
import tempfile
from pathlib import Path

import yaml

from . import check, pictures

MODEL = os.environ.get("S488_MODEL", "claude-opus-5-6")
SYSTEM = """You write the text for a web page about a 3D-printable robot part, for students and teachers who will print and build it.

Use only what the files and the drawing show. Never make up a measurement, a material, a test result or a claim that something fits; leave out what you can't tell. Use generic names for hardware: friction pin, axle, pin hole, grid unit. Give numbers with their units. Write short, plain sentences, with no marketing words.

- summary: one or two sentences: what it is, and what it attaches to or does.
- notes: for each piece asked for, a phrase of at most 15 words that says what the piece does or how it goes on. Don't repeat its label. No full stop.
- readme: the page's text in Markdown, starting with "## How it works", then "## Printing" and "## Putting it together" where the files say enough for them. No title, no HTML."""


def key(path: Path, name: str) -> str:
    return json.dumps(name) if path.suffix == ".json" else name


def set_value(path: Path, text: str, mapping, name: str, value: str, after: str) -> list[tuple[int, int, str]]:
    """The change that sets `name` in a mapping of a YAML file, right after the field `after`."""
    new = json.dumps(value, ensure_ascii=False)
    fields = {k.value: (k, v) for k, v in mapping.value}
    if name in fields:
        v = fields[name][1]
        block = v.style in ("|", ">")
        return [(v.start_mark.index, v.end_mark.index, new + ("\n" if block else ""))]
    k, v = fields[after]
    gap = ", " if mapping.flow_style else "\n" + " " * k.start_mark.column
    if v.style in ("|", ">"):
        return [(v.end_mark.index, v.end_mark.index, f"{gap.lstrip(chr(10))}{key(path, name)}: {new}\n")]
    return [(v.end_mark.index, v.end_mark.index, f"{gap}{key(path, name)}: {new}")]


def change(path: Path, edits) -> None:
    """Make changes to a file by position, last first, and check that it still reads."""
    text = path.read_text()
    for a, b, new in sorted(edits, reverse=True):
        text = text[:a] + new + text[b:]
    yaml.safe_load(text)
    path.write_text(text)


def write(it: check.Item, summary: str | None, notes: dict[str, str], readme: str | None) -> list[str]:
    """Put descriptions into an item's files. Returns what changed."""
    done = []
    top = it.dir / "system488.yaml"
    if summary:
        text = top.read_text()
        change(top, set_value(top, text, yaml.compose(text), "summary", summary, "title"))
        done.append("summary")
    if notes:
        path = it.view or top
        text = path.read_text()
        pieces = next(v for k, v in yaml.compose(text).value if k.value == "pieces")
        edits = []
        for m in pieces.value:
            pid = next(v.value for k, v in m.value if k.value == "id")
            if pid in notes:
                edits += set_value(path, text, m, "note", notes[pid], "label")
                done.append(f"note on {pid}")
        change(path, edits)
    if readme:
        (it.dir / "README.md").write_text(f"# {it.data['title']}\n\n{readme.strip()}\n")
        done.append("README.md")
    return done


def ask(it: check.Item, want: dict, client=None) -> dict:
    try:
        import anthropic
        from pydantic import BaseModel
    except ImportError:
        raise SystemExit('This needs the AI extra: install "s488util[ai]"')

    class Note(BaseModel):
        id: str
        note: str

    class Text(BaseModel):
        summary: str
        notes: list[Note]
        readme: str

    content = []
    with tempfile.TemporaryDirectory() as tmp:
        plan = None if any("file not found" in e for e in it.errors) else pictures.plan(it, Path(tmp))
        if plan:
            pictures.draw_one(plan)
            picture = base64.standard_b64encode((plan.kept / f"{it.slug}.webp").read_bytes()).decode()
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/webp", "data": picture}})
    for name in ("system488.yaml", it.view.name if it.view else "", "DESIGN.md", "README.md"):
        if name and (it.dir / name).is_file():
            content.append({"type": "text", "text": f"<file name={json.dumps(name)}>\n{(it.dir / name).read_text()}\n</file>"})
    content.append({"type": "text", "text": "Write these, and leave the others empty:\n" + "\n".join(
        (["- summary"] if want["summary"] else []) + [f"- the note for piece {pid}" for pid in want["notes"]] + (["- readme"] if want["readme"] else []))})
    try:
        client = client or anthropic.Anthropic()
        r = client.beta.messages.parse(
            model=MODEL, max_tokens=16000, system=SYSTEM, messages=[{"role": "user", "content": content}], output_format=Text,
            output_config={"effort": "medium"}, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    except anthropic.AuthenticationError:
        raise SystemExit("The API didn't accept your key. Check ANTHROPIC_API_KEY.")
    except anthropic.RateLimitError:
        raise SystemExit("The API is limiting your requests. Try again in a minute.")
    except anthropic.APIStatusError as e:
        raise SystemExit(f"The API refused the request ({e.status_code}): {e.message}")
    except anthropic.APIConnectionError:
        raise SystemExit("Could not reach the API.")
    except (TypeError, anthropic.AnthropicError) as e:
        raise SystemExit(f"This needs your own access to Claude: run `ant auth login`, or set ANTHROPIC_API_KEY. ({e})")
    except ValueError as e:         # its reply wasn't what we asked for
        raise SystemExit(f"{it.path}: the reply could not be read, so nothing changed: {e}")
    if r.stop_reason != "end_turn" or r.parsed_output is None:
        raise SystemExit(f"{it.path}: no usable reply ({r.stop_reason}), so nothing changed")
    return r.parsed_output.model_dump()


def describe(it: check.Item, rewrite=False, client=None) -> list[str]:
    y = it.data
    want = {
        "summary": rewrite or not y.get("summary"),
        "notes": [p["id"] for p in y.get("pieces") or [] if rewrite or not p.get("note")],
        "readme": not it.body.strip(),       # never written over: it is a person's text
    }
    if not any(want.values()):
        return []
    got = ask(it, want, client)
    notes = {n["id"]: " ".join(n["note"].split()) for n in got["notes"] if n["id"] in want["notes"] and n["note"].strip()}
    return write(it, " ".join(got["summary"].split()) if want["summary"] else None, notes, got["readme"] if want["readme"] else None)
