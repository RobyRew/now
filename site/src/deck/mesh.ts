// The shapes the deck is made of: turned on a lathe, drawn as a tube, or milled from a block.
import { cross, dot, sub, unit, type Vec } from './maths';

export interface Mesh { p: number[]; n: number[]; i: number[] }
const empty = (): Mesh => ({ p: [], n: [], i: [] });

/** A grid of points, `across` per row, joined into triangles. */
function join(mesh: Mesh, start: number, rows: number, across: number): void {
  for (let r = 0; r < rows - 1; r++) for (let c = 0; c < across - 1; c++) {
    const a = start + r * across + c, b = a + across;
    mesh.i.push(a, b, a + 1, a + 1, b, b + 1);
  }
}

/** `profile` is [radius, height] from the middle of the top outwards and down. Edges sharper than ~35° stay sharp. */
export function lathe(profile: [number, number][], around = 64): Mesh {
  const mesh = empty();
  const flat = profile.slice(1).map(([r, y], k) => { const [r0, y0] = profile[k]!; const l = Math.hypot(r - r0, y - y0) || 1; return [-(y - y0) / l, (r - r0) / l] as const; });
  flat.forEach((n, k) => {
    const start = mesh.p.length / 3;
    for (const end of [0, 1]) {
      const [r, y] = profile[k + end]!, near = flat[k + (end ? 1 : -1)];
      const soft = near && near[0] * n[0] + near[1] * n[1] > 0.82 ? [n[0] + near[0], n[1] + near[1]] : n;
      const l = Math.hypot(soft[0]!, soft[1]!);
      for (let c = 0; c <= around; c++) {
        const a = (c / around) * Math.PI * 2, x = Math.cos(a), z = Math.sin(a);
        mesh.p.push(r * x, y, r * z);
        mesh.n.push((soft[0]! / l) * x, soft[1]! / l, (soft[0]! / l) * z);
      }
    }
    join(mesh, start, 2, around + 1);
  });
  return mesh;
}

/** A smooth curve through the points. */
export function curve(points: Vec[], steps = 10): Vec[] {
  const out: Vec[] = [];
  for (let k = 0; k < points.length - 1; k++) {
    const [a, b, c, d] = [points[Math.max(0, k - 1)]!, points[k]!, points[k + 1]!, points[Math.min(points.length - 1, k + 2)]!];
    for (let s = 0; s < steps; s++) {
      const t = s / steps;
      out.push([0, 1, 2].map((q) => 0.5 * (2 * b[q]! + (c[q]! - a[q]!) * t + (2 * a[q]! - 5 * b[q]! + 4 * c[q]! - d[q]!) * t * t + (3 * b[q]! - a[q]! - 3 * c[q]! + d[q]!) * t * t * t)) as Vec);
    }
  }
  return [...out, points.at(-1)!];
}

export function tube(path: Vec[], radius: number | ((t: number) => number), around = 24): Mesh {
  const mesh = empty();
  let side: Vec = [0, 0, 1];
  path.forEach((at, k) => {
    const along = unit(sub(path[Math.min(k + 1, path.length - 1)]!, path[Math.max(k - 1, 0)]!));
    const drift = dot(side, along);
    side = unit([side[0] - along[0] * drift, side[1] - along[1] * drift, side[2] - along[2] * drift]);
    const up = cross(along, side), r = typeof radius === 'number' ? radius : radius(k / (path.length - 1));
    for (let c = 0; c <= around; c++) {
      const a = (c / around) * Math.PI * 2, u = Math.cos(a), v = Math.sin(a);
      const n: Vec = [side[0] * u + up[0] * v, side[1] * u + up[1] * v, side[2] * u + up[2] * v];
      mesh.p.push(at[0] + n[0] * r, at[1] + n[1] * r, at[2] + n[2] * r);
      mesh.n.push(...n);
    }
  });
  join(mesh, 0, path.length, around + 1);
  return mesh;
}

/** A block with rounded corners and a rounded upper edge, standing on y0. */
export function block(halfX: number, halfZ: number, corner: number, y0: number, y1: number, edge: number, steps = 8): Mesh {
  const mesh = empty();
  const rows: [inset: number, y: number, up: number][] = [[0, y0, 0], [0, y1 - edge, 0]];
  for (let k = 1; k <= 5; k++) { const a = (k / 5) * (Math.PI / 2); rows.push([edge * (1 - Math.cos(a)), y1 - edge + edge * Math.sin(a), Math.sin(a)]); }
  const outline = (inset: number): [x: number, z: number, nx: number, nz: number][] => {
    const out: [number, number, number, number][] = [];
    for (let q = 0; q < 4; q++) for (let s = 0; s <= steps; s++) {
      const a = ((q + s / steps) * Math.PI) / 2, x = Math.cos(a), z = Math.sin(a);
      const cx = (q === 0 || q === 3 ? 1 : -1) * (halfX - corner), cz = (q < 2 ? 1 : -1) * (halfZ - corner);
      out.push([cx + x * (corner - inset), cz + z * (corner - inset), x, z]);
    }
    return [...out, out[0]!];
  };
  const across = 4 * (steps + 1) + 1;
  for (const [inset, y, up] of rows) for (const [x, z, nx, nz] of outline(inset)) {
    const flat = Math.sqrt(1 - up * up);
    mesh.p.push(x, y, z);
    mesh.n.push(nx * flat, up, nz * flat);
  }
  join(mesh, 0, rows.length, across);
  const middle = mesh.p.length / 3;
  mesh.p.push(0, y1, 0); mesh.n.push(0, 1, 0);
  outline(edge).forEach(([x, z]) => { mesh.p.push(x, y1, z); mesh.n.push(0, 1, 0); });
  for (let c = 1; c < across; c++) mesh.i.push(middle, middle + c, middle + c + 1);
  return mesh;
}
