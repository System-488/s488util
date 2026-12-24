// The 3D view of a part or build, drawn like the pictures from drawings.py: each piece
// in its colour, shaded by which way its faces turn, with darker edges and an ink
// outline. Pointing at a piece highlights it and its table row; clicking keeps it
// highlighted. Models come from drawings.py (see pack there).
//
// The page has an element with data-model (the model's address, or # and the id of a
// script element that holds it in base64), data-title, a .stage, and buttons with
// data-do="in", "out" and "reset". These are optional:
//   data-tools            an element to put the set views, explode and cut controls in
//   data-piece="<id>"     a table row for a piece, and in it
//   data-show             a cell to put its Show, Ghost and Hide buttons in
//
// `npm run build` here makes src/s488util/web/viewer.js, which sets window.s488.
import {
  AlwaysStencilFunc, BackSide, BufferAttribute, BufferGeometry, DecrementWrapStencilOp, DoubleSide, FrontSide, Group,
  IncrementWrapStencilOp, InstancedBufferAttribute, InstancedBufferGeometry, LinearFilter, Mesh, NearestFilter,
  NotEqualStencilFunc, OrthographicCamera, PlaneGeometry, Scene, ShaderMaterial, Vector2, Vector3, Vector4,
  WebGLRenderer, WebGLRenderTarget, ZeroStencilOp,
} from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';

interface Head {
  q: number;
  radius: number;
  view: [number, number, number];
  pieces: {
    id: string; bought: boolean; color: string; vertices: number; faces: number; sharp: number; soft: number;
    show?: Show; explode?: [number, number, number];
  }[];
}

type Show = 'solid' | 'ghost' | 'hidden';

interface Piece {
  id: string;
  group: Group;
  mesh: Mesh<BufferGeometry, ShaderMaterial>;
  line: Mesh<BufferGeometry, ShaderMaterial>;
  inside: Mesh[]; // what fills the cut: two that count, and the fill
  idMaterial: ShaderMaterial;
  explode: Vector3 | null;
  show: Show;
  first: Show;
  row: HTMLElement | null;
}

// Colours go to the screen as they are (sRGB), the way the pictures are made.
const rgb = (hex: string) => new Vector3(...[1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255));
const OUTLINE = new Vector3(0.1, 0.1, 0.1);
const ID_WIDTH = 280; // pixels across the small picture used to find visible pieces
const GHOST = 0.16;

async function read(url: string): Promise<ReadableStream<Uint8Array<ArrayBuffer>>> {
  if (url.startsWith('#')) {
    const text = atob(document.getElementById(url.slice(1))!.textContent!.trim());
    return new Blob([Uint8Array.from(text, (c) => c.charCodeAt(0))]).stream();
  }
  const res = await fetch(url);
  if (!res.ok || !res.body) throw new Error(`${url}: ${res.status}`);
  return res.body;
}

async function load(url: string) {
  const buf = await new Response((await read(url)).pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
  const size = new DataView(buf).getUint32(0, true);
  const head: Head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, size)));
  let at = 4 + size;
  const table = (rows: number, cols: number) => {
    const n = rows * cols;
    const b = new Uint8Array(buf, at, n * 4);
    at += n * 4;
    const out = new Int32Array(n);
    let v = 0;
    for (let i = 0; i < n; i++) {
      const d = (b[i] | (b[n + i] << 8) | (b[2 * n + i] << 16) | (b[3 * n + i] << 24)) >>> 0;
      v += d & 1 ? -((d + 1) / 2) : d / 2;
      // stored column by column; wanted row by row
      out[(i % rows) * cols + Math.floor(i / rows)] = v;
    }
    return out;
  };
  return {
    head,
    pieces: head.pieces.map((p) => ({
      ...p,
      position: Float32Array.from(table(p.vertices, 3), (v) => v * head.q),
      index: table(p.faces, 3),
      sharpEdges: table(p.sharp, 2),
      softEdges: table(p.soft, 4),
    })),
  };
}

// One quad per edge, widened on screen to a width in device pixels. Soft edges are dropped unless the
// surface turns away there.
function edgeGeometry(position: Float32Array, sharp: Int32Array, soft: Int32Array) {
  const n = sharp.length / 2 + soft.length / 4;
  const ends = new Float32Array(n * 6);
  const sides = new Float32Array(n * 6);
  const isSoft = new Float32Array(n);
  const put = (to: Float32Array, at: number, v: number) => to.set(position.subarray(v * 3, v * 3 + 3), at);
  let e = 0;
  for (let i = 0; i < sharp.length; i += 2, e++) {
    put(ends, e * 6, sharp[i]);
    put(ends, e * 6 + 3, sharp[i + 1]);
  }
  for (let i = 0; i < soft.length; i += 4, e++) {
    put(ends, e * 6, soft[i]);
    put(ends, e * 6 + 3, soft[i + 1]);
    put(sides, e * 6, soft[i + 2]);
    put(sides, e * 6 + 3, soft[i + 3]);
    isSoft[e] = 1;
  }
  const g = new InstancedBufferGeometry();
  g.setAttribute('position', new BufferAttribute(new Float32Array([0, -1, 0, 1, -1, 0, 1, 1, 0, 0, 1, 0]), 3));
  g.setIndex([0, 1, 2, 0, 2, 3]);
  const split = (src: Float32Array, o: number) => {
    const out = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) out.set(src.subarray(i * 6 + o, i * 6 + o + 3), i * 3);
    return new InstancedBufferAttribute(out, 3);
  };
  g.setAttribute('a', split(ends, 0));
  g.setAttribute('b', split(ends, 3));
  g.setAttribute('c', split(sides, 0));
  g.setAttribute('d', split(sides, 3));
  g.setAttribute('soft', new InstancedBufferAttribute(isSoft, 1));
  g.instanceCount = n;
  return g;
}

// The section cut: everything on the far side of a plane is left out. xyz is the plane's
// direction and w how far along it the plane is, in the model's place on the page (so
// after the pieces have moved apart). All zero cuts nothing.
type Cut = { value: Vector4 };
const CUT = 'uniform vec4 cut; varying vec3 place; void trim() { if (dot(place, cut.xyz) > cut.w) discard; }';

const edgeMaterial = (width: number, ink: Vector3, size: { value: Vector2 }, lift: { value: number }, cut: Cut) =>
  new ShaderMaterial({
    uniforms: { size, lift, cut, width: { value: width }, ink: { value: ink }, solid: { value: 1 } },
    side: DoubleSide,
    vertexShader: /* glsl */ `
      attribute vec3 a, b, c, d;
      attribute float soft;
      uniform vec2 size;
      uniform float lift, width;
      varying vec3 place;
      vec4 clip(vec3 p) { return projectionMatrix * modelViewMatrix * vec4(p, 1.0); }
      float side(vec2 p, vec2 q, vec2 r) { return (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x); }
      void main() {
        vec4 p = clip(a), q = clip(b);
        vec2 P = p.xy * size, Q = q.xy * size;
        if (soft > 0.5 && side(P, Q, clip(c).xy * size) * side(P, Q, clip(d).xy * size) <= 0.0) {
          gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
          return;
        }
        vec2 along = Q - P;
        float len = length(along);
        along = len > 1e-4 ? along / len : vec2(1.0, 0.0);
        vec2 off = vec2(-along.y, along.x) * position.y + along * (position.x * 2.0 - 1.0) * 0.6;
        place = (modelMatrix * vec4(mix(a, b, position.x), 1.0)).xyz;
        gl_Position = mix(p, q, position.x);
        gl_Position.xy += off * width / size;
        gl_Position.z -= lift;
      }`,
    fragmentShader: /* glsl */ `
      uniform vec3 ink;
      uniform float solid;
      ${CUT}
      void main() {
        trim();
        gl_FragColor = vec4(ink, solid);
      }`,
  });

// The light is over the viewer's left shoulder, as in drawings.py (LIGHT, shade).
const faceMaterial = (color: Vector3, cut: Cut) =>
  new ShaderMaterial({
    uniforms: { cut, color: { value: color }, glow: { value: 0 }, solid: { value: 1 } },
    side: DoubleSide,
    polygonOffset: true,
    polygonOffsetFactor: 1,
    polygonOffsetUnits: 1,
    vertexShader: 'varying vec3 at, place; void main() { vec4 p = modelViewMatrix * vec4(position, 1.0); at = p.xyz; place = (modelMatrix * vec4(position, 1.0)).xyz; gl_Position = projectionMatrix * p; }',
    fragmentShader: /* glsl */ `
      uniform vec3 color;
      uniform float glow, solid;
      varying vec3 at;
      ${CUT}
      void main() {
        trim();
        vec3 n = normalize(cross(dFdx(at), dFdy(at)));
        if (n.z < 0.0) n = -n;
        float lit = 0.6 + 0.4 * max(dot(n, normalize(vec3(-0.35, 0.9, 1.0))), 0.0);
        gl_FragColor = vec4(mix(color * lit, vec3(1.0), glow), solid);
      }`,
  });

const PLACE = 'varying vec3 place; void main() { vec4 p = modelMatrix * vec4(position, 1.0); place = p.xyz; gl_Position = projectionMatrix * viewMatrix * p; }';
const flat = (n: number, cut: Cut) =>
  new ShaderMaterial({
    uniforms: { cut, n: { value: n / 255 } },
    side: DoubleSide,
    vertexShader: PLACE,
    fragmentShader: `uniform float n; ${CUT} void main() { trim(); gl_FragColor = vec4(n, 1.0, 0.0, 1.0); }`,
  });

// Where the cut goes through a piece it is filled with hatching, as on a drawing. At each
// pixel, `counter` counts how many more back faces than front ones are left; where that
// isn't zero the cut is inside the piece, and `filler`, a sheet along the cut, is drawn.
const counter = (side: typeof BackSide | typeof FrontSide, cut: Cut) => {
  const op = side === BackSide ? IncrementWrapStencilOp : DecrementWrapStencilOp;
  return new ShaderMaterial({
    uniforms: { cut },
    side,
    colorWrite: false,
    depthWrite: false,
    depthTest: false,
    stencilWrite: true,
    stencilFunc: AlwaysStencilFunc,
    stencilFail: op,
    stencilZFail: op,
    stencilZPass: op,
    vertexShader: PLACE,
    fragmentShader: `${CUT} void main() { trim(); gl_FragColor = vec4(1.0); }`,
  });
};
const filler = (color: Vector3, gap: number, turn: number) =>
  new ShaderMaterial({
    uniforms: { color: { value: color }, gap: { value: gap }, turn: { value: turn } },
    side: DoubleSide,
    stencilWrite: true,
    stencilRef: 0,
    stencilFunc: NotEqualStencilFunc,
    stencilFail: ZeroStencilOp,
    stencilZFail: ZeroStencilOp,
    stencilZPass: ZeroStencilOp,
    vertexShader: 'void main() { gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: /* glsl */ `
      uniform vec3 color;
      uniform float gap, turn;
      void main() {
        float line = step(mod(gl_FragCoord.x + turn * gl_FragCoord.y, gap), gap * 0.22);
        gl_FragColor = vec4(mix(mix(color, vec3(1.0), 0.45), color * 0.45, line), 1.0);
      }`,
  });

export async function start(root: HTMLElement) {
  const stage = root.querySelector<HTMLElement>('.stage')!;
  const { head, pieces: data } = await load(root.dataset.model!);

  const renderer = new WebGLRenderer({ antialias: true, alpha: true, stencil: true });
  // Fail here, so that the plain drawing stays, rather than show a broken view.
  renderer.debug.onShaderError = () => { throw new Error('a shader did not compile'); };
  const canvas = renderer.domElement;
  const size = { value: new Vector2(1, 1) }; // in device pixels
  const lift = { value: 0 };
  const cut: Cut = { value: new Vector4() };
  const scene = new Scene();
  const camera = new OrthographicCamera(-1, 1, 1, -1, 0.1, head.radius * 8);
  const home = new Vector3(...head.view).multiplyScalar(head.radius * 4);
  camera.up.set(0, 0, 1);
  camera.position.copy(home);

  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  const sheet = new PlaneGeometry(head.radius * 8, head.radius * 8);
  const pieces: Piece[] = data.map((p, i) => {
    const g = new BufferGeometry();
    g.setAttribute('position', new BufferAttribute(p.position, 3));
    g.setIndex(new BufferAttribute(new Uint32Array(p.index.buffer), 1));
    const color = rgb(p.color);
    const mesh = new Mesh(g, faceMaterial(color, cut));
    // edges darken the piece's colour, as the pictures' edges do (black at 55%)
    const ink = color.clone().multiplyScalar(0.45);
    const line = new Mesh<BufferGeometry, ShaderMaterial>(
      edgeGeometry(p.position, p.sharpEdges, p.softEdges),
      edgeMaterial((p.bought ? 0.75 : 1.05) * ratio, ink, size, lift, cut),
    );
    const count = [BackSide, FrontSide].map((side) => new Mesh(g, counter(side, cut)));
    const fill = new Mesh(sheet, filler(color, 7 * ratio, i % 2 ? 1 : -1));
    // Each piece is counted and filled before the next, and all of that before the faces.
    count.forEach((m) => (m.renderOrder = -2 * (data.length - i)));
    fill.renderOrder = -2 * (data.length - i) + 1;
    line.renderOrder = 1;
    for (const m of [mesh, line, ...count, fill]) m.frustumCulled = false;
    const group = new Group();
    group.add(mesh, line, ...count);
    scene.add(group, fill);
    const row = root.querySelector<HTMLElement>(`[data-piece="${p.id}"]`);
    const show = p.show ?? 'solid';
    return {
      id: p.id, group, mesh, line, inside: [...count, fill], idMaterial: flat(i + 1, cut), row,
      explode: p.explode ? new Vector3(...p.explode) : null, show, first: show,
    };
  });

  // The outline: ink wherever the paper is within a pixel or so of the part.
  const mask = new WebGLRenderTarget(1, 1, { minFilter: LinearFilter, magFilter: LinearFilter });
  const outline = new Mesh(
    new PlaneGeometry(2, 2),
    new ShaderMaterial({
      uniforms: { mask: { value: mask.texture }, size, ink: { value: OUTLINE }, reach: { value: 1.3 * ratio } },
      transparent: true,
      depthTest: false,
      depthWrite: false,
      vertexShader: 'varying vec2 at; void main() { at = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }',
      fragmentShader: /* glsl */ `
        uniform sampler2D mask;
        uniform vec2 size;
        uniform vec3 ink;
        uniform float reach;
        varying vec2 at;
        void main() {
          float near = 0.0;
          for (int i = 0; i < 16; i++) {
            float t = float(i) * 0.3926991;
            vec2 d = vec2(cos(t), sin(t)) / size;
            near = max(near, max(texture2D(mask, at + d * reach).g, texture2D(mask, at + d * reach * 0.5).g));
          }
          gl_FragColor = vec4(ink, near);
        }`,
    }),
  );
  outline.frustumCulled = false;
  const outlineScene = new Scene().add(outline);

  // A small picture of which piece is in front at each point.
  const ids = new WebGLRenderTarget(1, 1, { minFilter: NearestFilter, magFilter: NearestFilter });
  let idPixels = new Uint8Array(4);
  let idsRead = false;

  const controls = new OrbitControls(camera, canvas);
  controls.enablePan = false;
  controls.minZoom = 0.8;
  controls.maxZoom = 8;
  controls.rotateSpeed = 0.8;
  // Leave up-and-down swipes to the page, and only zoom with the wheel when
  // the person means to (pinch on a trackpad, or ctrl / cmd).
  canvas.style.touchAction = 'pan-y';
  canvas.addEventListener('wheel', (e) => { if (!e.ctrlKey && !e.metaKey) e.stopImmediatePropagation(); }, { capture: true });

  let active: Piece | null = null;
  function highlight(p: Piece | null) {
    if (p === active) return;
    for (const [q, on] of [[active, false], [p, true]] as const) {
      q?.row?.classList.toggle('on', on);
      if (q) q.mesh.material.uniforms.glow.value = on ? 0.35 : 0;
    }
    active = p;
    draw();
  }
  function pieceAt(e: MouseEvent) {
    if (!idsRead) renderer.readRenderTargetPixels(ids, 0, 0, ids.width, ids.height, idPixels);
    idsRead = true;
    const b = canvas.getBoundingClientRect();
    const x = Math.floor(((e.clientX - b.left) / b.width) * ids.width);
    const y = Math.floor((1 - (e.clientY - b.top) / b.height) * ids.height);
    const p = pieces[idPixels[(y * ids.width + x) * 4] - 1];
    return p?.row ? p : null;
  }
  // A click keeps a piece highlighted; pointing at another shows that one meanwhile.
  let chosen: Piece | null = null;
  const choose = (p: Piece | null) => {
    chosen = p === chosen ? null : p;
    highlight(chosen);
  };
  for (const p of pieces) {
    p.row?.addEventListener('pointerenter', () => highlight(p));
    p.row?.addEventListener('pointerleave', () => highlight(chosen));
    p.row?.addEventListener('click', () => choose(p));
  }
  canvas.addEventListener('pointermove', (e) => {
    if (e.buttons || e.pointerType === 'touch') return;
    highlight(pieceAt(e) ?? chosen);
  });
  canvas.addEventListener('pointerleave', () => highlight(chosen));
  // The end of a drag is also a click; only count those that stayed put.
  let down = [0, 0];
  canvas.addEventListener('pointerdown', (e) => (down = [e.clientX, e.clientY]));
  canvas.addEventListener('click', (e) => {
    if (Math.hypot(e.clientX - down[0], e.clientY - down[1]) < 5) choose(pieceAt(e));
  });

  // Pulling the pieces apart: each goes its own way, by `apart` of the longest way.
  const furthest = Math.max(0, ...pieces.map((p) => p.explode?.length() ?? 0));
  let apart = 0;
  const reach = () => head.radius * (1 + 0.8 * apart);
  function explode(to: number) {
    apart = to;
    for (const p of pieces) if (p.explode) p.group.position.copy(p.explode).multiplyScalar((to * head.radius) / furthest);
    slice();
    resize();
  }

  function setShow(p: Piece, to: Show) {
    p.show = to;
    for (const m of [p.mesh.material, p.line.material]) {
      m.transparent = to === 'ghost';
      m.depthWrite = to !== 'ghost';
      m.uniforms.solid.value = to === 'ghost' ? (m === p.mesh.material ? GHOST : 0.45) : 1;
      m.needsUpdate = true;
    }
    p.row?.classList.toggle('off', to === 'hidden');
    p.row?.querySelectorAll('[data-to]').forEach((b) => b.setAttribute('aria-pressed', String(b.getAttribute('data-to') === to)));
    if (p === active && to !== 'solid') highlight(null);
    draw();
  }

  // The cut goes across one direction, `at` from -1 to 1 through the model.
  let across: 'x' | 'y' | 'z' | '' = '';
  let at = 0;
  let flip = 1;
  function slice() {
    const n = new Vector3(+(across === 'x'), +(across === 'y'), +(across === 'z'));
    const w = at * reach();
    cut.value.set(n.x * flip, n.y * flip, n.z * flip, w * flip);
    for (const p of pieces) {
      const fill = p.inside[2];
      fill.position.copy(n).multiplyScalar(w);
      if (across) fill.quaternion.setFromUnitVectors(new Vector3(0, 0, 1), n);
    }
    draw();
  }

  let width = 0;
  let height = 0;
  let queued = false;
  function draw() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      render();
    });
  }

  function render() {
    if (!width) return;
    // Lift the lines about a pixel towards the viewer, so faces don't cut into them.
    const mmPerPixel = (camera.right - camera.left) / camera.zoom / width;
    lift.value = (2 * (mmPerPixel * 1.1 + 0.02)) / (camera.far - camera.near);
    camera.updateMatrixWorld();

    const paper = pieces.map((p) => p.mesh.material);
    for (const p of pieces) {
      p.line.visible = false;
      p.inside.forEach((m) => (m.visible = false));
      p.mesh.visible = p.show === 'solid';
      (p.mesh as Mesh).material = p.idMaterial;
    }
    renderer.setClearColor(0, 0);
    for (const target of [mask, ids]) {
      renderer.setRenderTarget(target);
      renderer.clear();
      renderer.render(scene, camera);
    }
    renderer.setRenderTarget(null);
    pieces.forEach((p, i) => {
      p.mesh.material = paper[i];
      p.mesh.visible = p.line.visible = p.show !== 'hidden';
      p.inside.forEach((m) => (m.visible = p.show === 'solid' && cut.value.lengthSq() > 0));
    });

    renderer.autoClear = false;
    renderer.clear();
    renderer.render(outlineScene, camera);
    renderer.render(scene, camera);
    idsRead = false;
  }

  function resize() {
    width = stage.clientWidth;
    height = stage.clientHeight;
    if (!width || !height) return;
    renderer.setPixelRatio(ratio);
    renderer.setSize(width, height);
    size.value.set(width * ratio, height * ratio);
    mask.setSize(width * ratio, height * ratio);
    ids.setSize(ID_WIDTH, Math.round((ID_WIDTH * height) / width));
    idPixels = new Uint8Array(ids.width * ids.height * 4);
    // The part fits whichever way it is turned.
    const perPixel = (reach() * 2.04) / Math.min(height, width);
    camera.right = (width / 2) * perPixel;
    camera.top = (height / 2) * perPixel;
    camera.left = -camera.right;
    camera.bottom = -camera.top;
    camera.updateProjectionMatrix();
    draw();
  }

  const reset = root.querySelector<HTMLButtonElement>('[data-do="reset"]')!;
  const zoom = (by: number) => {
    camera.zoom = Math.min(controls.maxZoom, Math.max(controls.minZoom, camera.zoom * by));
    camera.updateProjectionMatrix();
    reset.disabled = false;
    draw();
  };
  root.querySelector('[data-do="in"]')!.addEventListener('click', () => zoom(1.3));
  root.querySelector('[data-do="out"]')!.addEventListener('click', () => zoom(1 / 1.3));
  reset.addEventListener('click', () => {
    camera.position.copy(home);
    camera.zoom = 1;
    camera.updateProjectionMatrix();
    controls.update();
    pieces.forEach((p) => p.show !== p.first && setShow(p, p.first));
    clearTools();
    reset.disabled = true;
  });
  reset.disabled = true;
  controls.addEventListener('start', () => (reset.disabled = false));
  controls.addEventListener('change', draw);

  // The controls a page asks for with data-tools and data-show.
  const make = <K extends 'div' | 'span' | 'button' | 'input' | 'select' | 'option'>(tag: K, props: Record<string, string>, into: HTMLElement) => {
    const e: HTMLElementTagNameMap[K] = document.createElement(tag);
    Object.assign(e, props);
    into.append(e);
    return e;
  };
  let clearTools = () => {};
  const tools = root.querySelector<HTMLElement>('[data-tools]');
  if (tools) {
    const row = (name: string) => {
      const box = make('div', { role: 'group', ariaLabel: name }, tools);
      make('span', { textContent: name }, box);
      return box;
    };
    const from = row('From');
    // Never quite straight down, so that which way is up on screen stays settled.
    const sides: [string, [number, number, number]][] = [
      ['Front', [0, -1, 0]], ['Back', [0, 1, 0]], ['Left', [-1, 0, 0]], ['Right', [1, 0, 0]], ['Top', [0, -1e-4, 1]], ['Underneath', [0, -1e-4, -1]],
    ];
    for (const [name, way] of sides) {
      make('button', { type: 'button', textContent: name }, from).addEventListener('click', () => {
        camera.position.set(...way).multiplyScalar(head.radius * 4);
        controls.update();
        reset.disabled = false;
      });
    }
    const slider = (name: string, into: HTMLElement, min: number, onChange: (v: number) => void) => {
      const e = make('input', { type: 'range', min: String(min), max: '1', step: '0.005', value: '0', ariaLabel: name }, into);
      e.addEventListener('input', () => {
        onChange(+e.value);
        reset.disabled = false;
      });
      return e;
    };
    const pull = furthest > 0 ? slider('How far apart', row('Explode'), 0, explode) : null;
    const cutRow = row('Cut');
    const which = make('select', { ariaLabel: 'Where to cut' }, cutRow);
    for (const [value, text] of [['', 'None'], ['x', 'Side to side'], ['y', 'Front to back'], ['z', 'Top to bottom']]) make('option', { value, textContent: text }, which);
    const where = slider('How far through', cutRow, -1, (v) => { at = v; slice(); });
    const other = make('button', { type: 'button', textContent: 'Other half' }, cutRow);
    const choice = () => {
      across = which.value as typeof across;
      where.disabled = other.disabled = !across;
      slice();
    };
    which.addEventListener('change', () => {
      choice();
      reset.disabled = false;
    });
    other.addEventListener('click', () => { flip = -flip; slice(); });
    choice();
    clearTools = () => {
      which.value = '';
      where.value = '0';
      at = 0;
      flip = 1;
      if (pull) pull.value = '0';
      explode(0);
      choice();
    };
  }
  for (const p of pieces) {
    const cell = p.row?.querySelector<HTMLElement>('[data-show]');
    if (cell) {
      cell.addEventListener('click', (e) => e.stopPropagation());
      for (const [to, text] of [['solid', 'Show'], ['ghost', 'Ghost'], ['hidden', 'Hide']] as const) {
        const b = make('button', { type: 'button', textContent: text }, cell);
        b.dataset.to = to;
        b.addEventListener('click', () => {
          setShow(p, to);
          reset.disabled = false;
        });
      }
    }
    setShow(p, p.show);
  }

  canvas.tabIndex = 0;
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', `${root.dataset.title}, 3D drawing. Arrow keys turn it, plus and minus zoom.`);
  canvas.addEventListener('keydown', (e) => {
    const turn = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (turn) {
      const r = camera.position.length();
      const round = Math.atan2(camera.position.y, camera.position.x) + turn[0] * 0.15;
      const down = Math.min(Math.PI - 0.01, Math.max(0.01, Math.acos(camera.position.z / r) + turn[1] * 0.15));
      camera.position.set(Math.sin(down) * Math.cos(round), Math.sin(down) * Math.sin(round), Math.cos(down)).multiplyScalar(r);
      controls.update();
      reset.disabled = false;
    } else if (e.key === '+' || e.key === '=') zoom(1.3);
    else if (e.key === '-') zoom(1 / 1.3);
    else return;
    e.preventDefault();
  });

  controls.update();
  resize();
  render();
  stage.append(canvas);
  new ResizeObserver(resize).observe(stage);
  root.classList.add('live');
}

declare global {
  interface Window { s488: { start: typeof start } }
}
window.s488 = { start };

// A page that isn't built from modules marks its view with data-auto.
for (const root of document.querySelectorAll<HTMLElement>('[data-model][data-auto]')) {
  root.classList.add('loading');
  // If anything here fails, the drawing stays.
  start(root).catch((e) => console.warn('3D view not available:', e)).finally(() => root.classList.remove('loading'));
}
