// The lamps of the room, as glowing rectangles: a window at the back left, a strip at the back right, a dim ceiling, the
// rest of the room in front, and a small bright bulb whose light runs across the record as a thin line.
import { cross, dot, sub, unit, type Vec } from './maths';

export interface Lamp { at: Vec; out: Vec; u: Vec; v: Vec; light: Vec; area: number }
const lamp = (at: Vec, wide: number, high: number, light: Vec, to: Vec = [0, 0, 0]): Lamp => {
  const out = unit(sub(to, at)), side = unit(cross([0, 1, 0], out)), up = cross(out, side);
  return { at, out, u: side.map((c) => c / wide) as Vec, v: up.map((c) => c / high) as Vec, light, area: 4 * wide * high };
};
export const LAMPS: Lamp[] = [
  lamp([-3.6, 4.4, -5.4], 2.0, 1.5, [15, 14.2, 13]),
  lamp([5.4, 3.6, -2.6], 0.55, 2.2, [5.2, 5.8, 6.8]),
  lamp([0, 7.5, 1.5], 2.6, 1.6, [1.0, 1.0, 1.05]),
  lamp([0, 1.9, 9], 4.2, 1.2, [1.7, 1.75, 1.85]),
  lamp([-1.2, 5.2, -4.6], 0.16, 0.16, [130, 118, 98]),
];

const f = (n: number): string => { const t = String(Number(n.toFixed(6))); return /[.e]/.test(t) ? t : `${t}.`; };
const v3 = (v: Vec): string => `vec3(${v.map(f).join(', ')})`;
/** GLSL with the lamps written into it as numbers, one after the other instead of in a loop: compilers do far better with it. */
export const LAMPS_GLSL = `
/** \`soft\` blurs their edges, as a rough mirror does. */
vec3 lamps(vec3 p, vec3 d, float soft) {
  vec3 sum = vec3(0), q; float k, t, u, v, on; vec2 s;
${LAMPS.map(({ at, out, u, v, light }, i) => `  k = min(dot(d, ${v3(out)}), -1e-5); t = (${f(dot(at, out))} - dot(p, ${v3(out)})) / k; k = step(0., t) * step(k, -1e-4); t = max(t, 0.); q = p + d * t - ${v3(at)};
  u = abs(dot(q, ${v3(u)})); v = abs(dot(q, ${v3(v)})); s = soft * t * vec2(${f(Math.hypot(...u))}, ${f(Math.hypot(...v))});
  on = k * ramp(1. + s.x, .93 - s.x, u) * ramp(1. + s.y, .93 - s.y, v) / (max(1., s.x) * max(1., s.y));
${i === 0 ? '  on *= mix(ramp(.05, .09, u) * ramp(.03, .06, abs(v - .36)), .9, min(1., s.x * 12.)); // a window, with its bars\n' : ''}  sum += ${v3(light)} * on;`).join('\n')}
  return sum;
}`;
/** Light from the lamps on a matt surface: `count` points on the window, one on each of the others. */
export const ARRIVING_GLSL = LAMPS.map(({ at, out, u, v, light, area }, i) => {
  const wide = (w: Vec): Vec => { const l = dot(w, w); return w.map((c) => c / l) as Vec; };
  const point = (x: string): string => `x = ${x} * 2. - 1.; to = ${v3(at)} + ${v3(wide(u))} * x.x + ${v3(wide(v))} * x.y - p; far = dot(to, to); to /= sqrt(far); face = max(dot(n, to), 0.) * max(-dot(${v3(out)}, to), 0.) / far;`;
  const gain = light.map((c) => c * area * (i ? 1 : 0.8)) as Vec;
  return i ? `  ${point(`spread(${i * 31})`)}
  if (face > 0.) sum += ${v3(gain)} * (face * open(p, to, self));`
    : `  for (int k = 0; k < count; k++) { ${point('spread(k)')} if (face > 0.) got += face * open(p, to, self); }
  sum += ${v3(gain)} * (got / float(count));`;
}).join('\n');
export const WINDOW = LAMPS[0]!;
/** A point on the window, for the shadow on the table. */
export const WINDOW_GLSL = ((): string => { const { at, u, v } = WINDOW, w = (c: Vec): Vec => { const l = dot(c, c); return c.map((x) => x / l) as Vec; }; return `(${v3(at)} + ${v3(w(u))} * (x.x * 2. - 1.) + ${v3(w(v))} * (x.y * 2. - 1.))`; })();
