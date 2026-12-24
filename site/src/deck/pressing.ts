// What is on the record: the grooves of one song, and the traces of having been played.

/** Numbers that look random and are the same for the same words. */
export function dice(words: string): () => number {
  let state = 2166136261;
  for (let k = 0; k < words.length; k++) state = Math.imul(state ^ words.charCodeAt(k), 16777619);
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Loudness along the groove, unrolled: one turn across, the whole side from the edge (row 0) to the middle.
 *
 *  Loud grooves swing wider and scatter more light. At 33⅓ turns a minute a beat comes round at almost the same angle
 *  every turn, so on a real record it draws arms that wind slowly inwards; quiet parts are darker rings. */
export function press(song: string, size = 512): Uint8Array {
  const roll = dice(song), out = new Uint8Array(size * size * 2), turns = 128;
  const beats = roll() < 0.5 ? 3 : 4, drift = (0.012 + roll() * 0.03) * (roll() < 0.5 ? -1 : 1), swing = roll();
  const parts: { to: number; loud: number; beat: number }[] = [];
  for (let at = 0; at < 1;) {
    at += 0.05 + roll() * 0.12;
    parts.push({ to: at, loud: parts.length && roll() < 0.24 ? 0.12 + roll() * 0.16 : 0.45 + roll() * 0.5, beat: 0.45 + roll() * 0.55 });
  }
  const grain = Array.from({ length: 4096 }, roll), cells = 20;
  /** Changes slowly around the turn, and from one groove to the next. */
  const hair = (row: number, at: number): number => {
    const k = Math.floor(at * cells), t = at * cells - k, u = t * t * (3 - 2 * t), of = (q: number): number => grain[(row * 61 + (q % cells) * 17) & 4095]!;
    return of(k) * (1 - u) + of(k + 1) * u;
  };
  const hum = Array.from({ length: turns + 2 }, () => 0.72 + roll() * 0.28);
  for (let row = 0, part = 0; row < size; row++) {
    const at = row / size;
    while (at > parts[part]!.to) part++;
    const { loud, beat } = parts[part]!, edge = Math.min(1, (parts[part]!.to - at) * 160, part ? (at - parts[part - 1]!.to) * 160 : 1);
    for (let column = 0; column < size; column++) {
      const turned = at * turns + column / size, k = Math.floor(turned);
      const phase = turned * (beats + drift), on = phase - Math.floor(phase), off = (phase * 2 + 0.5 + swing * 0.1) % 1;
      const hit = Math.exp(-on * 6) + 0.35 * Math.exp(-off * 9);
      const level = loud * hum[k]! * (0.34 + 1.25 * beat * hit) * (0.85 + 0.3 * hair(k, column / size));
      const q = (row * size + column) * 2;
      out[q] = Math.min(255, 255 * level * (0.35 + 0.65 * Math.max(0, edge)));
      out[q + 1] = 255 * hair(row + 1500, column / size);
    }
  }
  return out;
}

/** Dust and lint (red), hairline scratches and the letters scratched into the run-out (green), finger marks (blue). */
export function wear(size: number, words: string): HTMLCanvasElement {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = size;
  const c = canvas.getContext('2d')!, roll = dice('this copy'), unit = size / 3.04;
  c.fillStyle = '#000';
  c.fillRect(0, 0, size, size);
  c.translate(size / 2, size / 2);
  c.scale(unit, unit);
  c.globalCompositeOperation = 'lighter';
  const spot = (): [number, number] => { const a = roll() * 6.2832, r = Math.sqrt(roll()) * 1.5; return [Math.cos(a) * r, Math.sin(a) * r]; };
  for (let k = 0; k < 9; k++) { // finger marks, near the edge where it is held
    const a = roll() * 6.2832, r = 1.12 + roll() * 0.3, x = Math.cos(a) * r, y = Math.sin(a) * r, w = 0.05 + roll() * 0.09;
    const g = c.createRadialGradient(x, y, 0, x, y, w);
    g.addColorStop(0, `rgb(0 0 ${90 + roll() * 110})`); g.addColorStop(0.7, 'rgb(0 0 50)'); g.addColorStop(1, 'rgb(0 0 0)');
    c.fillStyle = g;
    c.fillRect(x - w, y - w, 2 * w, 2 * w);
  }
  c.lineCap = 'round';
  for (let k = 0; k < 170; k++) { // from sleeves: long, thin, almost straight
    const [x, y] = spot(), a = roll() * 6.2832, l = 0.05 + roll() ** 3 * 0.9, bow = (roll() - 0.5) * 0.12;
    c.strokeStyle = `rgb(0 ${20 + roll() ** 2 * 150} 0)`;
    c.lineWidth = (0.5 + roll() * 0.8) / unit;
    c.beginPath();
    c.moveTo(x, y);
    c.quadraticCurveTo(x + Math.cos(a) * l * 0.5 - Math.sin(a) * bow, y + Math.sin(a) * l * 0.5 + Math.cos(a) * bow, x + Math.cos(a) * l, y + Math.sin(a) * l);
    c.stroke();
  }
  for (const [a, r, l, w] of [[0.4, 0.78, 0.62, 2.2], [2.7, 1.02, 0.4, 1.7], [4.5, 0.9, 0.52, 1.9]] as const) { // three that everyone remembers
    const x = Math.cos(a) * r, y = Math.sin(a) * r, b = a + 0.5 + roll() * 0.5;
    c.strokeStyle = 'rgb(0 235 0)';
    c.lineWidth = w / unit * (size / 2048);
    c.beginPath(); c.moveTo(x, y); c.quadraticCurveTo(x + Math.cos(b) * l * 0.5, y + Math.sin(b) * l * 0.55, x + Math.cos(b + 0.2) * l, y + Math.sin(b + 0.2) * l); c.stroke();
  }
  for (let k = 0; k < 90; k++) { // from needles: arcs around the middle
    const r = 0.62 + roll() * 0.84, a = roll() * 6.2832;
    c.strokeStyle = `rgb(0 ${15 + roll() * 70} 0)`;
    c.lineWidth = 0.7 / unit;
    c.beginPath(); c.arc(0, 0, r, a, a + 0.1 + roll() * 0.9); c.stroke();
  }
  for (let k = 0; k < 320; k++) { // dust
    const [x, y] = spot(), r = (0.35 + roll() ** 6 * 2.4) / unit * (size / 2048);
    c.fillStyle = `rgb(${60 + roll() * 195} 0 0)`;
    c.beginPath(); c.arc(x, y, r, 0, 6.2832); c.fill();
  }
  for (let k = 0; k < 16; k++) { // lint
    const [x, y] = spot(), l = 0.02 + roll() * 0.05, a = roll() * 6.2832, b = a + (roll() - 0.5) * 3;
    c.strokeStyle = `rgb(${120 + roll() * 110} 0 0)`;
    c.lineWidth = 1 / unit;
    c.beginPath(); c.moveTo(x, y); c.quadraticCurveTo(x + Math.cos(a) * l, y + Math.sin(a) * l, x + Math.cos(b) * l * 1.4, y + Math.sin(b) * l * 1.4); c.stroke();
  }
  c.fillStyle = 'rgb(0 210 0)';
  c.textAlign = 'center';
  [...words].forEach((letter, k) => {
    c.save();
    c.rotate(0.9 + k * 0.062 + roll() * 0.008);
    c.translate(0, -0.552 + roll() * 0.004);
    c.scale(0.001, 0.001);
    c.font = '500 38px ui-monospace, Menlo, monospace';
    c.fillText(letter, 0, 13);
    c.restore();
  });
  return canvas;
}
