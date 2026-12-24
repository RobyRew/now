// The record player: draws it, and moves it the way the real thing moves.
import { ARM, armAt, PARKED, RECORD, RPM, radiusAt, warp } from './geometry';
import { apply, basis, look, move, mul, perspective, raise, turn, type Mat, type Vec } from './maths';
import { ARM_CAPSULES, DECK_CAPSULES, parts, STROBE, type Group, type Part } from './parts';
import type { Mesh } from './mesh';
import { press, wear } from './pressing';
import { looks, SCREEN, SHOW, vertex, type Look } from './shaders';

interface Program { it: WebGLProgram; at: Map<string, WebGLUniformLocation | null> }
interface Drawn extends Part { vao: WebGLVertexArrayObject; count: number }

/** How fine the picture is: pixels per CSS pixel, and rays per pixel for the light on the record, for what stands still
 *  and for the arm. Taken down when frames come late. */
const QUALITY = [
  { fine: 2, record: 12, still: 12, arm: 20 }, { fine: 2, record: 7, still: 8, arm: 14 }, { fine: 1.5, record: 7, still: 8, arm: 12 },
  { fine: 1.25, record: 6, still: 6, arm: 10 }, { fine: 1, record: 5, still: 5, arm: 8 },
] as const;
/** The picture of what stands still is renewed in strips, one a frame. */
const STRIPS = 8;
const FULL = (RPM / 60) * Math.PI * 2;
const OFF_CENTRE = 0.004; // the hole is never quite in the middle
const LENS = { fov: (17.2 * Math.PI) / 180, away: 13.6, high: (57 * Math.PI) / 180, at: [0, -0.13, 0.02] as Vec };

interface Surface {
  size: [number, number];
  /** Four samples per pixel to draw into; the same with one; frames added up. */
  many: WebGLFramebuffer; one: WebGLFramebuffer; fresh: WebGLTexture; sum: WebGLFramebuffer; summed: WebGLTexture;
  /** What stands still, seen from the front; and, less fine, the reflections in the record. */
  still: WebGLFramebuffer; cache: WebGLTexture; light: WebGLFramebuffer; layers: WebGLTexture[]; rough: [number, number];
  free: () => void;
}

const matt = (part: Part): boolean => part.group === 'deck' && !(part.look === 'part' && part.metal === 1 && part.rough < 0.12);

export class Deck {
  private gl: WebGL2RenderingContext;
  private programs = new Map<string, Program>();
  private drawn: Drawn[] = [];
  private whole!: Drawn;
  private textures: Record<'cover' | 'groove' | 'wear', WebGLTexture>;
  private surface: Surface | null = null;
  private quality = 0;
  private late: number[] = [];
  private before = 0; // how late frames came before the picture was made coarser
  private skip = 20; // frames that don't count: at first the driver is still busy with the programs
  private good = 0;
  private bad = 0;
  private climbs = 0;
  private lit = ''; // the light of the last frame
  private rounds = 0; // how often what stands still has been added to since the light changed
  private frame = 0;
  private loop = 0;
  private last = 0;
  private rested = 0;
  private seen = true;
  private light = false;

  private playing = false;
  private progress: number | null = null;
  private speed = 0;
  private spin = 0.6;
  private yaw = PARKED;
  private sway = 0; // the arm's sideways speed
  private travelling = false;
  private lift = 0.4;
  private height = 0.06; // of the needle above a flat record, and its speed
  private bounce = 0;
  private dots = [0, 0.3, 0.1, 0.7];
  private view = { x: 0, y: 0, toX: 0, toY: 0 };
  private tint: Vec = [0.35, 0.38, 0.43];
  private readonly calm = matchMedia('(prefers-reduced-motion: reduce)').matches;

  constructor(private readonly canvas: HTMLCanvasElement, private readonly ready: () => void, private readonly failed: () => void) {
    const gl = canvas.getContext('webgl2', { alpha: true, antialias: false, depth: false, premultipliedAlpha: true, powerPreference: 'high-performance', failIfMajorPerformanceCaveat: true });
    if (!gl) throw new Error('no WebGL 2, or only without a graphics chip');
    this.gl = gl;
    gl.getExtension('KHR_parallel_shader_compile');
    this.quality = matchMedia('(pointer: coarse)').matches ? 1 : 0;
    this.textures = { cover: this.texture(), groove: this.texture(), wear: this.texture() };
    const sharp = gl.getExtension('EXT_texture_filter_anisotropic');
    if (sharp) for (const it of Object.values(this.textures)) { gl.bindTexture(gl.TEXTURE_2D, it); gl.texParameterf(gl.TEXTURE_2D, sharp.TEXTURE_MAX_ANISOTROPY_EXT, 8); }
    this.setSong('now');
    this.setCover('');
    gl.bindTexture(gl.TEXTURE_2D, this.textures.wear);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, wear(this.quality ? 1024 : 2048, 'NOW·SPOTIFY  A1  33⅓  ∞'));
    gl.generateMipmap(gl.TEXTURE_2D);

    for (const name of Object.keys(looks) as Look[]) this.compile(name, vertex(name === 'record' || name === 'light'), looks[name]);
    this.compile('show', SCREEN, SHOW);
    const all = parts();
    this.drawn = all.map((part) => this.upload(part));
    // What stands still and doesn't shine is one piece, except where its materials are worked out.
    const list = all.filter((part) => matt(part) && part.look !== 'bare' && part.look !== 'platter');
    const mesh: Mesh = { p: [], n: [], i: [] };
    for (const { mesh: { p, n, i }, at } of list) {
      const start = mesh.p.length / 3;
      for (let k = 0; k < p.length; k += 3) mesh.p.push(...apply(at, [p[k]!, p[k + 1]!, p[k + 2]!]));
      for (const c of n) mesh.n.push(c);
      for (const k of i) mesh.i.push(k + start);
    }
    this.whole = this.upload({ look: 'cached', group: 'deck', mesh, at: move(0, 0, 0), base: [0, 0, 0], metal: 0, rough: 1, pattern: 0 });

    canvas.addEventListener('webglcontextlost', () => this.quit());
    new ResizeObserver(() => this.wake()).observe(canvas);
    new IntersectionObserver(([entry]) => { this.seen = entry!.isIntersecting; if (this.seen) this.wake(); }).observe(canvas);
    document.addEventListener('visibilitychange', () => this.wake());
    if (!this.calm) addEventListener('pointermove', ({ clientX, clientY, pointerType }) => {
      if (pointerType !== 'mouse') return;
      const box = canvas.getBoundingClientRect();
      this.view.toX = Math.max(-1, Math.min(1, (clientX - box.x - box.width / 2) / innerWidth));
      this.view.toY = Math.max(-1, Math.min(1, (clientY - box.y - box.height / 2) / innerHeight));
      this.wake();
    }, { passive: true });
    void this.compiled();
  }

  // ── what the page tells it ────────────────────────────────────────────────

  /** `progress` is 0 to 1, or null when nothing is on the record. */
  set(playing: boolean, progress: number | null): void {
    this.playing = playing;
    this.progress = progress;
    this.wake();
  }

  /** Every song has its own grooves. */
  setSong(words: string): void {
    const { gl } = this, size = 512;
    gl.bindTexture(gl.TEXTURE_2D, this.textures.groove);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG8, size, size, 0, gl.RG, gl.UNSIGNED_BYTE, press(words, size));
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
    gl.generateMipmap(gl.TEXTURE_2D);
    this.wake();
  }

  private cover = '';
  setCover(url: string): void {
    this.cover = url;
    const show = (picture: TexImageSource): void => {
      const { gl } = this;
      gl.bindTexture(gl.TEXTURE_2D, this.textures.cover);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, picture);
      gl.generateMipmap(gl.TEXTURE_2D);
      this.wake();
    };
    if (!url) return show(this.blank());
    const image = new Image();
    image.crossOrigin = 'anonymous';
    image.onload = () => { if (url === this.cover) show(image); };
    image.src = url;
  }

  setColours(tint: Vec, light: boolean): void {
    if (light === this.light && tint.every((c, k) => c === this.tint[k])) return;
    this.tint = tint;
    this.light = light;
    this.wake();
  }

  /** The label of a record without a cover. */
  private blank(): HTMLCanvasElement {
    const canvas = document.createElement('canvas'), c = canvas.getContext('2d')!;
    canvas.width = canvas.height = 256;
    c.fillStyle = '#c9c4b8';
    c.fillRect(0, 0, 256, 256);
    c.fillStyle = '#1d1d1f';
    c.textAlign = 'center';
    c.font = '700 40px system-ui, sans-serif';
    c.fillText('now', 128, 78);
    c.font = '500 13px system-ui, sans-serif';
    c.fillText('33⅓ · STEREO', 128, 200);
    c.fillRect(48, 127, 56, 1.5);
    c.fillRect(152, 127, 56, 1.5);
    return canvas;
  }

  // ── WebGL ─────────────────────────────────────────────────────────────────

  private texture(): WebGLTexture {
    const { gl } = this, it = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, it);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    return it;
  }

  private compile(name: string, ...sources: [string, string]): void {
    const { gl } = this, it = gl.createProgram();
    [gl.VERTEX_SHADER, gl.FRAGMENT_SHADER].forEach((kind, k) => {
      const shader = gl.createShader(kind)!;
      gl.shaderSource(shader, sources[k]!);
      gl.compileShader(shader);
      gl.attachShader(it, shader);
    });
    gl.linkProgram(it);
    this.programs.set(name, { it, at: new Map() });
  }

  /** The driver builds the programs beside the page, where it can; the deck shows once they are done. */
  private async compiled(): Promise<void> {
    const { gl } = this, DONE = 0x91b1, aside = gl.getExtension('KHR_parallel_shader_compile');
    for (const { it } of this.programs.values()) {
      while (aside && !gl.getProgramParameter(it, DONE)) await new Promise((next) => setTimeout(next, 30));
      if (gl.getProgramParameter(it, gl.LINK_STATUS)) continue;
      console.warn('deck:', gl.getProgramInfoLog(it), ...(gl.getAttachedShaders(it) ?? []).map((s) => gl.getShaderInfoLog(s)));
      return this.failed();
    }
    this.built = true;
    this.wake();
  }
  private built = false;

  private upload(part: Part): Drawn {
    const { gl } = this, vao = gl.createVertexArray();
    gl.bindVertexArray(vao);
    [part.mesh.p, part.mesh.n].forEach((data, slot) => {
      gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW);
      gl.enableVertexAttribArray(slot);
      gl.vertexAttribPointer(slot, 3, gl.FLOAT, false, 0, 0);
    });
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint32Array(part.mesh.i), gl.STATIC_DRAW);
    gl.bindVertexArray(null);
    return { ...part, vao, count: part.mesh.i.length };
  }

  private use(name: string): (uniform: string) => WebGLUniformLocation | null {
    const { it, at } = this.programs.get(name)!;
    this.gl.useProgram(it);
    return (uniform) => { if (!at.has(uniform)) at.set(uniform, this.gl.getUniformLocation(it, uniform)); return at.get(uniform)!; };
  }

  /** Buffers for the current size. */
  private sized(): Surface | null {
    const { gl, canvas } = this, fine = Math.min(devicePixelRatio, QUALITY[this.quality]!.fine);
    const width = Math.round(canvas.clientWidth * fine), height = Math.round(canvas.clientHeight * fine);
    if (!width || !height) return null;
    if (this.surface?.size[0] === width && this.surface.size[1] === height) return this.surface;
    this.surface?.free();
    canvas.width = width;
    canvas.height = height;
    const made: (() => void)[] = [], rough: [number, number] = [Math.ceil(width * 0.42), Math.ceil(height * 0.42)];
    const deep = gl.getExtension('EXT_color_buffer_float') ?? gl.getExtension('EXT_color_buffer_half_float') ? gl.RGBA16F : gl.RGBA8;
    const buffer = (): WebGLFramebuffer => { const it = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, it); made.push(() => gl.deleteFramebuffer(it)); return it; };
    const plane = (format: number, slot: number, [w, h] = [width, height], filter: number = gl.NEAREST): WebGLTexture => {
      const it = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, it);
      gl.texStorage2D(gl.TEXTURE_2D, 1, format, w!, h!);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, filter);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, filter);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0 + slot, gl.TEXTURE_2D, it, 0);
      made.push(() => gl.deleteTexture(it));
      return it;
    };
    const store = (format: number, slot: number, samples: number): void => {
      const it = gl.createRenderbuffer();
      gl.bindRenderbuffer(gl.RENDERBUFFER, it);
      gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, format, width, height);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, slot, gl.RENDERBUFFER, it);
      made.push(() => gl.deleteRenderbuffer(it));
    };
    const samples = Math.min(4, gl.getParameter(gl.MAX_SAMPLES) as number);
    const many = buffer();
    store(gl.RGBA8, gl.COLOR_ATTACHMENT0, samples);
    store(gl.DEPTH_COMPONENT24, gl.DEPTH_ATTACHMENT, samples);
    const one = buffer(), fresh = plane(gl.RGBA8, 0), sum = buffer(), summed = plane(deep, 0), still = buffer(), cache = plane(deep, 0, [width, height], gl.LINEAR);
    store(gl.DEPTH_COMPONENT24, gl.DEPTH_ATTACHMENT, 0);
    const light = buffer(), layers = [0, 1].map((slot) => plane(deep, slot, rough, gl.LINEAR));
    gl.drawBuffers([gl.COLOR_ATTACHMENT0, gl.COLOR_ATTACHMENT1]);
    this.lit = '';
    this.rested = -1; // nothing to add the first frame to
    return this.surface = { size: [width, height], many, one, fresh, sum, summed, still, cache, light, layers, rough, free: () => made.forEach((drop) => drop()) };
  }

  // ── moving ────────────────────────────────────────────────────────────────

  /** Ends it for good: the drawing takes over. */
  private quit(): void {
    if (!this.built) return;
    this.built = false;
    cancelAnimationFrame(this.loop);
    this.failed();
  }
  private wake(): void {
    this.rested = Math.min(this.rested, 0);
    if (this.loop || !this.built || !this.seen || document.hidden) return;
    this.last = 0;
    this.loop = requestAnimationFrame(this.tick);
  }

  private readonly tick = (now: number): void => {
    this.loop = 0;
    if (!this.built || !this.seen || document.hidden) return;
    const passed = this.last ? now - this.last : 1000 / 60;
    if (this.last && passed < 13) { this.loop = requestAnimationFrame(this.tick); return; } // 60 pictures a second are enough
    this.last = now;
    if (passed < 1500) this.judge(passed);
    if (!this.built) return;
    const moves = this.step(Math.min(passed, 60) / 1000);
    this.rested = this.rested < 0 ? -1 : moves ? 0 : this.rested + 1;
    this.draw();
    if (this.rested < 0) { this.rested = 0; }
    if (moves || this.rested < 72 || this.rounds < 30) this.loop = requestAnimationFrame(this.tick);
  };

  /** Frames that come late make the picture coarser. If that doesn't bring them sooner, something else is slow (a phone
   *  saving power, say), and it goes back to how it was. After a while without late frames it tries to be finer again. */
  private judge(passed: number): void {
    if (this.skip-- > 0) return;
    this.late.push(passed);
    if (this.late.length < (passed > 60 ? 8 : 40)) return;
    const usual = this.late.sort((a, b) => a - b)[Math.floor(this.late.length * 0.6)]!, { before } = this;
    this.late = [];
    this.before = 0;
    if (usual < 21) {
      this.bad = 0;
      if (++this.good < 12 || !this.quality || this.climbs > 2) return;
      [this.good, this.skip] = [0, 20];
      this.climbs++;
      this.quality--;
    } else if (before && usual > before * 0.88 && usual < 60) {
      this.quality = Math.max(0, this.quality - 1);
      this.skip = 1800;
    } else if (this.quality < QUALITY.length - 1) {
      this.good = 0;
      this.before = usual;
      this.quality = Math.min(QUALITY.length - 1, this.quality + (usual > 45 ? 2 : 1));
      this.skip = 6;
    } else if (usual > 120 && ++this.bad > 9) this.quit();
  }

  /** One moment later. False when nothing moves any more. */
  private step(dt: number): boolean {
    const near = (time: number): number => 1 - Math.exp(-dt / time);
    const { view, progress } = this, down = this.playing && progress !== null;
    const wanted = progress === null ? PARKED : armAt(radiusAt(progress));
    if (this.calm) { // no motion wanted: straight to where everything belongs
      const same = this.yaw === wanted && this.lift === (down ? 0 : 1);
      [this.yaw, this.lift, this.height] = [wanted, down ? 0 : 1, down ? this.surfaceUnder(wanted) : 0.1];
      return !same;
    }
    view.x += (view.toX - view.x) * near(0.35);
    view.y += (view.toY - view.y) * near(0.35);

    // The motor pulls the platter up in under a second and brakes it a little slower.
    const goal = this.playing ? FULL : 0;
    this.speed += (goal - this.speed) * near(goal ? 0.32 : 0.5);
    if (Math.abs(goal - this.speed) < 0.004) this.speed = goal;
    this.spin = (this.spin + this.speed * dt) % (Math.PI * 2);
    const turns = this.speed / (Math.PI * 2);
    this.dots = [202, 209, 216, 223].map((count, k) => { const shown = (count * turns) / 120; return (this.dots[k]! + (shown - Math.round(shown)) * 120 * dt + 1) % 1; });

    // The arm is lifted before it travels, and let down slowly where it belongs.
    if (Math.abs(wanted - this.yaw) > 0.012) this.travelling = true;
    const up = this.travelling || !down;
    this.lift += ((up ? (progress === null && !this.travelling ? 0.4 : 1) : 0) - this.lift) * near(up ? 0.11 : 0.3);
    if (this.travelling) {
      if (this.lift > 0.88) { this.sway += ((wanted - this.yaw) * 14 - this.sway * 7.5) * dt; this.yaw += this.sway * dt; }
      if (Math.abs(wanted - this.yaw) < 0.0015 && Math.abs(this.sway) < 0.01) { this.travelling = false; this.sway = 0; }
    } else this.yaw += (wanted - this.yaw) * near(0.8);

    // The needle rides the record's waves. Arm and needle are a weight on a spring, about 9 swings a second.
    const under = this.surfaceUnder(this.yaw), held = 0.105 * this.lift, target = Math.max(under * (this.lift < 0.3 ? 1 : 0), held);
    for (let k = 0; k < 4; k++) { this.bounce += ((target - this.height) * 3200 - this.bounce * 34) * (dt / 4); this.height += this.bounce * (dt / 4); }
    if (this.lift < 0.3) this.height = Math.max(this.height, under);

    const settled = Math.abs(target - this.height) < 0.0004 && Math.abs(this.bounce) < 0.002 && Math.abs(wanted - this.yaw) < 0.0003;
    return this.speed > 0 || this.travelling || !settled || Math.abs(view.toX - view.x) + Math.abs(view.toY - view.y) > 0.002;
  }

  /** Where the needle meets the record: its angle on the record, and how high the record is there. */
  private surfaceUnder(yaw: number): number {
    const x = ARM.pivot[0] + ARM.length * Math.cos(yaw), z = ARM.pivot[2] + ARM.length * Math.sin(yaw), r = Math.hypot(x, z);
    return r > RECORD.radius ? 0 : warp(r, Math.atan2(z, x) - this.spin);
  }

  private groups(): Record<Group, Mat> {
    const [x, y, z] = ARM.pivot, tip = this.yaw - this.spin;
    const wobble = this.lift < 0.2 ? (OFF_CENTRE / 2.2) * Math.cos(tip) : 0;
    const yaw = mul(move(x, y, z), turn(this.yaw + wobble)), pitch = Math.asin((RECORD.top + this.height + ARM.drop - y) / ARM.length);
    return {
      deck: move(0, 0, 0), spin: turn(this.spin), yaw, pitch: mul(yaw, raise(pitch)),
      lever: mul(move(x + 0.27, 0.12, z + 0.13), turn(-0.25), basis([1, 0, 0], [0, Math.cos(0.75 * this.lift - 0.3), -Math.sin(0.75 * this.lift - 0.3)], [0, Math.sin(0.75 * this.lift - 0.3), Math.cos(0.75 * this.lift - 0.3)])),
    };
  }

  // ── drawing ───────────────────────────────────────────────────────────────

  private draw(): void {
    const { gl } = this, surface = this.sized();
    if (!surface) return;
    const [width, height] = surface.size, rays = QUALITY[this.quality]!, groups = this.groups();
    const eyeAt = (across: number, high: number): Vec => [LENS.at[0] + LENS.away * Math.cos(high) * Math.sin(across), LENS.at[1] + LENS.away * Math.sin(high), LENS.at[2] + LENS.away * Math.cos(high) * Math.cos(across)];
    const middle = eyeAt(0, LENS.high), eye = eyeAt(this.view.x * 0.045, LENS.high - this.view.y * 0.03);
    // The whole deck fits the width; a taller canvas shows more above and below it.
    const aspect = width / height, fov = 2 * Math.atan(Math.tan(LENS.fov / 2) * Math.max(1, 1.24 / aspect));
    const lens = perspective(fov, aspect, 5, 30), front = mul(lens, look(middle, LENS.at)), view = mul(lens, look(eye, LENS.at));
    const from: number[] = [], to: number[] = [], bound = [...apply(groups.pitch, [-0.55, 0, 0]), 0.24, ...apply(groups.pitch, [2.34, -0.08, -0.1]), 0];
    for (const [list, m] of [[ARM_CAPSULES, groups.pitch], [DECK_CAPSULES, groups.deck]] as const) for (const [a, b, r, gives] of list) { from.push(...apply(m, a), r); to.push(...apply(m, b), gives); }

    // Every round looks from a hair further aside, which smooths the edges.
    const nudge = (step: number): number => (((this.rounds * step) % 1) - 0.5) * 2;
    const shaken = mul(move(nudge(0.7548776662) / width, nudge(0.569840291) / height, 0), front);
    let still = false;
    const start = (name: string, count: number): ReturnType<Deck['use']> => {
      const at = this.use(name);
      gl.uniformMatrix4fv(at('uView'), false, still ? shaken : view);
      gl.uniformMatrix4fv(at('uFront'), false, front);
      gl.uniform3fv(at('uEye'), still ? middle : eye);
      gl.uniform3fv(at('uTint'), this.tint);
      gl.uniform1f(at('uRoom'), this.light ? 1.75 : 1);
      gl.uniform1f(at('uDark'), this.light ? 0.42 : 0.8);
      gl.uniform1f(at('uSpin'), this.spin);
      gl.uniform1f(at('uBlur'), this.speed / 60);
      gl.uniform1i(at('uRays'), count);
      gl.uniform1i(at('uFrame'), still ? this.rounds : this.frame);
      gl.uniform4fv(at('uFrom'), from);
      gl.uniform4fv(at('uTo'), to);
      gl.uniform4fv(at('uBound'), bound);
      ['uCover', 'uGroove', 'uWear', 'uCache', 'uQuiet', 'uLoud'].forEach((name_, slot) => gl.uniform1i(at(name_), slot));
      gl.uniform2f(at('uSize'), width, height);
      gl.uniform4fv(at('uDots'), this.dots);
      gl.uniform4f(at('uStrobe'), ...STROBE, 0.9);
      return at;
    };
    const paint = (at: ReturnType<Deck['use']>, part: Drawn): void => {
      gl.uniformMatrix4fv(at('uModel'), false, mul(groups[part.group], part.at));
      gl.uniform3fv(at('uBase'), part.base);
      gl.uniform1f(at('uMetal'), part.metal);
      gl.uniform1f(at('uRough'), part.rough);
      gl.uniform1i(at('uPattern'), part.pattern);
      gl.bindVertexArray(part.vao);
      gl.drawElements(gl.TRIANGLES, part.count, gl.UNSIGNED_INT, 0);
    };
    const each = (look_: Look, name: string, count: number, which: (part: Drawn) => boolean = () => true): void => {
      const list = this.drawn.filter((part) => part.look === look_ && which(part));
      if (list.length) { const at = start(name, count); list.forEach((part) => paint(at, part)); }
    };
    const into = (buffer: WebGLFramebuffer | null, [w, h]: [number, number], share = 1): void => {
      gl.bindFramebuffer(gl.FRAMEBUFFER, buffer);
      gl.viewport(0, 0, w, h);
      if (share < 1) { gl.enable(gl.BLEND); gl.blendFunc(gl.CONSTANT_ALPHA, gl.ONE_MINUS_CONSTANT_ALPHA); gl.blendColor(0, 0, 0, share); } else gl.disable(gl.BLEND);
    };
    const textures = (...list: (WebGLTexture | null)[]): void => list.forEach((it, slot) => { gl.activeTexture(gl.TEXTURE0 + slot); gl.bindTexture(gl.TEXTURE_2D, it); });
    const { cover, groove, wear: worn } = this.textures;
    this.frame++;
    gl.clearColor(0, 0, 0, 0);

    // 1. What stands still and doesn't shine: all of it at first, then strip by strip, each round adding to the picture.
    const STILL: Look[] = ['part', 'bare', 'platter', 'wood', 'table'];
    const first = !this.lit, lit = `${this.light} ${this.tint}`, strip = this.frame % STRIPS;
    if (lit !== this.lit) this.rounds = first ? 0 : Math.min(this.rounds, 2);
    this.lit = lit;
    still = true;
    into(surface.still, surface.size, first ? 1 : 1 / (Math.min(this.rounds, this.rested > 0 ? 99 : this.travelling ? 5 : 10) + 1.5));
    textures(cover, groove, worn);
    gl.enable(gl.DEPTH_TEST);
    if (!first) {
      const high = Math.ceil(height / STRIPS);
      gl.enable(gl.SCISSOR_TEST);
      gl.scissor(0, high * strip, width, high);
    }
    gl.depthMask(true);
    gl.depthFunc(gl.LEQUAL);
    gl.clear(first ? gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT : gl.DEPTH_BUFFER_BIT);
    gl.colorMask(false, false, false, false);
    gl.enable(gl.POLYGON_OFFSET_FILL); // a hair further away, so that the same surface passes afterwards
    gl.polygonOffset(1, 2);
    paint(start('depth', 0), this.whole);
    for (const name of ['bare', 'platter'] as const) each(name, 'depth', 0);
    gl.disable(gl.POLYGON_OFFSET_FILL);
    gl.colorMask(true, true, true, true);
    gl.depthMask(false);
    for (const name of STILL) each(name, name, rays.still, matt);
    gl.disable(gl.SCISSOR_TEST);
    gl.disable(gl.DEPTH_TEST);
    still = false;
    if (!first && strip === STRIPS - 1) this.rounds++;

    // 2. Reflections in the record.
    into(surface.light, surface.rough, first ? 1 : this.rested > 0 ? 1 / (this.rested + 4) : 0.26);
    if (first) gl.clear(gl.COLOR_BUFFER_BIT);
    each('light', 'light', rays.record);

    // 3. Everything, with its edges smoothed: the record, metal and dots anew, the rest out of 1.
    into(surface.many, surface.size);
    gl.enable(gl.DEPTH_TEST);
    gl.depthMask(true);
    gl.depthFunc(gl.LEQUAL);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    textures(cover, groove, worn, surface.cache, ...surface.layers);
    each('part', 'part', rays.arm, (part) => !matt(part));
    each('record', 'record', 0);
    each('platter', 'dots', 0);
    paint(start('cached', 0), this.whole);
    gl.bindVertexArray(null);
    gl.disable(gl.DEPTH_TEST);
    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, surface.many);
    gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, surface.one);
    gl.blitFramebuffer(0, 0, width, height, 0, 0, width, height, gl.COLOR_BUFFER_BIT, gl.NEAREST);

    // 4. Added to the frames before it: a trace of them while things move, all of them evenly at rest.
    into(surface.sum, surface.size, this.rested < 0 ? 1 : this.rested === 0 ? 0.65 : 1 / (this.rested + 1.5));
    textures(surface.fresh);
    gl.uniform1i(this.use('show')('uNew'), 0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    into(null, surface.size);
    textures(surface.summed);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    if (this.frame === 1) this.ready();
  }
}
