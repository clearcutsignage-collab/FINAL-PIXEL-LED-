import { MODES, newProject, newProgram, problems, portNodes } from './workspace.js';
import { parseDXF, place, inPolygon } from './dxfMapper.js';
import { renderNodes } from './timeline.js';
import { EFFECTS } from './effects.js';
import { buildLed } from './ledExporter.js';
import { record, download } from './exporter.js';

const $ = (q) => document.querySelector(q), view = $('#view'), g = view.getContext('2d');
let s = newProject('t1000'), sel = new Set(), past = [], saved = JSON.stringify(s);
let t = 0, playing = false, last = 0, drag = null, cam = { k: 1, x: 40, y: 40 }, busy = false;
const say = (m) => { $('#status').textContent = m; };
const prog = () => s.programs[s.cur];
const pitch = () => Math.max(1, +$('#pitch').value || 15);
const esc = (v) => String(v).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
const options = (list) => list.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
const groups = () => [...new Set(s.nodes.flatMap((n) => n.z))];
const node = (p, path = 'manual') => ({ x: p.x, y: p.y, port: +$('#port').value || 0, path, z: [] });

function commit() {
  const now = JSON.stringify(s);
  if (now !== saved) { past.push(saved); if (past.length > 40) past.shift(); saved = now; }
  sync();
}
function sync() {
  $('#info').textContent = `${MODES[s.mode].label}: ${s.nodes.length} / ${MODES[s.mode].max} pixels, ${sel.size} selected`;
  const port = $('#port').value;
  $('#port').innerHTML = Array.from({ length: MODES[s.mode].ports }, (_, i) => `<option value="${i}">Port ${i + 1} (${portNodes(s, i).length})</option>`).join('');
  if (+port < MODES[s.mode].ports) $('#port').value = port || 0;
  $('#pick').innerHTML = '<option value="">Choose…</option>' + [...new Set(s.nodes.map((n) => n.path))].map((p) => `<option value="p:${esc(p)}">${esc(p)}</option>`).join('') + groups().map((z) => `<option value="g:${esc(z)}">Group: ${esc(z)}</option>`).join('');
  $('#tgroup').innerHTML = options(['All', ...groups()]);
  $('#prog').innerHTML = s.programs.map((p, i) => `<option value="${i}">${esc(p.name)}</option>`).join('');
  $('#prog').value = s.cur; $('#len').value = prog().len; $('#scrub').max = prog().len;
  for (const k of ['order', 'chip', 'fps']) $(`#${k}`).value = s[k];
  const L = prog().len;
  $('#tracks').innerHTML = prog().tracks.map((tr, i) => `<div class="track"><span>${esc(tr.group)}: ${esc(tr.fx)}</span><div class="lane"><div class="block" data-i="${i}" style="left:${(tr.start / L) * 100}%;width:${((tr.end - tr.start) / L) * 100}%">${tr.start.toFixed(1)}–${tr.end.toFixed(1)}s</div></div><button data-del="${i}">Remove</button></div>`).join('');
}
function fit() {
  if (!s.nodes.length) { cam = { k: 1, x: 40, y: 40 }; return; }
  const xs = s.nodes.map((n) => n.x), ys = s.nodes.map((n) => n.y), x0 = Math.min(...xs), y0 = Math.min(...ys);
  cam.k = Math.min(920 / (Math.max(...xs) - x0 || 1), 480 / (Math.max(...ys) - y0 || 1), 8);
  cam.x = 40 - x0 * cam.k; cam.y = 40 - y0 * cam.k;
}
function paint(ctx, time, overlay) {
  const rgb = renderNodes(s.nodes, prog(), time, pitch()), r = Math.max(2, pitch() * cam.k * 0.3);
  ctx.fillStyle = '#000'; ctx.fillRect(0, 0, view.width, view.height);
  const at = (n) => [n.x * cam.k + cam.x, n.y * cam.k + cam.y];
  const dot = (n, rad) => { ctx.beginPath(); ctx.arc(...at(n), rad, 0, 7); };
  s.nodes.forEach((n, i) => {
    const lit = rgb[i * 4] + rgb[i * 4 + 1] + rgb[i * 4 + 2] > 0;
    if (!lit && !overlay) return;
    ctx.fillStyle = lit ? `rgb(${rgb[i * 4]},${rgb[i * 4 + 1]},${rgb[i * 4 + 2]})` : '#333'; dot(n, r); ctx.fill();
    if (overlay && sel.has(i)) { ctx.strokeStyle = '#fff'; dot(n, r + 2); ctx.stroke(); }
  });
  if (!overlay || !$('#wiring').checked) return;
  ctx.font = '10px sans-serif';
  for (let p = 0; p < MODES[s.mode].ports; p++) {
    const run = portNodes(s, p); if (!run.length) continue;
    ctx.strokeStyle = `hsl(${p * 45} 90% 60% / .6)`; ctx.beginPath(); run.forEach((e) => ctx.lineTo(...at(e.n))); ctx.stroke();
    ctx.fillStyle = '#fff';
    run.forEach((e, k) => { if (k === 0 || k === run.length - 1 || r > 6 || k % 10 === 9) ctx.fillText(k ? String(k + 1) : `P${p + 1} IN 1`, at(e.n)[0] + r, at(e.n)[1] - r); });
  }
}
function loop(now) {
  if (playing) {
    t += (now - last) / 1000;
    if (t >= prog().len) { if ($('#loop').checked) t %= prog().len; else { t = 0; playing = false; $('#play').textContent = 'Play'; } }
    $('#scrub').value = t;
  }
  last = now;
  if (!busy) paint(g, t, true);
  $('#time').textContent = `${t.toFixed(2)}s`;
  requestAnimationFrame(loop);
}

const point = (e) => {
  const b = view.getBoundingClientRect();
  return { x: (((e.clientX - b.left) * view.width) / b.width - cam.x) / cam.k, y: (((e.clientY - b.top) * view.height) / b.height - cam.y) / cam.k };
};
const hit = (p) => s.nodes.findIndex((n) => Math.hypot(n.x - p.x, n.y - p.y) * cam.k < Math.max(6, pitch() * cam.k * 0.4));
view.onpointerdown = (e) => {
  const p = point(e), i = hit(p), tool = $('#tool').value;
  view.setPointerCapture(e.pointerId);
  drag = { from: p, last: p, path: [p], lasso: e.altKey, add: e.shiftKey };
  if (tool === 'add') s.nodes.push(node(p));
  if (tool === 'erase' && i >= 0) { s.nodes.splice(i, 1); sel.clear(); }
};
view.onpointermove = (e) => {
  if (!drag) return;
  const p = point(e), tool = $('#tool').value;
  if (tool === 'move') sel.forEach((i) => { s.nodes[i].x += p.x - drag.last.x; s.nodes[i].y += p.y - drag.last.y; });
  if (tool === 'erase') { const i = hit(p); if (i >= 0) { s.nodes.splice(i, 1); sel.clear(); } }
  drag.last = p; drag.path.push(p);
};
view.onpointerup = (e) => {
  if (!drag) return;
  const a = drag.from, b = point(e), tool = $('#tool').value;
  if (tool === 'line') s.nodes.push(...place([[a.x, a.y], [b.x, b.y]], pitch()).map((p) => node(p)));
  if (tool === 'select') {
    const click = Math.hypot(b.x - a.x, b.y - a.y) * cam.k < 4;
    if (!drag.add) sel.clear();
    if (click) { const i = hit(b); if (i >= 0 && !sel.delete(i)) sel.add(i); }
    else s.nodes.forEach((n, i) => {
      if (drag.lasso ? inPolygon(n, drag.path) : n.x >= Math.min(a.x, b.x) && n.x <= Math.max(a.x, b.x) && n.y >= Math.min(a.y, b.y) && n.y <= Math.max(a.y, b.y)) sel.add(i);
    });
  }
  drag = null; commit();
};

// Wiring order is simply the order of s.nodes, filtered by port.
const OPS = {
  port: () => sel.forEach((i) => { s.nodes[i].port = +$('#port').value; }),
  group: () => { const name = $('#gname').value.trim(); if (!name || !sel.size) return say('Select pixels and type a group name.'); s.nodes.forEach((n, i) => { n.z = n.z.filter((z) => z !== name); if (sel.has(i)) n.z.push(name); }); },
  delete: () => { s.nodes = s.nodes.filter((_, i) => !sel.has(i)); sel.clear(); },
  reverse: () => { const ids = [...sel].sort((a, b) => a - b), rev = ids.map((i) => s.nodes[i]).reverse(); ids.forEach((i, k) => { s.nodes[i] = rev[k]; }); },
  start: () => {
    if (sel.size !== 1) return say('Select exactly one pixel to start from.');
    const first = s.nodes[[...sel][0]], ids = s.nodes.map((_, i) => i).filter((i) => s.nodes[i].port === first.port && s.nodes[i].path === first.path);
    const run = ids.map((i) => s.nodes[i]), k = run.indexOf(first);
    [...run.slice(k), ...run.slice(0, k)].forEach((n, j) => { s.nodes[ids[j]] = n; }); sel.clear();
  },
  first: () => reorder(true), last: () => reorder(false),
};
function reorder(front) {
  const a = s.nodes.filter((_, i) => sel.has(i)), b = s.nodes.filter((_, i) => !sel.has(i));
  s.nodes = front ? [...a, ...b] : [...b, ...a]; sel = new Set(a.map((n) => s.nodes.indexOf(n)));
}
document.querySelectorAll('[data-op]').forEach((el) => { el.onclick = () => { OPS[el.dataset.op](); commit(); }; });
$('#pick').onchange = (e) => {
  const v = e.target.value, key = v.slice(2);
  sel = new Set(s.nodes.map((_, i) => i).filter((i) => (v[0] === 'p' ? s.nodes[i].path === key : s.nodes[i].z.includes(key)))); sync();
};
$('#dxf').onchange = async (e) => {
  const file = e.target.files[0]; if (!file) return;
  e.target.value = '';
  try {
    const { paths, skipped } = parseDXF(await file.text());
    if (!paths.length) throw new Error('No usable paths. Export as ASCII DXF and convert text to curves.');
    const stamp = s.nodes.length;
    paths.forEach((p, i) => s.nodes.push(...place(p.pts, pitch(), +$('#count').value).map((q) => node(q, `${p.layer} #${stamp + i + 1}`))));
    fit(); commit();
    say(`Imported ${paths.length} paths.${skipped.length ? ` Skipped: ${skipped.join(', ')}.` : ''}`);
  } catch (err) { say(`Could not import: ${err.message}`); }
};
$('#new').onchange = (e) => {
  const mode = e.target.value; e.target.value = '';
  if (mode && confirm('Start a new workspace? Unsaved work will be lost.')) { s = newProject(mode); sel.clear(); past = []; saved = JSON.stringify(s); t = 0; fit(); sync(); }
};
for (const k of ['order', 'chip', 'fps']) $(`#${k}`).onchange = (e) => { s[k] = k === 'fps' ? +e.target.value : e.target.value; commit(); };
$('#prog').onchange = (e) => { s.cur = +e.target.value; t = 0; commit(); };
$('#addprog').onclick = () => { if (s.programs.length >= 16) return say('Controllers hold up to 16 programs.'); s.programs.push(newProgram(s.programs.length + 1)); s.cur = s.programs.length - 1; commit(); };
$('#len').onchange = (e) => { const p = prog(); p.len = Math.max(1, Math.min(120, +e.target.value || 10)); p.tracks.forEach((tr) => { tr.end = Math.min(tr.end, p.len); tr.start = Math.min(tr.start, Math.max(0, tr.end - 0.2)); }); commit(); };
$('#fx').innerHTML = options(Object.keys(EFFECTS));
$('#addtrack').onclick = () => { prog().tracks.push({ group: $('#tgroup').value, fx: $('#fx').value, colors: [$('#c1').value, $('#c2').value], speed: 1, start: 0, end: prog().len }); commit(); };
$('#tracks').onclick = (e) => { if (e.target.dataset.del !== undefined) { prog().tracks.splice(+e.target.dataset.del, 1); commit(); } };
$('#tracks').onpointerdown = (e) => {
  const el = e.target.closest('.block'); if (!el) return;
  const tr = prog().tracks[el.dataset.i], L = prog().len, w = el.parentElement.clientWidth, x = e.clientX;
  const resize = e.offsetX > el.clientWidth - 4, { start, end } = tr;
  const move = (ev) => {
    const d = ((ev.clientX - x) / w) * L;
    if (resize) tr.end = Math.max(start + 0.2, Math.min(L, end + d));
    else { tr.start = Math.max(0, Math.min(L - (end - start), start + d)); tr.end = tr.start + end - start; }
    el.style.left = `${(tr.start / L) * 100}%`; el.style.width = `${((tr.end - tr.start) / L) * 100}%`;
  };
  window.addEventListener('pointermove', move);
  window.addEventListener('pointerup', () => { window.removeEventListener('pointermove', move); commit(); }, { once: true });
};
$('#play').onclick = () => { playing = !playing; $('#play').textContent = playing ? 'Pause' : 'Play'; };
$('#scrub').oninput = (e) => { t = +e.target.value; };
$('#undo').onclick = () => { if (!past.length) return; saved = past.pop(); s = JSON.parse(saved); sel.clear(); sync(); };
$('#save').onclick = () => download(new Blob([saved], { type: 'application/json' }), 'led-mapping.json');
$('#load').onchange = async (e) => {
  const file = e.target.files[0]; if (!file) return;
  e.target.value = '';
  try {
    const d = JSON.parse(await file.text());
    if (d.v !== 2 || !MODES[d.mode] || !Array.isArray(d.nodes)) throw new Error('not a mapping project');
    s = d; sel.clear(); past = []; saved = JSON.stringify(s); fit(); sync();
  } catch (err) { say(`Could not load: ${err.message}`); }
};
$('#led').onclick = () => {
  const bad = problems(s); if (bad.length) return say(bad.join(' '));
  download(buildLed(s, prog(), pitch()), `untested_${String(s.cur).padStart(2, '0')}_1.led`);
  say('Experimental file saved. Its format is not verified for any controller.');
};
$('#video').onclick = async () => {
  if (busy) return;
  busy = true;
  try { await record({ canvas: view, duration: prog().len, fps: s.fps, format: 'webm', loop: false, render: (time) => paint(g, time, false), onProgress: (p) => say(`Recording ${Math.round(p * 100)}%. Keep this window visible.`) }); say('Video saved.'); }
  catch (err) { say(err.message); }
  busy = false;
};
sync(); requestAnimationFrame(loop);
