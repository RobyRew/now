import { gsap } from 'gsap';

// By default GSAP slows its clock when frames are rare. In a tab that comes back from the background the needle would
// then lag behind the song, so it follows real time instead.
gsap.ticker.lagSmoothing(0);

// Geometry of components/Turntable.astro: the arm's angle that puts the needle on a radius (law of cosines between
// the pivot, the record's centre and the needle).
const PIVOT = { x: 356, y: 52 };
const CENTRE = { x: 200, y: 200 };
const NEEDLE = 203; // from the pivot
const OUTER = 141; // where the first groove starts
const INNER = 70; // where the last one ends
const PARKED = -5; // degrees, beside the record

const dx = CENTRE.x - PIVOT.x;
const dy = CENTRE.y - PIVOT.y;
const distance = Math.hypot(dx, dy);
const toCentre = (Math.atan2(dy, dx) * 180) / Math.PI;

function angleAt(radius: number): number {
  const cos = (distance ** 2 + NEEDLE ** 2 - radius ** 2) / (2 * distance * NEEDLE);
  return toCentre - (Math.acos(cos) * 180) / Math.PI - 90;
}

/** The flat record player, for browsers that can't draw the real one. */
export class Drawing {
  private spin: gsap.core.Tween | null = null;
  private arm: SVGGElement;
  private cover: SVGImageElement;
  private playing = false;
  private readonly still = matchMedia('(prefers-reduced-motion: reduce)').matches;

  constructor(root: SVGSVGElement) {
    this.arm = root.querySelector('[data-arm]')!;
    this.cover = root.querySelector('[data-cover]')!;
    gsap.set(this.arm, { svgOrigin: `${PIVOT.x} ${PIVOT.y}`, rotation: PARKED });
    if (!this.still) {
      this.spin = gsap.to(root.querySelector('[data-record]'), {
        rotation: 360, svgOrigin: `${CENTRE.x} ${CENTRE.y}`, duration: 5.4, ease: 'none', repeat: -1, paused: true,
      });
    }
  }

  setCover(url: string): void {
    if (this.cover.getAttribute('href') === url) return;
    if (url) this.cover.setAttribute('href', url);
    else this.cover.removeAttribute('href');
  }

  /** `progress` is 0 to 1, or null when nothing is on the record. The motor takes a moment to start and to stop. */
  set(playing: boolean, progress: number | null): void {
    const angle = progress === null ? PARKED : angleAt(OUTER - (OUTER - INNER) * Math.min(1, Math.max(0, progress)));
    const moved = Math.abs(Number(gsap.getProperty(this.arm, 'rotation')) - angle);
    gsap.to(this.arm, { rotation: angle, svgOrigin: `${PIVOT.x} ${PIVOT.y}`, duration: this.still ? 0 : moved > 1 ? 1.1 : 0.9, ease: moved > 1 ? 'power2.inOut' : 'none', overwrite: true });
    if (playing === this.playing || !this.spin) return;
    this.playing = playing;
    if (playing) this.spin.play();
    gsap.to(this.spin, { timeScale: playing ? 1 : 0, duration: playing ? 1.2 : 1.8, ease: 'power2.out', overwrite: true, onComplete: () => void (playing || this.spin?.pause()) });
  }
}
