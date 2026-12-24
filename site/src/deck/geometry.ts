// Measurements of the deck, in decimetres: a 12-inch record, an arm of 230 mm from its pivot to the needle, 15 mm
// longer than the way to the spindle, bent by 22° so that the cartridge stays along the groove.
// x goes right, y up, z towards the viewer. The record's centre is the origin and the middle of the deck.
import type { Vec } from './maths';

export const DECK = { x: 2.25, z: 1.8, corner: 0.17, bottom: -0.52, ground: -0.68 };
export const PLATTER = { top: 0.14, flat: 1.585, foot: 1.7, low: 0.03 };
export const RECORD = { radius: 1.5, base: 0.162, top: 0.182, label: 0.5, first: 1.45, last: 0.62 };
export const ARM = { pivot: [1.8, 0.42, -1.17] as Vec, length: 2.3, drop: 0.235, bend: (22 * Math.PI) / 180 };
export const RPM = 100 / 3;

const reach = Math.hypot(ARM.pivot[0], ARM.pivot[2]);
const toSpindle = Math.atan2(-ARM.pivot[2], -ARM.pivot[0]);
/** The arm's direction (from +x towards +z) that puts the needle `radius` away from the spindle: the law of cosines. */
export function armAt(radius: number): number {
  return toSpindle - Math.acos((reach ** 2 + ARM.length ** 2 - radius ** 2) / (2 * reach * ARM.length));
}
export const PARKED = armAt(1.98);

/** How far the needle has come along the side, 0 to 1. */
export const radiusAt = (progress: number): number => RECORD.first - (RECORD.first - RECORD.last) * Math.min(1, Math.max(0, progress));

/** A record that isn't flat: how high its surface is lifted at a radius and an angle of its own. In shaders.ts as well. */
export const WARP = [0.0165, 0.0065, 0.0032, 0.7] as const;
export function warp(r: number, a: number): number {
  return r * r * (WARP[0] * (0.5 + 0.5 * Math.cos(2 * a + WARP[3])) + WARP[1] * (0.5 + 0.5 * Math.cos(a + 1.3)) + WARP[2] * r * (0.5 + 0.5 * Math.cos(3 * a + 4)));
}

/** A point on the headshell's line, `back` from the needle. Seen from the arm's pivot: x towards the needle, z towards the spindle. */
export const along = (back: number, y = 0): Vec => [ARM.length - Math.cos(ARM.bend) * back, y, -Math.sin(ARM.bend) * back];
/** The middle of the arm's tube, in an S. */
export const TUBE: Vec[] = [[0, 0, 0], [0.36, 0, 0], [0.76, 0, -0.022], [1.12, 0, -0.112], [1.42, 0, -0.216], [1.6, 0, -0.25], along(0.6), along(0.44)];
