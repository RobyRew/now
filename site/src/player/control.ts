// The player's state and its commands.
//
// A click changes the screen at once. The command goes to the service, which answers when Spotify has taken it, and
// the player's real state comes by push (/api/player/events). Until that state shows the change, what was asked for
// is laid over it as an `Expected`; it goes away when the real state agrees, when Spotify refuses, or after a while.
import type { Now } from '../lib/live';
import { account, call, mine, says, SignedOut, type Account, type Player, type Song } from './api';
import { Here } from './here';
import { $ } from './dom';

interface Expected { group: string; over: (player: Player) => Player; met: (player: Player) => boolean; until: number }
type Body = Record<string, unknown>;

let real: Player | null = null;
let expected: Expected[] = [];
let note = '';
let before: Song[] = []; // what played earlier in the same album or playlist, for "previous"
const watchers = new Set<() => void>();
export const watch = (draw: () => void): void => void watchers.add(draw);
const changed = (): void => { for (const draw of watchers) draw(); };

export const here = new Here($('[data-here]'), changed);
export const problem = (): string => note;
export const devices = (): Player['devices'] => real?.devices ?? [];

export function player(): Player | null {
  if (here.active) return here.player(devices());
  return real && expected.reduce((seen, change) => change.over(seen), real);
}
export const where = (seen = player()): number => (seen?.now ? Math.min(seen.now.progress_ms + (seen.now.playing ? performance.now() - seen.at : 0), seen.now.duration_ms || Infinity) : 0);
export const tell = (words: string): void => { note = words; changed(); };

// ── what Spotify says ───────────────────────────────────────────────────────

let source: EventSource | null = null;
let onAccounts: (accounts: Account[]) => void = () => undefined;
let onLost: () => void = () => undefined;

/** Follow the player of the picked account. `lost` is called when the stream ended for good: signed out, for one. */
export function follow(accounts: typeof onAccounts = onAccounts, lost: typeof onLost = onLost): void {
  [onAccounts, onLost] = [accounts, lost];
  source?.close();
  const stream = source = new EventSource(mine('/api/player/events'));
  stream.addEventListener('player', (event) => {
    const last = real;
    real = { ...(JSON.parse((event as MessageEvent<string>).data) as Player), at: performance.now() };
    if (last?.account !== real.account || last.context_uri !== real.context_uri) before = [];
    else if (before.at(-1)?.uri === real.uri) before.pop();
    else if (last.uri !== real.uri && last.now) before = [...before.slice(-20), asSong(last)];
    if (note === says('no_account') || note === says('account_not_connected') || note === says('service_unreachable')) note = '';
    settle();
  });
  stream.addEventListener('problem', (event) => {
    const code = JSON.parse((event as MessageEvent<string>).data) as string;
    real = null;
    expected = [];
    note = code === 'no_account' ? '' : says(code);
    changed();
  });
  stream.addEventListener('accounts', (event) => onAccounts(JSON.parse((event as MessageEvent<string>).data) as Account[]));
  stream.onerror = () => { if (stream === source && stream.readyState === EventSource.CLOSED) setTimeout(() => stream === source && onLost(), 3000); };
}

function settle(): void {
  const now = performance.now();
  expected = expected.filter((change) => change.until > now && !(real && change.met(real)));
  changed();
}

// ── what somebody asks for ──────────────────────────────────────────────────

const asNow = (song: Song, seen: Player): Now => ({
  context: '', context_kind: '', device: '', device_type: '', user: '', when: '', account: seen.account, song_url: '', artist_url: '', context_url: '', user_url: '', play_url: '',
  ...seen.now, playing: true, paused: false, title: song.title, artist: song.artist, cover: song.cover, duration_ms: song.duration_ms, progress_ms: 0,
});
const asSong = ({ uri, now }: Player): Song => ({ uri, title: now?.title ?? '', artist: now?.artist ?? '', cover: now?.cover ?? '', duration_ms: now?.duration_ms ?? 0 });

/** What the player will look like once Spotify has done it. Every change names the result, not the step to it, so a
 *  newer one of the same group replaces an older one. */
function expect(action: string, body: Body, seen: Player, upcoming?: Song[], song?: Song): Omit<Expected, 'until'> | null {
  const at = performance.now();
  const track = (next: Song, queue: Song[], context = seen.context_uri): Omit<Expected, 'until'> => ({
    group: 'track', met: (p) => p.uri === next.uri && Boolean(p.now?.playing),
    over: (p) => ({ ...p, at, uri: next.uri, context_uri: context, queue, now: asNow(next, p) }),
  });
  const queue = (list: Song[], met: Expected['met']): Omit<Expected, 'until'> => ({ group: 'queue', met, over: (p) => ({ ...p, queue: list }) });
  switch (action) {
    case 'pause': case 'play': {
      if (action === 'play' && body.uri) return song ? track(song, upcoming ?? [], String(body.uri)) : null;
      const playing = action === 'play', progress_ms = where(seen);
      return { group: 'playing', met: (p) => p.now?.playing === playing, over: (p) => ({ ...p, at, now: p.now && { ...p.now, playing, paused: !playing, progress_ms } }) };
    }
    case 'next': return seen.queue[0] ? track(seen.queue[0], seen.queue.slice(1)) : null;
    case 'previous': case 'seek': {
      // Early in a song Spotify goes to the one before it, later it starts the song again.
      const last = before.at(-1);
      if (action === 'previous' && last && where(seen) < 3000 && real?.uri === seen.uri) return track(last, [asSong(seen), ...seen.queue]);
      const progress_ms = action === 'seek' ? Number(body.position_ms) : 0;
      return { group: 'seek', met: (p) => p.uri !== seen.uri || Math.abs(where(p) - progress_ms - (p.now?.playing ? performance.now() - at : 0)) < 2500,
        over: (p) => ({ ...p, at, now: p.now && { ...p.now, progress_ms } }) };
    }
    case 'volume': return { group: 'volume', met: (p) => Math.abs((p.devices.find((d) => d.active)?.volume ?? 0) - Number(body.percent)) <= 2,
      over: (p) => ({ ...p, devices: p.devices.map((d) => (d.active ? { ...d, volume: Number(body.percent) } : d)) }) };
    case 'shuffle': return { group: 'shuffle', met: (p) => p.shuffle === body.on, over: (p) => ({ ...p, shuffle: Boolean(body.on) }) };
    case 'repeat': return { group: 'repeat', met: (p) => p.repeat === body.mode, over: (p) => ({ ...p, repeat: body.mode as Player['repeat'] }) };
    case 'transfer': return { group: 'device', met: (p) => p.devices.some((d) => d.active && d.id === body.device), over: (p) => ({ ...p, devices: p.devices.map((d) => ({ ...d, active: d.id === body.device })) }) };
    case 'queue': {
      if (!song) return null;
      const by = seen.queue.filter((s) => s.queued);
      const had = new Set(real?.queue.map((s) => s.uid));
      return queue([...by, { ...song, uid: '', queued: true }, ...seen.queue.filter((s) => !s.queued)], (p) => p.queue.some((s) => s.queued && s.uri === song.uri && !had.has(s.uid)));
    }
    case 'unqueue': return queue(seen.queue.filter((s) => s.uid !== body.uid), (p) => !p.queue.some((s) => s.uid === body.uid));
    case 'arrange-queue': { const first = (body.uids as string[])[0]; return queue([...seen.queue.filter((s) => s.uid === first), ...seen.queue.filter((s) => s.uid !== first)], (p) => p.queue[0]?.uid === first); }
    case 'clear-queue': return queue(seen.queue.filter((s) => !s.queued), (p) => !p.queue.some((s) => s.queued));
    case 'sleep': return { group: 'sleep', met: (p) => (p.sleep_seconds !== null) === Number(body.seconds) > 0, over: (p) => ({ ...p, sleep_seconds: Number(body.seconds) || null }) };
  }
  return null;
}

const EDITS = new Set(['unqueue', 'arrange-queue', 'clear-queue', 'queue']);

/** One command, on the screen now and at Spotify as soon as the ones before it are through. */
export function send(action: string, body: Body = {}, song?: Song, upcoming?: Song[]): void {
  note = '';
  if (here.active) return action === 'queue' ? song && here.add(song) : here.take(action, body);
  const seen = player();
  const change = seen && expect(action, body, seen, upcoming, song);
  let laid: Expected | undefined;
  if (change) {
    // A new song makes what was asked about the old one pointless.
    const gone = change.group === 'track' ? ['track', 'seek', 'playing', 'queue'] : [change.group];
    const wait = EDITS.has(action) ? 12_000 : 6000;
    laid = { ...change, until: performance.now() + wait };
    expected = [...expected.filter((e) => !gone.includes(e.group)), laid];
    setTimeout(settle, wait + 50);
  }
  changed();
  void post(action, body).then((code) => {
    if (!code) return;
    expected = expected.filter((e) => e !== laid);
    tell(says(code));
  });
}

interface Job { action: string; body: Body; done: ((code: string) => void)[] }
/** Commands go out one after the other, so Spotify gets them in the order they were asked for. Changes to the queue
 *  take longer and have a line of their own. */
class Line {
  private readonly jobs: Job[] = [];
  private busy = false;
  add(action: string, body: Body): Promise<string> {
    return new Promise((done) => {
      const waiting = ['volume', 'seek'].includes(action) && this.jobs.find((job) => job.action === action);
      if (waiting) { waiting.body = body; waiting.done.push(done); } else this.jobs.push({ action, body, done: [done] });
      void this.run();
    });
  }
  private async run(): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    for (let job = this.jobs.shift(); job; job = this.jobs.shift()) {
      let code = '';
      try {
        const { ok, body } = await call('POST', `${mine(`/api/player/${job.action}`)}${account ? '&' : '?'}wait=0`, job.body);
        if (!ok) code = body.error ?? 'failed';
      } catch (error) { if (!(error instanceof SignedOut)) code = 'failed'; }
      for (const done of job.done) done(code);
    }
    this.busy = false;
  }
}
const lines = [new Line(), new Line()] as const;
const post = (action: string, body: Body): Promise<string> => lines[EDITS.has(action) ? 1 : 0].add(action, body);

// ── starting something ──────────────────────────────────────────────────────

/** Play a song, inside its album or playlist when it has one. With no Spotify app open anywhere it plays here. */
export function play(list: Song[], index = 0, context = ''): void {
  const song = list[index];
  if (!song) return;
  const active = devices().some((d) => d.active);
  if (here.active || (!active && !devices().length)) {
    if (!here.active) note = 'No Spotify app is open, so it plays in this browser.';
    return here.start(list, index, context);
  }
  const place = context && context !== song.uri ? { uri: context, track: song.uri } : { uri: song.uri };
  send('play', { ...place, ...(active ? {} : { device: devices()[0]!.id }) }, song, context ? list.slice(index + 1, index + 16) : []);
}

/** Take the sound to this browser, from wherever it plays now. */
export function playHere(): void {
  if (here.active) return;
  const seen = player();
  const from = where(seen);
  if (seen?.now?.playing) send('pause');
  note = seen?.uri ? '' : 'Pick a song and it plays here.';
  here.active = true;
  if (seen?.uri && seen.now) here.start([{ uri: seen.uri, title: seen.now.title, artist: seen.now.artist, cover: seen.now.cover, duration_ms: seen.now.duration_ms }, ...seen.queue], 0, seen.context_uri, from);
  changed();
}

export function playOn(device: string): void {
  if (!here.active) return send('transfer', { device });
  const { uri, context_uri: context, now } = here.player([]), at = Math.round(here.where()), song = here.song, going = now?.playing;
  here.stop();
  if (!going || !song) return send('transfer', { device });
  const inside = /^spotify:(album|playlist|artist|collection|user:[^:]+:collection)/.test(context);
  send('play', { ...(inside ? { uri: context, track: uri } : { uri }), position_ms: here.preview ? 0 : at, device }, song);
}
