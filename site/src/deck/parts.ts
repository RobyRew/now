// Every piece of the deck: its shape, where it belongs, and what it is made of.
import { along, ARM, DECK, PARKED, PLATTER, RECORD, TUBE } from './geometry';
import { lay, layZ, move, mul, turn, type Mat, type Vec } from './maths';
import { block, curve, lathe, tube, type Mesh } from './mesh';
import type { Look } from './shaders';

/** What a piece moves with: nothing, the platter, the arm sideways, the arm up and down as well, the cue lever. */
export type Group = 'deck' | 'spin' | 'yaw' | 'pitch' | 'lever';
export interface Part { look: Look; group: Group; mesh: Mesh; at: Mat; base: Vec; metal: number; rough: number; pattern: number }
interface Stuff { base: Vec; metal: number; rough: number; pattern?: number }

const CHROME: Stuff = { base: [0.86, 0.865, 0.875], metal: 1, rough: 0.09 };
const SATIN: Stuff = { base: [0.7, 0.71, 0.72], metal: 1, rough: 0.34 };
const GRIP: Stuff = { ...SATIN, rough: 0.28, pattern: 1 };
const BLACK: Stuff = { base: [0.014, 0.014, 0.016], metal: 0, rough: 0.36, pattern: 8 };
const GLOSS: Stuff = { base: [0.012, 0.012, 0.013], metal: 0, rough: 0.14 };
const RUBBER: Stuff = { base: [0.012, 0.012, 0.012], metal: 0, rough: 0.75 };
const RED: Stuff = { base: [2.6, 0.16, 0.05], metal: 0, rough: 0.5, pattern: 4 };
const still = move(0, 0, 0);

export const STROBE: Vec = [-1.29, 0.105, 1.25];

export function parts(): Part[] {
  const all: Part[] = [];
  const add = (look: Look, group: Group, mesh: Mesh, at: Mat = still, stuff: Stuff = SATIN): void =>
    void all.push({ look, group, mesh, at, base: stuff.base, metal: stuff.metal, rough: stuff.rough, pattern: stuff.pattern ?? 0 });
  const [px, py, pz] = ARM.pivot;

  // ── the arm, moving up and down (origin: its pivot; x towards the needle, z towards the spindle) ──
  add('part', 'pitch', tube(curve(TUBE), 0.045, 32), still, CHROME);
  add('part', 'pitch', lathe([[0, 0.2], [0.05, 0.2], [0.066, 0.185], [0.074, 0.06], [0.074, -0.07], [0.06, -0.085], [0, -0.085]], 40), lay(), CHROME);
  add('part', 'pitch', lathe([[0, 0.1], [0.05, 0.1], [0.058, 0.092], [0.058, -0.092], [0.05, -0.1], [0, -0.1]], 40), layZ(), SATIN);
  add('part', 'pitch', lathe([[0.034, -0.08], [0.034, -0.72], [0.026, -0.735], [0, -0.735]], 28), lay(), CHROME);
  add('part', 'pitch', lathe([[0.034, -0.27], [0.15, -0.27], [0.158, -0.278], [0.158, -0.335], [0.034, -0.335]], 72), mul(lay(), move(0, 0, 0)), { ...BLACK, pattern: 0 });
  add('part', 'pitch', lathe([[0.034, -0.34], [0.158, -0.34], [0.17, -0.352], [0.17, -0.46]], 72), lay(), SATIN);
  add('part', 'pitch', lathe([[0.172, -0.46], [0.172, -0.565]], 96), lay(), GRIP);
  add('part', 'pitch', lathe([[0.17, -0.565], [0.17, -0.6], [0.155, -0.618], [0.034, -0.618]], 72), lay(), SATIN);
  const head = mul(move(ARM.length, 0, 0), turn(ARM.bend));
  add('part', 'pitch', lathe([[0.03, -0.27], [0.05, -0.27], [0.058, -0.28], [0.058, -0.4], [0.05, -0.412], [0.03, -0.412]], 48), mul(head, lay()), GRIP);
  add('part', 'pitch', block(0.195, 0.08, 0.03, -0.044, -0.022, 0.006), mul(head, move(-0.095, 0, 0)), { base: [0.78, 0.785, 0.79], metal: 1, rough: 0.24, pattern: 3 });
  for (const z of [-0.05, 0.05]) add('part', 'pitch', lathe([[0, -0.004], [0.014, -0.004], [0.018, -0.009], [0.018, -0.022]], 20), mul(head, move(0.035, 0, z)), CHROME);
  add('part', 'pitch', block(0.09, 0.068, 0.012, -0.185, -0.045, 0.008), mul(head, move(-0.03, 0, 0)), { ...GLOSS, pattern: 7 });
  add('part', 'pitch', block(0.05, 0.045, 0.01, -0.212, -0.18, 0.006), mul(head, move(0.0, 0, 0)), GLOSS);
  add('part', 'pitch', tube([[-0.05, -0.2, 0], [-0.002, -ARM.drop + 0.004, 0], [0, -ARM.drop - 0.004, 0]], (t) => 0.007 - 0.005 * t, 12), head, CHROME);
  add('part', 'pitch', tube(curve([[-0.03, -0.034, -0.06], [-0.02, -0.036, -0.12], [0.0, -0.02, -0.18], [0.03, 0.02, -0.225]]), (t) => 0.013 - 0.004 * t, 14), head, CHROME);

  // ── the arm's bearing, turning sideways ──
  add('part', 'yaw', lathe([[0, -0.1], [0.125, -0.1], [0.14, -0.115], [0.14, -0.185]], 56), still, SATIN);
  for (const z of [-0.128, 0.128]) {
    add('part', 'yaw', block(0.055, 0.02, 0.014, -0.11, 0.07, 0.008), move(0, 0, z), SATIN);
    add('part', 'yaw', lathe([[0, 0.012], [0.02, 0.012], [0.026, 0.006], [0.026, -0.012], [0.02, -0.018], [0, -0.018]], 24), mul(move(0, 0, z * 1.17), layZ()), CHROME);
  }

  // ── what stands still ──
  const base = move(px, 0, pz);
  add('part', 'deck', lathe([[0, 0.05], [0.335, 0.05], [0.348, 0.038], [0.348, 0]], 96), base, BLACK);
  add('part', 'deck', lathe([[0.2, 0.152], [0.25, 0.152], [0.264, 0.14]], 80), base, SATIN);
  add('part', 'deck', lathe([[0.266, 0.14], [0.266, 0.06]], 96), base, GRIP);
  add('part', 'deck', lathe([[0, 0.232], [0.16, 0.232], [0.172, 0.22], [0.172, 0.15]], 64), base, BLACK);
  add('part', 'deck', lathe([[0, 0.12], [0.044, 0.12], [0.052, 0.112], [0.052, 0.05]], 40), move(px + 0.17, 0, pz + 0.245), GRIP); // anti-skating
  const rest = mul(base, turn(PARKED));
  add('part', 'deck', block(0.2, 0.035, 0.03, 0.05, 0.075, 0.008), mul(rest, move(0.46, 0, -0.02)), BLACK);
  add('part', 'deck', lathe([[0, 0.36], [0.02, 0.36], [0.026, 0.352], [0.026, 0.06]], 24), mul(rest, move(0.6, 0, 0)), CHROME);
  add('part', 'deck', tube(Array.from({ length: 15 }, (_, k): Vec => { const a = -0.15 + (k / 14) * (Math.PI + 0.3); return [0.6, py + 0.012 - Math.sin(a) * 0.066, Math.cos(a) * 0.066]; }), 0.014, 14), rest, RUBBER);
  add('part', 'deck', tube(curve([[0.33, 0.1, 0.16], [0.36, 0.31, 0.13], [0.36, 0.345, 0.05], [0.36, 0.345, -0.1]]), 0.013, 12), mul(base, turn(PARKED + 0.35)), BLACK); // the lift's bridge

  add('part', 'deck', lathe([[0, 0.3], [0.014, 0.298], [0.028, 0.284], [0.036, 0.258], [0.036, 0.14]], 40), still, CHROME);
  const well = move(-px, 0, pz);
  add('part', 'deck', lathe([[0.03, 0.022], [0.031, 0.05], [0.045, 0.062], [0.1, 0.066], [0.118, 0.056], [0.15, 0.056], [0.16, 0.066], [0.178, 0.064], [0.19, 0.05], [0.19, 0.0]], 96), well, { ...CHROME, rough: 0.16 });
  add('part', 'deck', lathe([[0, 0.022], [0.031, 0.022]], 24), well, RUBBER);
  add('part', 'deck', lathe([[0.19, 0.003], [0.226, 0.003], [0.232, 0]], 96), well, RUBBER);
  add('part', 'deck', block(0.165, 0.165, 0.03, 0, 0.034, 0.008), move(-1.9, 0, 1.4), { ...SATIN, pattern: 6 });
  add('part', 'deck', block(0.19, 0.19, 0.045, 0, 0.004, 0.002), move(-1.9, 0, 1.4), RUBBER);
  for (const x of [-1.55, -1.37]) add('part', 'deck', block(0.062, 0.042, 0.014, 0, 0.026, 0.006), move(x, 0, 1.52), SATIN);
  add('part', 'deck', lathe([[0, 0.012], [0.01, 0.01], [0.014, 0]], 16), move(-1.55, 0, 1.43), RED);
  add('part', 'deck', lathe([[0, 0.2], [0.05, 0.2], [0.068, 0.184], [0.072, 0.02], [0.082, 0.008], [0.082, 0]], 56), move(STROBE[0], 0, STROBE[2]), SATIN);
  add('part', 'deck', lathe([[0, 0.014], [0.02, 0.01], [0.03, 0]], 24), mul(move(STROBE[0] + 0.05, 0.1, STROBE[2] - 0.05), turn(-0.77), lay()), RED);
  add('part', 'deck', block(0.11, 0.52, 0.02, 0, 0.008, 0.003), move(2.03, 0, 1.03), { ...GLOSS, rough: 0.3, pattern: 5 });
  add('part', 'deck', block(0.072, 0.045, 0.014, 0.008, 0.062, 0.012), move(2.03, 0, 1.03), SATIN);
  for (const x of [-1, 1]) for (const z of [-1, 1]) add('part', 'deck', lathe([[0.25, DECK.bottom], [0.26, DECK.bottom - 0.02], [0.24, DECK.ground]], 40), move(x * 1.8, 0, z * 1.38), RUBBER);

  // The cue lever turns around a pin on the base.
  add('part', 'deck', lathe([[0, 0.142], [0.018, 0.142], [0.024, 0.136], [0.024, 0.05]], 24), move(px + 0.27, 0, pz + 0.13), CHROME);
  add('part', 'lever', tube(curve([[0, 0, 0], [0.0, 0.03, 0.1], [0.02, 0.06, 0.24]]), 0.012, 12), still, CHROME);
  add('part', 'lever', tube([[0.02, 0.06, 0.23], [0.026, 0.072, 0.33]], (t) => 0.021 - 0.003 * t, 14), still, RUBBER);

  // ── the record and what it lies on ──
  const rings = [0.03, 0.09, 0.17, 0.3, 0.42, 0.485, 0.5, 0.56, 0.62, 0.75, 0.9, 1.05, 1.2, 1.32, 1.42, 1.46, 1.476, 1.488, 1.496, 1.5];
  const lift = (r: number): number => RECORD.top + (r <= 0.5 ? 0.004 : r > 1.455 && r < 1.49 ? 0.006 * Math.sin(((r - 1.455) / 0.035) * Math.PI) : r >= 1.49 ? -0.9 * (r - 1.49) ** 2 * 100 : 0);
  add('record', 'spin', lathe([...rings.map((r): [number, number] => [r, lift(r)]), [1.5, RECORD.base], [1.45, RECORD.base - 0.002]], 240));
  add('light', 'spin', lathe([...rings.filter((r) => r < 1.495).map((r): [number, number] => [r === 0.03 ? 0 : r, lift(r)]), [1.56, RECORD.top]], 240)); // a little wider than the record, for the layers of light on it
  add('bare', 'deck', lathe([[0, RECORD.top], [1.465, RECORD.top]], 160));
  add('part', 'deck', lathe([[1.36, 0.158], [1.515, 0.158], [1.52, PLATTER.top]], 160), still, RUBBER);
  add('platter', 'deck', lathe([[1.5, PLATTER.top], [PLATTER.flat, PLATTER.top], [PLATTER.foot, PLATTER.low], [PLATTER.foot, -0.02]], 240));
  add('wood', 'deck', block(DECK.x, DECK.z, DECK.corner, DECK.bottom, 0, 0.034, 12));
  add('table', 'deck', { p: [-6, DECK.ground, -6, 6, DECK.ground, -6, -6, DECK.ground, 6, 6, DECK.ground, 6], n: [0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1, 0], i: [0, 1, 2, 2, 1, 3] });
  return all;
}

/** The arm for the rays, as capsules: both ends, radius, how much light it gives back. */
export const ARM_CAPSULES: [Vec, Vec, number, number][] = [
  [[-0.72, 0, 0], [0.1, 0, 0], 0.036, 0.7], [[-0.56, 0, 0], [-0.38, 0, 0], 0.165, 0.5],
  [[0, 0, 0], [0.76, 0, -0.022], 0.047, 0.8], [[0.76, 0, -0.022], [1.12, 0, -0.112], 0.045, 0.8], [[1.12, 0, -0.112], [1.42, 0, -0.216], 0.045, 0.8],
  [[1.42, 0, -0.216], [1.6, 0, -0.25], 0.045, 0.8], [[1.6, 0, -0.25], along(0.28), 0.046, 0.8], [along(0.24, -0.04), along(-0.05, -0.04), 0.06, 0.6], [along(0.09, -0.12), along(-0.02, -0.12), 0.062, 0.06],
];
/** Its base, and the spindle. */
export const DECK_CAPSULES: [Vec, Vec, number, number][] = [
  [[ARM.pivot[0], 0.02, ARM.pivot[2]], [ARM.pivot[0], 0.34, ARM.pivot[2]], 0.17, 0.12], [[0, 0.1, 0], [0, 0.265, 0], 0.036, 0.8],
];
