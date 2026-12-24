// Vectors and 4 × 4 matrices (column by column, as WebGL reads them).
export type Vec = [number, number, number];
export type Mat = Float32Array;

export const sub = (a: Vec, b: Vec): Vec => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const cross = (a: Vec, b: Vec): Vec => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
export const dot = (a: Vec, b: Vec): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export const unit = (a: Vec): Vec => { const l = Math.hypot(...a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };

export function basis(x: Vec, y: Vec, z: Vec, at: Vec = [0, 0, 0]): Mat {
  return new Float32Array([...x, 0, ...y, 0, ...z, 0, ...at, 1]);
}
export const move = (x: number, y: number, z: number): Mat => basis([1, 0, 0], [0, 1, 0], [0, 0, 1], [x, y, z]);
/** Turns from +x towards +z: clockwise when seen from above, as records do. */
export const turn = (a: number): Mat => basis([Math.cos(a), 0, Math.sin(a)], [0, 1, 0], [-Math.sin(a), 0, Math.cos(a)]);
/** Raises +x towards +y. */
export const raise = (a: number): Mat => basis([Math.cos(a), Math.sin(a), 0], [-Math.sin(a), Math.cos(a), 0], [0, 0, 1]);
/** Lays a shape that stands along y down along +x. */
export const lay = (): Mat => basis([0, -1, 0], [1, 0, 0], [0, 0, 1]);
/** Lays a shape that stands along y down along +z. */
export const layZ = (): Mat => basis([1, 0, 0], [0, 0, 1], [0, -1, 0]);

export function mul(...all: Mat[]): Mat {
  return all.reduce((a, b) => {
    const out = new Float32Array(16);
    for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) out[c * 4 + r]! += a[k * 4 + r]! * b[c * 4 + k]!;
    return out;
  });
}
export const apply = (m: Mat, [x, y, z]: Vec): Vec => [0, 1, 2].map((r) => m[r]! * x + m[4 + r]! * y + m[8 + r]! * z + m[12 + r]!) as Vec;

export function perspective(fovY: number, aspect: number, near: number, far: number): Mat {
  const f = 1 / Math.tan(fovY / 2);
  return new Float32Array([f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) / (near - far), -1, 0, 0, (2 * far * near) / (near - far), 0]);
}
export function look(eye: Vec, at: Vec): Mat {
  const z = unit(sub(eye, at)), x = unit(cross([0, 1, 0], z)), y = cross(z, x);
  return new Float32Array([x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, -dot(x, eye), -dot(y, eye), -dot(z, eye), 1]);
}
