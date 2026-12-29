// Program queue: decides which looks are on screen at time t.
export const totalDuration = (list) => list.reduce((a, p) => a + p.dur, 0);

/** Returns [{look, weight}]; two entries during a crossfade into the next program. */
export function framesAt(list, t, trans) {
  const total = totalDuration(list);
  let x = ((t % total) + total) % total, i = 0;
  while (x >= list[i].dur) x -= list[i++].dur;
  const p = list[i], f = Math.min(trans, p.dur), left = p.dur - x;
  if (list.length < 2 || left >= f) return [{ look: p, weight: 1 }];
  const k = left / f, next = list[(i + 1) % list.length];
  return [{ look: p, weight: k }, { look: next, weight: 1 - k }];
}

// ---- Mapping suite: multi-layer tracks over pixel groups ----
import { paintLayer } from './effects.js';
/** RGB per node at time t. Later tracks draw over earlier ones. */
export function renderNodes(nodes, program, t, pitch) {
  const buf = new Uint8ClampedArray(nodes.length * 4);
  if (!nodes.length) return buf;
  const x0 = Math.min(...nodes.map((n) => n.x)), y0 = Math.min(...nodes.map((n) => n.y));
  const cells = nodes.map((n) => ({ x: Math.round((n.x - x0) / pitch), y: Math.round((n.y - y0) / pitch) }));
  const w = 1 + Math.max(...cells.map((c) => c.x)), h = 1 + Math.max(...cells.map((c) => c.y));
  for (const tr of program.tracks) {
    if (t < tr.start || t >= tr.end) continue;
    const ids = nodes.map((_, i) => i).filter((i) => tr.group === 'All' || nodes[i].z.includes(tr.group));
    const pixels = ids.map((i, s) => ({ i, ...cells[i], k: cells[i].y * w + cells[i].x, u: cells[i].x / w, v: cells[i].y / h, s, len: ids.length }));
    paintLayer(buf, pixels, { fx: tr.fx, colors: tr.colors, speed: tr.speed, scale: 1, dir: 'forward', bright: 1 }, t - tr.start, w, h);
  }
  return buf;
}
