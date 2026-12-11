// analysis-graph canvas: a graph-paper board of Python-file nodes.
// Plain ES module for anywidget; no build step. The code editor (CodeMirror) is prebuilt into
// codemirror.js, which sets globalThis.__agCM before this file runs (see editor/index.js).

const GRID = 20; // minor grid spacing in world units; nodes snap to it
const MAJOR = 5; // a major line every 5 minor lines

// When the canvas is a whole tab (tab.js), __agHost names the app around it and __agPost
// sends it messages ("open this file", "show it in the file browser").
const host = () => globalThis.__agHost || "notebook";
const hostPost = (msg) => globalThis.__agPost?.(msg);

// VS Code notebooks: desktop serves outputs from vscode-webview://, while VS Code for the Web
// (and code-server) uses https, so also look for the widget loader VS Code's Jupyter support adds.
function inVSCode() {
  return globalThis.__agHost === "vscode" || location.protocol.startsWith("vscode") || typeof globalThis.acquireVsCodeApi === "function" ||
    !!(globalThis.vscIPyWidgets8 || globalThis.vscIPyWidgets7 || globalThis.ipywidgetsKernel);
}

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const svgNS = "http://www.w3.org/2000/svg";
function s(tag, attrs = {}) {
  const el = document.createElementNS(svgNS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

const snap = (v) => Math.round(v / GRID) * GRID;

// ------------------------------------------------------------ wire routing
// Wires run along the graph paper: horizontal and vertical legs with rounded corners, through
// the gaps between cards, never behind one. Each wire is a shortest path with few bends on a
// grid made from the cards' edges and the middles of the gaps between them. Wires from the same
// output share their trunk; wires from different outputs that would share a gap are then
// spread into lanes side by side, ordered so they cross as little as possible.
const WIRE_CLEAR = 14; // how far a wire stays from a card
const WIRE_STUB = 22; // straight run out of an output and into an input
const WIRE_BEND = 36; // a bend costs as much as this much extra length
const WIRE_LANE = 12; // space between wires side by side in a gap (less where the gap is narrow)
const WIRE_RADIUS = 60; // corners are rounded as wide as the legs allow, up to this

// rects: [{x, y, w, h}] card boxes. wires: [{id, key, a: {x, y}, b: {x, y}}], a the output
// handle and b the input handle; wires with the same key (same output) may share legs.
// Returns Map id -> list of points, or no entry when a wire can't be routed.
// keep: Map id -> points from an earlier call, reused as they are for those wires (while a card
// is dragged, only the wires it touches are routed again). out.raw holds the points before the
// lanes were spread, to pass back as keep.
function routeWires(rects, wires, keep = null) {
  const C = WIRE_CLEAR;
  // hard: the cards themselves, which wires never cross. soft: a band around each card that
  // wires avoid when there is room, so they can still squeeze between cards placed close.
  const hard = rects.map((r) => ({ x0: r.x - 2, y0: r.y - 2, x1: r.x + r.w + 2, y1: r.y + r.h + 2 }));
  const soft = rects.map((r) => ({ x0: r.x - C, y0: r.y - C, x1: r.x + r.w + C, y1: r.y + r.h + C }));
  const inside = (x, y) => hard.some((b) => x > b.x0 && x < b.x1 && y > b.y0 && y < b.y1);
  // The straight run out of a handle stops halfway to a card in the way.
  const room = (x, y, dir) => {
    let d = WIRE_STUB * 2;
    for (const b of hard) if (y > b.y0 && y < b.y1) d = Math.min(d, dir > 0 ? (b.x0 >= x ? b.x0 - x : d) : (b.x1 <= x ? x - b.x1 : d));
    return Math.max(2, Math.min(WIRE_STUB, d / 2));
  };
  const ends = wires.map((w) => ({ w, s: { x: Math.round(w.a.x + room(w.a.x, w.a.y, 1)), y: w.a.y }, t: { x: Math.round(w.b.x - room(w.b.x, w.b.y, -1)), y: w.b.y } }))
    .filter((e) => !inside(e.s.x, e.s.y) && !inside(e.t.x, e.t.y));
  const out = new Map();
  out.raw = new Map();
  const kept = new Map();
  for (const e of ends) if (keep?.has(e.w.id)) kept.set(e.w.id, keep.get(e.w.id));
  const todo = ends.filter((e) => !kept.has(e.w.id));
  if (!todo.length) { finish(); return out; }
  function finish() {
    for (const [id, pts] of kept) out.set(id, pts);
    for (const [id, pts] of out) out.raw.set(id, pts.map((p) => ({ ...p })));
    spreadLanes(out, rects, new Map(ends.map((e) => [e.w.id, e.w.key])));
  }

  // Grid lines: card edges, the edges of the bands around them, the middle of each gap between
  // cards, the wire ends, and a margin all round so a wire can always go around everything.
  const lines = (lo, hi, extra) => {
    const edges = [...new Set(hard.flatMap((b) => [lo(b), hi(b)]).map(Math.round))].sort((p, q) => p - q);
    const mids = [];
    for (let i = 1; i < edges.length; i++) if (edges[i] - edges[i - 1] > 6) mids.push(Math.round((edges[i] + edges[i - 1]) / 2));
    const v = [...edges, ...soft.flatMap((b) => [lo(b), hi(b)]).map(Math.round), ...mids, ...extra.map(Math.round)];
    const mn = Math.min(...v) - 2 * C, mx = Math.max(...v) + 2 * C;
    return { at: [...new Set([mn, mx, ...v])].sort((p, q) => p - q), mids: new Set(mids) };
  };
  // Lines in the middle of a gap read better than lines hugging a card, so runs along the
  // others cost a little more.
  const X = lines((b) => b.x0, (b) => b.x1, todo.flatMap((e) => [e.s.x, e.t.x]));
  const Y = lines((b) => b.y0, (b) => b.y1, todo.flatMap((e) => [e.s.y, e.t.y]));
  const xs = X.at, ys = Y.at, xMid = xs.map((v) => X.mids.has(v)), yMid = ys.map((v) => Y.mids.has(v));
  const NX = xs.length, NY = ys.length;
  const xi = new Map(xs.map((v, i) => [v, i])), yi = new Map(ys.map((v, i) => [v, i]));
  // pt[k]: grid point k is inside a box. hStep/vStep[k]: the step from k to the next point
  // right/down passes through a box.
  const lower = (arr, v) => { let lo = 0, hi = arr.length; while (lo < hi) { const m = (lo + hi) >> 1; if (arr[m] < v) lo = m + 1; else hi = m; } return lo; };
  function mark(boxes) {
    const pt = new Uint8Array(NX * NY), hStep = new Uint8Array(NX * NY), vStep = new Uint8Array(NX * NY);
    for (const b of boxes) {
      const i0 = Math.max(0, lower(xs, b.x0) - 1), i1 = lower(xs, b.x1), j0 = Math.max(0, lower(ys, b.y0) - 1), j1 = lower(ys, b.y1);
      for (let i = i0; i <= i1 && i < NX; i++) {
        for (let j = j0; j <= j1 && j < NY; j++) {
          const k = j * NX + i;
          const inX = xs[i] > b.x0 && xs[i] < b.x1, inY = ys[j] > b.y0 && ys[j] < b.y1;
          if (inX && inY) pt[k] = 1;
          if (inY && i + 1 < NX && (xs[i] + xs[i + 1]) / 2 > b.x0 && (xs[i] + xs[i + 1]) / 2 < b.x1) hStep[k] = 1;
          if (inX && j + 1 < NY && (ys[j] + ys[j + 1]) / 2 > b.y0 && (ys[j] + ys[j + 1]) / 2 < b.y1) vStep[k] = 1;
        }
      }
    }
    return { pt, hStep, vStep };
  }
  const H = mark(hard), S = mark(soft);

  // Legs already taken: step key -> set of wire keys, so other outputs' wires prefer free
  // gaps and a wire from the same output follows its siblings.
  const used = new Map();
  const DX = [1, 0, -1, 0], DY = [0, 1, 0, -1]; // east, south, west, north
  const N4 = NX * NY * 4;
  // Search state per (point, heading). seen[] holds the search number that last touched a
  // state, so nothing needs clearing between wires.
  const g = new Float64Array(N4), prev = new Int32Array(N4), seen = new Uint16Array(N4), done = new Uint16Array(N4);
  let search = 0;
  // A binary heap of states by f, ties going to the state nearer the end.
  let hf = new Float64Array(1024), hs = new Int32Array(1024), hn = 0;
  const push = (f, st) => {
    if (hn === hf.length) { const f2 = new Float64Array(hn * 2), s2 = new Int32Array(hn * 2); f2.set(hf); s2.set(hs); hf = f2; hs = s2; }
    let i = hn++;
    while (i > 0) { const p = (i - 1) >> 1; if (hf[p] <= f) break; hf[i] = hf[p]; hs[i] = hs[p]; i = p; }
    hf[i] = f; hs[i] = st;
  };
  const pop = () => {
    const top = hs[0], f = hf[--hn], st = hs[hn];
    let i = 0;
    for (;;) { const l = 2 * i + 1, r = l + 1; let m = -1, mf = f; if (l < hn && hf[l] < mf) { m = l; mf = hf[l]; } if (r < hn && hf[r] < mf) m = r; if (m < 0) break; hf[i] = hf[m]; hs[i] = hs[m]; i = m; }
    hf[i] = f; hs[i] = st;
    return top;
  };

  function astar(sk, tk, key) {
    if (++search === 65535) { search = 1; seen.fill(0); done.fill(0); }
    hn = 0;
    const tx = xs[tk % NX], ty = ys[(tk / NX) | 0];
    // slightly over-weighted distance to go: near-shortest paths, found much faster
    const h0 = (k) => 1.15 * (Math.abs(xs[k % NX] - tx) + Math.abs(ys[(k / NX) | 0] - ty));
    const s0 = sk * 4; // leaving the output heading east
    g[s0] = 0; prev[s0] = -1; seen[s0] = search; push(h0(sk), s0);
    while (hn) {
      const st = pop();
      if (done[st] === search) continue;
      done[st] = search;
      const k = st >> 2, d = st & 3;
      if (k === tk) return st;
      const x = k % NX, y = (k / NX) | 0;
      for (let nd = 0; nd < 4; nd++) {
        if (nd === (d + 2) % 4) continue; // no doubling back
        const nx = x + DX[nd], ny = y + DY[nd];
        if (nx < 0 || ny < 0 || nx >= NX || ny >= NY) continue;
        const nk = ny * NX + nx;
        if (H.pt[nk]) continue;
        const stepK = nd === 0 || nd === 1 ? k : nk; // the step's left/top point
        if ((nd & 1) ? H.vStep[stepK] : H.hStep[stepK]) continue;
        const len = Math.abs(xs[nx] - xs[x]) + Math.abs(ys[ny] - ys[y]);
        const who = used.get(stepK * 2 + (nd & 1));
        let cost = len * ((nd & 1) ? (xMid[x] ? 1 : 1.2) : (yMid[y] ? 1 : 1.2));
        // a gap already holding other outputs' wires costs more, so wires spread over the free
        // gaps; one holding only this output's wires costs less, so siblings follow one trunk
        let others = 0;
        if (who) for (const k2 of who) if (k2 !== key) others++;
        if ((nd & 1) ? S.vStep[stepK] : S.hStep[stepK]) cost *= 4 + 4 * others; // close along a card, worse when crowded
        else cost *= others ? 1 + 1.5 * others : who?.has(key) ? 0.4 : 1;
        const pin = pinned.get(nk);
        if (pin !== undefined && pin !== key && nk !== tk) cost += 400;
        if (nd !== d) cost += WIRE_BEND;
        if (nk === tk && nd !== 0) { if (nd === 2) continue; cost += WIRE_BEND; } // the last leg runs east, into the input
        const ns = nk * 4 + nd, ng = g[st] + cost;
        if (seen[ns] !== search || ng < g[ns]) { g[ns] = ng; prev[ns] = st; seen[ns] = search; push(ng + h0(nk), ns); }
      }
    }
    return -1;
  }

  // Siblings one after another, longest first, so the shared trunk is laid down once.
  // Where each wire leaves its output and enters its input: other wires keep off these points,
  // so they never run along a leg that is pinned level with a handle.
  const pinned = new Map();
  for (const e of ends) for (const pt of [e.s, e.t]) {
    const i = xi.get(Math.round(pt.x)), j = yi.get(Math.round(pt.y));
    if (i !== undefined && j !== undefined) pinned.set(j * NX + i, e.w.key);
  }
  todo.sort((p, q) => (p.w.key < q.w.key ? -1 : p.w.key > q.w.key ? 1 : (q.t.x - q.s.x) - (p.t.x - p.s.x)));
  for (const e of todo) {
    const sk = yi.get(Math.round(e.s.y)) * NX + xi.get(Math.round(e.s.x));
    const tk = yi.get(Math.round(e.t.y)) * NX + xi.get(Math.round(e.t.x));
    const end = astar(sk, tk, e.w.key);
    if (end < 0) continue;
    const ks = [];
    for (let st = end; st >= 0; st = prev[st]) {
      const k = st >> 2;
      if (ks[ks.length - 1] !== k) ks.push(k);
    }
    ks.reverse();
    for (let i = 1; i < ks.length; i++) {
      const p = ks[i - 1], q = ks[i], horiz = (p / NX | 0) === (q / NX | 0);
      const id = Math.min(p, q) * 2 + (horiz ? 0 : 1);
      if (!used.has(id)) used.set(id, new Set());
      used.get(id).add(e.w.key);
    }
    const pts = [{ x: e.w.a.x, y: e.w.a.y }, ...ks.map((k) => ({ x: xs[k % NX], y: ys[(k / NX) | 0] })), { x: e.w.b.x, y: e.w.b.y }];
    // Grid points are rounded: keep the end legs exactly level with the handles.
    pts[1].y = e.w.a.y; pts[pts.length - 2].y = e.w.b.y;
    out.set(e.w.id, simplify(pts));
  }
  finish();
  return out;
}

// Drop points in the middle of straight runs.
function simplify(pts) {
  const r = [pts[0]];
  for (let i = 1; i < pts.length; i++) {
    const p = pts[i], q = r[r.length - 1];
    if (Math.abs(p.x - q.x) < 0.5 && Math.abs(p.y - q.y) < 0.5) continue;
    if (r.length >= 2) {
      const o = r[r.length - 2];
      if ((Math.abs(o.x - q.x) < 0.5 && Math.abs(q.x - p.x) < 0.5) || (Math.abs(o.y - q.y) < 0.5 && Math.abs(q.y - p.y) < 0.5)) { r[r.length - 1] = p; continue; }
    }
    r.push(p);
  }
  return r;
}

// Wires that run along the same line over the same stretch are moved apart into lanes, one
// per output (wires from the same output stay together as one trunk until they branch off), so
// wires from different outputs never lie on top of each other. The lanes are ordered so the wires
// cross each other least where they turn off, and squeezed (never past the cards on either
// side) where the gap is narrow.
function spreadLanes(routes, rects, keyOf) {
  for (const vertical of [true, false]) {
    const along = vertical ? "y" : "x", across = vertical ? "x" : "y";
    const lo0 = vertical ? (r) => r.y : (r) => r.x, len0 = vertical ? (r) => r.h : (r) => r.w;
    const at0 = vertical ? (r) => r.x : (r) => r.y, size0 = vertical ? (r) => r.w : (r) => r.h;
    const segs = [];
    for (const [id, pts] of routes) {
      for (let i = 0; i < pts.length - 1; i++) {
        const p = pts[i], q = pts[i + 1];
        if (Math.abs(p[across] - q[across]) > 0.5) continue;
        // which side the legs before and after this one go to: -1 left/up, 1 right/down
        const sideIn = i > 0 ? Math.sign(pts[i - 1][across] - p[across]) : 0, sideOut = i < pts.length - 2 ? Math.sign(pts[i + 2][across] - q[across]) : 0;
        // the first and last legs are level with the handles: they stay, and others move aside
        segs.push({ id, key: keyOf.get(id), i, fixed: i === 0 || i === pts.length - 2, at: p[across], lo: Math.min(p[along], q[along]), hi: Math.max(p[along], q[along]),
          ends: [[p[along], sideIn], [q[along], sideOut]] });
      }
    }
    const byLine = new Map();
    for (const sg of segs) { const k = Math.round(sg.at); if (!byLine.has(k)) byLine.set(k, []); byLine.get(k).push(sg); }
    const shifts = [];
    for (const [at, line] of byLine) {
      line.sort((p, q) => p.lo - q.lo);
      // clusters of overlapping stretches
      let cl = [], hi = -Infinity, lo = Infinity;
      const flush = () => {
        const fixed = cl.filter((sg) => sg.fixed);
        const fixedKeys = new Set(fixed.map((sg) => sg.key));
        // a sibling running alongside a pinned leg of its own output stays on it
        const free = cl.filter((sg) => !sg.fixed && !fixedKeys.has(sg.key));
        for (const sg of cl) if (!sg.fixed && fixedKeys.has(sg.key)) fixed.push(sg);
        const ids = [...new Set(free.map((sg) => sg.key))];
        const group = ids.map((k) => free.filter((sg) => sg.key === k));
        if (fixed.length) group.push(fixed);
        if (ids.length && group.length > 1) {
          const order = laneOrder(group);
          // the room between the nearest cards on either side, along this stretch
          let left = -Infinity, right = Infinity;
          for (const r of rects) {
            if (lo0(r) + len0(r) <= lo || lo0(r) >= hi) continue;
            if (at0(r) + size0(r) <= at) left = Math.max(left, at0(r) + size0(r));
            else if (at0(r) >= at) right = Math.min(right, at0(r));
          }
          const n = order.length, pad = 5;
          if (fixed.length) {
            // lanes either side of the legs that can't move
            const f = order.indexOf(group.length - 1);
            let sp = WIRE_LANE;
            if (f > 0) sp = Math.min(sp, (at - left - pad) / f);
            if (f < n - 1) sp = Math.min(sp, (right - at - pad) / (n - 1 - f));
            sp = Math.max(2, sp);
            order.forEach((gi, lane) => { if (gi !== group.length - 1) for (const sg of group[gi]) shifts.push([sg, (lane - f) * sp]); });
          } else {
            const sp = Math.max(2, Math.min(WIRE_LANE, (right - left - 2 * pad) / (n - 1)));
            const half = ((n - 1) / 2) * sp;
            const c = Math.max(left + pad + half, Math.min(right - pad - half, at));
            order.forEach((gi, lane) => { const off = c - at + (lane - (n - 1) / 2) * sp; for (const sg of group[gi]) shifts.push([sg, off]); });
          }
        }
        cl = []; hi = -Infinity; lo = Infinity;
      };
      for (const sg of line) { if (sg.lo >= hi - 1) flush(); cl.push(sg); hi = Math.max(hi, sg.hi); lo = Math.min(lo, sg.lo); }
      flush();
    }
    for (const [sg, off] of shifts) { const pts = routes.get(sg.id); pts[sg.i][across] += off; pts[sg.i + 1][across] += off; }
  }
}

// group[g]: the legs of one wire on a shared line. Order the groups so that the legs that
// turn off one side are on that side: a leg turning right at a point where another wire is
// still running crosses it unless it is the righter one.
function laneOrder(group) {
  const n = group.length;
  // cost[a][b]: crossings when a is placed before (left of / above) b
  const cost = Array.from({ length: n }, () => new Array(n).fill(0));
  const runs = (gr, v) => gr.some((sg) => v > sg.lo + 0.5 && v < sg.hi - 0.5);
  for (let a = 0; a < n; a++) for (let b = 0; b < n; b++) {
    if (a === b) continue;
    for (const sg of group[a]) for (const [v, side] of sg.ends) if (side > 0 && runs(group[b], v)) cost[a][b]++;
    for (const sg of group[b]) for (const [v, side] of sg.ends) if (side < 0 && runs(group[a], v)) cost[a][b]++;
  }
  const idx = [...Array(n).keys()];
  if (n <= 6) {
    let best = null, bestC = Infinity;
    const perm = (rest, acc, c) => {
      if (c >= bestC) return;
      if (!rest.length) { best = acc; bestC = c; return; }
      for (const r of rest) perm(rest.filter((x) => x !== r), [...acc, r], c + acc.reduce((s2, a) => s2 + cost[a][r], 0));
    };
    perm(idx, [], 0);
    return best;
  }
  return idx.sort((a, b) => cost[a][b] - cost[b][a]);
}

// An SVG path through the points with rounded corners, as wide as the legs allow.
function roundedPath(pts) {
  let d = `M ${pts[0].x} ${pts[0].y}`;
  for (let i = 1; i < pts.length - 1; i++) {
    const p = pts[i - 1], q = pts[i], n = pts[i + 1];
    const l1 = Math.hypot(q.x - p.x, q.y - p.y), l2 = Math.hypot(n.x - q.x, n.y - q.y);
    const r = Math.min(WIRE_RADIUS, l1 / 2, l2 / 2);
    if (r < 0.5) { d += ` L ${q.x} ${q.y}`; continue; }
    const ax = q.x + ((p.x - q.x) / l1) * r, ay = q.y + ((p.y - q.y) / l1) * r;
    const bx = q.x + ((n.x - q.x) / l2) * r, by = q.y + ((n.y - q.y) / l2) * r;
    d += ` L ${ax} ${ay} Q ${q.x} ${q.y} ${bx} ${by}`;
  }
  const z = pts[pts.length - 1];
  return d + ` L ${z.x} ${z.y}`;
}

// ------------------------------------------------------------ layered layout
// "Tidy up" lays the graph out in layers, the way graph tools such as ELK and Graphviz do:
//  1. Columns: each card goes in a column by how many steps feed into it. A card that feeds
//     more wires than it takes in sits just left of the first card it feeds, not far away.
//  2. Channels: a wire that skips over columns gets a channel through each column it crosses,
//     so it runs straight past the cards there, never behind one. Wires from one output share it.
//  3. Order: each column is ordered so as few wires cross as possible (sweeps that put each card
//     at the average place of its neighbours, then swaps of neighbouring cards).
//  4. Alignment: each card moves up or down to line its inputs up with the outputs feeding them,
//     so a chain of steps is one straight row and a card that fans out sits in the middle of the
//     cards it feeds, with even gaps between the cards in a column.
// Separate groups of connected cards are stacked one above the other, in the order they are on
// the canvas now; cards with no wires at all go in a row underneath.
const LAYOUT_ROW_GAP = 60; // space between cards in a column
const LAYOUT_COL_GAP = 100; // space between columns, at least...
const LAYOUT_LANE = 12; // ...and room for each output whose wires turn in that space to have its own lane
const LAYOUT_CHANNEL = 20; // height of the channel a long wire gets through a column
const LAYOUT_CHANNEL_GAP = 20; // space between a channel and a card
const LAYOUT_GROUP_GAP = 120; // space between separate groups of cards

// cards: [{id, x, y, w, h, ins: {port: dy}, outs: {port: dy}}], dy the height of the port's
// handle from the card's top (x and y, where the card is now, only break ties).
// edges: [{source, source_port, target, target_port}].
// Returns Map id -> {x, y}, with the top-left of the whole layout at (0, 0).
function layeredLayout(cards, edges, grid = 20) {
  const byId = new Map(cards.map((c) => [c.id, c]));
  const es = edges.filter((e) => e.source !== e.target && byId.has(e.source) && byId.has(e.target));
  // groups of cards connected by wires
  const root = new Map(cards.map((c) => [c.id, c.id]));
  const find = (a) => { while (root.get(a) !== a) { root.set(a, root.get(root.get(a))); a = root.get(a); } return a; };
  for (const e of es) root.set(find(e.source), find(e.target));
  const groups = new Map();
  for (const c of cards) { const r = find(c.id); if (!groups.has(r)) groups.set(r, []); groups.get(r).push(c); }
  const near = (a, b) => a.y - b.y || a.x - b.x;
  const top = (g) => g.reduce((m, c) => (near(c, m) < 0 ? c : m));
  const linkedGroups = [...groups.values()].filter((g) => g.length > 1).sort((a, b) => near(top(a), top(b)));
  const loose = [...groups.values()].filter((g) => g.length === 1).map((g) => g[0]).sort(near);

  const out = new Map();
  let y = 0, width = 0;
  for (const g of linkedGroups) {
    const ids = new Set(g.map((c) => c.id));
    const placed = layoutGroup(g, es.filter((e) => ids.has(e.source)), grid);
    let h = 0;
    for (const [id, p] of placed) {
      out.set(id, { x: p.x, y: p.y + y });
      h = Math.max(h, p.y + byId.get(id).h);
      width = Math.max(width, p.x + byId.get(id).w);
    }
    y += Math.ceil((h + LAYOUT_GROUP_GAP) / grid) * grid;
  }
  // cards with no wires: rows underneath, as wide as the rest (or a few cards wide)
  const rowW = Math.max(width, loose.slice(0, 3).reduce((a, c) => a + c.w + LAYOUT_COL_GAP, 0));
  let x = 0, rowH = 0;
  for (const c of loose) {
    if (x > 0 && x + c.w > rowW) { x = 0; y += Math.ceil((rowH + LAYOUT_ROW_GAP) / grid) * grid; rowH = 0; }
    out.set(c.id, { x, y });
    x += Math.ceil((c.w + LAYOUT_COL_GAP) / grid) * grid;
    rowH = Math.max(rowH, c.h);
  }
  return out;
}

function layoutGroup(cards, edges, grid) {
  const card = new Map(cards.map((c) => [c.id, c]));
  const near = (a, b) => a.y - b.y || a.x - b.x;
  // ---- 1. columns. Wires that would make a loop are left out of the layout.
  const kids = new Map(cards.map((c) => [c.id, []])), parents = new Map(cards.map((c) => [c.id, []]));
  const state = new Map(), topo = [];
  const visit = (id) => {
    state.set(id, 1);
    for (const e of edges) {
      if (e.source !== id) continue;
      const s = state.get(e.target);
      if (s === 1) continue; // back to a card still being visited: a loop
      kids.get(id).push(e); parents.get(e.target).push(e);
      if (!s) visit(e.target);
    }
    state.set(id, 2);
    topo.push(id);
  };
  for (const c of [...cards].sort(near)) if (!state.has(c.id)) visit(c.id);
  topo.reverse();
  const rank = new Map();
  for (const id of topo) rank.set(id, Math.max(-1, ...parents.get(id).map((e) => rank.get(e.source))) + 1);
  // pull a card right, next to what it feeds, when that shortens more wires than it stretches
  for (const id of [...topo].reverse()) {
    const ks = kids.get(id);
    if (!ks.length) continue;
    const outs = new Set(ks.map((e) => e.source_port)).size; // wires from one output share a trunk
    if (outs > parents.get(id).length || !parents.get(id).length) rank.set(id, Math.min(...ks.map((e) => rank.get(e.target))) - 1);
  }
  const r0 = Math.min(...rank.values());
  for (const [k, v] of rank) rank.set(k, v - r0);
  const nLayers = Math.max(...rank.values()) + 1;

  // ---- 2. channels for wires that skip columns, one per output per column
  const items = new Map(); // id -> {id, h, ins, outs, dummy, layer}
  for (const c of cards) items.set(c.id, { id: c.id, h: c.h, ins: c.ins, outs: c.outs, dummy: false, layer: rank.get(c.id), y0: c.y });
  const segs = []; // {s, sp, t, tp, w, key}
  for (const id of topo) for (const e of kids.get(id)) {
    const key = `${e.source}\u0000${e.source_port}`;
    let s = e.source, sp = e.source_port;
    for (let r = rank.get(e.source) + 1; r < rank.get(e.target); r++) {
      const d = `\u0000${key}\u0000${r}`;
      if (!items.has(d)) {
        items.set(d, { id: d, h: LAYOUT_CHANNEL, ins: { "": LAYOUT_CHANNEL / 2 }, outs: { "": LAYOUT_CHANNEL / 2 }, dummy: true, layer: r, y0: card.get(e.source).y });
        segs.push({ s, sp, t: d, tp: "", key });
      }
      s = d; sp = "";
    }
    if (!segs.some((g) => g.s === s && g.sp === sp && g.t === e.target && g.tp === e.target_port)) segs.push({ s, sp, t: e.target, tp: e.target_port, key });
  }
  for (const g of segs) {
    const n = items.get(g.s).dummy + items.get(g.t).dummy;
    g.w = n === 2 ? 8 : n === 1 ? 2 : 1; // keep long wires straightest
  }
  const segsIn = new Map([...items.keys()].map((k) => [k, []])), segsOut = new Map([...items.keys()].map((k) => [k, []]));
  for (const g of segs) { segsOut.get(g.s).push(g); segsIn.get(g.t).push(g); }
  let layers = Array.from({ length: nLayers }, () => []);
  for (const it of items.values()) layers[it.layer].push(it.id);
  for (const L of layers) L.sort((a, b) => items.get(a).y0 - items.get(b).y0 || (a < b ? -1 : 1));

  // ---- 3. order within columns
  // where a port sits, counting each card in a column as 1: its place plus how far down the port is
  const frac = (id, port, side) => { const it = items.get(id); const dy = (side === "in" ? it.ins : it.outs)[port]; return it.dummy ? 0.5 : Math.min(1, Math.max(0, (dy ?? it.h / 2) / Math.max(1, it.h))) * 0.9; };
  const idx = new Map();
  const index = () => { for (const L of layers) L.forEach((id, i) => idx.set(id, i)); };
  const crossings = (li) => {
    const ws = [];
    for (const id of layers[li]) for (const g of segsOut.get(id)) ws.push([idx.get(g.s) + frac(g.s, g.sp, "out"), idx.get(g.t) + frac(g.t, g.tp, "in")]);
    let n = 0;
    for (let i = 0; i < ws.length; i++) for (let j = i + 1; j < ws.length; j++) if ((ws[i][0] - ws[j][0]) * (ws[i][1] - ws[j][1]) < 0) n++;
    return n;
  };
  const total = () => { let n = 0; for (let i = 0; i + 1 < nLayers; i++) n += crossings(i); return n; };
  const sweep = (li, down) => {
    const L = layers[li];
    const key = new Map();
    for (const id of L) {
      const gs = down ? segsIn.get(id) : segsOut.get(id);
      key.set(id, gs.length ? gs.reduce((a, g) => a + (down ? idx.get(g.s) + frac(g.s, g.sp, "out") : idx.get(g.t) + frac(g.t, g.tp, "in")), 0) / gs.length : idx.get(id));
    }
    L.sort((a, b) => key.get(a) - key.get(b) || idx.get(a) - idx.get(b));
    L.forEach((id, i) => idx.set(id, i));
  };
  index();
  let best = layers.map((L) => [...L]), bestN = total();
  for (let it = 0; it < 12 && bestN > 0; it++) {
    for (let li = 1; li < nLayers; li++) sweep(li, true);
    for (let li = nLayers - 2; li >= 0; li--) sweep(li, false);
    const n = total();
    if (n < bestN) { bestN = n; best = layers.map((L) => [...L]); }
  }
  layers = best;
  index();
  // swap neighbours in a column while that removes crossings
  for (let pass = 0, better = true; better && pass < 20; pass++) {
    better = false;
    for (let li = 0; li < nLayers; li++) {
      const L = layers[li];
      for (let i = 0; i + 1 < L.length; i++) {
        const here = () => (li > 0 ? crossings(li - 1) : 0) + (li + 1 < nLayers ? crossings(li) : 0);
        const before = here();
        [L[i], L[i + 1]] = [L[i + 1], L[i]]; idx.set(L[i], i); idx.set(L[i + 1], i + 1);
        if (here() < before) { better = true; continue; }
        [L[i], L[i + 1]] = [L[i + 1], L[i]]; idx.set(L[i], i); idx.set(L[i + 1], i + 1);
      }
    }
  }

  // ---- 4. heights: each column as close as it can get to lining every wire up, keeping its
  // order and gaps (a weighted least-squares fit, solved by pooling adjacent violators)
  const Y = new Map();
  // gaps are rounded so that cards packed tight against each other are all on the grid together
  const gapAfter = (a, b) => {
    const gap = items.get(a).dummy && items.get(b).dummy ? 0 : items.get(a).dummy || items.get(b).dummy ? LAYOUT_CHANNEL_GAP : LAYOUT_ROW_GAP;
    return Math.ceil((items.get(a).h + gap) / grid) * grid - items.get(a).h;
  };
  for (const L of layers) { let y = 0; for (let i = 0; i < L.length; i++) { Y.set(L[i], y); y += items.get(L[i]).h + (i + 1 < L.length ? gapAfter(L[i], L[i + 1]) : 0); } }
  const fitLayer = (L, useIn, useOut) => {
    const blocks = [];
    let off = 0;
    for (let i = 0; i < L.length; i++) {
      const id = L[i], it = items.get(id);
      let sw = 0, sy = 0;
      if (useIn) for (const g of segsIn.get(id)) { sw += g.w; sy += g.w * (Y.get(g.s) + items.get(g.s).outs[g.sp] - it.ins[g.tp]); }
      if (useOut) for (const g of segsOut.get(id)) { sw += g.w; sy += g.w * (Y.get(g.t) + items.get(g.t).ins[g.tp] - it.outs[g.sp]); }
      const w = sw || 0.001, t = (sw ? sy / sw : Y.get(id)) - off;
      blocks.push({ w, v: t, n: 1 });
      while (blocks.length > 1 && blocks[blocks.length - 2].v > blocks[blocks.length - 1].v) {
        const b = blocks.pop(), a = blocks[blocks.length - 1];
        a.v = (a.v * a.w + b.v * b.w) / (a.w + b.w); a.w += b.w; a.n += b.n;
      }
      if (i + 1 < L.length) off += it.h + gapAfter(id, L[i + 1]);
    }
    let i = 0; off = 0;
    for (const b of blocks) for (let k = 0; k < b.n; k++, i++) {
      Y.set(L[i], b.v + off);
      if (i + 1 < L.length) off += items.get(L[i]).h + gapAfter(L[i], L[i + 1]);
    }
  };
  for (let it = 0; it < 10; it++) {
    for (let li = 1; li < nLayers; li++) fitLayer(layers[li], true, false);
    for (let li = nLayers - 2; li >= 0; li--) fitLayer(layers[li], false, true);
  }
  for (let it = 0; it < 4; it++) for (let li = 0; li < nLayers; li++) fitLayer(layers[li], true, true);
  // Least squares leaves a card with wires pulling both ways halfway between them, so no wire is
  // straight. Now move each card, within the room it has, to its weighted median: that makes as
  // many wires as it can exactly straight, and keeps a card that fans out in the middle.
  for (let it = 0; it < 6; it++) {
    let moved = false;
    for (const L of layers) for (let i = 0; i < L.length; i++) {
      const id = L[i], item = items.get(id);
      const want = [];
      for (const g of segsIn.get(id)) want.push([Y.get(g.s) + items.get(g.s).outs[g.sp] - item.ins[g.tp], g.w, true]);
      for (const g of segsOut.get(id)) want.push([Y.get(g.t) + items.get(g.t).ins[g.tp] - item.outs[g.sp], g.w, false]);
      if (!want.length) continue;
      want.sort((a, b) => a[0] - b[0]);
      const half = want.reduce((a, w) => a + w[1], 0) / 2;
      let acc = 0, lo = want[0], hi = want[want.length - 1];
      for (const w of want) { acc += w[1]; if (acc >= half - 1e-9) { lo = w; break; } }
      acc = 0;
      for (let k = want.length - 1; k >= 0; k--) { acc += want[k][1]; if (acc >= half - 1e-9) { hi = want[k]; break; } }
      // pulled equally by a wire in and a wire out: line up with the wire in, so a chain of steps
      // reads as one row. Pulled equally by two wires on one side (a fan): stay in the middle.
      let y = lo[2] !== hi[2] ? (lo[2] ? lo[0] : hi[0]) : Math.min(hi[0], Math.max(lo[0], Y.get(id)));
      if (i > 0) y = Math.max(y, Y.get(L[i - 1]) + items.get(L[i - 1]).h + gapAfter(L[i - 1], id));
      if (i + 1 < L.length) y = Math.min(y, Y.get(L[i + 1]) - item.h - gapAfter(id, L[i + 1]));
      if (Math.abs(y - Y.get(id)) > 0.01) { Y.set(id, y); moved = true; }
    }
    if (!moved) break;
  }
  // Onto the grid. Cards joined by a straight wire move together, by the same amount, so the
  // wire stays straight; each such row of cards (or a card on its own) moves to the nearest line.
  const row = new Map([...items.keys()].map((k) => [k, k]));
  const head = (a) => { while (row.get(a) !== a) a = row.get(a); return a; };
  const join = (a, b) => { const p = head(a), q = head(b); if (p !== q) row.set(p, q); };
  for (const g of segs) if (Math.abs(Y.get(g.s) + items.get(g.s).outs[g.sp] - Y.get(g.t) - items.get(g.t).ins[g.tp]) < 0.5) join(g.s, g.t);
  // and cards packed tight in a column move together, so none of them has to push the next
  for (const L of layers) for (let i = 0; i + 1 < L.length; i++) if (Y.get(L[i + 1]) - Y.get(L[i]) - items.get(L[i]).h - gapAfter(L[i], L[i + 1]) < 0.5) join(L[i], L[i + 1]);
  const shiftOf = new Map();
  for (const it of items.values()) {
    const r = head(it.id);
    if (!shiftOf.has(r) || (shiftOf.get(r).dummy && !it.dummy)) shiftOf.set(r, { dummy: it.dummy, d: Math.round(Y.get(it.id) / grid) * grid - Y.get(it.id) });
  }
  for (const L of layers) {
    let floor = -Infinity;
    for (let i = 0; i < L.length; i++) {
      const id = L[i];
      const y = Math.round(Math.max(Y.get(id) + shiftOf.get(head(id)).d, floor));
      Y.set(id, y);
      if (i + 1 < L.length) floor = y + items.get(id).h + gapAfter(id, L[i + 1]);
    }
  }
  const dy = Math.floor(Math.min(...Y.values()) / grid) * grid; // back to the top, on the grid
  // ---- columns' x: wider gaps where many wires turn
  const X = [];
  let x = 0;
  for (let li = 0; li < nLayers; li++) {
    X.push(x);
    const w = Math.max(0, ...layers[li].map((id) => (items.get(id).dummy ? 0 : card.get(id).w)));
    const turning = new Set();
    for (const id of layers[li]) for (const g of segsOut.get(id)) if (Math.abs(Y.get(g.s) + items.get(g.s).outs[g.sp] - Y.get(g.t) - items.get(g.t).ins[g.tp]) >= 0.5) turning.add(g.key);
    x += Math.ceil((w + Math.max(LAYOUT_COL_GAP, 64 + LAYOUT_LANE * turning.size)) / grid) * grid;
  }
  const out = new Map();
  for (const c of cards) out.set(c.id, { x: X[rank.get(c.id)], y: Y.get(c.id) - dy });
  return out;
}
// ------------------------------------------------------------ end of layered layout

// A small Python highlighter for the code editor (the read-only view uses Pygments in Python).
// Class names match Pygments' short names so one stylesheet colours both.
const PY_KEYWORDS = new Set("and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case".split(" "));
const PY_CONSTS = new Set(["True", "False", "None"]);
const PY_BUILTINS = new Set("abs all any bool bytes callable chr dict dir divmod enumerate filter float format frozenset getattr hasattr hash hex id input int isinstance issubclass iter len list map max min next object open ord pow print range repr reversed round set setattr slice sorted str sum super tuple type vars zip self cls Exception ValueError TypeError KeyError IndexError RuntimeError".split(" "));
const PY_TOKEN = /(#[^\n]*)|([rbuRBUfF]{0,2}(?:"""[\s\S]*?(?:"""|$(?![\s\S]))|'\'\'[\s\S]*?(?:'\'\'|$(?![\s\S]))|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?))|(@[\w.]+)|(\b(?:0[xob][\da-f_]+|\d[\d_]*\.?[\d_]*(?:e[+-]?\d+)?j?|\.\d[\d_]*(?:e[+-]?\d+)?j?)\b)|([A-Za-z_]\w*)/gi;
const escHtml = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

// The same for SQL (and plain text for other linked files).
const SQL_KEYWORDS = new Set(("select from where and or not in is null as join left right inner outer full cross on group by order having limit offset " +
  "union all distinct insert into values update set delete create replace table view with case when then else end between like ilike " +
  "exists cast over partition qualify asc desc true false if temporary temp merge using matched lateral flatten pivot unpivot window rows range " +
  "preceding following current row interval date timestamp").split(" "));
const SQL_TOKEN = /(--[^\n]*|\/\*[\s\S]*?(?:\*\/|$(?![\s\S])))|('(?:''|[^'])*'?)|("(?:""|[^"])*"?)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][\w$]*)(\s*\()?/g;
function highlightSql(code) {
  let out = "", last = 0, m;
  SQL_TOKEN.lastIndex = 0;
  while ((m = SQL_TOKEN.exec(code))) {
    if (m[0] === "") { SQL_TOKEN.lastIndex++; continue; }
    out += escHtml(code.slice(last, m.index));
    last = m.index + m[0].length;
    if (m[1]) out += `<span class="c1">${escHtml(m[1])}</span>`;
    else if (m[2]) out += `<span class="s1">${escHtml(m[2])}</span>`;
    else if (m[3]) out += escHtml(m[3]); // quoted identifier
    else if (m[4]) out += `<span class="mi">${m[4]}</span>`;
    else {
      const w = m[5], cls = SQL_KEYWORDS.has(w.toLowerCase()) ? "k" : m[6] ? "nf" : "";
      out += (cls ? `<span class="${cls}">${escHtml(w)}</span>` : escHtml(w)) + escHtml(m[6] || "");
    }
  }
  return out + escHtml(code.slice(last));
}
function highlightFor(file, code) {
  if (!file || file.endsWith(".py")) return highlightPy(code);
  if (/\.(sql|hql|prql)$/i.test(file)) return highlightSql(code);
  return escHtml(code);
}

function highlightPy(code) {
  let out = "", last = 0, prevWord = "", m;
  PY_TOKEN.lastIndex = 0;
  while ((m = PY_TOKEN.exec(code))) {
    if (m[0] === "") { PY_TOKEN.lastIndex++; continue; }
    out += escHtml(code.slice(last, m.index));
    last = m.index + m[0].length;
    let cls = "";
    if (m[1]) cls = "c1";
    else if (m[2]) cls = /^[rbuRBUfF]{0,2}("""|\'\'\')/.test(m[2]) ? "sd" : "s2";
    else if (m[3]) cls = "nd";
    else if (m[4]) cls = "mi";
    else if (m[5]) {
      const w = m[5];
      cls = prevWord === "def" ? "nf" : prevWord === "class" ? "nc" : PY_KEYWORDS.has(w) ? "k" : PY_CONSTS.has(w) ? "kc" : PY_BUILTINS.has(w) ? "nb" : "";
      prevWord = w;
    }
    if (!m[5]) prevWord = "";
    out += cls ? `<span class="${cls}">${escHtml(m[0])}</span>` : escHtml(m[0]);
  }
  return out + escHtml(code.slice(last));
}

// ------------------------------------------------------------ toolbar that fits its width
// Like VS Code's toolbars: when the buttons don't fit, they show only their icons (hover for the
// name), and if that is still too wide the least-used ones move into a "⋯" menu at the end.
// Works on any child of the toolbar: a button's icon is the symbol before its first space, and
// its data-keep says how long it stays in view. Re-checked when the toolbar is resized or any
// control in it appears, disappears or changes its text.
const KEEP_DEFAULT = 40;
const ICON_LABEL = /^([^\p{L}\p{N}\s]+)\s+(\S[\s\S]*)$/u;

function adaptToolbar(toolbar, root) {
  const more = h("button", { class: "ag-btn ag-icon ag-more", "data-tip": "More actions", title: "More actions", "aria-haspopup": "menu", "aria-expanded": "false" }, "⋯");
  const menu = h("div", { class: "ag-menu ag-more-menu", role: "menu" });
  toolbar.append(more);
  root.append(menu);
  let moved = []; // [element, placeholder] for non-buttons shown inside the open menu

  const isSep = (el) => el.classList.contains("ag-sep");
  const appHidden = (el) => el.hidden || el.style.display === "none";
  const controls = () => [...toolbar.children].filter((el) => el !== more && !isSep(el));
  const keepOf = (el) => { const n = Number(el.dataset.keep); return Number.isFinite(n) && el.dataset.keep !== "" ? n : KEEP_DEFAULT; };
  const labelOf = (b) => b.dataset.label ?? b.textContent.trim();

  // "▶ Run all" becomes <span class=ag-ic>▶</span><span class=ag-lbl> Run all</span>, so the
  // label can be hidden. Done again whenever the app sets a button's text.
  function split(btn) {
    if (btn.querySelector(":scope > .ag-lbl")) return;
    const text = btn.textContent;
    const m = text.trim().match(ICON_LABEL);
    btn.classList.toggle("ag-has-ic", !!m);
    if (!m) { delete btn.dataset.label; return; }
    btn.dataset.label = text.trim();
    btn.replaceChildren(h("span", { class: "ag-ic" }, m[1]), h("span", { class: "ag-lbl" }, " " + m[2]));
    btn.setAttribute("aria-label", text.trim());
    // Only a title this made itself is replaced; one the app set (now or later) stays.
    const cur = btn.getAttribute("title") || btn.dataset.tipTitle || "";
    if (!cur || cur === btn.dataset.autoTitle) { btn.title = text.trim(); btn.dataset.autoTitle = text.trim(); delete btn.dataset.tipTitle; }
  }

  function restoreMoved() {
    for (const [el, ph] of moved) ph.replaceWith(el);
    moved = [];
  }

  function buildMenu() {
    restoreMoved();
    const rows = [];
    for (const el of controls()) {
      if (!el.classList.contains("ag-overflowed") || appHidden(el)) continue;
      if (el.tagName === "BUTTON") {
        const label = el.dataset.label || [el.textContent.trim(), el.title].filter(Boolean).join("  ");
        rows.push(h("button", { class: "ag-menu-item" + (el.classList.contains("ag-danger") ? " ag-danger-item" : ""), role: "menuitem", disabled: el.disabled, title: el.title || undefined,
          onclick: (ev) => { ev.stopPropagation(); closeMenu(); el.click(); } }, label));
      } else {
        // A status or a control such as the Parallel picker moves into the menu while it is open.
        const ph = document.createComment("");
        el.replaceWith(ph);
        moved.push([el, ph]);
        rows.push(h("div", { class: "ag-menu-row" }, el));
      }
    }
    menu.replaceChildren(...rows);
  }

  function openMenu() {
    mo.disconnect();
    buildMenu();
    watch();
    menu.classList.add("ag-show");
    more.setAttribute("aria-expanded", "true");
    const rr = root.getBoundingClientRect(), br = more.getBoundingClientRect();
    menu.style.top = `${br.bottom - rr.top + 4}px`;
    menu.style.left = `${Math.max(4, Math.min(br.right - rr.left - menu.offsetWidth, rr.width - menu.offsetWidth - 4))}px`;
    menu.querySelector(".ag-menu-item:not(:disabled)")?.focus({ preventScroll: true });
  }
  function closeMenu() {
    if (!menu.classList.contains("ag-show")) return;
    menu.classList.remove("ag-show");
    more.setAttribute("aria-expanded", "false");
    mo.disconnect();
    restoreMoved();
    watch();
  }
  more.addEventListener("click", (e) => { e.stopPropagation(); menu.classList.contains("ag-show") ? closeMenu() : openMenu(); });
  const onDown = (e) => { if (!menu.contains(e.target) && !more.contains(e.target)) closeMenu(); };
  const onKey = (e) => { if (e.key === "Escape" && menu.classList.contains("ag-show")) { e.stopPropagation(); closeMenu(); more.focus({ preventScroll: true }); } };
  document.addEventListener("pointerdown", onDown, true);
  document.addEventListener("keydown", onKey, true);

  // A separator shows only with something visible on both sides of it.
  function tidySeps() {
    let seenBefore = false, pending = null;
    for (const el of toolbar.children) {
      if (el === more) continue;
      if (isSep(el)) {
        el.classList.add("ag-sep-hidden");
        if (seenBefore) pending = el;
        seenBefore = false;
        continue;
      }
      if (appHidden(el) || el.classList.contains("ag-overflowed")) continue;
      if (pending) { pending.classList.remove("ag-sep-hidden"); pending = null; }
      seenBefore = true;
    }
  }

  function fit() {
    if (!toolbar.isConnected || toolbar.clientWidth === 0) return;
    const wasOpen = menu.classList.contains("ag-show");
    mo.disconnect();
    restoreMoved();
    const all = controls();
    for (const el of all) { if (el.tagName === "BUTTON") split(el); el.classList.remove("ag-overflowed"); }
    toolbar.classList.remove("ag-compact");
    more.style.display = "none";
    tidySeps();
    const tooWide = () => toolbar.scrollWidth > toolbar.clientWidth + 1;
    if (tooWide()) {
      toolbar.classList.add("ag-compact");
      if (tooWide()) {
        more.style.display = "";
        const order = new Map(all.map((el, i) => [el, i]));
        const candidates = all.filter((el) => !appHidden(el) && keepOf(el) < 100)
          .sort((a, b) => keepOf(a) - keepOf(b) || order.get(b) - order.get(a));
        for (const el of candidates) {
          if (!tooWide()) break;
          el.classList.add("ag-overflowed");
          tidySeps();
        }
      }
    }
    if (more.style.display === "none") { if (wasOpen) { menu.classList.remove("ag-show"); more.setAttribute("aria-expanded", "false"); } }
    else if (wasOpen) buildMenu();
    watch();
  }

  let queued = false;
  const queueFit = () => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; fit(); });
  };
  const mo = new MutationObserver(queueFit);
  function watch() {
    mo.takeRecords();
    mo.observe(toolbar, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["style", "hidden", "disabled", "class"] });
  }
  const ro = new ResizeObserver(queueFit);
  ro.observe(toolbar);
  if (document.fonts?.ready) document.fonts.ready.then(queueFit);
  fit();
  watch();

  return () => {
    mo.disconnect(); ro.disconnect();
    document.removeEventListener("pointerdown", onDown, true);
    document.removeEventListener("keydown", onKey, true);
  };
}

// ------------------------------------------------------------ tooltips for small buttons
// Icon buttons (the ones on each card, and toolbar buttons squeezed down to their icon) get a
// quick tooltip that names them in bold, with the longer hint from their title under it. The
// browser's own title tooltip is slow, and it never shows on a card that re-renders while
// running, so this one is drawn by the canvas and follows the button under the pointer.
const TIP_TARGETS = ".ag-mini, .ag-btn";
const TIP_DELAY = 450; // ms before the first tooltip; moving to the next button shows it at once
const TIP_WARM = 600; // ms after a tooltip hides during which the next one shows at once

function tipName(btn) {
  if (btn.dataset.tip) return btn.dataset.tip;
  const lbl = btn.querySelector(":scope > .ag-lbl");
  if (lbl && getComputedStyle(lbl).display === "none") {
    const label = btn.dataset.label || btn.textContent.trim();
    return label.match(ICON_LABEL)?.[2] ?? label;
  }
  return "";
}

function addTooltips(root) {
  const tip = h("div", { class: "ag-tip", role: "tooltip" });
  root.append(tip);
  let target = null, timer = 0, hiddenAt = -Infinity;

  // While its tooltip is up a button's title moves to data-tip-title, so the browser's own
  // tooltip doesn't show on top. Put back on leave, unless the app has set a new title meanwhile.
  const titleOf = (btn) => btn.getAttribute("title") || btn.dataset.tipTitle || "";
  function release() {
    if (!target) return;
    if (target.dataset.tipTitle !== undefined) {
      if (!target.getAttribute("title")) target.setAttribute("title", target.dataset.tipTitle);
      delete target.dataset.tipTitle;
    }
    target = null;
  }
  function hide() {
    clearTimeout(timer);
    if (tip.classList.contains("ag-show")) hiddenAt = performance.now();
    tip.classList.remove("ag-show");
    release();
  }
  function show() {
    if (!target?.isConnected) return hide();
    const name = tipName(target);
    const desc = titleOf(target).trim();
    if (!name && !desc) return;
    if (target.getAttribute("title")) { target.dataset.tipTitle = target.getAttribute("title"); target.removeAttribute("title"); }
    tip.replaceChildren(...(name ? [h("div", { class: "ag-tip-name" }, name)] : []),
      ...(desc && desc !== name && desc !== target.dataset.label ? [h("div", { class: "ag-tip-desc" }, desc)] : []));
    tip.classList.add("ag-show");
    const rr = root.getBoundingClientRect(), br = target.getBoundingClientRect();
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    let top = br.bottom - rr.top + 6;
    if (top + th > rr.height - 4 && br.top - rr.top - th - 6 >= 4) top = br.top - rr.top - th - 6;
    const left = Math.max(4, Math.min(br.left - rr.left + br.width / 2 - tw / 2, rr.width - tw - 4));
    tip.style.top = `${top}px`;
    tip.style.left = `${left}px`;
  }

  root.addEventListener("pointerover", (e) => {
    if (e.pointerType === "touch") return;
    const btn = e.target.closest?.(TIP_TARGETS);
    if (btn === target) return;
    const wasShown = tip.classList.contains("ag-show");
    hide();
    if (!btn || !root.contains(btn) || btn.closest(".ag-menu")) return;
    target = btn;
    const warm = wasShown || performance.now() - hiddenAt < TIP_WARM;
    timer = setTimeout(show, warm ? 0 : TIP_DELAY);
  });
  root.addEventListener("pointerout", (e) => {
    if (target && !target.contains(e.relatedTarget)) hide();
  });
  // A click, a drag, a key or a scroll puts the tooltip away until the pointer moves to another button.
  const away = () => {
    clearTimeout(timer);
    if (tip.classList.contains("ag-show")) { tip.classList.remove("ag-show"); hiddenAt = performance.now(); }
  };
  root.addEventListener("pointerdown", away, true);
  root.addEventListener("wheel", away, { passive: true, capture: true });
  root.addEventListener("keydown", away, true);
  // The cards re-render while they run: carry the tooltip over to the same button in the new card.
  const mo = new MutationObserver(() => {
    if (!target || target.isConnected) return;
    const shown = tip.classList.contains("ag-show");
    release();
    const under = lastPt && document.elementFromPoint(lastPt.x, lastPt.y)?.closest?.(TIP_TARGETS);
    if (!under || !root.contains(under) || under.closest(".ag-menu")) return hide();
    target = under;
    if (shown) show(); else { clearTimeout(timer); timer = setTimeout(show, TIP_DELAY); }
  });
  let lastPt = null;
  root.addEventListener("pointermove", (e) => { lastPt = { x: e.clientX, y: e.clientY }; }, { passive: true });
  mo.observe(root, { subtree: true, childList: true });

  return () => { hide(); mo.disconnect(); };
}

function render({ model, el }) {
  const view = { x: 40, y: 40, z: 1 };
  const nodeEls = new Map(); // id -> { el, sig }
  let drag = null; // active pointer interaction
  let selectedEdge = null;
  const selected = new Set(); // ids of selected cards (click, Shift/Ctrl/⌘-click to add)
  let firstLayout = true;
  let pendingFit = false;
  let layoutQueued = false;
  // Notebooks can render outputs while hidden or before fonts load, so edges are
  // re-measured whenever the canvas or any node changes size.
  function scheduleLayout() {
    if (layoutQueued) return;
    layoutQueued = true;
    requestAnimationFrame(() => {
      layoutQueued = false;
      if (!viewport.isConnected || viewport.clientWidth === 0) return;
      if (pendingFit) { pendingFit = false; fit(); } else drawEdges();
    });
  }
  const ro = new ResizeObserver((entries) => {
    for (const en of entries) if (en.target.dataset?.id) noteCardSize(en.target);
    scheduleLayout();
  });
  // Card status. Python sends the whole thing when cards are added or removed (change:status),
  // and otherwise only the cards that changed (a "status" message), so it is kept here.
  let status = model.get("status") || {};
  const outputsOpen = new Map(); // node id -> bool, set when the user toggles a node's outputs

  // ------------------------------------------------------------ skeleton
  const runAllBtn = h("button", { class: "ag-btn ag-primary", title: "Run every node (unchanged nodes are skipped)", onclick: () => model.send({ type: "run" }) }, "▶ Run all");
  const stopBtn = h("button", { class: "ag-btn ag-stop", title: "Stop the run. Snowflake queries in flight are cancelled.", onclick: () => model.send({ type: "stop" }) }, "■ Stop");
  // Clear every card's results, after a second click to confirm (Ctrl/⌘+Z brings them back).
  const clearBtn = h("button", { class: "ag-btn", title: "Clear every card's results (Ctrl/⌘+Z brings them back)", onclick: () => askClearAll() }, "⌫ Clear all");
  const clearYes = h("button", { class: "ag-btn ag-danger", onclick: () => { hideClearAsk(); model.send({ type: "clear_results" }); viewport.focus({ preventScroll: true }); } }, "Clear all results");
  const clearNo = h("button", { class: "ag-btn", onclick: () => hideClearAsk() }, "Cancel");
  const clearAsk = h("span", { class: "ag-confirm" }, h("span", { class: "ag-lbl" }, "Clear every card's results?"), clearYes, clearNo);
  let clearAskTimer = null;
  function askClearAll() {
    clearBtn.style.display = "none"; clearAsk.style.display = "";
    clearYes.focus({ preventScroll: true });
    clearTimeout(clearAskTimer); clearAskTimer = setTimeout(hideClearAsk, 8000);
  }
  function hideClearAsk() { clearTimeout(clearAskTimer); clearAsk.style.display = "none"; renderClearButton(); }
  clearAsk.style.display = "none";
  const forceBtn = h("button", { class: "ag-btn", title: "Re-run every node, ignoring cached results", onclick: () => model.send({ type: "run", force: true }) }, "⟳ Re-run all");
  const refreshBtn = h("button", { class: "ag-btn", title: "Re-read files from disk", onclick: () => { model.send({ type: "refresh" }); if (viewing) requestSource(viewing); } }, "↻ Reload files");
  const fitBtn = h("button", { class: "ag-btn", title: "Fit graph to view", onclick: () => fit() }, "⤢ Fit");
  const sizesBtn = h("button", { class: "ag-btn", title: "Put every card you resized back to its default size (Ctrl/⌘+Z undoes)", onclick: () => resetSizes() }, "⤡ Reset sizes");
  const tidyBtn = h("button", { class: "ag-btn", title: "Lay the cards out in columns by data flow, lined up with the cards they connect to, with as few crossing wires as possible (Ctrl/⌘+Z undoes)", onclick: () => autoLayout() }, "⊞ Tidy up");
  const outputsBtn = h("button", { class: "ag-btn", onclick: () => toggleAllOutputs() }, "▾ Expand outputs");
  // Wires are straight (routed along the grid around the cards, with rounded corners) or curvy
  // (the classic S-curve straight from output to input). Remembered per browser.
  const WIRE_KEY = "analysis-graph:wire-style";
  let wireStyle = "straight";
  try { if (localStorage.getItem(WIRE_KEY) === "curvy") wireStyle = "curvy"; } catch {}
  const wiresBtn = h("button", { class: "ag-btn ag-wires-btn", onclick: () => setWireStyle(wireStyle === "curvy" ? "straight" : "curvy") });
  function renderWiresButton() {
    wiresBtn.textContent = wireStyle === "curvy" ? "∿ Curvy wires" : "⌐ Straight wires";
    wiresBtn.title = wireStyle === "curvy" ? "Wires are curvy S-curves. Click for straight wires that go around the cards." : "Wires go around the cards along the grid. Click for curvy S-curves.";
  }
  function setWireStyle(style) {
    wireStyle = style;
    try { localStorage.setItem(WIRE_KEY, style); } catch {}
    renderWiresButton();
    drawEdges();
  }
  renderWiresButton();
  const zoomIn = h("button", { class: "ag-btn ag-icon", "data-tip": "Zoom in", title: "Zoom in", onclick: () => zoomAt(1.2) }, "+");
  const zoomOut = h("button", { class: "ag-btn ag-icon", "data-tip": "Zoom out", title: "Zoom out", onclick: () => zoomAt(1 / 1.2) }, "−");
  // Shown while any card is skipped, so skips are never forgotten about.
  const unskipBtn = h("button", { class: "ag-btn ag-unskip", title: "Include every skipped card in runs again", onclick: () => model.send({ type: "skip", ids: [], skip: false }) });
  // Changes save themselves, so the toolbar only says so. "Save as…" appears only when there is
  // no graph file yet or autosave is off (a graph made in Python with canvas(autosave=False)).
  const saveBtn = h("button", { class: "ag-btn", title: "Write the graph to a .graph.json file", onclick: () => model.send({ type: "save" }) }, "Save as…");
  const saveState = h("span", { class: "ag-save-state" });
  const pathLabel = h("span", { class: "ag-path" });
  const notice = h("span", { class: "ag-notice" });
  // How many steps may run at once. Steps start as soon as their inputs are ready.
  const workersSel = h("select", { class: "ag-select", title: "How many steps can run at the same time. Steps that don't depend on each other run side by side." });
  workersSel.addEventListener("change", () => { model.set("max_workers", Number(workersSel.value)); model.save_changes(); });
  const workersBox = h("label", { class: "ag-workers" }, "Parallel ", workersSel);
  const zoomGroup = h("span", { class: "ag-zoom" }, zoomOut, zoomIn); // they leave the toolbar together
  const toolbar = h("div", { class: "ag-toolbar" }, runAllBtn, stopBtn, forceBtn, refreshBtn, clearBtn, clearAsk, workersBox, unskipBtn, h("span", { class: "ag-sep" }), zoomGroup, fitBtn, tidyBtn, sizesBtn, outputsBtn, wiresBtn, h("span", { class: "ag-sep" }), pathLabel, saveState, saveBtn);
  // When the toolbar is too narrow, buttons first drop to their icons, then the least-used move
  // into a "⋯" menu (see adaptToolbar). Higher keeps a control in view longer; anything without
  // a priority (a new button) gets KEEP_DEFAULT. 100 means it never leaves the toolbar.
  const keep = (el, n) => { el.dataset.keep = String(n); };
  keep(runAllBtn, 100); keep(stopBtn, 100); keep(clearAsk, 100);
  keep(saveState, 90); keep(saveBtn, 85); keep(unskipBtn, 80);
  keep(forceBtn, 60); keep(fitBtn, 55); keep(tidyBtn, 45); keep(zoomGroup, 44);
  keep(outputsBtn, 40); keep(clearBtn, 35); keep(workersBox, 30); keep(refreshBtn, 25); keep(pathLabel, 20); keep(wiresBtn, 15); keep(sizesBtn, 10);

  const fileFilter = h("input", { class: "ag-filter", placeholder: "Filter files…", oninput: () => renderFiles() });
  const fileList = h("div", { class: "ag-files" });
  // The file list folds away to a thin strip, for more room on the canvas. Remembered per browser.
  const SIDE_KEY = "analysis-graph:files-collapsed";
  const sideToggle = h("button", { class: "ag-side-title", title: "Hide or show the file list", "aria-expanded": "true",
    onclick: () => setSidebar(!sidebar.classList.contains("ag-collapsed")) },
    h("span", { class: "ag-chevron" }, "▾"), h("span", { class: "ag-side-label" }, "Python files"));
  function setSidebar(collapsed, remember = true) {
    sidebar.classList.toggle("ag-collapsed", collapsed);
    sideToggle.setAttribute("aria-expanded", String(!collapsed));
    sideToggle.title = collapsed ? "Show the Python files" : "Hide the file list";
    if (remember) try { localStorage.setItem(SIDE_KEY, collapsed ? "1" : "0"); } catch {}
    scheduleLayout();
  }
  const sidebar = h("div", { class: "ag-sidebar" },
    sideToggle,
    fileFilter,
    fileList,
    h("div", { class: "ag-hint" }, inVSCode()
      ? "Drag a file onto the grid. To drop .py files from VS Code's Explorer or your computer, hold Shift as you drop. Drag from an output ● to an input ● to connect. Click a card to select it (Shift-click for more): it glows green, what feeds it glows purple, what uses it orange, the rest fades to grey. Double-click a card to edit its code. S skips selected cards in runs. Ctrl/⌘+Z undoes."
      : "Drag a file onto the grid, or drop .py files from your computer. Drag from an output ● to an input ● to connect. Click a card to select it (Shift-click for more): it glows green, what feeds it glows purple, what uses it orange, the rest fades to grey. Double-click a card to edit its code. S skips selected cards in runs. Ctrl/⌘+Z undoes."));

  // Edges live in a full-size SVG behind the nodes, drawn in world coordinates through a
  // transformed <g>. (A tiny overflow:visible SVG inside the transformed world gets clipped
  // by some notebook stylesheets.)
  const edgeSvg = s("svg", { class: "ag-edges" });
  const edgeLayer = s("g");
  edgeSvg.append(edgeLayer);
  const world = h("div", { class: "ag-world" });
  const empty = h("div", { class: "ag-empty" }, h("div", { class: "ag-empty-title" }, "Drop Python files here"), h("div", {}, "Each file needs a run(...) function. Its parameters become inputs, and what it returns becomes outputs."));
  const viewport = h("div", { class: "ag-viewport", tabindex: "0" }, edgeSvg, world, empty);
  // Code panel: slides over the right side of the canvas to read, and edit, a node's .py file.
  let viewing = null; // { id } for a node, or { file } for a workspace file
  const codeTitle = h("div", { class: "ag-code-title" });
  const codeFile = h("div", { class: "ag-code-file" });
  // The path line can be selected like any text; this button copies the whole path in one click.
  const copyPathBtn = h("button", { class: "ag-mini ag-copy-path", "data-tip": "Copy path", title: "Copy the full path",
    onclick: () => copyText(codeFile.title, "Path copied") }, "⧉");
  const codeFileRow = h("div", { class: "ag-code-file-row" }, codeFile, copyPathBtn);
  const syncCopyPath = () => { copyPathBtn.style.display = codeFile.title ? "" : "none"; };
  new MutationObserver(syncCopyPath).observe(codeFile, { attributes: true, attributeFilter: ["title"] });
  syncCopyPath();
  const codeBody = h("div", { class: "ag-code-body", tabindex: "0" });
  const codeTabs = h("div", { class: "ag-code-tabs" }); // the card's .py and the files it links to
  const copyBtn = h("button", { class: "ag-btn", title: "Copy the code", onclick: () => copyCode() }, "Copy");
  const editBtn = h("button", { class: "ag-btn", title: "Edit this file", onclick: () => startEdit() }, "✎ Edit");
  const saveCodeBtn = h("button", { class: "ag-btn ag-primary", style: "display:none", title: "Save the file (Ctrl/⌘+S). Cards that use it will need to run again.", onclick: () => saveEdit() }, "Save");
  const cancelBtn = h("button", { class: "ag-btn", style: "display:none", title: globalThis.__agCM ? "Discard your changes and go back to the file on disk (Ctrl/⌘+Z undoes this)" : "Discard your changes", onclick: () => cancelEdit() }, globalThis.__agCM ? "Revert" : "Cancel");
  const reloadCodeBtn = h("button", { class: "ag-btn", "data-tip": "Reload", title: "Re-read this file from disk", onclick: () => viewing && requestSource(viewing) }, "↻");
  const codePanel = h("div", { class: "ag-code", "aria-hidden": "true" },
    h("div", { class: "ag-code-head" },
      h("div", { class: "ag-code-names" }, codeTitle, codeFileRow, codeTabs),
      editBtn, saveCodeBtn, cancelBtn, copyBtn, reloadCodeBtn,
      h("button", { class: "ag-btn ag-icon", "data-tip": "Close", title: "Close the panel (Esc)", onclick: () => closeCode() }, "×")),
    codeBody);
  // Drag the panel's left edge to make it wider or narrower; the width is remembered.
  const PANEL_KEY = "analysis-graph:code-width";
  const codeGrip = h("div", { class: "ag-code-grip", title: "Drag to resize the panel. Double-click to reset." });
  codePanel.append(codeGrip);
  const setPanelWidth = (w) => { codePanel.style.width = w ? `${w}px` : ""; };
  try { setPanelWidth(Number(localStorage.getItem(PANEL_KEY)) || 0); } catch {}
  codeGrip.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault(); e.stopPropagation();
    codeGrip.setPointerCapture(e.pointerId);
    codePanel.classList.add("ag-resizing-panel");
    const right = codePanel.getBoundingClientRect().right;
    const max = () => Math.max(320, body.clientWidth - 120);
    const move = (ev) => setPanelWidth(Math.round(Math.min(max(), Math.max(280, right - ev.clientX))));
    const up = () => {
      codeGrip.removeEventListener("pointermove", move);
      codeGrip.removeEventListener("pointerup", up);
      codePanel.classList.remove("ag-resizing-panel");
      try { localStorage.setItem(PANEL_KEY, String(codePanel.offsetWidth)); } catch {}
    };
    codeGrip.addEventListener("pointermove", move);
    codeGrip.addEventListener("pointerup", up);
  });
  codeGrip.addEventListener("dblclick", () => { setPanelWidth(0); try { localStorage.removeItem(PANEL_KEY); } catch {} });
  const body = h("div", { class: "ag-body" }, sidebar, viewport, codePanel, notice);
  try { if (localStorage.getItem(SIDE_KEY) === "1") setSidebar(true, false); } catch {}
  const root = h("div", { class: "ag-root" }, toolbar, body);
  el.append(root);
  const stopAdapting = adaptToolbar(toolbar, root);
  const stopTips = addTooltips(root);

  // ------------------------------------------------------------ view
  function applyView() {
    world.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.z})`;
    edgeLayer.setAttribute("transform", `translate(${view.x} ${view.y}) scale(${view.z})`);
    const minor = GRID * view.z;
    const major = minor * MAJOR;
    viewport.style.setProperty("--ag-minor", `${minor}px`);
    viewport.style.setProperty("--ag-major", `${major}px`);
    viewport.style.backgroundPosition = `${view.x}px ${view.y}px`;
  }

  function toWorld(clientX, clientY) {
    const r = viewport.getBoundingClientRect();
    return { x: (clientX - r.left - view.x) / view.z, y: (clientY - r.top - view.y) / view.z };
  }

  function zoomAt(factor, clientX, clientY) {
    const r = viewport.getBoundingClientRect();
    const cx = clientX ?? r.left + r.width / 2;
    const cy = clientY ?? r.top + r.height / 2;
    const before = toWorld(cx, cy);
    view.z = Math.min(3, Math.max(0.15, view.z * factor));
    view.x = cx - r.left - before.x * view.z;
    view.y = cy - r.top - before.y * view.z;
    applyView();
  }

  function fit() {
    const nodes = model.get("nodes");
    if (!nodes.length) return;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const n of nodes.map(placed)) {
      const ne = nodeEls.get(n.id)?.el;
      const w = ne ? ne.offsetWidth : 240, hh = ne ? ne.offsetHeight : 120;
      minX = Math.min(minX, n.x); minY = Math.min(minY, n.y);
      maxX = Math.max(maxX, n.x + w); maxY = Math.max(maxY, n.y + hh);
    }
    const r = viewport.getBoundingClientRect();
    const pad = 40;
    view.z = Math.min(1.25, Math.max(0.15, Math.min((r.width - 2 * pad) / (maxX - minX), (r.height - 2 * pad) / (maxY - minY))));
    view.x = (r.width - (maxX - minX) * view.z) / 2 - minX * view.z;
    view.y = (r.height - (maxY - minY) * view.z) / 2 - minY * view.z;
    applyView();
    drawEdges();
  }

  // ------------------------------------------------------------ files
  function renderFiles() {
    const q = fileFilter.value.toLowerCase();
    const used = new Set(model.get("nodes").map((n) => n.file));
    fileList.replaceChildren(
      ...model.get("files").filter((f) => f.toLowerCase().includes(q)).map((f) => {
        const item = h("div", { class: "ag-file" + (used.has(f) ? " ag-used" : ""), draggable: "true", title: `Click to read ${f}. Drag onto the grid (or double-click) to add it.` },
          h("span", { class: "ag-file-icon" }, "🐍"), h("span", { class: "ag-file-name" }, f));
        item.addEventListener("dragstart", (e) => {
          e.dataTransfer.setData("application/x-ag-file", f);
          e.dataTransfer.setData("text/plain", f);
          e.dataTransfer.effectAllowed = "copy";
        });
        item.addEventListener("click", () => openCode({ file: f }));
        item.addEventListener("contextmenu", (e) => showMenu(e, { file: f }));
        item.addEventListener("dblclick", () => {
          const r = viewport.getBoundingClientRect();
          const p = toWorld(r.left + r.width / 3, r.top + r.height / 3);
          model.send({ type: "add_file", file: f, x: snap(p.x), y: snap(p.y) });
        });
        return item;
      })
    );
    if (!fileList.childElementCount) fileList.append(h("div", { class: "ag-hint" }, "No .py files found in the workspace yet."));
  }

  // ------------------------------------------------------------ nodes
  function connectedInputs() {
    const set = new Set();
    for (const e of model.get("edges")) set.add(`${e.target}.${e.target_port}`);
    return set;
  }

  function previewEl(p, nodeId, port) {
    if (!p) return null;
    if (p.kind === "png") return imagePreview(p, nodeId, port);
    if (p.kind === "html") { const d = h("div", { class: "ag-preview-html" }); d.innerHTML = p.data; return d; }
    return h("pre", { class: "ag-preview-text" }, p.data);
  }

  // A plot opens in the side panel, like a .py file does.
  function imagePreview(p, nodeId, port) {
    return h("img", { class: "ag-preview-img ag-clickable", src: `data:image/png;base64,${p.data}`, title: "Click to view. Right-click to copy it.",
      onclick: (e) => { e.stopPropagation(); openCode({ id: nodeId, port }); } });
  }

  function buildNode(n, st, connected) {
    const state = st?.state || "idle";
    const skipped = n.skip || st?.skipped;
    const card = h("div", { class: `ag-node ag-${state}` + (st?.queued && state !== "running" ? " ag-queued" : "") + (skipped ? " ag-skipped" : ""), "data-id": n.id });
    const head = h("div", { class: "ag-node-head", title: `${n.doc || n.file}\nClick to select, double-click to read the code, double-click the name to rename.` },
      h("span", { class: "ag-dot", title: skipped ? "skipped" : state }),
      h("span", { class: "ag-title", title: n.label }, n.label),
      h("div", { class: "ag-node-actions" },
      h("button", { class: "ag-mini ag-code-btn", "data-tip": "Code", title: n.linked?.length ? `Read ${n.linked[0].file.split("/").pop()} (and the .py in the next tab)` : "Read this file's code", onclick: (e) => { e.stopPropagation(); openMain(n); } }, "</>"),
      h("button", { class: "ag-mini ag-skip-btn" + (n.skip ? " ag-on" : ""), "data-tip": n.skip ? "Skipped" : "Skip", title: n.skip ? "Skipped: runs leave this card out and use its last result. Click (or S) to include it again." : "Skip this card in runs and reuse its last result (S)", onclick: (e) => { e.stopPropagation(); toggleSkip(selected.has(n.id) ? [...selected] : [n.id], !n.skip); } }, "⏭"),
      st?.state === "running"
        ? h("button", { class: "ag-mini ag-stop-btn", "data-tip": "Stop", title: "Stop this card. The rest of the run goes on; the cards below it wait.", onclick: (e) => { e.stopPropagation(); model.send({ type: "stop", id: n.id }); } }, "■")
        : h("button", { class: "ag-mini", "data-tip": n.skip ? "Run anyway" : "Run", title: (n.skip ? "Run this card anyway (it stays marked as skipped), plus what it depends on" : "Run this card and everything it depends on") + ".\n⌥/Alt-click: run only this card, with the last results of the cards above it.", onclick: (e) => { e.stopPropagation(); runCard(n.id, e.altKey); } }, "▶"),
      h("button", { class: "ag-mini", "data-tip": "Remove", title: "Remove from graph (the file is kept)", onclick: (e) => { e.stopPropagation(); model.send({ type: "remove", id: n.id }); } }, "×")));
    card.addEventListener("dblclick", (e) => {
      if (e.target.closest("button, input, textarea, details, .ag-handle, .ag-resize, .ag-chip, .ag-title")) return;
      e.stopPropagation();
      openMain(n);
    });
    head.querySelector(".ag-title").addEventListener("dblclick", (e) => {
      e.stopPropagation();
      const title = head.querySelector(".ag-title");
      const input = h("input", { class: "ag-rename", value: n.label });
      title.replaceWith(input);
      input.focus(); input.select();
      const done = (commit) => { if (commit && input.value !== n.label) model.send({ type: "rename", id: n.id, label: input.value.trim() }); else input.replaceWith(title); };
      input.addEventListener("keydown", (ev) => { ev.stopPropagation(); if (ev.key === "Enter") done(true); if (ev.key === "Escape") done(false); });
      input.addEventListener("blur", () => done(true));
    });
    card.append(head, h("div", { class: "ag-node-file" }, n.file,
      state === "running" ? h("span", { class: "ag-elapsed", "data-id": n.id }, ` · running ${elapsed(n.id)}`) : st?.queued ? h("span", { class: "ag-elapsed" }, " · waiting") : null));
    if (skipped && state !== "running") card.append(h("div", { class: "ag-skip-note" + (st?.has_result ? "" : " ag-warn"),
      title: st?.has_result ? "Runs leave this step out. The steps below it use its last result." : "Runs leave this step out, and it has no result yet, so the steps below it can't run." },
      st?.has_result ? "Skipped · using last result" : "Skipped · no result yet"));
    if (n.doc) card.append(h("div", { class: "ag-node-doc" }, n.doc));
    // The scripts this step runs, e.g. the .sql a generic runner .py executes. Click to open.
    if (n.linked?.length) {
      card.append(h("div", { class: "ag-linked" }, n.linked.map((l) => h("button", {
        class: "ag-linked-file" + (viewing?.file === l.file && viewing?.owner === n.id ? " ag-on" : ""),
        title: `${l.file}${l.input ? ` (from the ${l.input} input)` : " (named in the code)"}. Click to read and edit it.`,
        onclick: (e) => { e.stopPropagation(); openCode({ file: l.file, owner: n.id }); },
        onpointerdown: (e) => e.stopPropagation(),
        ondblclick: (e) => e.stopPropagation(),
      }, h("span", { class: "ag-linked-icon" }, fileIcon(l.file)), h("span", { class: "ag-linked-name" }, l.file.split("/").pop())))));
    }

    const ins = h("div", { class: "ag-inputs" });
    for (const p of n.inputs) {
      const isConn = connected.has(`${n.id}.${p.name}`);
      const row = h("div", { class: "ag-port ag-in", "data-node": n.id, "data-port": p.name },
        h("span", { class: "ag-handle" + (isConn ? " ag-on" : ""), "data-node": n.id, "data-port": p.name, "data-dir": "in", title: isConn ? "Drag to disconnect" : "Connect an output here" }),
        h("span", { class: "ag-port-name" }, p.name));
      if (!isConn) row.append(paramChip(n, p));
      ins.append(row);
    }
    const outs = h("div", { class: "ag-outputs" });
    for (const o of n.outputs) {
      outs.append(h("div", { class: "ag-port ag-out" },
        h("span", { class: "ag-port-name" }, o),
        h("span", { class: "ag-handle", "data-node": n.id, "data-port": o, "data-dir": "out", title: "Drag to an input" })));
    }
    card.append(h("div", { class: "ag-ports" }, ins, outs));

    if (n.spec_error) card.append(h("pre", { class: "ag-error-text" }, n.spec_error));
    else if (st?.error) card.append(errorBox(n.id, st));

    const previews = st?.previews || {};
    const keys = Object.keys(previews);
    if (keys.length || st?.stdout) {
      // leaf nodes (final results) show their outputs by default; others start collapsed
      const isLeaf = !model.get("edges").some((e) => e.source === n.id);
      const open = outputsOpen.has(n.id) ? outputsOpen.get(n.id) : isLeaf;
      const det = h("details", { class: "ag-results", open },
        h("summary", {}, keys.length ? `Outputs${st.duration != null ? ` · ${fmtDur(st.duration)}` : ""}` : "Printed output"));
      for (const k of keys) {
        const p = previews[k];
        det.append(outputBlock(n, st, k, p, st.files?.[k]));
        // a list or dict of plots and tables: each one on its own, with its own title
        if (p.kind === "group") det.append(h("div", { class: "ag-group-items" }, ...p.items.map((it) => outputBlock(n, st, `${k}[${it.key}]`, it.preview, null))));
      }
      if (st?.stdout) det.append(h("div", { class: "ag-preview" }, h("div", { class: "ag-preview-label" }, "printed"), h("pre", { class: "ag-preview-text ag-stdout" }, st.stdout)));
      det.addEventListener("toggle", () => { outputsOpen.set(n.id, det.open); renderOutputsButton(); });
      det.addEventListener("pointerdown", (e) => e.stopPropagation());
      card.append(det);
    }

    for (const corner of ["bl", "br"]) {
      card.append(h("div", { class: `ag-resize ag-resize-${corner}`, "data-corner": corner, title: "Drag to resize. Double-click to fit the content again.",
        ondblclick: (e) => { e.stopPropagation(); commitMoves([{ id: n.id, x: n.x, y: n.y, w: null, h: null }]); } }));
    }
    card.addEventListener("pointerdown", (e) => startNodeDrag(e, n.id));
    card.addEventListener("contextmenu", (e) => showMenu(e, { id: n.id }));
    if (viewing && (viewing.id || viewing.owner) === n.id) card.classList.add("ag-viewing");
    return card;
  }

  // One output (or one plot or table inside an output that holds several: ref "charts[0]")
  // on a card: its title and subtitle, its name and type, and the plot, table or text.
  function outputBlock(n, st, k, p, saved) {
    const isImg = p.kind === "png";
    const isTable = !!p.table;
    const isGroup = p.kind === "group";
    const titled = st.titles?.[k];
    const count = isGroup ? ` · ${p.items.length} ${p.items.every((it) => it.preview.kind === "png") ? "plots" : "items"}, each below` : "";
    return h("div", { class: "ag-preview" + (titled ? " ag-titled" : "") + (isGroup ? " ag-group" : ""), "data-port": k, title: saved ? `Saved to ${saved.file}. Right-click to copy or find it.` : isImg ? "Right-click to copy the image." : null,
      oncontextmenu: (e) => { e.stopPropagation(); showMenu(e, { id: n.id, port: k, image: isImg, table: isTable, onCard: true }); } },
      titled ? outputHead(n.id, k, titled) : null,
      h("div", { class: "ag-preview-label", title: "Double-click to give this output a title and subtitle",
        ondblclick: (e) => { e.stopPropagation(); editTitle(n.id, k); } }, `${k} `, h("span", { class: "ag-type" }, p.type ? p.type + count : count.replace(/^ · /, "")),
        titled ? null : h("button", { class: "ag-link-btn ag-title-btn", title: "Give this output a title and subtitle, to tell it apart at a glance", onclick: (e) => { e.stopPropagation(); editTitle(n.id, k); } }, "✎ Title"),
        isTable ? h("span", { class: "ag-table-actions" },
          h("button", { class: "ag-link-btn", title: "See every row in the side panel", onclick: (e) => { e.stopPropagation(); openCode({ id: n.id, port: k, table: true }); } }, "⤢ Open"),
          h("button", { class: "ag-link-btn", title: "Copy every row, to paste into Google Sheets or Excel", onclick: (e) => { e.stopPropagation(); copyTable({ id: n.id, port: k }); } }, "⧉ Copy")) : null),
      isGroup ? null : previewEl(p, n.id, k));
  }

  // An output's title and subtitle, big above it, so a card with several plots or tables
  // reads at a glance. They come from ag.titled(value, "Title", "Subtitle") in the step's
  // code, or are typed here (double-click the heading); a typed one wins and is saved in the
  // graph file.
  function outputHead(id, port, t) {
    const from = t.source === "code" ? "Set in the step's code with ag.titled(...)" : "Typed on the canvas";
    return h("div", { class: "ag-output-head", title: `${from}. Double-click to edit.`,
      ondblclick: (e) => { e.stopPropagation(); editTitle(id, port); } },
      t.title ? h("div", { class: "ag-output-title" }, t.title) : null,
      t.subtitle ? h("div", { class: "ag-output-subtitle" }, t.subtitle) : null);
  }

  // Edit an output's title and subtitle in place, on its card. Enter saves, Esc cancels;
  // clearing both goes back to the title in the code (or none).
  function editTitle(id, port) {
    const box = nodeEls.get(id)?.el.querySelector(`.ag-preview[data-port="${CSS.escape(port)}"]`);
    if (!box || box.querySelector(".ag-title-form")) return;
    const cur = status[id]?.titles?.[port] || {};
    const title = h("input", { class: "ag-title-input", type: "text", placeholder: "Title", spellcheck: "false" });
    const sub = h("input", { class: "ag-subtitle-input", type: "text", placeholder: "Subtitle (optional)", spellcheck: "false" });
    title.value = cur.title || ""; sub.value = cur.subtitle || "";
    const hint = cur.source === "code" ? "Enter saves · Esc cancels · clear both to use the code's title" : "Enter saves · Esc cancels · clear both to remove";
    const form = h("div", { class: "ag-title-form" }, title, sub, h("div", { class: "ag-hint" }, hint));
    const head = box.querySelector(".ag-output-head");
    if (head) head.style.display = "none";
    box.prepend(form);
    let finished = false;
    const done = (commit) => {
      if (finished) return; finished = true;
      const t = title.value.trim(), s = sub.value.trim();
      form.remove();
      if (head) head.style.display = "";
      if (commit && (t !== (cur.title || "") || s !== (cur.subtitle || ""))) model.send({ type: "title", id, port, title: t, subtitle: s });
    };
    for (const input of [title, sub]) {
      input.addEventListener("pointerdown", (e) => e.stopPropagation());
      input.addEventListener("dblclick", (e) => e.stopPropagation());
      input.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "Enter") { e.preventDefault(); done(true); }
        if (e.key === "Escape") { e.preventDefault(); done(false); }
      });
    }
    // clicking away saves, but moving between the two boxes doesn't
    form.addEventListener("focusout", (e) => { if (!form.contains(e.relatedTarget)) done(true); });
    title.focus();
    title.select();
  }

  // The title block over a plot or table opened in the side panel.
  function panelHead(t) {
    return t ? h("div", { class: "ag-panel-head" },
      t.title ? h("div", { class: "ag-output-title" }, t.title) : null,
      t.subtitle ? h("div", { class: "ag-output-subtitle" }, t.subtitle) : null) : null;
  }

  const fileIcon = (f) => (/\.(sql|hql|prql)$/i.test(f) ? "🗄" : /\.(ya?ml|json|toml|ini|cfg)$/i.test(f) ? "⚙" : "📄");
  // A card's main script: the first file it links to (its SQL), else its own .py.
  function openMain(n) {
    const first = n.linked?.[0];
    openCode(first ? { file: first.file, owner: n.id } : { id: n.id });
  }

  function toggleSkip(ids, skip) {
    if (ids.length) model.send({ type: "skip", ids, skip });
  }

  function select(id, additive) {
    if (!additive) selected.clear();
    if (id == null) {} else if (additive && selected.has(id)) selected.delete(id); else selected.add(id);
    markSelection();
  }

  // The selected cards' lineage: what feeds them glows purple, what depends on them orange.
  function lineage(ids, dir) {
    const next = new Map();
    for (const e of model.get("edges")) {
      const [from, to] = dir === "up" ? [e.target, e.source] : [e.source, e.target];
      if (!next.has(from)) next.set(from, []);
      next.get(from).push(to);
    }
    const seen = new Set(), stack = [...ids];
    while (stack.length) for (const m of next.get(stack.pop()) || []) if (!seen.has(m)) { seen.add(m); stack.push(m); }
    return seen;
  }
  function markSelection() {
    const up = selected.size ? lineage(selected, "up") : new Set();
    const down = selected.size ? lineage(selected, "down") : new Set();
    for (const [nid, entry] of nodeEls) {
      const sel = selected.has(nid);
      entry.el.classList.toggle("ag-selected", sel);
      entry.el.classList.toggle("ag-upstream", !sel && up.has(nid));
      entry.el.classList.toggle("ag-downstream", !sel && !up.has(nid) && down.has(nid));
      // cards the selection neither depends on nor affects fade back
      entry.el.classList.toggle("ag-unrelated", selected.size > 0 && !sel && !up.has(nid) && !down.has(nid));
    }
    for (const e of model.get("edges")) {
      const els = edgeEls.get(e.id);
      if (!els) continue;
      const inUp = (selected.has(e.target) || up.has(e.target)) && up.has(e.source);
      const inDown = (selected.has(e.source) || down.has(e.source)) && down.has(e.target);
      els[0].classList.toggle("ag-edge-up", inUp);
      els[0].classList.toggle("ag-edge-down", !inUp && inDown);
      els[0].classList.toggle("ag-edge-unrelated", selected.size > 0 && !inUp && !inDown);
    }
  }

  function renderSkipButton() {
    const count = model.get("nodes").filter((n) => n.skip).length;
    unskipBtn.textContent = `⏭ ${count} skipped · include all`;
    unskipBtn.style.display = count ? "" : "none";
  }

  function paramChip(n, p) {
    const has = Object.prototype.hasOwnProperty.call(n.params, p.name);
    const text = has ? n.params[p.name] : p.has_default ? p.default : "needs input";
    const chip = h("span", { class: "ag-chip" + (has ? " ag-set" : p.has_default ? " ag-default" : " ag-required"),
      title: `${text}\n\nClick to edit (a Python literal). Leave empty to reset.` }, text);
    chip.addEventListener("pointerdown", (e) => e.stopPropagation());
    chip.addEventListener("click", (e) => {
      e.stopPropagation();
      // A text box that shows the whole value, wraps, grows as you type, and can be resized
      // from its corner. Enter saves, Shift+Enter adds a line, Esc cancels.
      // starts with the default when there is no value, so it can be tweaked rather than retyped
      const before = has ? n.params[p.name] : p.has_default ? p.default : "";
      const width = chip.offsetWidth + 24;
      const input = h("textarea", { class: "ag-chip-input", rows: "1", spellcheck: "false", placeholder: p.has_default ? p.default : "value" });
      input.value = before;
      input.style.width = `${Math.max(240, width)}px`;
      chip.replaceWith(input);
      const grow = () => { if (!input.dataset.resized) { input.style.height = "auto"; input.style.height = `${input.scrollHeight + 2}px`; } };
      grow();
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
      let finished = false;
      const done = (commit) => {
        if (finished) return; finished = true;
        if (commit && input.value !== before) model.send({ type: "set_param", id: n.id, name: p.name, value: input.value });
        else input.replaceWith(chip);
      };
      input.addEventListener("input", grow);
      input.addEventListener("pointerdown", (ev) => { ev.stopPropagation(); input.dataset.resized = "1"; });
      input.addEventListener("dblclick", (ev) => ev.stopPropagation());
      input.addEventListener("keydown", (ev) => {
        ev.stopPropagation();
        if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); done(true); }
        if (ev.key === "Escape") done(false);
      });
      input.addEventListener("blur", () => done(true));
    });
    return chip;
  }

  // A failed card's error: the lines from its own file, and the whole traceback on request.
  const fullTrace = new Set(); // ids of cards showing the whole traceback
  function errorBox(id, st) {
    const box = h("div", { class: "ag-error-box" });
    const pre = h("pre", { class: "ag-error-text" });
    const show = () => {
      const full = fullTrace.has(id) && st.trace;
      pre.textContent = full ? st.trace : st.error;
      pre.classList.toggle("ag-error-full", !!full);
      if (toggle) toggle.textContent = full ? "Show less" : "Show full traceback";
    };
    const toggle = st.trace ? h("button", { class: "ag-link-btn ag-trace-btn", title: "Include the lines inside the libraries the step called",
      onclick: (e) => { e.stopPropagation(); fullTrace.has(id) ? fullTrace.delete(id) : fullTrace.add(id); show(); } }) : null;
    box.addEventListener("pointerdown", (e) => e.stopPropagation());
    box.addEventListener("dblclick", (e) => e.stopPropagation());
    show();
    box.append(pre);
    if (toggle) box.append(h("div", { class: "ag-error-actions" }, toggle,
      h("button", { class: "ag-link-btn", title: "Copy the error text", onclick: (e) => { e.stopPropagation(); copyText(pre.textContent, "Error copied"); } }, "⧉ Copy")));
    return box;
  }

  function runCard(id, only) { model.send(only ? { type: "run", id, only: true } : { type: "run", id }); }

  // Live timers on running steps, measured in the browser so the kernel's clock doesn't matter.
  const runningSince = new Map(); // node id -> performance.now() when it was first seen running
  function elapsed(id) { return fmtDur(((performance.now() - (runningSince.get(id) ?? performance.now())) / 1000)); }
  function trackRunning(status) {
    for (const id of runningSince.keys()) if (status[id]?.state !== "running") runningSince.delete(id);
    for (const [id, st] of Object.entries(status)) if (st.state === "running" && !runningSince.has(id)) runningSince.set(id, performance.now());
  }
  const tick = setInterval(() => {
    if (!runningSince.size) return;
    for (const span of world.querySelectorAll(".ag-elapsed[data-id]")) span.textContent = ` · running ${elapsed(span.dataset.id)}`;
  }, 200);

  function renderClearButton() {
    if (clearAsk.style.display !== "none") return;
    const any = Object.values(status).some((st) => st && (st.has_result || st.error || st.state === "done" || st.state === "error"));
    const busy = Object.values(status).some((st) => st?.state === "running" || st?.queued);
    clearBtn.style.display = any ? "" : "none";
    clearBtn.disabled = busy;
  }

  function renderStopButton() {
    const busy = Object.values(status).some((st) => st?.state === "running" || st?.queued);
    stopBtn.style.display = busy ? "" : "none";
    runAllBtn.disabled = busy;
  }

  function renderWorkers() {
    const value = model.get("max_workers") || 0;
    const auto = model.get("auto_workers") || 1;
    const choices = [...new Set([1, 2, 4, 8, 16, value].filter((v) => v > 0))].sort((a, b) => a - b);
    workersSel.replaceChildren(
      h("option", { value: "0" }, `auto (${auto})`),
      ...choices.map((v) => h("option", { value: String(v) }, v === 1 ? "off (1 at a time)" : `${v} at once`)));
    workersSel.value = String(value);
  }

  function fmtDur(sec) { return sec < 1 ? `${Math.round(sec * 1000)} ms` : `${sec.toFixed(1)} s`; }

  function renderNodes() {
    const nodes = model.get("nodes");
    trackRunning(status);
    const connected = connectedInputs();
    const seen = new Set();
    for (const n of nodes) {
      seen.add(n.id);
      const { x, y, w, h: ht, ...rest } = n;
      const portsConn = n.inputs.map((p) => connected.has(`${n.id}.${p.name}`));
      const isLeaf = !model.get("edges").some((e) => e.source === n.id);
      let entry = nodeEls.get(n.id);
      const st = status[n.id];
      const stSig = entry && entry.st === st ? entry.stSig : JSON.stringify(st ?? null);
      const sig = JSON.stringify([rest, portsConn, isLeaf]) + stSig;
      if (!entry || entry.sig !== sig) {
        const card = buildNode(n, status[n.id], connected);
        if (entry) { ro.unobserve(entry.el); entry.el.replaceWith(card); } else world.append(card);
        ro.observe(card);
        entry = { el: card, sig };
        nodeEls.set(n.id, entry);
      }
      entry.st = st; entry.stSig = stSig;
      if (!(drag && (drag.kind === "node" || drag.kind === "resize") && drag.id === n.id)) {
        const p = placed(n);
        entry.el.style.left = `${p.x}px`;
        entry.el.style.top = `${p.y}px`;
        entry.el.style.width = p.w ? `${p.w}px` : "";
        entry.el.style.height = p.h ? `${p.h}px` : "";
        entry.el.classList.toggle("ag-sized", !!p.h);
      }
    }
    for (const [id, entry] of nodeEls) if (!seen.has(id)) { ro.unobserve(entry.el); entry.el.remove(); nodeEls.delete(id); selected.delete(id); }
    markSelection();
    renderStopButton();
    renderClearButton();
    renderSizesButton();
    renderSkipButton();
    renderOutputsButton();
    empty.style.display = nodes.length ? "none" : "flex";
    if (firstLayout && nodes.length) { firstLayout = false; pendingFit = true; }
    scheduleLayout();
  }

  // ------------------------------------------------------------ no overlaps
  // Positions and sizes sent to Python but not yet echoed back, so a status update in between
  // doesn't flick a card back to where it was.
  const pendingPos = new Map(); // id -> { x, y, w?, h?, t }
  function placed(n) {
    const p = pendingPos.get(n.id);
    if (p && (performance.now() - p.t > 4000 || (p.x === n.x && p.y === n.y && (!("w" in p) || (p.w || null) === (n.w || null)) && (!("h" in p) || (p.h || null) === (n.h || null))))) {
      pendingPos.delete(n.id);
      return n;
    }
    return p ? { ...n, ...p } : n;
  }

  // auto: a move the canvas made itself (making room for a grown card), which undo skips over
  function commitMoves(moves, auto = false, label = null) {
    if (!moves.length) return;
    const t = performance.now();
    for (const m of moves) pendingPos.set(m.id, { ...(pendingPos.get(m.id) || {}), ...m, t });
    model.send({ type: "move", moves, ...(auto ? { auto: true } : {}), ...(label ? { label } : {}) });
    renderNodes();
  }

  // Cards grow when outputs appear or open, and cards can be dropped or resized onto others.
  // Whenever a card's size changes, the cards it now covers are pushed out of its way.
  const cardSizes = new Map(); // id -> "w×h" last measured
  const grown = new Set(), arrived = new Set();
  let overlapsQueued = false, sizesSeen = false;
  function noteCardSize(card) {
    if (!card.offsetWidth) return; // hidden notebook output: nothing to measure yet
    const id = card.dataset.id, size = `${card.offsetWidth}x${card.offsetHeight}`;
    if (cardSizes.get(id) === size) return;
    // a card added after the first layout looks for a free spot itself; others push neighbours away
    (cardSizes.has(id) || !sizesSeen ? grown : arrived).add(id);
    cardSizes.set(id, size);
    queueOverlaps();
  }
  function queueOverlaps() {
    if (overlapsQueued) return;
    overlapsQueued = true;
    requestAnimationFrame(() => {
      overlapsQueued = false;
      if (drag && (drag.kind === "node" || drag.kind === "resize")) return; // onUp queues again
      if (!grown.size && !arrived.size) return;
      if (!viewport.isConnected || viewport.clientWidth === 0) return;
      sizesSeen = true;
      const first = new Set(grown), last = new Set(arrived);
      grown.clear(); arrived.clear();
      commitMoves(resolveOverlaps(first, last), true);
    });
  }

  // Lay cards down one at a time: those in `first` (they just grew), then the rest from top to
  // bottom, then those in `last` (just dropped or added). A card that covers one already laid
  // down moves the shortest way out from under it, onto the grid with a gap.
  function resolveOverlaps(first, last) {
    const GAP = GRID;
    const rects = [];
    for (const n of model.get("nodes")) {
      const el = nodeEls.get(n.id)?.el;
      if (!el || !el.offsetWidth) continue;
      const p = placed(n);
      rects.push({ id: n.id, x: p.x, y: p.y, x0: p.x, y0: p.y, w: el.offsetWidth, h: el.offsetHeight });
    }
    const rank = (r) => (first.has(r.id) ? 0 : last.has(r.id) ? 2 : 1);
    rects.sort((a, b) => rank(a) - rank(b) || a.y - b.y || a.x - b.x);
    const down = [];
    const hits = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
    for (const r of rects) {
      for (let tries = 0; tries < 200; tries++) {
        const o = down.find((d) => hits(r, d));
        if (!o) break;
        const moves = [
          ["x", o.x + o.w + GAP - r.x], ["y", o.y + o.h + GAP - r.y],
          ["x", o.x - GAP - r.w - r.x], ["y", o.y - GAP - r.h - r.y],
        ];
        // after a few tries only push down, so a card squeezed between two others can't bounce forever
        const [axis, dist] = tries < 6 ? moves.reduce((a, b) => (Math.abs(b[1]) < Math.abs(a[1]) ? b : a)) : moves[1];
        const v = r[axis] + dist;
        r[axis] = dist > 0 ? Math.ceil(v / GRID) * GRID : Math.floor(v / GRID) * GRID;
      }
      down.push(r);
    }
    return rects.filter((r) => r.x !== r.x0 || r.y !== r.y0).map((r) => ({ id: r.id, x: r.x, y: r.y }));
  }

  // ------------------------------------------------------------ flow order
  const COL_GAP = 80; // space between a card and the cards it feeds
  const cardSize = (id) => { const el = nodeEls.get(id)?.el; return el ? { w: el.offsetWidth, h: el.offsetHeight } : { w: 504, h: 160 }; };

  // When a card is dragged past cards that use its outputs, move those (and what they feed)
  // to the right of it, so data still flows left to right. Sets their pending positions.
  function pushDependents(id) {
    const nodes = new Map(model.get("nodes").map((n) => [n.id, placed(n)]));
    const pos = new Map([...nodes].map(([k, n]) => [k, { x: n.x, y: n.y }]));
    const parents = new Map();
    for (const e of model.get("edges")) { if (!parents.has(e.target)) parents.set(e.target, new Set()); parents.get(e.target).add(e.source); }
    const moved = new Set();
    const queue = [...lineage([id], "down")];
    // settle in dependency order: repeat until nothing moves (graphs are small)
    for (let pass = 0; pass < queue.length + 1; pass++) {
      let changed = false;
      for (const t of queue) {
        let minX = -Infinity;
        for (const src of parents.get(t) || []) {
          const sp = pos.get(src);
          if (sp) minX = Math.max(minX, sp.x + cardSize(src).w + COL_GAP);
        }
        const tp = pos.get(t);
        if (tp && tp.x < minX) { tp.x = Math.ceil(minX / GRID) * GRID; moved.add(t); changed = true; }
      }
      if (!changed) break;
    }
    const t = performance.now();
    const out = [];
    for (const m of moved) {
      const p = pos.get(m);
      pendingPos.set(m, { ...(pendingPos.get(m) || {}), x: p.x, y: p.y, t });
      out.push({ id: m, x: p.x, y: p.y });
    }
    return out;
  }

  // "Tidy up": a layered layout (see layeredLayout), starting where the graph's top-left corner
  // is now. Measures each card and where its ports are, so wires can be lined up exactly.
  function autoLayout() {
    const nodes = model.get("nodes").map(placed);
    if (!nodes.length) return;
    const cards = nodes.map((n) => {
      const { w, h: ht } = cardSize(n.id);
      const ports = (dir) => {
        const out = {};
        for (const el of nodeEls.get(n.id)?.el.querySelectorAll(`.ag-handle[data-dir="${dir}"]`) || []) {
          const p = handlePos(n.id, el.dataset.port, dir);
          if (p) out[el.dataset.port] = p.y - n.y;
        }
        return out;
      };
      return { id: n.id, x: n.x, y: n.y, w, h: ht, ins: ports("in"), outs: ports("out") };
    });
    // a port that isn't on the card (yet) lines up with the card's middle
    const edges = model.get("edges");
    const byCard = new Map(cards.map((c) => [c.id, c]));
    for (const e of edges) {
      const s = byCard.get(e.source), t = byCard.get(e.target);
      if (s && !(e.source_port in s.outs)) s.outs[e.source_port] = s.h / 2;
      if (t && !(e.target_port in t.ins)) t.ins[e.target_port] = t.h / 2;
    }
    const at = layeredLayout(cards, edges, GRID);
    const x0 = snap(Math.min(...nodes.map((n) => n.x))), y0 = snap(Math.min(...nodes.map((n) => n.y)));
    const moves = nodes.map((n) => ({ id: n.id, x: x0 + at.get(n.id).x, y: y0 + at.get(n.id).y }))
      .filter((m) => { const n = byCard.get(m.id); return n.x !== m.x || n.y !== m.y; });
    commitMoves(moves);
    flash("Cards tidied. Ctrl/⌘+Z puts them back.");
    requestAnimationFrame(() => fit());
  }

  // Every resized card back to its default size, like double-clicking each one's corner. Cards
  // that grow push their neighbours out of the way as usual.
  function resizedCards() { return model.get("nodes").filter((n) => { const p = placed(n); return p.w || p.h; }); }
  function resetSizes() {
    const cards = resizedCards();
    if (!cards.length) return;
    commitMoves(cards.map((n) => { const p = placed(n); return { id: n.id, x: p.x, y: p.y, w: null, h: null }; }), false, "size reset");
    flash(`${cards.length} card${cards.length === 1 ? "" : "s"} back to the default size. Ctrl/⌘+Z puts them back.`);
  }
  function renderSizesButton() { sizesBtn.style.display = resizedCards().length ? "" : "none"; }

  // One button opens or closes every card's outputs.
  function allOutputs() { return [...world.querySelectorAll(".ag-node > details.ag-results")]; }
  function renderOutputsButton() {
    const dets = allOutputs();
    const anyOpen = dets.some((d) => d.open);
    outputsBtn.style.display = dets.length ? "" : "none";
    outputsBtn.textContent = anyOpen ? "▴ Collapse outputs" : "▾ Expand outputs";
    outputsBtn.title = anyOpen ? "Close the outputs on every card" : "Open the outputs on every card";
  }
  function toggleAllOutputs() {
    const dets = allOutputs();
    const open = !dets.some((d) => d.open);
    for (const det of dets) {
      outputsOpen.set(det.closest(".ag-node").dataset.id, open);
      det.open = open;
    }
    renderOutputsButton();
  }

  // ------------------------------------------------------------ edges
  function handlePos(nodeId, port, dir) {
    const entry = nodeEls.get(nodeId);
    if (!entry) return null;
    const hEl = entry.el.querySelector(`.ag-handle[data-dir="${dir}"][data-port="${CSS.escape(port)}"]`);
    if (!hEl) return null;
    const r = hEl.getBoundingClientRect();
    return toWorld(r.left + r.width / 2, r.top + r.height / 2);
  }

  function curve(a, b) {
    const dx = Math.max(40, Math.abs(b.x - a.x) * 0.5);
    return `M ${a.x} ${a.y} C ${a.x + dx} ${a.y}, ${b.x - dx} ${b.y}, ${b.x} ${b.y}`;
  }

  // Every wire's path, routed around the cards where they are now. A wire that can't be routed
  // (its end is under another card) falls back to a plain curve.
  // moving: the card being dragged or resized. Only its wires, and wires that now cross it, are
  // routed again; the rest keep their last route until the card is let go.
  let lastRoutes = null;
  let lastFull = { sig: "", routes: null }; // the last full routing, reused while nothing moved
  function wirePaths(moving = null) {
    if (wireStyle === "curvy") {
      const m = new Map();
      for (const e of model.get("edges")) {
        const a = handlePos(e.source, e.source_port, "out"), b = handlePos(e.target, e.target_port, "in");
        if (a && b) m.set(e.id, curve(a, b));
      }
      return m;
    }
    const rects = [];
    let box = null;
    for (const [id, { el }] of nodeEls) {
      if (!el.offsetWidth) continue;
      const r = { x: el.offsetLeft, y: el.offsetTop, w: el.offsetWidth, h: el.offsetHeight };
      rects.push(r);
      if (id === moving) box = { x0: r.x - WIRE_CLEAR, y0: r.y - WIRE_CLEAR, x1: r.x + r.w + WIRE_CLEAR, y1: r.y + r.h + WIRE_CLEAR };
    }
    const wires = [];
    for (const e of model.get("edges")) {
      const a = handlePos(e.source, e.source_port, "out"), b = handlePos(e.target, e.target_port, "in");
      if (a && b) wires.push({ id: e.id, key: `${e.source}.${e.source_port}`, a, b, touches: e.source === moving || e.target === moving });
    }
    // Runs and clicks redraw the wires often; route again only when a card or handle moved.
    const sig = moving ? "" : JSON.stringify([rects, wires]);
    const paths = (routes) => new Map(wires.map((w) => [w.id, routes.has(w.id) ? roundedPath(routes.get(w.id)) : curve(w.a, w.b)]));
    if (sig && sig === lastFull.sig) return paths(lastFull.routes);
    let keep = null;
    if (moving && box && lastRoutes) {
      const crosses = (pts) => pts.some((p, i) => i > 0 && Math.max(p.x, pts[i - 1].x) > box.x0 && Math.min(p.x, pts[i - 1].x) < box.x1 && Math.max(p.y, pts[i - 1].y) > box.y0 && Math.min(p.y, pts[i - 1].y) < box.y1);
      keep = new Map();
      for (const w of wires) { const pts = lastRoutes.get(w.id); if (pts && !w.touches && !crosses(pts)) keep.set(w.id, pts); }
    }
    const routes = routeWires(rects, wires, keep);
    lastRoutes = routes.raw;
    lastFull = { sig, routes };
    return paths(routes);
  }

  const edgeEls = new Map(); // edge id -> [path, hit], so a drag can update wires in place
  // While a card is dragged or resized, the wires are re-routed around it once per frame.
  let rerouteQueued = false;
  function moveEdgesOf(id) {
    if (rerouteQueued) return;
    rerouteQueued = true;
    requestAnimationFrame(() => {
      rerouteQueued = false;
      if (!drag) return; // let go: the full redraw has it
      for (const [eid, d] of wirePaths(id)) {
        const els = edgeEls.get(eid);
        if (els) { els[0].setAttribute("d", d); els[1].setAttribute("d", d); }
      }
    });
  }

  function drawEdges() {
    edgeLayer.replaceChildren();
    edgeEls.clear();
    const paths = wirePaths();
    for (const e of model.get("edges")) {
      const d = paths.get(e.id);
      if (!d) continue;
      const st = status[e.source]?.skipped ? "skipped" : status[e.source]?.state || "idle";
      const hit = s("path", { d, class: "ag-edge-hit" });
      const path = s("path", { d, class: `ag-edge ag-edge-${st}` + (selectedEdge === e.id ? " ag-selected" : "") });
      hit.addEventListener("pointerdown", (ev) => { ev.stopPropagation(); selectedEdge = e.id; viewport.focus({ preventScroll: true }); drawEdges(); });
      hit.addEventListener("dblclick", (ev) => { ev.stopPropagation(); model.send({ type: "disconnect", target: e.target, target_port: e.target_port }); });
      const title = s("title"); title.textContent = `${e.source}.${e.source_port} → ${e.target}.${e.target_port} (double-click or Delete to remove)`;
      hit.append(title);
      edgeLayer.append(path, hit);
      edgeEls.set(e.id, [path, hit]);
    }
    if (selected.size) markSelection();
    if (drag && drag.kind === "wire" && drag.to) {
      edgeLayer.append(s("path", { d: drag.reverse ? curve(drag.to, drag.from) : curve(drag.from, drag.to), class: "ag-edge ag-edge-temp" }));
    }
  }

  // ------------------------------------------------------------ pointer
  function startNodeDrag(e, id) {
    if (e.button !== 0) return;
    const handle = e.target.closest(".ag-handle");
    if (handle) return startWire(e, handle);
    const corner = e.target.closest(".ag-resize");
    if (corner) return startResize(e, id, corner.dataset.corner);
    if (e.target.closest("button, input, details")) return;
    e.stopPropagation();
    const n = placed(model.get("nodes").find((m) => m.id === id));
    const p = toWorld(e.clientX, e.clientY);
    drag = { kind: "node", id, dx: p.x - n.x, dy: p.y - n.y, x: n.x, y: n.y, moved: false, additive: e.shiftKey || e.ctrlKey || e.metaKey };
    viewport.focus({ preventScroll: true });
    nodeEls.get(id).el.classList.add("ag-dragging");
    selectedEdge = null;
  }

  const MIN_W = 180;
  function startResize(e, id, corner) {
    e.stopPropagation();
    e.preventDefault();
    const n = model.get("nodes").find((m) => m.id === id);
    const card = nodeEls.get(id)?.el;
    if (!n || !card) return;
    const p = placed(n);
    // The card can't get shorter than its header and ports; the outputs area scrolls instead.
    const res = card.querySelector(":scope > .ag-results");
    const minH = Math.max(60, card.offsetHeight - (res ? res.offsetHeight - 40 : 0));
    drag = { kind: "resize", id, corner, sx: e.clientX, sy: e.clientY, x0: p.x, y: p.y, w0: card.offsetWidth, h0: card.offsetHeight,
      minH: Math.min(minH, card.offsetHeight), x: p.x, w: card.offsetWidth, h: card.offsetHeight, moved: false };
    card.classList.add("ag-resizing");
    viewport.focus({ preventScroll: true });
  }

  function startWire(e, handle) {
    e.stopPropagation();
    e.preventDefault();
    const nodeId = handle.dataset.node, port = handle.dataset.port, dir = handle.dataset.dir;
    if (dir === "in") {
      // pick up an existing connection from this input
      const existing = model.get("edges").find((ed) => ed.target === nodeId && ed.target_port === port);
      if (!existing) {
        drag = { kind: "wire", reverse: true, target: nodeId, target_port: port, from: handlePos(nodeId, port, "in") };
        return;
      }
      model.send({ type: "disconnect", target: nodeId, target_port: port });
      drag = { kind: "wire", source: existing.source, source_port: existing.source_port, from: handlePos(existing.source, existing.source_port, "out") };
      drag.to = toWorld(e.clientX, e.clientY);
      drawEdges();
      return;
    }
    drag = { kind: "wire", source: nodeId, source_port: port, from: handlePos(nodeId, port, "out") };
  }

  viewport.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 && e.button !== 1) return;
    if (e.target.closest(".ag-node")) return;
    drag = { kind: "pan", sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y, moved: false };
    viewport.classList.add("ag-panning");
    if (selectedEdge) { selectedEdge = null; drawEdges(); }
  });

  const onMove = (e) => {
    if (!drag) return;
    if (drag.kind === "pan") {
      view.x = drag.vx + e.clientX - drag.sx;
      view.y = drag.vy + e.clientY - drag.sy;
      if (Math.abs(e.clientX - drag.sx) + Math.abs(e.clientY - drag.sy) > 3) drag.moved = true;
      applyView();
    } else if (drag.kind === "node") {
      const p = toWorld(e.clientX, e.clientY);
      drag.x = snap(p.x - drag.dx); drag.y = snap(p.y - drag.dy);
      drag.moved = true;
      const ne = nodeEls.get(drag.id)?.el;
      if (ne) { ne.style.left = `${drag.x}px`; ne.style.top = `${drag.y}px`; }
      moveEdgesOf(drag.id);
    } else if (drag.kind === "resize") {
      const d = drag;
      const dx = (e.clientX - d.sx) / view.z, dy = (e.clientY - d.sy) / view.z;
      d.w = Math.max(MIN_W, snap(d.w0 + (d.corner === "bl" ? -dx : dx)));
      d.h = Math.max(d.minH, snap(d.h0 + dy));
      d.x = d.corner === "bl" ? d.x0 + d.w0 - d.w : d.x0;
      d.moved = true;
      const ne = nodeEls.get(d.id)?.el;
      if (ne) {
        ne.style.left = `${d.x}px`; ne.style.width = `${d.w}px`; ne.style.height = `${d.h}px`;
        ne.classList.add("ag-sized");
      }
      moveEdgesOf(d.id);
    } else if (drag.kind === "wire") {
      drag.to = toWorld(e.clientX, e.clientY);
      for (const el of root.querySelectorAll(".ag-handle.ag-target")) el.classList.remove("ag-target");
      const over = document.elementFromPoint(e.clientX, e.clientY)?.closest?.(".ag-handle");
      if (over && over.dataset.dir === (drag.reverse ? "out" : "in")) over.classList.add("ag-target");
      drawEdges();
    }
  };

  const onUp = (e) => {
    if (!drag) return;
    const d = drag;
    drag = null;
    queueOverlaps(); // sizes that changed during the drag
    viewport.classList.remove("ag-panning");
    if (d.kind === "node") {
      nodeEls.get(d.id)?.el.classList.remove("ag-dragging");
      if (d.moved) {
        // the dropped card keeps its spot unless it lands on another card; then it slides to the nearest gap
        pendingPos.set(d.id, { ...(pendingPos.get(d.id) || {}), x: d.x, y: d.y, t: performance.now() });
        const pushed = pushDependents(d.id);
        const nudged = resolveOverlaps(new Set(), new Set([d.id]));
        const moves = new Map(pushed.map((m) => [m.id, m]));
        for (const m of nudged) moves.set(m.id, m);
        const mine = moves.get(d.id);
        moves.delete(d.id);
        commitMoves([{ id: d.id, x: mine?.x ?? d.x, y: mine?.y ?? d.y }, ...moves.values()]);
      } else {
        select(d.id, d.additive); // a click (no drag) selects the card; a double-click reads its code
      }
    } else if (d.kind === "resize") {
      nodeEls.get(d.id)?.el.classList.remove("ag-resizing");
      if (d.moved) commitMoves([{ id: d.id, x: d.x, y: d.y, w: d.w, h: d.h }]);
    } else if (d.kind === "pan") {
      if (!d.moved && selected.size) select(null, false); // click on empty paper clears it
    } else if (d.kind === "wire") {
      for (const el of root.querySelectorAll(".ag-handle.ag-target")) el.classList.remove("ag-target");
      const over = document.elementFromPoint(e.clientX, e.clientY)?.closest?.(".ag-handle");
      if (over && !d.reverse && over.dataset.dir === "in") {
        model.send({ type: "connect", source: d.source, source_port: d.source_port, target: over.dataset.node, target_port: over.dataset.port });
      } else if (over && d.reverse && over.dataset.dir === "out") {
        model.send({ type: "connect", source: over.dataset.node, source_port: over.dataset.port, target: d.target, target_port: d.target_port });
      }
      drawEdges();
    }
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);

  // Browsers can scroll an overflow:hidden box (e.g. on focus or drag); the canvas pans
  // with its own transform instead, so undo any native scrolling.
  viewport.addEventListener("scroll", () => { viewport.scrollLeft = 0; viewport.scrollTop = 0; });

  // Trackpads: pinch zooms toward the fingers (browsers send it as a wheel event with ctrlKey
  // set), and a two-finger swipe pans in any direction. Mouse wheels pan up and down, Shift+wheel
  // pans sideways, and Ctrl/⌘+wheel zooms.
  viewport.addEventListener("wheel", (e) => {
    if (e.target.closest?.(".ag-node") && !e.ctrlKey && !e.metaKey && scrollsInside(e)) return; // scroll the output instead
    e.preventDefault();
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? viewport.clientHeight : 1; // lines or pages to pixels
    const dx = e.deltaX * unit, dy = e.deltaY * unit;
    if (e.ctrlKey || e.metaKey) {
      // a pinch sends small deltas many times a second; a mouse wheel notch sends ~100
      zoomAt(Math.exp(-Math.max(-60, Math.min(60, dy)) * 0.01), e.clientX, e.clientY);
    } else if (e.shiftKey && !dx) {
      view.x -= dy; applyView();
    } else {
      view.x -= dx; view.y -= dy; applyView();
    }
  }, { passive: false });

  // Safari (JupyterLab in Safari) sends pinches as gesture events instead.
  let gestureScale = 1;
  viewport.addEventListener("gesturestart", (e) => { e.preventDefault(); gestureScale = 1; });
  viewport.addEventListener("gesturechange", (e) => {
    e.preventDefault();
    zoomAt(e.scale / gestureScale, e.clientX, e.clientY);
    gestureScale = e.scale;
  });
  viewport.addEventListener("gestureend", (e) => e.preventDefault());

  // True when the wheel would scroll a box inside a card (a long table or printed output),
  // so swiping over it reads it, and at its end the swipe pans the canvas again.
  function scrollsInside(e) {
    for (let el = e.target; el && el !== viewport && el.nodeType === 1; el = el.parentElement) {
      const cs = getComputedStyle(el);
      if (e.deltaY && /(auto|scroll)/.test(cs.overflowY) && el.scrollHeight > el.clientHeight + 1) {
        if (e.deltaY < 0 ? el.scrollTop > 0 : el.scrollTop + el.clientHeight < el.scrollHeight - 1) return true;
      }
      if (e.deltaX && /(auto|scroll)/.test(cs.overflowX) && el.scrollWidth > el.clientWidth + 1) {
        if (e.deltaX < 0 ? el.scrollLeft > 0 : el.scrollLeft + el.clientWidth < el.scrollWidth - 1) return true;
      }
      if (el.classList.contains("ag-node")) break;
    }
    return false;
  }

  // Ctrl/⌘+Z undoes the last change to the graph; Ctrl/⌘+Shift+Z (or Ctrl+Y) redoes it.
  // Typing in a box keeps the browser's own undo.
  root.addEventListener("keydown", (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    if (e.target.closest?.("input, textarea, select, [contenteditable]")) return;
    const k = e.key.toLowerCase();
    const redo = (k === "z" && e.shiftKey) || (k === "y" && !e.metaKey);
    if (k !== "z" && !redo) return;
    e.preventDefault();
    e.stopPropagation();
    if (drag) return;
    pendingPos.clear(); // let the restored positions show
    model.send({ type: redo ? "redo" : "undo" });
  });

  viewport.addEventListener("keydown", (e) => {
    if ((e.key === "s" || e.key === "S") && !e.ctrlKey && !e.metaKey && !e.altKey && selected.size) {
      // skip the selection; if all of it is skipped already, include it again
      const nodes = model.get("nodes").filter((n) => selected.has(n.id));
      toggleSkip(nodes.map((n) => n.id), !nodes.every((n) => n.skip));
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    if (e.key === "Escape" && selected.size) { select(null, false); return; }
    if ((e.key === "Delete" || e.key === "Backspace") && selectedEdge) {
      const ed = model.get("edges").find((x) => x.id === selectedEdge);
      if (ed) model.send({ type: "disconnect", target: ed.target, target_port: ed.target_port });
      selectedEdge = null;
      e.preventDefault();
      e.stopPropagation();
    }
  });

  // ------------------------------------------------------------ drop
  viewport.addEventListener("dragover", (e) => { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; viewport.classList.add("ag-drop"); });
  viewport.addEventListener("dragleave", () => viewport.classList.remove("ag-drop"));
  viewport.addEventListener("drop", async (e) => {
    e.preventDefault();
    viewport.classList.remove("ag-drop");
    const p = toWorld(e.clientX, e.clientY);
    const file = e.dataTransfer.getData("application/x-ag-file");
    if (file) { model.send({ type: "add_file", file, x: snap(p.x), y: snap(p.y) }); return; }
    const dropped = [...(e.dataTransfer.files || [])].filter((f) => f.name.endsWith(".py"));
    if (!dropped.length) {
      const text = e.dataTransfer.getData("text/plain").trim();
      // VS Code explorer and some file managers drop a path or URI as text
      if (text.endsWith(".py")) model.send({ type: "add_file", file: decodeURI(text.replace(/^file:\/\//, "")), x: snap(p.x), y: snap(p.y) });
      else flash("Only .py files can be dropped", "error");
      return;
    }
    let i = 0;
    for (const f of dropped) {
      const content = await f.text();
      model.send({ type: "upload", name: f.name, content, x: snap(p.x + 40 * i), y: snap(p.y + 40 * i) });
      i++;
    }
  });

  // ------------------------------------------------------------ code viewer
  let lastCode = "";
  let viewingVersion = null;
  function requestSource(target) {
    if (target.table) { model.send({ type: "table_view", id: target.id, port: target.port }); return; }
    if (target.port) model.send({ type: "image", id: target.id, port: target.port });
    else model.send({ type: "source", ...target });
  }

  const viewingCard = () => (viewing ? viewing.id || viewing.owner : null);
  function markViewing() {
    for (const [id, entry] of nodeEls) {
      entry.el.classList.toggle("ag-viewing", viewingCard() === id);
      for (const b of entry.el.querySelectorAll(".ag-linked-file")) b.classList.remove("ag-on");
    }
    if (viewing?.owner) {
      const n = model.get("nodes").find((m) => m.id === viewing.owner);
      const i = n?.linked?.findIndex((l) => l.file === viewing.file) ?? -1;
      if (i >= 0) nodeEls.get(viewing.owner)?.el.querySelectorAll(".ag-linked-file")[i]?.classList.add("ag-on");
    }
    renderTabs();
  }

  function renderTabs() {
    const n = viewingCard() && !viewing.port ? model.get("nodes").find((m) => m.id === viewingCard()) : null;
    if (!n || !n.linked?.length) { codeTabs.replaceChildren(); codeTabs.style.display = "none"; return; }
    const tabs = [...n.linked.map((l) => ({ label: l.file.split("/").pop(), title: l.file, target: { file: l.file, owner: n.id }, on: viewing.owner === n.id && viewing.file === l.file })),
      { label: n.file.split("/").pop(), title: `${n.file} (the step's Python)`, target: { id: n.id }, on: viewing.id === n.id }];
    codeTabs.style.display = "";
    codeTabs.replaceChildren(...tabs.map((t) => h("button", { class: "ag-code-tab" + (t.on ? " ag-on" : ""), title: t.title,
      onclick: () => openCode(t.target) }, h("span", { class: "ag-linked-icon" }, t.target.id ? "🐍" : fileIcon(t.target.file)), t.label)));
  }

  function openCode(target) {
    if (viewing && viewing.id === target.id && viewing.file === target.file && viewing.port === target.port && viewing.owner === target.owner && codePanel.classList.contains("ag-open")) return;
    if (!leaveEdit()) return;
    viewing = target;
    viewingVersion = null;
    copyBtn.style.display = target.port && !target.table ? "none" : "";
    copyBtn.textContent = target.table ? "Copy table" : "Copy";
    setEditing(false);
    editBtn.style.display = "none"; // shown once the code arrives
    codePanel.classList.add("ag-open");
    codePanel.setAttribute("aria-hidden", "false");
    codeTitle.textContent = target.id ? (model.get("nodes").find((n) => n.id === target.id)?.label || target.id) + (target.port ? ` · ${target.port}` : "") : target.file.split("/").pop();
    codeFile.textContent = "Loading…";
    markViewing();
    requestSource(target);
    if (target.id || target.owner) revealNode(target.id || target.owner);
  }

  // Pan so the node being read is not hidden under the panel.
  function revealNode(id) {
    const card = nodeEls.get(id)?.el;
    if (!card) return;
    const vr = viewport.getBoundingClientRect();
    const cr = card.getBoundingClientRect();
    const visibleRight = vr.right - codePanel.offsetWidth;
    if (cr.right <= visibleRight - 16 && cr.left >= vr.left + 16) return;
    const target = vr.left + Math.max(16, (visibleRight - vr.left - cr.width) / 2);
    view.x += target - cr.left;
    applyView();
    drawEdges();
  }

  function closeCode() {
    if (!leaveEdit()) return;
    setEditing(false);
    viewing = null;
    codePanel.classList.remove("ag-open");
    codePanel.setAttribute("aria-hidden", "true");
    markViewing();
  }

  function showSource(msg) {
    if (!viewing || viewing.port || (viewing.id ? viewing.id !== msg.id : viewing.file !== msg.file)) return;
    if (CM) {
      lastCode = msg.code;
      codeTitle.textContent = msg.label || msg.file.split("/").pop();
      codeFile.title = msg.path;
      showInEditor(msg.code);
      return;
    }
    if (editing) { // a reload while editing: keep the user's text, but note what is on disk now
      if (msg.code !== editBase) { editBase = msg.code; flash("The file changed on disk. Saving will overwrite it.", "error"); }
      return;
    }
    lastCode = msg.code;
    editBtn.style.display = "";
    const lines = msg.html || msg.code.replace(/\n$/, "").split("\n");
    codeTitle.textContent = msg.label || msg.file.split("/").pop();
    codeFile.textContent = `${msg.file} · ${lines.length} line${lines.length === 1 ? "" : "s"}`;
    codeFile.title = msg.path;
    const gutter = h("div", { class: "ag-code-gutter" }, lines.map((_, i) => h("div", {}, String(i + 1))));
    const code = h("pre", { class: "ag-code-text" });
    if (msg.html) code.innerHTML = lines.map((l) => l || " ").join("\n"); // escaped by Pygments in Python
    else code.textContent = lines.join("\n");
    const scroll = codeBody.scrollTop;
    codeBody.replaceChildren(h("div", { class: "ag-code-grid" }, gutter, code));
    codeBody.scrollTop = scroll;
  }

  function showTable(msg) {
    if (!viewing?.table || viewing.id !== msg.id || viewing.port !== msg.port) return;
    viewingVersion = msg.version;
    codeTitle.textContent = `${msg.label} · ${msg.port}`;
    const more = msg.shown < msg.rows ? ` · showing the first ${msg.shown.toLocaleString()}; Copy takes all` : "";
    codeFile.textContent = `${msg.rows.toLocaleString()} rows × ${msg.cols} columns${more}`;
    codeFile.title = msg.path || "";
    const box = h("div", { class: "ag-table-view" });
    box.innerHTML = msg.html; // made by pandas, which escapes cell text
    box.addEventListener("contextmenu", (e) => showMenu(e, { id: msg.id, port: msg.port, table: true }));
    codeBody.replaceChildren(...[panelHead(msg.titles), box].filter(Boolean));
    copyBtn.style.display = "";
    copyBtn.textContent = "Copy table";
  }

  function showImage(msg) {
    if (!viewing || viewing.id !== msg.id || viewing.port !== msg.port) return;
    viewingVersion = msg.version;
    codeTitle.textContent = `${msg.label} · ${msg.port}`;
    codeFile.textContent = msg.file || "Not saved to disk (shown from memory)";
    codeFile.title = msg.path || "";
    codeBody.replaceChildren(...[panelHead(msg.titles)].filter(Boolean), h("div", { class: "ag-image-view" },
      h("img", { src: `data:image/png;base64,${msg.data}`, alt: `${msg.label} ${msg.port}`, oncontextmenu: (e) => showMenu(e, { id: msg.id, port: msg.port, image: true }) })));
  }

  // Keep a plot in the panel current when its node re-runs.
  function refreshViewedImage() {
    if (!viewing?.port || !codePanel.classList.contains("ag-open")) return;
    const st = status[viewing.id];
    // one plot in a list of them ("charts[0]") goes by the version of the whole output
    if (st?.state === "done" && st.files?.[viewing.port.split("[")[0]]?.version !== viewingVersion) requestSource(viewing);
  }

  // ------------------------------------------------------------ code editing
  // With codemirror.js loaded (the usual case) a file opens straight into a full editor:
  // multi-cursor, find and replace, autocomplete, bracket matching, folding, Ctrl/⌘+S.
  // Without it, "Edit" swaps the read-only view for a transparent <textarea> over a
  // highlighted <pre>, with colours from a small highlighter that runs as you type.
  const CM = globalThis.__agCM;
  let editing = false;
  let editBase = "";      // the file's text when editing started (for conflict checks)
  let discardArmed = false;
  let editor = null;      // { getText, cm } with CodeMirror, else { ta, pre, gutter, getText }

  function setEditing(on) {
    editing = on;
    discardArmed = false;
    if (!on && editor?.cm) { editor.cm.destroy(); editor = null; }
    codePanel.classList.toggle("ag-editing", on && !CM);
    codePanel.classList.toggle("ag-cm-open", on && !!CM);
    saveCodeBtn.style.display = on ? "" : "none";
    if (!CM) cancelBtn.style.display = on ? "" : "none";
    editBtn.style.display = on || viewing?.port || CM ? "none" : "";
    reloadCodeBtn.style.display = on && !CM ? "none" : "";
    markDirty();
  }

  function isDirty() { return editing && editor && editor.getText() !== editBase; }

  function markDirty() {
    const dirty = isDirty();
    codePanel.classList.toggle("ag-dirty", dirty);
    saveCodeBtn.disabled = !dirty;
    if (CM) cancelBtn.style.display = editing && dirty ? "" : "none";
  }

  const viewingFile = () => viewing.file || model.get("nodes").find((m) => m.id === viewing.id)?.file || "";
  function showFileLine(text) {
    const n = text.split("\n").length;
    codeFile.textContent = `${viewingFile()} · ${n} line${n === 1 ? "" : "s"}${isDirty() ? " · unsaved" : ""}`;
  }

  // CodeMirror: open the file ready to edit. Later copies from disk (↻, another editor, a
  // save) replace the text when there are no unsaved edits, and only warn when there are.
  function showInEditor(code) {
    if (editing && editor?.cm) {
      if (code !== editBase) {
        if (isDirty()) flash(`${viewingFile().split("/").pop()} changed on disk. Saving will overwrite it; Revert loads the new copy.`, "error");
        else editor.cm.setText(code);
        editBase = code;
      }
      markDirty(); showFileLine(editor.getText());
      return;
    }
    editBase = code;
    const box = h("div", { class: "ag-cm" });
    // keep notebook shortcuts (and canvas keys) away from the editor; Esc is handled inside
    for (const ev of ["keydown", "keyup", "keypress"]) box.addEventListener(ev, (e) => e.stopPropagation());
    codeBody.replaceChildren(box);
    const cm = CM.createEditor({
      parent: box, doc: code, language: CM.languageFor(viewing.id ? ".py" : viewing.file),
      onChange: (text) => { markDirty(); showFileLine(text); },
      onSave: () => saveEdit(),
      onEscape: () => { closeCode(); return true; },
    });
    editor = { cm, getText: cm.getText };
    setEditing(true);
    showFileLine(code);
  }

  // Pick up edits made outside the canvas when the editor has none of its own.
  function resyncEditor() {
    if (CM && editing && viewing && !viewing.port && !isDirty() && codePanel.classList.contains("ag-open")) requestSource(viewing);
  }

  // Returns true when it is fine to leave the editor. Unsaved changes need a second try.
  function leaveEdit() {
    if (!isDirty()) return true;
    if (discardArmed) return true;
    discardArmed = true;
    flash("You have unsaved changes. Save, or do that again to discard them.", "error");
    setTimeout(() => { discardArmed = false; }, 4000);
    return false;
  }

  function startEdit() {
    if (!viewing || viewing.port) return;
    if (CM) { showInEditor(lastCode); editor?.cm.focus(); return; }
    editBase = lastCode;
    const ta = h("textarea", { class: "ag-edit-input", spellcheck: "false", autocapitalize: "off", autocomplete: "off", wrap: "off", "aria-label": "Python code" });
    ta.value = lastCode;
    const pre = h("pre", { class: "ag-code-text ag-edit-hl", "aria-hidden": "true" });
    const gutter = h("div", { class: "ag-code-gutter" });
    editor = { ta, pre, gutter, getText: () => ta.value };
    const stack = h("div", { class: "ag-edit-stack" }, pre, ta);
    codeBody.replaceChildren(h("div", { class: "ag-code-grid ag-edit-grid" }, gutter, stack));
    ta.addEventListener("input", () => { paintEditor(); markDirty(); });
    ta.addEventListener("keydown", onEditKey);
    for (const ev of ["keyup", "input", "click"]) ta.addEventListener(ev, keepCaretVisible);
    // keep notebook shortcuts (and canvas keys) away from the editor
    for (const ev of ["keydown", "keyup", "keypress"]) ta.addEventListener(ev, (e) => { if (e.key !== "Escape") e.stopPropagation(); });
    setEditing(true);
    paintEditor();
    ta.focus({ preventScroll: true });
    ta.setSelectionRange(0, 0);
  }

  function paintEditor() {
    const { ta, pre, gutter } = editor;
    const text = ta.value;
    const n = text.split("\n").length;
    if (gutter.childElementCount !== n) gutter.replaceChildren(...Array.from({ length: n }, (_, i) => h("div", {}, String(i + 1))));
    pre.innerHTML = highlightFor(viewing.id ? ".py" : viewing.file, text) + "\n"; // trailing newline keeps the last empty line's height
    showFileLine(text);
  }

  function onEditKey(e) {
    const ta = e.target;
    const mod = e.ctrlKey || e.metaKey;
    if (mod && e.key.toLowerCase() === "s") { e.preventDefault(); saveEdit(); return; }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); cancelEdit(); return; }
    const { selectionStart: a, selectionEnd: b, value } = ta;
    const lineStart = value.lastIndexOf("\n", a - 1) + 1;
    if (e.key === "Tab") {
      e.preventDefault();
      if (a !== b && value.slice(a, b).includes("\n") || e.shiftKey) {
        // indent / dedent every selected line
        const end = b > a && value[b - 1] === "\n" ? b - 1 : b;
        const block = value.slice(lineStart, end);
        const lines = block.split("\n");
        const out = lines.map((l) => e.shiftKey ? l.replace(/^ {1,4}/, "") : "    " + l).join("\n");
        ta.setSelectionRange(lineStart, end);
        document.execCommand("insertText", false, out) || replaceRange(ta, lineStart, end, out);
        ta.setSelectionRange(lineStart, lineStart + out.length);
      } else {
        const spaces = " ".repeat(4 - ((a - lineStart) % 4));
        document.execCommand("insertText", false, spaces) || replaceRange(ta, a, b, spaces);
      }
      paintEditor(); markDirty();
    } else if (e.key === "Enter" && !mod && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      const line = value.slice(lineStart, a);
      let indent = line.match(/^[ \t]*/)[0];
      if (/:\s*(#.*)?$/.test(line)) indent += "    ";
      document.execCommand("insertText", false, "\n" + indent) || replaceRange(ta, a, b, "\n" + indent);
      paintEditor(); markDirty();
    } else if (e.key === "Backspace" && a === b && a > lineStart && /^ +$/.test(value.slice(lineStart, a))) {
      // delete back to the previous indent stop
      e.preventDefault();
      const w = (a - lineStart) % 4 || 4;
      ta.setSelectionRange(a - w, a);
      document.execCommand("delete") || replaceRange(ta, a - w, a, "");
      paintEditor(); markDirty();
    }
  }

  // The textarea never scrolls itself (it is as big as the code), so scroll the panel to the caret.
  function keepCaretVisible() {
    if (!editor) return;
    const { ta, pre } = editor;
    const before = ta.value.slice(0, ta.selectionEnd);
    const line = before.split("\n").length - 1;
    const col = before.length - before.lastIndexOf("\n") - 1;
    const cs = getComputedStyle(pre);
    const lh = parseFloat(cs.lineHeight) || 18;
    const cw = lh * 0.42; // close enough to a monospace character width for scrolling
    const top = pre.getBoundingClientRect().top - codeBody.getBoundingClientRect().top + codeBody.scrollTop + line * lh;
    if (top < codeBody.scrollTop) codeBody.scrollTop = top - lh;
    else if (top + lh > codeBody.scrollTop + codeBody.clientHeight) codeBody.scrollTop = top + 2 * lh - codeBody.clientHeight;
    const left = ta.getBoundingClientRect().left - codeBody.getBoundingClientRect().left + codeBody.scrollLeft + col * cw;
    if (left > codeBody.scrollLeft + codeBody.clientWidth - 30) codeBody.scrollLeft = left - codeBody.clientWidth + 60;
    else if (left < codeBody.scrollLeft + 50) codeBody.scrollLeft = Math.max(0, left - 80);
  }

  // fallback where execCommand is unavailable (it keeps the browser's undo history when it works)
  function replaceRange(ta, a, b, text) {
    ta.setRangeText(text, a, b, "end");
    return true;
  }

  function saveEdit() {
    if (!isDirty()) return;
    const code = editor.getText();
    flash("Saving…");
    model.send({ type: "save_source", ...(viewing.id ? { id: viewing.id } : { file: viewing.file }), code, base: editBase });
  }

  function cancelEdit() {
    if (CM && editor?.cm) { // Revert: back to the file on disk (Ctrl/⌘+Z brings the edits back)
      editor.cm.setText(editBase);
      markDirty(); showFileLine(editBase);
      requestSource(viewing);
      return;
    }
    if (!leaveEdit()) return;
    setEditing(false);
    editor = null;
    requestSource(viewing);
  }

  // After a save the server sends the file back; leave edit mode only if it matches what we saved.
  function onSourceSaved(msg) {
    if (!editing || !editor) return false;
    if (msg.code !== editor.getText()) return false;
    if (CM) { editBase = msg.code; markDirty(); return true; } // stay in the editor
    setEditing(false);
    editor = null;
    return true;
  }

  async function copyCode() {
    if (viewing?.table) return copyTable(viewing);
    const text = editing && editor ? editor.getText() : lastCode;
    try { await navigator.clipboard.writeText(text); flash("Code copied"); }
    catch { flash("Copy failed: select the code and copy it instead", "error"); }
  }

  // Esc closes the panel. Notebooks move focus to the cell around the widget, so listen on the
  // document and accept keys aimed at this widget or at the cell that holds it.
  const onEsc = (e) => {
    if (e.key !== "Escape" || !viewing || e.target.closest?.("input, textarea") || menu.classList.contains("ag-show")) return;
    if (editing && !CM) return;
    if (e.target.closest?.(".cm-editor")) return; // the editor handles Esc itself (search, completion, then close)
    if (!(root.contains(e.target) || e.target.contains?.(root))) return;
    e.stopPropagation(); e.preventDefault();
    closeCode();
  };
  document.addEventListener("keydown", onEsc, true);
  window.addEventListener("focus", resyncEditor);

  const onCustom = (msg) => {
    if (msg?.type === "status") {
      status = msg.replace ? { ...msg.nodes } : { ...status, ...msg.nodes };
      renderNodes(); refreshViewedImage();
    } else if (msg?.type === "source") { onSourceSaved(msg); showSource(msg); }
    else if (msg?.type === "image") showImage(msg);
    else if (msg?.type === "image_data") onImageData(msg);
    else if (msg?.type === "table_data") onTableData(msg);
    else if (msg?.type === "table") showTable(msg);
  };
  codeFile.addEventListener("contextmenu", (e) => { if (viewing && (!viewing.port || status[viewing.id]?.files?.[viewing.port])) showMenu(e, viewing); });

  // ------------------------------------------------------------ right-click menu
  // Find a file on disk: in the Jupyter file browser, in the computer's file manager, or copy its path.
  const menu = h("div", { class: "ag-menu", role: "menu" });
  root.append(menu);

  function targetFile(target) {
    if (target.text) return null;
    if (target.port) {
      const f = status[target.id]?.files?.[target.port];
      return f ? { file: f.file, image: f.image, version: f.version, csv: f.csv } : null;
    }
    if (target.id) {
      const n = model.get("nodes").find((m) => m.id === target.id);
      return n ? { file: n.file, image: false } : null;
    }
    return { file: target.file, image: false };
  }

  function showMenu(e, target) {
    const tf = targetFile(target);
    const isImage = !!target.port && (target.image || tf?.image);
    const isTable = !!target.port && !!target.table;
    const isCard = !!target.id && !target.port && !target.file;
    const onCardOutput = !!target.port && !!target.onCard;
    const items = textMenuItems(e);
    if (!tf && !isImage && !isTable && !isCard && !onCardOutput && !items.length) return;
    e.preventDefault(); e.stopPropagation();
    if (isCard) {
      if (status[target.id]?.state === "running") items.push(["Stop this card", () => model.send({ type: "stop", id: target.id })]);
      else {
        items.push(["Run with what it depends on", () => runCard(target.id, false)]);
        items.push(["Run only this card", () => runCard(target.id, true)]);
        const st = status[target.id];
        if (st && (st.has_result || st.error || st.state === "done" || st.state === "error")) {
          const ids = selected.has(target.id) && selected.size > 1 ? [...selected] : [target.id];
          items.push([ids.length > 1 ? `Clear results of ${ids.length} cards` : "Clear results", () => model.send({ type: "clear_results", ids })]);
        }
      }
    }
    if (onCardOutput) items.push([status[target.id]?.titles?.[target.port] ? "Edit title…" : "Add title…", () => editTitle(target.id, target.port)]);
    if (isImage) items.push(["Copy image", () => copyImage(target)]);
    if (isTable) {
      items.push(["Copy table (all rows)", () => copyTable(target)]);
      if (!(viewing?.table && viewing.id === target.id && viewing.port === target.port)) items.push(["Open table", () => openCode({ id: target.id, port: target.port, table: true })]);
    }
    if (!tf) {} else if (host() === "jupyterlab") {
      // A tab in JupyterLab: open files and show them in the file browser of the same window.
      const sp = serverPath(tf.file);
      if (sp) {
        items.push([tf.image ? "Open image in JupyterLab" : "Open in JupyterLab editor", () => hostPost({ type: "ag-open", path: sp.path })]);
        items.push(["Show in file browser", () => hostPost({ type: "ag-reveal", path: sp.path })]);
      }
    } else if (host() === "vscode") {
      items.push([tf.image ? "Open image in VS Code" : "Open in editor", () => hostPost({ type: "ag-open", path: absolutePath(tf.file) })]);
      items.push(["Reveal in Explorer view", () => hostPost({ type: "ag-reveal", path: absolutePath(tf.file) })]);
    } else {
      const tree = jupyterTreeUrl(tf.file);
      if (tree) items.push(["Show in Jupyter file browser", () => window.open(tree, "_blank", "noopener")]);
    }
    if (tf?.csv) {
      // Tables are saved as Parquet plus a CSV copy: these find the CSV.
      if (host() === "vscode") {
        items.push(["Open CSV in editor", () => hostPost({ type: "ag-open", path: absolutePath(tf.csv) })]);
        items.push(["Reveal CSV in Explorer view", () => hostPost({ type: "ag-reveal", path: absolutePath(tf.csv) })]);
      } else if (host() === "jupyterlab") {
        const sp = serverPath(tf.csv);
        if (sp) items.push(["Show CSV in file browser", () => hostPost({ type: "ag-reveal", path: sp.path })]);
      }
      items.push([`Reveal CSV in ${model.get("file_manager") || "file manager"}`, () => model.send({ type: "reveal", id: target.id, port: target.port, csv: true })]);
    }
    if (tf) {
      items.push([`Show in ${model.get("file_manager") || "file manager"}`, () => model.send({ type: "reveal", id: target.id, port: target.port, file: target.file })]);
      if (tf.image && host() !== "jupyterlab" && host() !== "vscode") {
        const url = jupyterFilesUrl(tf.file, tf.version);
        if (url) items.push(["Open image in new browser tab", () => window.open(url, "_blank", "noopener")]);
      }
      items.push(["Copy path", () => copyText(absolutePath(tf.file), "Path copied")]);
    }
    const name = tf ? tf.file : target.port ? `${target.id}.${target.port}` : "";
    menu.replaceChildren(name ? h("div", { class: "ag-menu-file", title: tf ? tf.file : "Not saved to disk" }, name.split("/").pop()) : "",
      ...items.filter(([label], i) => items.findIndex(([l]) => l === label) === i).map(([label, fn]) => h("button", { class: "ag-menu-item", role: "menuitem",
        onclick: (ev) => { ev.stopPropagation(); hideMenu(); fn(); } }, label)));
    menu.classList.add("ag-show");
    const rr = root.getBoundingClientRect();
    const x = Math.min(e.clientX - rr.left, rr.width - menu.offsetWidth - 4);
    const y = Math.min(e.clientY - rr.top, rr.height - menu.offsetHeight - 4);
    menu.style.left = `${Math.max(4, x)}px`;
    menu.style.top = `${Math.max(4, y)}px`;
    menu.querySelector(".ag-menu-item")?.focus({ preventScroll: true });
  }

  function hideMenu() { menu.classList.remove("ag-show"); }
  const onDocDown = (e) => { if (!menu.contains(e.target)) hideMenu(); };
  const onMenuKey = (e) => { if (e.key === "Escape" && menu.classList.contains("ag-show")) { e.stopPropagation(); hideMenu(); } };
  document.addEventListener("pointerdown", onDocDown, true);
  document.addEventListener("keydown", onMenuKey, true);
  viewport.addEventListener("wheel", hideMenu, { passive: true });

  // Copy a plot as a PNG, to paste into Slack, a doc or an email. The browser's clipboard is
  // tried first (with the full-size image from Python); where a page may not put images on
  // the clipboard (some VS Code and browser setups), Python copies it on the computer instead.
  const imageRequests = new Map(); // req -> resolve
  let imageReq = 0;
  function fetchImage(target) {
    const req = ++imageReq;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { imageRequests.delete(req); reject(new Error("timed out")); }, 15000);
      imageRequests.set(req, (msg) => { clearTimeout(timer); msg.error ? reject(new Error(msg.error)) : resolve(msg.data); });
      model.send({ type: "image_data", id: target.id, port: target.port, req });
    });
  }
  function onImageData(msg) {
    const done = imageRequests.get(msg.req);
    if (done) { imageRequests.delete(msg.req); done(msg); }
  }
  const pngBlob = (b64) => new Blob([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))], { type: "image/png" });

  // Copy a whole table so it pastes into Google Sheets (or Excel) as cells: HTML for
  // spreadsheets, tab-separated text for everything else. Python sends every row.
  const tableRequests = new Map();
  function fetchTable(target) {
    const req = ++imageReq;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { tableRequests.delete(req); reject(new Error("timed out")); }, 60000);
      tableRequests.set(req, (msg) => { clearTimeout(timer); msg.error ? reject(new Error(msg.error)) : resolve(msg); });
      model.send({ type: "table_data", id: target.id, port: target.port, req });
    });
  }
  function onTableData(msg) {
    const done = tableRequests.get(msg.req);
    if (done) { tableRequests.delete(msg.req); done(msg); }
  }
  async function copyTable(target) {
    flash("Copying table…");
    const data = fetchTable(target);
    let copied = false;
    try {
      if (!navigator.clipboard?.write || typeof ClipboardItem === "undefined") throw new Error("no clipboard API");
      await navigator.clipboard.write([new ClipboardItem({
        "text/plain": data.then((d) => new Blob([d.tsv], { type: "text/plain" })),
        "text/html": data.then((d) => new Blob([d.html], { type: "text/html" })),
      })]);
      copied = true;
    } catch (err) {
      if (/not a table|Unknown node/.test(String(err?.message))) { flash(String(err.message), "error"); return; }
      model.send({ type: "copy_table", id: target.id, port: target.port }); // Python copies it and says how it went
    }
    if (copied) {
      const d = await data;
      const more = d.rows < d.total ? ` (the first ${d.rows.toLocaleString()} of ${d.total.toLocaleString()})` : "";
      flash(`Copied ${d.rows.toLocaleString()} rows${more}. Paste into Google Sheets or Excel.`);
    }
  }

  async function copyImage(target) {
    flash("Copying image…");
    try {
      if (!navigator.clipboard?.write || typeof ClipboardItem === "undefined") throw new Error("no clipboard API");
      // A promise inside the ClipboardItem keeps the click's permission while Python answers.
      await navigator.clipboard.write([new ClipboardItem({ "image/png": fetchImage(target).then(pngBlob) })]);
      flash("Image copied");
    } catch (err) {
      model.send({ type: "copy_image", id: target.id, port: target.port }); // Python says how it went
    }
  }

  async function copyText(text, done) {
    try { await navigator.clipboard.writeText(text); flash(done); }
    catch {
      // VS Code can always reach the clipboard, even when the frame the canvas is in can't.
      if (host() === "vscode") { hostPost({ type: "ag-copy", text }); flash(done); }
      else flash(`Copy failed. The text is: ${text.length > 200 ? text.slice(0, 200) + "…" : text}`, "error");
    }
  }

  // ------------------------------------------------------------ copyable text
  // Everything the run makes (errors, tracebacks, printed output, values, tables, file paths)
  // can be selected with the mouse and copied with Ctrl/⌘+C or the right-click menu.
  const TEXT_BLOCKS = [
    [".ag-error-text", "Copy error"],
    [".ag-stdout", "Copy printed output"],
    [".ag-preview-text", "Copy value"],
    [".ag-preview-html, .ag-table-view", "Copy table text"],
    [".ag-code-file", null], // the path: "Copy path" (below)
    [".ag-code-title", "Copy title"],
    [".ag-code-text", "Copy code"],
    [".ag-notice", "Copy message"],
  ];
  const editable = (el) => !!el?.closest?.("input, textarea, select, [contenteditable], .cm-editor");
  // The text selected inside the canvas, or "" when there is none.
  function selectedText() {
    const sel = getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount) return "";
    const node = sel.getRangeAt(0).commonAncestorContainer;
    return root.contains(node) ? sel.toString() : "";
  }
  // Copy items for a right-click: the selection, and the whole block of text under the pointer.
  function textMenuItems(e) {
    const items = [];
    const sel = selectedText();
    if (sel) items.push(["Copy", () => copyText(sel, "Copied")]);
    for (const [css, label] of TEXT_BLOCKS) {
      const block = e.target.closest?.(css);
      if (!block || !root.contains(block)) continue;
      if (block === codeFile) { if (codeFile.title) items.push(["Copy path", () => copyText(codeFile.title, "Path copied")]); }
      else {
        const text = block.innerText || block.textContent || "";
        if (text.trim() && text !== sel) items.push([label, () => copyText(text, "Copied")]);
      }
      break;
    }
    return items;
  }
  // Text with no menu of its own (the side panel, notices) gets one with just the copy items.
  root.addEventListener("contextmenu", (e) => {
    if (e.defaultPrevented || editable(e.target) || menu.contains(e.target)) return;
    showMenu(e, { text: true });
  });
  // A click on the canvas or a card clears the old selection, as it would on a page.
  root.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || editable(e.target) || menu.contains(e.target)) return;
    if (e.target.closest(".ag-error-box, .ag-results, .ag-code-body, .ag-code-names, .ag-notice, button")) return;
    if (selectedText()) getSelection().removeAllRanges();
  }, true);
  // An error notice stays up while the pointer is on it, so its text can be selected.
  notice.addEventListener("mouseenter", () => clearTimeout(noticeTimer));
  notice.addEventListener("mouseleave", () => {
    if (notice.classList.contains("ag-show")) noticeTimer = setTimeout(() => notice.classList.remove("ag-show"), 2500);
  });
  // VS Code shows the canvas in a frame inside its own page, and there (on macOS above all)
  // ⌘/Ctrl+C never reaches the frame's text. Copy the selection ourselves.
  root.addEventListener("keydown", (e) => {
    if (host() !== "vscode" || !(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || e.key.toLowerCase() !== "c") return;
    let text = "";
    if (editor?.cm && editor.cm.dom.contains(e.target)) {
      const st = editor.cm.state;
      text = st.selection.ranges.filter((r) => !r.empty).map((r) => st.sliceDoc(r.from, r.to)).join("\n");
    } else if (!editable(e.target)) text = selectedText();
    if (!text) return;
    e.preventDefault();
    e.stopPropagation();
    copyText(text, "Copied");
  });

  function absolutePath(file) {
    if (/^([A-Za-z]:)?[\\/]/.test(file)) return file;
    const ws = model.get("workspace_path") || "";
    const sep = ws.includes("\\") ? "\\" : "/";
    return ws ? ws.replace(/[\\/]$/, "") + sep + file.split("/").join(sep) : file;
  }

  // ------------------------------------------------------------ Jupyter links
  function jupyterServer() {
    if (inVSCode()) return null;
    let page = null;
    try {
      // In a JupyterLab tab the canvas is a frame served through the Jupyter server: read the page around it.
      const doc = host() === "jupyterlab" ? window.parent.document : document;
      const cfg = doc.getElementById("jupyter-config-data");
      page = cfg ? JSON.parse(cfg.textContent) : null;
    } catch { page = null; }
    const roots = model.get("jupyter_roots") || [];
    if (!page || !roots.length) return null;
    const norm = (b) => (b || "/").replace(/\/?$/, "/");
    const base = norm(page.baseUrl);
    const port = Number(location.port || (location.protocol === "https:" ? 443 : 80));
    const r = roots.find((x) => norm(x.base_url) === base && x.port === port) || roots.find((x) => norm(x.base_url) === base) || roots[0];
    return { base, prefix: r.prefix, notebook: /notebook/i.test(page.appName || "") };
  }

  // file (relative to the workspace) -> path relative to the Jupyter server root
  function serverPath(file) {
    if (/^([A-Za-z]:)?[\\/]/.test(file)) return null; // outside the workspace
    const j = jupyterServer();
    return j ? { j, path: (j.prefix ? `${j.prefix}/` : "") + file } : null;
  }
  const encPath = (p) => p.split("/").map(encodeURIComponent).join("/");

  function jupyterTreeUrl(file) {
    const sp = serverPath(file);
    if (!sp) return null;
    if (sp.j.notebook) return `${location.origin}${sp.j.base}tree/${encPath(sp.path.split("/").slice(0, -1).join("/"))}`;
    // A separate workspace, so the new tab doesn't disturb the layout of this one.
    return `${location.origin}${sp.j.base}lab/workspaces/analysis-graph-files/tree/${encPath(sp.path)}?reset`;
  }

  function jupyterFilesUrl(file, version) {
    const sp = serverPath(file);
    return sp ? `${location.origin}${sp.j.base}files/${encPath(sp.path)}?v=${encodeURIComponent(version || "")}` : null;
  }
  model.on("msg:custom", onCustom);

  // ------------------------------------------------------------ notices
  let noticeTimer;
  function flash(text, level = "info") {
    notice.textContent = text;
    notice.className = `ag-notice ag-show ag-${level}`;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => notice.classList.remove("ag-show"), level === "error" ? 6000 : 2500);
  }

  // ------------------------------------------------------------ wiring
  function sizeRoot() { const hh = model.get("height"); root.style.height = hh > 0 ? `${hh}px` : "100%"; } // 0: fill a tab
  let savingTimer;
  function showSaveState(justSaved) {
    const auto = model.get("autosaving"), err = model.get("save_error");
    saveBtn.style.display = auto ? "none" : "";
    saveBtn.textContent = model.get("graph_path") ? "Save" : "Save as…";
    clearTimeout(savingTimer);
    if (err) {
      saveState.className = "ag-save-state ag-error";
      saveState.textContent = "Not saved";
      saveState.title = `The last change could not be written to the graph file: ${err}`;
    } else if (!auto) {
      saveState.className = "ag-save-state ag-muted";
      saveState.textContent = model.get("graph_path") ? "Autosave off" : "";
      saveState.title = "Changes are kept until you press Save.";
    } else if (justSaved) {
      saveState.className = "ag-save-state ag-saving";
      saveState.textContent = "Saving…";
      savingTimer = setTimeout(() => showSaveState(false), 350);
    } else {
      saveState.className = "ag-save-state ag-saved";
      saveState.textContent = "Saved ✓";
      saveState.title = `Every change is saved to ${model.get("graph_path")} as you make it.`;
    }
  }
  function showPath() { const p = model.get("graph_path"); pathLabel.textContent = p ? p.split(/[\\/]/).pop() : "unsaved"; pathLabel.title = p || "Not saved yet"; }

  const handlers = {
    "change:nodes": () => {
      renderNodes(); renderFiles();
      if (viewingCard() && !model.get("nodes").some((n) => n.id === viewingCard())) { discardArmed = true; closeCode(); } // node removed
      else { renderTabs(); resyncEditor(); }
    },
    "change:edges": () => renderNodes(),
    "change:status": () => { status = model.get("status") || {}; renderNodes(); refreshViewedImage(); },
    "change:files": () => renderFiles(),
    "change:height": sizeRoot,
    "change:graph_path": () => { showPath(); showSaveState(false); },
    "change:autosaving": () => showSaveState(false),
    "change:save_seq": () => showSaveState(true),
    "change:save_error": () => showSaveState(false),
    "change:max_workers": renderWorkers,
    "change:auto_workers": renderWorkers,
    "change:notice": () => { const n = model.get("notice"); if (n?.text) flash(n.text, n.level); },
  };
  for (const [ev, fn] of Object.entries(handlers)) model.on(ev, fn);

  ro.observe(viewport);
  sizeRoot(); showPath(); showSaveState(false); applyView(); renderFiles(); renderNodes();
  const io = new IntersectionObserver(() => scheduleLayout());
  io.observe(root);
  if (document.fonts?.ready) document.fonts.ready.then(scheduleLayout);

  renderWorkers();
  model.send({ type: "status_sync" }); // catch up on card status sent before this view opened

  return () => {
    clearInterval(tick);
    for (const [ev, fn] of Object.entries(handlers)) model.off(ev, fn);
    model.off("msg:custom", onCustom);
    document.removeEventListener("keydown", onEsc, true);
    window.removeEventListener("focus", resyncEditor);
    if (editor?.cm) editor.cm.destroy();
    document.removeEventListener("pointerdown", onDocDown, true);
    document.removeEventListener("keydown", onMenuKey, true);
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
    ro.disconnect();
    io.disconnect();
    stopAdapting();
    stopTips();
  };
}

export default { render };
