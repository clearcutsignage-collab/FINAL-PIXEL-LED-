export const MODES = {
  t1000: { label: 'T-1000S (1 port)', ports: 1, max: 2048 },
  t8000: { label: 'T-8000 (8 ports)', ports: 8, max: 8192 },
};
export const newProgram = (n) => ({ name: `Program ${n}`, len: 10, tracks: [] });
export const newProject = (mode) => ({ v: 2, mode, nodes: [], programs: [newProgram(1)], cur: 0, order: 'RGB', chip: 'WS2811', fps: 25, script: '' });
export const portNodes = (s, port) => s.nodes.map((n, i) => ({ n, i })).filter((e) => e.n.port === port);
export function problems(s) {
  const m = MODES[s.mode], out = [];
  if (!s.nodes.length) out.push('Add some pixels first.');
  if (s.nodes.length > m.max) out.push(`${s.nodes.length} pixels exceeds the ${m.max} limit.`);
  if (s.nodes.some((n) => n.port >= m.ports)) out.push('Some pixels are on a port this controller does not have.');
  return out;
}
