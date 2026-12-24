// Hearing music in this browser: Spotify's own embedded player, moved from page to song by this file.
//
// The frame is Spotify's. It plays whole songs when this browser is logged in at open.spotify.com, and 30-second
// previews when it isn't. It is loaded when somebody asks for sound here, not before. The page talks to it with the
// messages Spotify's iFrame API script sends (play, pause, resume, seek), without loading that script next to the
// admin session. If Spotify changes them, the frame's own buttons still work.
import type { Now } from '../lib/live';
import type { Device, Player, Song } from './api';

const HOST = 'https://open.spotify.com';
const PREVIEW_MAX = 31_000;
interface Update { isPaused?: boolean; isBuffering?: boolean; position?: number; duration?: number }

export class Here {
  active = false;
  /** Spotify plays a preview: this browser isn't logged in there, or can't tell the frame that it is. */
  preview = false;
  silent = false;
  private list: Song[] = [];
  private index = 0;
  private context = '';
  private frame: HTMLIFrameElement | null = null;
  private playing = false;
  private started = false;
  private loading = false;
  private position = 0;
  private duration = 0;
  private at = 0;
  private shuffled = false;
  private repeat: Player['repeat'] = 'off';
  private quiet = 0;
  private from = 0; // where a song taken over from a device goes on, once the frame plays the whole of it

  constructor(private readonly slot: HTMLElement, private readonly changed: () => void) {
    addEventListener('message', (event: MessageEvent<{ type?: string; payload?: Update }>) => {
      if (event.origin !== HOST || !this.frame || event.source !== this.frame.contentWindow) return;
      if (event.data?.type === 'ready') { this.loading = false; this.tell('load_complete_ack'); this.tell('play'); }
      // Until the next song's frame is ready, the last one still reports, its end even twice.
      if (event.data?.type === 'playback_update' && event.data.payload && !this.loading) this.update(event.data.payload);
    });
  }

  get song(): Song | undefined { return this.list[this.index]; }

  start(list: Song[], index = 0, context = '', from = 0): void {
    this.active = true;
    this.list = [...list];
    this.context = context;
    this.load(Math.max(0, Math.min(index, list.length - 1)), from);
  }

  stop(): void {
    this.active = this.playing = false;
    clearTimeout(this.quiet);
    this.frame?.remove();
    this.frame = null;
    this.slot.hidden = true;
  }

  where(): number { return this.position + (this.playing ? performance.now() - this.at : 0); }

  /** What the page draws, in the shape the API gives for a real device. */
  player(devices: Device[]): Player {
    const song = this.song;
    const now = song ? {
      playing: this.playing, paused: !this.playing, title: song.title, artist: song.artist, cover: song.cover, progress_ms: this.position,
      duration_ms: this.duration || song.duration_ms, device: 'This browser', when: '', context: '', context_kind: '', device_type: '', user: '', account: 0,
      song_url: '', artist_url: '', context_url: '', user_url: '', play_url: '',
    } satisfies Now : null;
    return { account: 0, now, uri: song?.uri ?? '', context_uri: this.context, shuffle: this.shuffled, repeat: this.repeat, devices: devices.map((d) => ({ ...d, active: false })),
      queue: this.list.slice(this.index + 1).map((s, n) => ({ ...s, uid: `here${this.index + 1 + n}` })), sleep_seconds: null, at: this.at };
  }

  /** A command of the page, done here. */
  take(action: string, body: Record<string, unknown>): void {
    const place = (uid: unknown): number => Number(String(uid).slice(4));
    switch (action) {
      case 'pause': this.tell('pause'); this.move(this.where(), false); break;
      case 'play': if (this.frame) { this.tell('resume'); this.move(this.position, true); } else if (this.song) this.load(this.index); break;
      case 'seek': this.tell('seek', { timestamp: Number(body.position_ms) / 1000 }); this.move(Number(body.position_ms), this.playing); break;
      case 'next': this.step(1, true); break;
      case 'previous': if (this.where() > 3000 || this.index === 0) this.take('seek', { position_ms: 0 }); else this.load(this.index - 1); break;
      case 'shuffle': this.shuffled = Boolean(body.on); if (this.shuffled) this.list = [...this.list.slice(0, this.index + 1), ...mixed(this.list.slice(this.index + 1))]; break;
      case 'repeat': this.repeat = body.mode as Player['repeat']; break;
      case 'unqueue': this.list.splice(place(body.uid), 1); break;
      case 'arrange-queue': { const [moved] = this.list.splice(place((body.uids as string[])[0]), 1); if (moved) this.list.splice(this.index + 1, 0, moved); break; }
      case 'clear-queue': this.list = this.list.filter((song, n) => n <= this.index || !song.queued); break;
    }
    this.changed();
  }

  add(song: Song): void {
    const after = this.list.findIndex((s, n) => n > this.index && !s.queued);
    this.list.splice(after < 0 ? this.list.length : after, 0, { ...song, queued: true });
    this.changed();
  }

  private load(index: number, from = 0): void {
    this.index = index;
    const [, kind, id] = this.song?.uri.split(':') ?? [];
    if (!kind || !id) return;
    this.preview = this.silent = this.started = false;
    this.duration = 0;
    this.from = from;
    this.loading = true;
    this.move(from, true);
    const frame = this.frame ?? document.createElement('iframe');
    frame.title = 'Spotify player';
    frame.allow = 'autoplay; clipboard-write; encrypted-media; fullscreen; picture-in-picture';
    frame.className = 'block h-20 w-full rounded-xl border-0';
    frame.src = `${HOST}/embed/${kind}/${id}?utm_source=generator${document.documentElement.dataset.theme === 'light' ? '' : '&theme=0'}`;
    if (!this.frame) { this.frame = frame; this.slot.replaceChildren(frame); }
    this.slot.hidden = false;
    clearTimeout(this.quiet);
    this.quiet = window.setTimeout(() => { if (!this.started && this.active) { this.silent = true; this.move(from, false); this.changed(); } }, 9000);
    this.changed();
  }

  private step(by: number, asked = false): void {
    if (this.repeat === 'track' && !asked) return this.load(this.index);
    const next = this.index + by;
    if (next < this.list.length) return this.load(next);
    if (this.repeat === 'context' && this.list.length) return this.load(0);
    this.tell('pause');
    this.move(0, false);
    this.changed();
  }

  private update({ isPaused = false, isBuffering = false, position = 0, duration = 0 }: Update): void {
    const was = this.playing;
    if (duration) this.duration = duration;
    this.preview = duration > 0 && duration < PREVIEW_MAX && (this.song?.duration_ms ?? 0) > duration + 5000;
    if (!isPaused && !isBuffering && position > 0 && !this.started) {
      this.started = true;
      this.silent = false;
      if (this.from > 5000 && !this.preview) return this.take('seek', { position_ms: this.from });
    }
    // The end: a last report at the full length, still "playing", or paused and back at zero.
    if (this.started && duration > 0 && (position >= duration - 60 || (isPaused && was && position === 0))) return this.step(1);
    // Before the first sound the frame reports "paused": the page keeps showing what was asked for.
    this.move(position, this.started ? !isPaused : this.playing);
    this.changed();
  }

  private move(position: number, playing: boolean): void { this.position = Math.max(0, position); this.playing = playing; this.at = performance.now(); }
  private tell(command: string, more: Record<string, unknown> = {}): void { this.frame?.contentWindow?.postMessage({ command, ...more }, HOST); }
}

function mixed<T>(list: T[]): T[] {
  const out = [...list];
  for (let n = out.length - 1; n > 0; n--) { const m = Math.floor(Math.random() * (n + 1)); [out[n], out[m]] = [out[m]!, out[n]!]; }
  return out;
}
