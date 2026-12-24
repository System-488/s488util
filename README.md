# s488util

The tools every [System 488](https://system488.org) repository uses. They check a repository, make its STL files from OpenSCAD, and make web pages with 3D views of its parts.

system488.org is built with the same code.

## Install

You need [uv](https://docs.astral.sh/uv/). This installs the `s488` command in its own environment:

```bash
uv tool install git+https://github.com/System-488/s488util
```

`uv tool upgrade s488util` updates it.

## Use

Run these in a repository's top folder.

| Command | What it does |
|---|---|
| `s488 check` | Says item by item whether system488.org can import the repository, and what to fix |
| `s488 pages` | Makes a web page with a 3D view for each item, in `_site/` |
| `s488 pages --serve` | The same, and shows them at http://127.0.0.1:4488 |
| `s488 view parts/my-part` | Starts the item's `view.yaml`, which says what its 3D view shows |
| `s488 render` | Makes the STL files again from the OpenSCAD sources |
| `s488 render --check` | Changes nothing; says which STL files differ from their sources |
| `s488 describe` | Writes missing descriptions with Claude (optional, needs an API key) |

`view`, `render` and `describe` take the names of items. `render` and `describe` do every item if you name none.

`render` runs the repository's OpenSCAD files, so use it on your own repository or on files you have read. It needs OpenSCAD 2026 or later. Nothing else here runs code from a repository.

## 3D views

An item's `view.yaml` lists its pieces: an STL file for each, in its place, with a name, a colour and a note. It can also group them, make some see-through, and say how they move apart. The format is [packages/view-format.md](https://github.com/System-488/system488-spec/blob/main/packages/view-format.md) in the specification.

```yaml
system488: 1
pieces:
  - { id: frame, group: Frame, label: Frame, note: Holds the servo, stl: assembly/frame.stl, colour: "#e8c547" }
  - { id: servo, label: 9 g servo, hardware: true, stl: assembly/servo.stl, colour: "#333333", explode: [0, 0, 45] }
```

The pages are plain files with nothing loaded from another site. You can open them from the folder, or put them on any web server.

## In a GitHub Action

This checks the repository and publishes its pages to GitHub Pages on each push to the main branch. On other branches and pull requests it only checks that the pages can be made. Save it as `.github/workflows/check.yml`:

```yaml
name: check
on: [push, pull_request, workflow_dispatch]
jobs:
  package:
    uses: System-488/s488util/.github/workflows/package.yml@v0
    permissions:
      contents: read
      pages: write
      id-token: write
```

In the repository's settings, under Pages, set the source to GitHub Actions. No AI or key is used.

## Descriptions with AI

`s488 describe` writes an item's `summary`, the `note` of each piece and its `README.md`, where they are missing. It sends Claude the item's text files and drawing. `--rewrite` writes the summary and notes again; it never writes over a README. Read the changes with `git diff` before you commit them.

It needs the `ai` extra, and a sign-in or a key of your own:

```bash
uv tool install "s488util[ai] @ git+https://github.com/System-488/s488util"
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
s488 describe parts/my-part
```

It uses Claude Opus 5.6; set `S488_MODEL` for another model. If the model declines a request, the API may answer it with another Claude model.

## Working on it

| File | What |
|---|---|
| `src/s488util/check.py` | Reads and checks repositories; everything else reads them through it |
| `src/s488util/drawings.py`, `pictures.py` | Draw an item from its STL files, and keep the drawings |
| `src/s488util/pages.py` | The web pages |
| `src/s488util/viewfile.py`, `describe.py`, `render.py` | `s488 view`, `s488 describe`, `s488 render` |
| `src/s488util/importer.py` | `s488 site`, which system488.org is built with |
| `viewer/` | The 3D view, in TypeScript with three.js |

```bash
uv run --extra ai python -m unittest discover tests
```

After changing `viewer/viewer.ts`, run `npm ci && npm run build` in `viewer/` and commit the `viewer.js` it makes.

Repositories follow the tag `v0`. Move it when a change is ready for all of them.

`web/` includes [three.js](https://threejs.org) (MIT) and the Routed Gothic font (SIL Open Font License).
