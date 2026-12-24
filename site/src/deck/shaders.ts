// The deck's light. The shapes are drawn as triangles; what each pixel looks like is ray traced: rays go from the
// surface to the lamps for soft shadows, and off the surface for reflections. The rays meet simpler stand-ins for the
// deck (planes, discs, and capsules for the arm), so a pixel can send dozens of them.
//
// Light changes far slower than the record turns, so it is worked out apart from what moves. Matt surfaces look the same
// from everywhere: they are painted once, seen from the front, refined bit by bit, and thrown back onto the shapes like a
// slide (the cache). Reflections in the record have layers of their own, a few rays a frame, added up (RECORD_LIGHT). The
// last step puts the metal, the turning grooves, dust and dots on top, at full sharpness.
import { DECK, PLATTER, RECORD, WARP } from './geometry';
import { ARRIVING_GLSL, LAMPS_GLSL, WINDOW, WINDOW_GLSL } from './lamps';

const f = (n: number): string => (Number.isInteger(n) ? `${n}.` : String(n));
/** Stand-ins for the arm, and for the arm with what stands still around it. */
export const ARM_CAPSULES = 9;
export const CAPSULES = 11;
/** The same line for one stand-in after the other. */
const each = (from: number, to: number, line: (i: number) => string): string => Array.from({ length: to - from }, (_, k) => line(from + k)).join(' ');

const WARPED = `
const vec4 WARP = vec4(${WARP.map(f).join(', ')});
/** Height of the record's surface at a radius and an angle of its own, and its slope outwards and along the groove. */
vec3 warped(float r, float a) {
  float two = .5 + .5 * cos(2. * a + WARP.w), one = .5 + .5 * cos(a + 1.3), three = .5 + .5 * cos(3. * a + 4.);
  float h = r * r * (WARP.x * two + WARP.y * one + WARP.z * r * three);
  float out_ = 2. * r * (WARP.x * two + WARP.y * one) + 3. * r * r * WARP.z * three;
  float along = r * (-WARP.x * sin(2. * a + WARP.w) - WARP.y * .5 * sin(a + 1.3) - WARP.z * r * 1.5 * sin(3. * a + 4.));
  return vec3(h, out_, along);
}`;

const RAMP = `
/** smoothstep that may also fall, which GLSL's own leaves undefined. */
float ramp(float from, float to, float x) { x = clamp((x - from) / (to - from), 0., 1.); return x * x * (3. - 2. * x); }
`;

export const vertex = (record: boolean): string => `#version 300 es
precision highp float;
layout(location = 0) in vec3 aPosition;
layout(location = 1) in vec3 aNormal;
uniform mat4 uView, uModel, uFront;
centroid out vec3 vWorld, vNormal, vLocal; // never beyond a shape's edge
centroid out vec4 vSlide;
${WARPED}
void main() {
  vec3 at = aPosition;
  vLocal = at;
  ${record ? 'at.y += warped(length(at.xz), atan(at.z, at.x)).x; at.x += .004;' : ''}
  vec4 world = uModel * vec4(at, 1.);
  vWorld = world.xyz;
  vNormal = ${record ? 'aNormal' : 'mat3(uModel) * aNormal'};
  vSlide = uFront * world;
  gl_Position = uView * world;
}`;

const COMMON = `#version 300 es
precision highp float;
precision highp int;
centroid in vec3 vWorld, vNormal, vLocal;
centroid in vec4 vSlide;
const float PI = 3.14159265;
const int NONE = 0, RECORD = 1, PLINTH = 2, PLATTER = 3, ARM = 4;
uniform vec3 uEye, uTint;
uniform float uRoom, uSpin, uBlur, uDark;
uniform int uRays, uFrame;
uniform vec4 uFrom[${CAPSULES}], uTo[${CAPSULES}], uBound[2]; // the last: one capsule around the whole arm
uniform sampler2D uCover;

${RAMP}
// ── noise ───────────────────────────────────────────────────────────────────
vec2 jitter;
float grain(vec2 p) { return fract(52.9829189 * fract(dot(p, vec2(.06711056, .00583715)))); }
void shuffle() { vec2 p = gl_FragCoord.xy + 5.588238 * float(uFrame % 64); jitter = vec2(grain(p), grain(p.yx + 37.7)); }
/** The i-th of a set of points spread evenly over the unit square, different in every pixel and frame. */
vec2 spread(int i) { return fract(jitter + vec2(.7548776662, .5698402910) * float(i)); }
float hash(vec2 p) { p = fract(p * vec2(.1031, .1030)); p += dot(p, p.yx + 33.33); return fract((p.x + p.y) * p.x * 7.31); }
float noise(vec2 p) {
  vec2 i = floor(p), u = fract(p); u = u * u * (3. - 2. * u);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), u.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), u.x), u.y);
}
float cloud(vec2 p) { float s = 0., a = .5; for (int i = 0; i < 5; i++) { s += a * noise(p); p = mat2(1.6, 1.2, -1.2, 1.6) * p + 3.1; a *= .5; } return s; }

// ── the room ────────────────────────────────────────────────────────────────
vec3 room(vec3 d) {
  vec3 low = vec3(.012, .012, .014), wall = vec3(.075, .078, .088) + .05 * uTint, high = vec3(.17, .175, .19);
  vec3 c = d.y > 0. ? mix(wall, high, ramp(0., .9, d.y)) : mix(wall, low, ramp(0., -.35, d.y));
  c += .10 * uTint * ramp(.2, 1., d.x) * ramp(-.3, .3, d.y);
  return c * uRoom;
}
${LAMPS_GLSL}

// ── what rays meet ──────────────────────────────────────────────────────────
float capsule(vec3 p, vec3 d, vec3 a, vec3 b, float r) {
  vec3 ba = b - a, oa = p - a;
  float baba = dot(ba, ba), bard = dot(ba, d), baoa = dot(ba, oa), rdoa = dot(d, oa), oaoa = dot(oa, oa);
  float qa = baba - bard * bard, qb = baba * rdoa - baoa * bard, qc = baba * oaoa - baoa * baoa - r * r * baba, h = qb * qb - qa * qc;
  if (h < 0.) return -1.;
  float t = (-qb - sqrt(h)) / qa, y = baoa + t * bard;
  if (y > 0. && y < baba) return t;
  vec3 oc = y <= 0. ? oa : p - b;
  qb = dot(d, oc); qc = dot(oc, oc) - r * r; h = qb * qb - qc;
  return h > 0. ? -qb - sqrt(h) : -1.;
}
bool passes(vec3 p, vec3 d) {
  vec3 a = uBound[0].xyz, b = uBound[1].xyz - a; float r = uBound[0].w;
  vec3 near = p - a - b * clamp(dot(p - a, b) / dot(b, b), 0., 1.);
  return dot(near, near) < r * r || capsule(p, d, a, uBound[1].xyz, r) > 0.;
}
/** 1 when nothing of the deck is in the way. */
float open(vec3 p, vec3 d, int self) {
  if (self == NONE) { // the table: only the deck's body matters
    vec3 k = 1. / d, a = (vec3(-${f(DECK.x)}, ${f(DECK.bottom)}, -${f(DECK.z)}) - p) * k, b = (vec3(${f(DECK.x)}, 0., ${f(DECK.z)}) - p) * k;
    vec3 lo = min(a, b), hi = max(a, b);
    float near = max(max(lo.x, lo.y), lo.z), far = min(min(hi.x, hi.y), hi.z);
    return near < far && far > 0. ? 0. : 1.;
  }
  if (self == PLINTH) {
    float a = dot(d.xz, d.xz), b = dot(p.xz, d.xz), c = dot(p.xz, p.xz) - 2.72, h = b * b - a * c;
    if (h > 0.) { float t = (-b - sqrt(h)) / a; if (t > 0. && p.y + d.y * t < .17) return 0.; }
  }
  if (self == ARM) return 1.;
  float most = -1.;
  ${each(ARM_CAPSULES, CAPSULES, (i) => `most = max(most, capsule(p, d, uFrom[${i}].xyz, uTo[${i}].xyz, uFrom[${i}].w));`)}
  if (passes(p, d)) { ${each(0, ARM_CAPSULES, (i) => `most = max(most, capsule(p, d, uFrom[${i}].xyz, uTo[${i}].xyz, uFrom[${i}].w));`)} }
  return step(most, 0.);
}
/** The light that comes along a ray. */
vec3 trace(vec3 p, vec3 d, int self, float soft) {
  float best = 1e9;
  vec3 seen = vec3(0);
  if (d.y < -1e-3) {
    if (self != RECORD) {
      float t = (${f(RECORD.top)} - p.y) / d.y; vec3 q = p + d * t; float r = length(q.xz);
      if (t > 0. && r < ${f(RECORD.radius)}) {
        best = t;
        if (r < ${f(RECORD.label)}) { float c = cos(uSpin), s = sin(uSpin); vec2 l = vec2(c * q.x + s * q.z, -s * q.x + c * q.z); seen = textureLod(uCover, l + .5, 3.).rgb * .55 * uRoom; }
        else seen = vec3(.012) + .05 * lamps(q, reflect(d, vec3(0, 1, 0)), .1);
      }
    }
    if (self != PLATTER && self != RECORD && best > 1e8) {
      float t = (${f(PLATTER.top)} - p.y) / d.y; vec3 q = p + d * t;
      if (t > 0. && dot(q.xz, q.xz) < 2.7) { best = t; seen = .6 * room(reflect(d, vec3(0, 1, 0))) + .1; }
    }
    if (self != PLINTH && best > 1e8) {
      float t = -p.y / d.y; vec3 q = p + d * t;
      if (t > 0. && abs(q.x) < ${f(DECK.x)} && abs(q.z) < ${f(DECK.z)}) { best = t; seen = vec3(.125, .064, .034) * (.42 * uRoom + .26) * (.55 + .9 * noise(q.xz * vec2(1.3, 13.))) * ramp(-.05, .45, t); }
    }
  }
  if (self != ARM) {
    vec4 from = vec4(0), to; float t;
    ${each(ARM_CAPSULES, CAPSULES, (i) => `t = capsule(p, d, uFrom[${i}].xyz, uTo[${i}].xyz, uFrom[${i}].w); if (t > 0. && t < best) { best = t; from = uFrom[${i}]; to = uTo[${i}]; }`)}
    if (passes(p, d)) { ${each(0, ARM_CAPSULES, (i) => `t = capsule(p, d, uFrom[${i}].xyz, uTo[${i}].xyz, uFrom[${i}].w); if (t > 0. && t < best) { best = t; from = uFrom[${i}]; to = uTo[${i}]; }`)} }
    if (from.w > 0.) {
      vec3 q = p + d * best, a = from.xyz, b = to.xyz - a, n = normalize(q - a - b * clamp(dot(q - a, b) / dot(b, b), 0., 1.)), r = reflect(d, n);
      return (room(r) + lamps(q, r, soft)) * to.w;
    }
  }
  return best < 1e8 ? seen : room(d) + lamps(p, d, soft);
}

// ── surfaces ────────────────────────────────────────────────────────────────
void frame(vec3 n, out vec3 t, out vec3 b) { t = normalize(abs(n.y) < .99 ? cross(n, vec3(0, 1, 0)) : cross(n, vec3(1, 0, 0))); b = cross(n, t); }

/** Light arriving on a matt surface: points on each lamp, and the room from all sides. */
vec3 arriving(vec3 p, vec3 n, int self) {
  vec3 sum = vec3(0), t, b, to; vec2 x; float far, face, got = 0.;
  int count = max(4, uRays / 2);
  p += n * .004;
${ARRIVING_GLSL}
  count = max(4, uRays / 3);
  frame(n, t, b);
  vec3 all = vec3(0);
  for (int k = 0; k < count; k++) {
    vec2 x = spread(k + 101); float r = sqrt(x.x), a = 2. * PI * x.y;
    vec3 d = t * r * cos(a) + b * r * sin(a) + n * sqrt(1. - x.x);
    all += room(d) * mix(.12, 1., open(p, d, self));
  }
  return sum + all * PI / float(count);
}

/** Mirror images, blurred by the surface's roughness (GGX). */
vec3 mirrored(vec3 p, vec3 n, vec3 v, float rough, vec3 f0, int self, int count) {
  vec3 sum = vec3(0), t, b;
  frame(n, t, b);
  p += n * .004;
  // Half of the blur comes from the rays' spread, half from soft lamps: that takes far fewer rays.
  float whole = rough * rough, a = whole * .62, soft = max(rough < .12 ? 0. : whole * 1.3, length(fwidth(n)) * .9), // at least as blurred as the surface turns within a pixel
     nv = max(dot(n, v), 1e-3), k = a * .5;
  for (int i = 0; i < count; i++) {
    vec2 x = spread(i + 7);
    x.x *= .92; // without the far tail, which only makes sparkles
    float c = sqrt((1. - x.x) / (1. + (a * a - 1.) * x.x)), s = sqrt(max(0., 1. - c * c)), w = 2. * PI * x.y;
    vec3 h = t * s * cos(w) + b * s * sin(w) + n * c, l = reflect(-v, h);
    float nl = dot(n, l), vh = max(dot(v, h), 0.);
    if (nl <= 0.) continue;
    float g = nl / (nl * (1. - k) + k) * nv / (nv * (1. - k) + k);
    vec3 fresnel = f0 + (1. - f0) * pow(max(1. - vh, 0.), 5.);
    sum += min(trace(p, l, self, soft), vec3(9)) * fresnel * g * vh / (nv * c);
  }
  return sum / float(count);
}

/** Reflections off fine grooves that run around the middle: spread far across them and hardly along them. */
vec3 grooved(vec3 p, vec3 n, vec3 across, vec3 along, vec3 v, float wide, float narrow, vec3 f0, int self) {
  vec3 sum = vec3(0);
  p += n * .003;
  for (int i = 0; i < uRays; i++) {
    vec2 x = spread(i);
    float u = (float(i) + x.x) / float(uRays) * 2. - 1., lean = wide * u * (.3 + .7 * u * u);
    vec3 h = normalize(n + across * tan(lean) + along * narrow * (x.y + fract(x.x * 7.13) - 1.)), l = reflect(-v, h);
    float vh = dot(v, h), nl = dot(l, n);
    if (vh <= 0. || nl <= .01) continue;
    sum += (f0 + (1. - f0) * pow(max(1. - vh, 0.), 5.)) * trace(p, l, self, narrow * 1.6) * ramp(0., .25, nl);
  }
  return clamp(sum / float(uRays), 0., 50.);
}

vec4 finish(vec3 c, float alpha) {
  c = max(c, 0.) * 1.22;
  c = mat3(.59719, .07600, .02840, .35458, .90834, .13383, .04823, .01566, .83777) * c; // ACES, after Stephen Hill
  c = (c * (c + .0245786) - .000090537) / (c * (.983729 * c + .4329510) + .238081);
  c = clamp(mat3(1.60475, -.10208, -.00327, -.53108, 1.10813, -.07276, -.07367, -.00605, 1.07602) * c, 0., 1.);
  c = mix(12.92 * c, 1.055 * pow(c, vec3(1. / 2.4)) - .055, step(.0031308, c));
  return vec4(c * alpha, alpha);
}
`;

const GROOVED = `
/** 1 where there is music. */
float music(float r) { return ramp(${f(RECORD.last - 0.02)}, ${f(RECORD.last)}, r) * ramp(${f(RECORD.first + 0.012)}, ${f(RECORD.first)}, r); }
vec3 round_(vec3 v) { float c = cos(uSpin), s = sin(uSpin); return vec3(c * v.x - s * v.z, v.y, s * v.x + c * v.z); }`;

/** Reflections in the record, without anything that turns: off quiet grooves, and off loud ones. */
const RECORD_LIGHT = `${COMMON}
layout(location = 0) out vec4 quiet;
layout(location = 1) out vec4 loud;
${WARPED}
${GROOVED}
void main() {
  shuffle();
  vec3 v = normalize(uEye - vWorld);
  float r = length(vLocal.xz), a = atan(vLocal.z, vLocal.x);
  vec2 way = vLocal.xz / max(r, 1e-4);
  vec3 across = round_(vec3(way.x, 0, way.y)), along = round_(vec3(-way.y, 0, way.x)), bent = warped(r, a);
  vec3 n = normalize(round_(normalize(vNormal)) - across * bent.y - along * bent.z);
  across = normalize(across + n * bent.y); along = normalize(along + n * bent.z);
  if (r < .515) { quiet = loud = vec4(mirrored(vWorld, n, v, .42, vec3(.035), RECORD, uRays), 1.); return; }
  float in_ = music(r);
  quiet = vec4(grooved(vWorld, n, across, along, v, mix(.045, .60, in_), mix(.010, .014, in_), vec3(.046), RECORD), 1.);
  loud = vec4(grooved(vWorld, n, across, along, v, mix(.55, 1.05, in_), mix(.014, .085, in_), vec3(.046), RECORD), 1.);
}`;

/** Light that falls on the record, for its label, dust and scratches. */
const RECORD_BARE = `${COMMON}
out vec4 colour;
void main() { shuffle(); colour = vec4(arriving(vWorld, vec3(0, 1, 0), RECORD), 1.); }`;

const RECORD_LOOK = `${COMMON}
out vec4 colour;
uniform sampler2D uGroove, uWear, uQuiet, uLoud, uCache;
uniform vec2 uSize;
${GROOVED}
vec2 turned(vec2 v, float a) { float c = cos(a), s = sin(a); return vec2(c * v.x - s * v.y, s * v.x + c * v.y); }

void main() {
  shuffle();
  float r = length(vLocal.xz), a = atan(vLocal.z, vLocal.x);
  vec2 way = vLocal.xz / max(r, 1e-4), spot = gl_FragCoord.xy / uSize;
  vec3 still = vec3(0), wild = vec3(0);
  for (int i = 0; i < 4; i++) { vec2 at = spot + (vec2(i & 1, i >> 1) - .5) * 3.2 / uSize; still += texture(uQuiet, at).rgb / 4.; wild += texture(uLoud, at).rgb / 4.; } // evens out the rays' grain
  vec3 light = textureLod(uCache, vSlide.xy / vSlide.w * .5 + .5, 0.).rgb;

  // What the eye keeps of a moving surface: the marks of the last moment, one after the other.
  vec3 marks = vec3(0); vec2 pressed = vec2(0);
  float row = (${f(RECORD.first + 0.005)} - r) / ${f(RECORD.first - RECORD.last + 0.02)}, u = a / (2. * PI), ux = fract(u + .5);
  vec2 dx = vec2(abs(dFdx(u)) < abs(dFdx(ux)) ? dFdx(u) : dFdx(ux), dFdx(row)), dy = vec2(abs(dFdy(u)) < abs(dFdy(ux)) ? dFdy(u) : dFdy(ux), dFdy(row));
  vec2 wx = dFdx(vLocal.xz) / 3.04, wy = dFdy(vLocal.xz) / 3.04;
  for (int i = 0; i < 6; i++) {
    float back = uBlur * (float(i) + jitter.x) / 6.;
    marks += textureGrad(uWear, turned(vLocal.xz, back) / 3.04 + .5, wx, wy).rgb;
    pressed += textureGrad(uGroove, vec2(u + back / (2. * PI), row), dx, dy).rg;
  }
  marks /= 6.; pressed /= 6.;

  if (r < ${f(RECORD.label)}) {
    vec3 print = vec3(0);
    vec2 px = dFdx(vLocal.xz), py = dFdy(vLocal.xz);
    for (int i = 0; i < 6; i++) print += textureGrad(uCover, turned(vLocal.xz, uBlur * (float(i) + jitter.y) / 6.) * .995 + .5, px, py).rgb;
    print = pow(print / 6., vec3(2.2)) * .86;
    // Paper pressed into hot vinyl: a ring from the stamper, lit on the side that faces the window, a soft edge, fibres.
    vec3 to = normalize(vec3(${WINDOW.at.map(f).join(', ')})), out_ = round_(vec3(way.x, 0, way.y));
    float ring = ramp(.010, 0., abs(r - .172)) - ramp(.010, 0., abs(r - .184)), rim = ramp(.018, 0., ${f(RECORD.label)} - r);
    float fibre = noise(vLocal.xz * 210.) + noise(vLocal.zx * 330.) - 1.;
    vec3 c = print * light / PI * (1. - .35 * rim) * (1. + dot(out_, to) * (.9 * ring - .5 * rim) + .10 * fibre) + still * (1. + .3 * fibre);
    c = mix(c, vec3(.45) * light / PI, marks.r * .35);
    colour = finish(c * ramp(.034, .045, r), 1.);
    return;
  }

  // Grooves: loud ones swing wider. Single turns show where the pixels are fine enough for them.
  float level = pressed.x, in_ = music(r), fine = 0., size = fwidth(r);
  for (int i = 0; i < 3; i++) { float per = i == 0 ? 60. : i == 1 ? 150. : 420.; fine += (noise(vec2(r * per, 3.7 * float(i))) - .5) * (1. - ramp(.25, .7, size * per)); }
  float turn_ = (r - .505) / .034 - u, wind = ramp(.09, .02, abs(fract(turn_) - .5)) * step(r, ${f(RECORD.last)}) + ramp(.12, .03, abs(fract((r - ${f(RECORD.first)}) / .016 - u) - .5)) * step(${f(RECORD.first)}, r) * step(r, 1.487);
  vec3 c = mix(still, wild, clamp(mix(wind, ramp(.05, .85, level), in_) + .25 * marks.b, 0., 1.));
  c *= 1. + in_ * (.95 * fine + 1.7 * (level - .40) + .55 * (pressed.y - .5));
  c += (.0030 + .006 * marks.b) * light;                       // the black itself, and finger marks
  c += marks.g * (.022 * light + 1.6 * wild);                  // scratches catch the light from any side
  c = mix(c, vec3(.42, .41, .39) * light / PI, marks.r * .8);  // dust
  colour = finish(c, 1.);
}`;

/** The platter's metal, as it would look without dots. */
const PLATTER_LOOK = `${COMMON}
out vec4 colour;
void main() {
  shuffle();
  vec3 v = normalize(uEye - vWorld), n = normalize(vNormal), metal = vec3(.80, .81, .82);
  float r = length(vWorld.xz);
  vec2 way = vWorld.xz / r;
  vec3 along = vec3(-way.y, 0, way.x), across = cross(along, n);
  float rim = step(${f(PLATTER.flat)}, r), shade = 1. + .16 * (noise(vec2(r * 260., 1.)) - .5) * (1. - ramp(.3, .8, fwidth(r) * 260.));
  vec3 c = grooved(vWorld, n, across, along, v, mix(.16, .30, rim), mix(.02, .05, rim), metal, PLATTER) * shade;
  // The record lies close above: hardly any light gets under its edge.
  c *= mix(.12, 1., ramp(${f(RECORD.radius)}, ${f(RECORD.radius + 0.05)}, r));
  colour = finish(c + metal * shade * arriving(vWorld, n, PLATTER) * .035, 1.);
}`;

/** Four rows of dots around the platter. Under the strobe the row for the right speed stands still; without it they blur. */
const DOTS_LOOK = `#version 300 es
precision highp float;
centroid in vec3 vWorld, vNormal, vLocal;
centroid in vec4 vSlide;
uniform sampler2D uCache;
uniform vec4 uDots, uStrobe; // how far each row seems to have turned; where the lamp is, and how bright
uniform float uSpin, uBlur;
out vec4 colour;
const float PI = 3.14159265;
${RAMP}
void main() {
  vec4 metal = textureLod(uCache, vSlide.xy / vSlide.w * .5 + .5, 0.);
  float r = length(vWorld.xz), a = atan(vWorld.z, vWorld.x), w = fwidth(r), slope = (r - ${f(PLATTER.flat)}) / ${f(PLATTER.foot - PLATTER.flat)}, shade = 1.;
  vec3 red = vec3(0);
  if (slope > .001 && slope < 1. && vWorld.y > ${f(PLATTER.low)}) {
    float at = slope * 4.5 - .25, lane = floor(at), far = length(vWorld - uStrobe.xyz), glow = uStrobe.w * exp(-far * far * 16.);
    shade = .30;
    if (lane >= 0. && lane < 4.) {
      float count = lane == 0. ? 202. : lane == 1. ? 209. : lane == 2. ? 216. : 223., gap = 2. * PI * r / count, wide = gap * .36;
      float blurred = ramp(.12, .6, uBlur * count / (2. * PI)), high = (fract(at) - .5) * ${f(PLATTER.foot - PLATTER.flat)} * 1.4 / 4.5;
      vec2 d = vec2((fract((a - uSpin) * count / (2. * PI)) - .5) * gap, high) / wide, e = vec2((fract(a * count / (2. * PI) - uDots[int(lane)]) - .5) * gap, high) / wide;
      float soft = w / wide * .8, dot_ = ramp(1. + soft, 1. - soft, length(d)), lit = ramp(1. + soft, 1. - soft, length(e));
      float mean = .72 * sqrt(max(0., 1. - high * high / (wide * wide)));
      shade = mix(.26, 1.18, mix(dot_ * (1. - .35 * d.y), mean, blurred));
      red = vec3(1., .16, .07) * glow * (.06 + .9 * lit);
    }
  }
  colour = vec4(1. - (1. - min(metal.rgb * shade, 1.)) * (1. - min(red, 1.)), metal.a);
}`;

const WOOD_LOOK = `${COMMON}
out vec4 colour;
/** Walnut: a board sawn from beside the heart of the trunk, so its rings run lengthwise and close into arches. */
vec4 walnut(vec2 p) {
  float drift = noise(vec2(p.x * .38, 2.3)) - .5, wave = cloud(vec2(p.x * .7 + 3., p.y * 1.7)) - .5;
  float heart = length(vec2(p.y - .5 - .8 * drift, .55 + .15 * p.x)) + .26 * wave, ring = heart * 5.2 + 1.1 * cloud(vec2(p.x * .5, p.y * 5.)), at = fract(ring), of = hash(vec2(floor(ring), 4.));
  float late = ramp(.05, .9, at) * ramp(1., .93, at), w = fwidth(p.y);
  float fibre = noise(vec2(p.x * 7., p.y * 150.)) * .5 + noise(vec2(p.x * 16., p.y * 330.)) * .5, streak = cloud(vec2(p.x * .55 + 8., p.y * 11. + 3. * wave));
  float pore = ramp(.62, .82, noise(vec2(p.x * 11., p.y * 260.))) * ramp(.28, .6, noise(vec2(p.x * 2.6, p.y * 17.) + 5.)) * (1. - ramp(.4, 1.6, w * 260.));
  vec3 c = mix(vec3(.176, .094, .050), vec3(.088, .043, .023), late * (.35 + .5 * of));
  c = mix(c, vec3(.050, .025, .015), ramp(.42, .74, streak) * .72);
  c *= (.88 + .20 * of) * (.72 + .56 * mix(.5, fibre, 1. - ramp(.5, 2., w * 330.)));
  c *= .92 + .16 * noise(vec2(p.x * 5. + 2. * p.y, p.y * .8)); // the shimmer across the grain
  return vec4(c * (1. - .62 * pore), pore);
}
void main() {
  shuffle();
  vec3 v = normalize(uEye - vWorld), n = normalize(vNormal);
  vec4 wood = abs(n.x) > .75 ? walnut(vec2(abs(vWorld.x) - vWorld.y * .5, vWorld.z)) : walnut(vec2(vWorld.x, vWorld.z - vWorld.y * .8));
  float r = length(vWorld.xz), gap = ramp(1.755, 1.735, r) * step(.5, n.y); // the well the platter runs in
  wood.rgb *= 1. - .93 * gap;
  vec3 waves = vec3(noise(vWorld.xz * vec2(5., 60.)) - .5, 0, noise(vWorld.zx * vec2(60., 5.) + 7.) - .5);
  vec3 c = wood.rgb * arriving(vWorld, n, PLINTH) / PI;
  c += mirrored(vWorld, normalize(n + waves * .012), v, .2 + .25 * wood.a, vec3(.042), PLINTH, max(6, uRays)) * (1. - .8 * gap);
  colour = finish(c, 1.);
}`;

/** What stands still, out of its finished picture. */
const CACHED = `#version 300 es
precision highp float;
centroid in vec3 vWorld;
centroid in vec4 vSlide;
uniform sampler2D uCache; uniform float uDark; out vec4 colour;
void main() {
  colour = textureLod(uCache, vSlide.xy / vSlide.w * .5 + .5, 0.);
  if (vWorld.y < ${f(DECK.ground + 0.005)}) colour = vec4(0, 0, 0, min(colour.a, uDark)); // the table only ever shows shadow, never the deck that hid it from the front
}`;
const DEPTH = `#version 300 es
precision highp float;
out vec4 colour;
void main() { colour = vec4(0); }`;

const PART_LOOK = `${COMMON}
out vec4 colour;
uniform vec3 uBase;
uniform float uMetal, uRough;
uniform int uPattern;
void main() {
  shuffle();
  vec3 v = normalize(uEye - vWorld), n = normalize(vNormal), base = uBase;
  if (dot(n, v) < 0.) n = -n;
  float rough = uRough, metal = uMetal, a = atan(vLocal.z, vLocal.x), r = length(vLocal.xz);
  vec3 glow = vec3(0);
  if (uPattern == 1 || uPattern == 2) { // milled grip, or a scale around a ring
    vec3 along = normalize(cross(vec3(0, 1, 0), vec3(vNormal.x, 0, vNormal.z) + 1e-4));
    if (uPattern == 1) { float k = a * 96. / (2. * PI), sharp = 1. - ramp(.2, .7, fwidth(k)); n = normalize(n + along * (fract(k) - .5) * 1.1 * sharp); base *= mix(.75, .55 + .6 * ramp(.0, .35, abs(fract(k) - .5)), sharp); }
    else { float k = a * 40. / (2. * PI), w = fwidth(k); float line = ramp(.08 + w, .08, abs(fract(k) - .5)) * step(vLocal.y, mod(floor(k), 5.) == 0. ? .05 : .03); base = mix(base, vec3(.85), line); metal *= 1. - line; }
  } else if (uPattern == 3) { // the headshell's slots
    float hole = step(abs(abs(vLocal.z) - .034), .009) * step(abs(vLocal.x + .02), .085);
    base *= 1. - .95 * hole; metal *= 1. - hole; rough = mix(rough, .8, hole);
  } else if (uPattern == 4) glow = uBase;
  else if (uPattern == 5) { // the pitch scale
    float k = vLocal.z / .0525, w = fwidth(k), line = ramp(.1 + w, .1, abs(fract(k + .5) - .5)) * step(abs(vLocal.z), .43);
    float long_ = mod(floor(k + .5), 4.) == 0. ? .075 : .05;
    base = mix(base, vec3(.75), line * step(.028, abs(vLocal.x)) * step(abs(vLocal.x), long_));
    base *= 1. - .97 * step(abs(vLocal.x), .011) * step(abs(vLocal.z), .45);
  } else if (uPattern == 6) { // start and stop
    float d = length(vLocal.xz), w = fwidth(d), ring = ramp(.006 + w, .006, abs(d - .062)), bar = ramp(.006 + w, .006, abs(vLocal.x)) * step(abs(vLocal.z + .05), .032);
    base *= 1. - .85 * max(ring * (1. - step(abs(vLocal.x), .024) * step(vLocal.z, 0.)), bar);
  } else if (uPattern == 7) base = mix(base, .12 + .75 * uTint, step(.052, vLocal.x)); // the stylus holder, in the song's colour
  else if (uPattern == 8) { vec2 g = vec2(noise(vLocal.xz * 160.), noise(vLocal.zx * 170.)) - .5; n = normalize(n + vec3(g.x, 0, g.y) * .10); } // sandblasted
  vec3 f0 = mix(vec3(.045), base, metal);
  vec3 c = metal > .99 ? vec3(0) : base * (1. - metal) * arriving(vWorld, n, ARM) / PI;
  c += mirrored(vWorld, n, v, rough, f0, ARM, rough < .12 ? max(6, uRays / 2) : max(8, uRays));
  colour = finish(c + glow, 1.);
}`;

const TABLE_LOOK = `${COMMON}
out vec4 colour;
void main() {
  shuffle();
  vec3 p = vWorld, n = vec3(0, 1, 0);
  float all = 0., got = 0.;
  int count = max(8, uRays);
  for (int k = 0; k < count; k++) {
    vec2 x = spread(k); vec3 to = normalize(${WINDOW_GLSL} - p);
    all += to.y; got += to.y * open(p, to, NONE);
  }
  float lamp = got / all, sky = 0.;
  for (int k = 0; k < count; k++) { vec2 x = spread(k + 53); float r = sqrt(x.x), a = 2. * PI * x.y; sky += open(p, vec3(r * cos(a), sqrt(1. - x.x), r * sin(a)), NONE); }
  vec2 side = abs(vSlide.xy / vSlide.w); // gone before the picture ends
  float away = ramp(3.1, 2.3, length(p.xz * vec2(.92, 1.12))) * ramp(1., .86, side.x) * ramp(1., .80, side.y);
  float dark = (1. - (.45 * lamp + .55 * sky / float(count))) * uDark * away;
  colour = vec4(0, 0, 0, dark);
}`;

export const looks = { light: RECORD_LIGHT, bare: RECORD_BARE, record: RECORD_LOOK, platter: PLATTER_LOOK, dots: DOTS_LOOK, wood: WOOD_LOOK, part: PART_LOOK, table: TABLE_LOOK, cached: CACHED, depth: DEPTH };
export type Look = keyof typeof looks;

export const SCREEN = `#version 300 es
void main() { vec2 p = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4. - 1.; gl_Position = vec4(p, 0, 1); }`;
export const SHOW = `#version 300 es
precision highp float;
uniform sampler2D uNew; out vec4 colour;
void main() {
  colour = texelFetch(uNew, ivec2(gl_FragCoord.xy), 0);
  colour += (fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(.06711056, .00583715)))) - .5) / 255. * colour.a; // no steps in dark gradients
}`;
