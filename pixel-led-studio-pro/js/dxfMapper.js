// DXF (ASCII) parsing, node placement and hit testing. Output units: mm, Y pointing down.
const arc = (cx, cy, r, a, sweep) => Array.from({ length: 49 }, (_, i) => [cx + r * Math.cos(a + (sweep * i) / 48), cy + r * Math.sin(a + (sweep * i) / 48)]);
function bulged(v, closed) {
  const out = [];
  const count = closed ? v.length : v.length - 1;
  for (let i = 0; i < count; i++) {
    const a = v[i], b = v[(i + 1) % v.length];
    if (!a.b) { out.push([a.x, a.y], [b.x, b.y]); continue; }
    const th = 4 * Math.atan(a.b), dx = b.x - a.x, dy = b.y - a.y, k = 1 / (2 * Math.tan(th / 2));
    const cx = (a.x + b.x) / 2 - dy * k, cy = (a.y + b.y) / 2 + dx * k;
    out.push(...arc(cx, cy, Math.hypot(a.x - cx, a.y - cy), Math.atan2(a.y - cy, a.x - cx), th));
  }
  return out;
}
function spline(deg, knots, pts, weights) {
  const lo = knots[deg], hi = knots[pts.length];
  return Array.from({ length: pts.length * 12 + 1 }, (_, j) => {
    const t = lo + ((hi - lo) * j) / (pts.length * 12);
    let k = deg; while (k < pts.length - 1 && t >= knots[k + 1]) k++;
    const d = Array.from({ length: deg + 1 }, (_, i) => { const w = weights[k - deg + i] ?? 1, p = pts[k - deg + i]; return [p[0] * w, p[1] * w, w]; });
    for (let r = 1; r <= deg; r++) for (let i = deg; i >= r; i--) {
      const l = knots[k - deg + i], a = (t - l) / (knots[i + 1 + k - r] - l || 1);
      d[i] = d[i].map((v, n) => (1 - a) * d[i - 1][n] + a * v);
    }
    return [d[deg][0] / d[deg][2], d[deg][1] / d[deg][2]];
  });
}
export function parseDXF(text) {
  const lines = text.split(/\r?\n/), pairs = [];
  for (let i = 0; i + 1 < lines.length; i += 2) pairs.push([Number(lines[i]), lines[i + 1].trim()]);
  const u = pairs.findIndex((p) => p[1] === '$INSUNITS');
  const scale = { 1: 25.4, 4: 1, 5: 10, 6: 1000 }[u < 0 ? 4 : Number(pairs[u + 1][1])] ?? 1;
  const ents = []; let on = false;
  for (const [c, v] of pairs) {
    if (c === 2 && v === 'ENTITIES') on = true;
    else if (c === 0 && v === 'ENDSEC') on = false;
    else if (on && c === 0) ents.push({ type: v, data: [] });
    else if (on) ents.at(-1)?.data.push([c, v]);
  }
  const paths = [], skipped = new Set(); let poly = null;
  for (const { type, data } of ents) {
    const all = (c) => data.filter((d) => d[0] === c).map((d) => Number(d[1]));
    const one = (c) => all(c)[0] ?? 0, layer = data.find((d) => d[0] === 8)?.[1] ?? '0';
    const push = (pts) => paths.push({ layer, pts });
    if (type === 'LINE') push([[one(10), one(20)], [one(11), one(21)]]);
    else if (type === 'CIRCLE') push(arc(one(10), one(20), one(40), 0, Math.PI * 2));
    else if (type === 'ARC') push(arc(one(10), one(20), one(40), (one(50) * Math.PI) / 180, ((((one(51) - one(50)) % 360) + 360) % 360 * Math.PI) / 180));
    else if (type === 'LWPOLYLINE') {
      const v = [];
      for (const [c, val] of data) { if (c === 10) v.push({ x: +val, y: 0, b: 0 }); if (c === 20) v.at(-1).y = +val; if (c === 42) v.at(-1).b = +val; }
      push(bulged(v, one(70) & 1));
    } else if (type === 'POLYLINE') poly = { layer, closed: one(70) & 1, v: [] };
    else if (type === 'VERTEX') poly?.v.push({ x: one(10), y: one(20), b: one(42) });
    else if (type === 'SEQEND' && poly) { paths.push({ layer: poly.layer, pts: bulged(poly.v, poly.closed) }); poly = null; }
    else if (type === 'SPLINE' && all(10).length) { const ys = all(20); push(spline(one(71), all(40), all(10).map((x, i) => [x, ys[i]]), all(41))); }
    else skipped.add(type);
  }
  // Join touching segments so outlines wire as one run.
  const near = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]) * scale < 0.5;
  const joined = [];
  const rest = paths.filter((p) => p.pts.length > 1);
  while (rest.length) {
    const p = rest.shift();
    for (let i = 0; i < rest.length; i++) {
      const q = rest[i]; if (q.layer !== p.layer) continue;
      const end = p.pts.at(-1);
      if (near(end, q.pts[0])) p.pts.push(...q.pts.slice(1));
      else if (near(end, q.pts.at(-1))) p.pts.push(...q.pts.slice(0, -1).reverse());
      else continue;
      rest.splice(i, 1); i = -1;
    }
    joined.push({ layer: p.layer, pts: p.pts.map(([x, y]) => [x * scale, -y * scale]) });
  }
  return { paths: joined, skipped: [...skipped] };
}
export function place(pts, pitch, count) {
  const seg = pts.slice(1).map((p, i) => Math.hypot(p[0] - pts[i][0], p[1] - pts[i][1]));
  const total = seg.reduce((a, b) => a + b, 0);
  const closed = Math.hypot(pts[0][0] - pts.at(-1)[0], pts[0][1] - pts.at(-1)[1]) < 0.5;
  const n = count || Math.max(1, Math.round(total / pitch) + (closed ? 0 : 1));
  const step = total / Math.max(1, closed ? n : n - 1);
  let i = 0, done = 0;
  return Array.from({ length: n }, (_, k) => {
    const d = k * step;
    while (i < seg.length - 1 && done + seg[i] < d) done += seg[i++];
    const f = seg[i] ? Math.min(1, (d - done) / seg[i]) : 0;
    return { x: pts[i][0] + (pts[i + 1][0] - pts[i][0]) * f, y: pts[i][1] + (pts[i + 1][1] - pts[i][1]) * f };
  });
}
export const inPolygon = (p, poly) => poly.reduce((hit, a, i) => {
  const b = poly[(i + 1) % poly.length];
  return (a.y > p.y) !== (b.y > p.y) && p.x < ((b.x - a.x) * (p.y - a.y)) / (b.y - a.y) + a.x ? !hit : hit;
}, false);
