// The record player on the live page: the 3D one from deck/, or the drawing where the browser can't show it.
import type { Deck } from '../deck/deck';
import type { Drawing } from './drawing';

export class Turntable {
  private deck: Deck | null = null;
  private drawing: Drawing | null = null;
  private cover = '';
  private song = '';
  private state: [playing: boolean, progress: number | null] = [false, null];

  constructor(private readonly root: HTMLElement) { void this.open(); }

  private async open(): Promise<void> {
    // The first time, a browser needs a moment to build the deck's programs. If that takes long, the drawing stands in.
    const waiting = setTimeout(() => void this.draw(), 2000);
    const over = (): void => {
      clearTimeout(waiting);
      this.deck = null;
      this.root.classList.remove('is-ready');
      this.root.querySelector('canvas')?.remove();
      void this.draw();
    };
    try {
      const { Deck } = await import('../deck/deck');
      this.deck = new Deck(this.root.querySelector('canvas')!, () => {
        clearTimeout(waiting);
        this.root.classList.add('is-ready');
        this.drawing?.set(false, null);
        this.drawing = null;
      }, over);
      if (this.song) this.deck.setSong(this.song);
      if (this.cover) this.deck.setCover(this.cover);
      this.colours();
      new MutationObserver(() => this.colours()).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'style'] });
      this.deck.set(...this.state);
    } catch {
      over();
    }
  }

  private async draw(): Promise<void> {
    const { Drawing } = await import('./drawing');
    if (this.drawing || this.root.classList.contains('is-ready')) return;
    const svg = this.root.querySelector<SVGSVGElement>('[data-drawing]')!;
    svg.removeAttribute('hidden');
    this.drawing = new Drawing(svg);
    this.drawing.setCover(this.cover);
    this.drawing.set(...this.state);
  }

  /** The page's tint (lib/tint.ts) and theme reach into the picture: its colour is on the walls of the room. */
  private colours(): void {
    const root = document.documentElement, tint = getComputedStyle(root).getPropertyValue('--tint').trim().split(/\s+/).map((c) => (Number(c) / 255) ** 2.2);
    if (tint.length === 3 && tint.every(Number.isFinite)) this.deck?.setColours(tint as [number, number, number], root.dataset.theme === 'light');
  }

  setSong(song: string, cover: string): void {
    if (song !== this.song) { this.song = song; this.deck?.setSong(song); }
    if (cover === this.cover) return;
    this.cover = cover;
    this.deck?.setCover(cover);
    this.drawing?.setCover(cover);
  }

  /** `progress` is 0 to 1, or null when nothing is on the record. */
  set(playing: boolean, progress: number | null): void {
    this.state = [playing, progress];
    this.deck?.set(playing, progress);
    this.drawing?.set(playing, progress);
  }
}
