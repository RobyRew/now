import { apiUrl } from '../config';

export interface Now {
  playing: boolean; paused: boolean; title: string; artist: string; cover: string; context: string; context_kind: string;
  device: string; device_type: string; user: string; when: string; account: number; song_url: string; artist_url: string;
  context_url: string; user_url: string; play_url: string; progress_ms: number; duration_ms: number;
}
export interface Answer { now: Now | null; live: number; at: string }
export interface About { mode: 'read-only' | 'login'; version: string; accounts: number; endpoints: Record<string, string> }

export async function about(): Promise<About> {
  const response = await fetch(apiUrl('/api'));
  if (!response.ok) throw new Error(`the service answered ${response.status}`);
  return (await response.json()) as About;
}

/** Calls back with the current answer and on every change. The browser reconnects by itself. */
export function listen(onAnswer: (answer: Answer) => void, onLost: (lost: boolean) => void): void {
  const source = new EventSource(apiUrl('/api/events'));
  source.addEventListener('now', (event) => { onLost(false); onAnswer(JSON.parse((event as MessageEvent<string>).data) as Answer); });
  source.onerror = () => {
    onLost(true);
    if (source.readyState === EventSource.CLOSED) setTimeout(() => listen(onAnswer, onLost), 15_000);
  };
}

/** Follows a song between two answers: where it is, once a second. */
export class Progress {
  private at = 0;
  private from = 0;
  private song: Now | null = null;
  constructor(private readonly draw: (ms: number, song: Now) => void) {
    setInterval(() => { if (this.song?.playing && document.visibilityState === 'visible') this.tick(); }, 1000);
  }
  /** `at` is the performance.now() at which song.progress_ms was true. */
  set(song: Now | null, at = performance.now()): void { this.song = song; this.at = at; this.from = song?.progress_ms ?? 0; this.tick(); }
  private tick(): void {
    if (!this.song) return;
    const ms = this.from + (this.song.playing ? performance.now() - this.at : 0);
    this.draw(Math.min(ms, this.song.duration_ms || ms), this.song);
  }
}

export const clock = (ms: number): string => `${Math.floor(ms / 60_000)}:${String(Math.floor(ms / 1000) % 60).padStart(2, '0')}`;

export function ago(stamp: string): string {
  const seconds = (new Date(stamp).getTime() - Date.now()) / 1000;
  if (Number.isNaN(seconds)) return '';
  const format = new Intl.RelativeTimeFormat('en', { numeric: 'auto' });
  for (const [unit, size] of [['day', 86_400], ['hour', 3600], ['minute', 60]] as const) {
    if (Math.abs(seconds) >= size) return format.format(Math.round(seconds / size), unit);
  }
  return 'just now';
}
