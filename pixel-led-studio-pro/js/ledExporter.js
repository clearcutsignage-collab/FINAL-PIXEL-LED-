// EXPERIMENTAL .led writer. LEDEdit's format has no public specification.
// This layout is an assumption and has NOT been verified on T-1000S / T-8000 hardware.
// Calibrate HEADER and encodeFrame() against a real LEDEdit export before relying on it.
import { MODES, portNodes } from './workspace.js';
import { renderNodes } from './timeline.js';

const HEADER = new Uint8Array(0); // assumed: none
const CHANNELS = { RGB: [0, 1, 2], GRB: [1, 0, 2], BRG: [2, 0, 1] };

// Assumed frame: for each pixel slot, one RGB triple per port; short ports are padded black.
function encodeFrame(rgba, ports, slots, order) {
  const out = new Uint8Array(slots * ports.length * 3);
  let o = 0;
  for (let s = 0; s < slots; s++) for (const port of ports) {
    const e = port[s];
    for (const c of CHANNELS[order]) out[o++] = e ? rgba[e.i * 4 + c] : 0;
  }
  return out;
}
export function buildLed(state, program, pitch) {
  const ports = Array.from({ length: MODES[state.mode].ports }, (_, p) => portNodes(state, p));
  const slots = Math.max(...ports.map((p) => p.length));
  const frames = Math.round(program.len * state.fps);
  const parts = [HEADER];
  for (let f = 0; f < frames; f++) parts.push(encodeFrame(renderNodes(state.nodes, program, f / state.fps, pitch), ports, slots, state.order));
  return new Blob(parts, { type: 'application/octet-stream' });
}
