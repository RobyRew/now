// What plays: the panel with the controls, the small bar for phones, the queue and the lyrics.
import { ago, clock, Progress } from '../lib/live';
import { tintFrom } from '../lib/tint';
import { call, mine, type Player, type Song } from './api';
import { devices, here, play, playHere, player, playOn, problem, send, tell, watch, where } from './control';
import { $, copy, make, setRange, text } from './dom';

const seek = $<HTMLInputElement>('[data-seek]');
const volume = $<HTMLInputElement>('[data-volume]');
const sleep = $<HTMLSelectElement>('[data-sleep]');
const heart = $<HTMLButtonElement>('[data-like]');
let dragging: 'seek' | 'volume' | '' = '';

const progress = new Progress((ms, song) => {
  if (dragging === 'seek') return;
  setRange(seek, song.duration_ms ? (ms / song.duration_ms) * 1000 : 0);
  text('[data-elapsed]', clock(ms));
});

// ── liked or not ────────────────────────────────────────────────────────────

const liked = new Map<string, boolean>();
export async function isLiked(uri: string): Promise<boolean | undefined> {
  if (!liked.has(uri) && uri.startsWith('spotify:track:')) {
    const { ok, body } = await call<{ saved: Record<string, boolean> }>('GET', mine(`/api/me/saved?uris=${uri}`));
    if (ok) liked.set(uri, body.saved[uri] ?? false);
  }
  return liked.get(uri);
}
export async function like(uri: string, on: boolean): Promise<void> {
  liked.set(uri, on);
  draw();
  const { ok } = await call(on ? 'PUT' : 'DELETE', mine('/api/me/liked'), { uris: [uri] });
  if (!ok) { liked.set(uri, !on); tell('Spotify didn’t save that. Try again.'); }
}
export const forgetLikes = (): void => liked.clear();
heart.addEventListener('click', () => { const uri = player()?.uri; if (uri) void like(uri, heart.getAttribute('aria-pressed') !== 'true'); });

// ── drawing ─────────────────────────────────────────────────────────────────

let shownSong = '', shownDevices = '', shownQueue = '';

export function draw(): void {
  const seen = player(), now = seen?.now ?? null, active = seen?.devices.find((d) => d.active);
  const on = Boolean(now && (now.playing || now.paused));
  for (const part of document.querySelectorAll('[data-player]')) part.toggleAttribute('data-playing', Boolean(now?.playing));
  for (const name of document.querySelectorAll('[data-title]')) name.textContent = now?.title ?? 'Nothing playing';
  for (const name of document.querySelectorAll('[data-artist]')) name.textContent = now ? now.artist + (on || !now.when ? '' : ` · last played ${ago(now.when)}`) : 'Pick something from your library.';
  for (const image of document.querySelectorAll<HTMLImageElement>('[data-cover], [data-small-cover]')) {
    image.hidden = !now?.cover;
    if (now?.cover && image.getAttribute('src') !== now.cover) image.src = now.cover;
  }
  tintFrom(now?.cover ?? '');
  text('[data-length]', clock(now?.duration_ms ?? 0));
  seek.disabled = !on;
  progress.set(now, seen?.at);
  for (const button of document.querySelectorAll('[data-do="toggle"]')) button.setAttribute('aria-label', now?.playing ? 'Pause' : 'Play');
  $('[data-do="shuffle"]').setAttribute('aria-pressed', String(seen?.shuffle ?? false));
  const repeat = seen?.repeat ?? 'off';
  $('[data-do="repeat"]').setAttribute('aria-pressed', String(repeat !== 'off'));
  $('[data-do="repeat"]').setAttribute('aria-label', `Repeat: ${{ off: 'off', context: 'all', track: 'this song' }[repeat]}`);
  $('[data-repeat-one]').hidden = repeat !== 'track';
  volume.disabled = here.active || active?.volume == null;
  if (active?.volume != null && dragging !== 'volume') setRange(volume, active.volume);
  sleep.disabled = here.active;
  sleep.options[0]!.textContent = seen?.sleep_seconds ? 'Turn the timer off' : 'Off';
  if (!seen?.sleep_seconds) sleep.value = '0';
  text('[data-player-status]', problem() || status(seen));
  $('[data-web-player]').hidden = !(here.active ? here.preview || here.silent : seen && !devices().length);

  const uri = seen?.uri ?? '';
  heart.hidden = !uri.startsWith('spotify:track:');
  heart.setAttribute('aria-pressed', String(liked.get(uri) ?? false));
  heart.setAttribute('aria-label', liked.get(uri) ? 'Remove from Liked Songs' : 'Save to Liked Songs');
  if (uri !== shownSong) {
    shownSong = uri;
    document.title = now ? `${now.title} · ${now.artist}` : 'Player';
    if (uri) void isLiked(uri).then(draw).catch(() => undefined);
    void lyrics();
  }
  for (const row of document.querySelectorAll<HTMLElement>('[data-uri]')) row.toggleAttribute('data-current', row.dataset.uri === uri && uri !== '');
  drawDevices(seen);
  drawQueue(seen);
}

function status(seen: Player | null): string {
  if (here.active && here.silent) return 'Press play in the Spotify player below: this browser wants a click there first.';
  if (here.active && here.preview) return 'Only previews: this browser isn’t logged in to Spotify, or keeps its cookies from other sites.';
  if (seen?.sleep_seconds) return 'The sleep timer is on.';
  return '';
}

function drawDevices(seen: Player | null): void {
  const found = [...devices().map((d) => ({ id: d.id, name: d.name || 'Unnamed device', on: Boolean(seen?.devices.find((s) => s.id === d.id)?.active) })), { id: '', name: 'This browser', on: here.active }];
  const key = JSON.stringify(found);
  if (key === shownDevices) return;
  shownDevices = key;
  $('[data-devices]').replaceChildren(...found.map(({ id, name, on }) => {
    const button = make('button', { type: 'button', className: 'rw-chip', textContent: name });
    button.setAttribute('aria-pressed', String(on));
    button.addEventListener('click', () => (id ? playOn(id) : playHere()));
    return button;
  }));
}

// ── up next ─────────────────────────────────────────────────────────────────

function drawQueue(seen: Player | null): void {
  const queue = seen?.queue ?? [];
  const key = queue.map((song) => `${song.uid}${song.uri}${song.title}${song.queued}`).join();
  if (key === shownQueue) return;
  shownQueue = key;
  $('[data-queue-empty]').hidden = queue.length > 0;
  $('[data-clear-queue]').hidden = !queue.some((song) => song.queued);
  const rows = (list: Song[]): HTMLElement[] => list.map((song) => {
    const row = copy('#queued');
    songInto(row, song);
    $('[data-play]', row).addEventListener('click', () => {
      const context = song.queued ? '' : seen?.context_uri ?? '';
      if (here.active) return play([...queue.slice(queue.indexOf(song))], 0, context);
      play([song, ...queue.slice(queue.indexOf(song) + 1)], 0, /^spotify:(album|playlist|artist|user:[^:]+:collection)/.test(context) ? context : '');
    });
    const first = $<HTMLButtonElement>('[data-first]', row), out = $<HTMLButtonElement>('[data-out]', row);
    first.hidden = song === queue[0];
    first.disabled = out.disabled = !song.uid;
    first.addEventListener('click', () => send('arrange-queue', { uids: [song.uid] }));
    out.addEventListener('click', () => send('unqueue', { uid: song.uid }));
    return row;
  });
  $('[data-queued]').replaceChildren(...rows(queue.filter((song) => song.queued)));
  $('[data-upcoming]').replaceChildren(...rows(queue.filter((song) => !song.queued)));
  $('[data-upcoming-title]').hidden = !(queue.some((song) => song.queued) && queue.some((song) => !song.queued));
}
$('[data-clear-queue]').addEventListener('click', () => send('clear-queue'));

export function songInto(row: HTMLElement, song: Song): void {
  const image = $<HTMLImageElement>('img', row);
  if (song.cover) image.src = song.cover; else image.removeAttribute('src');
  text('[data-name]', song.title, row);
  text('[data-sub]', song.artist, row);
  row.dataset.uri = song.uri;
  row.toggleAttribute('data-current', song.uri === player()?.uri);
}

// ── lyrics ──────────────────────────────────────────────────────────────────

interface Lyrics { synced: boolean; provider: string; lines: { at_ms: number | null; words: string }[] }
const words = new Map<string, Lyrics | null>();
let sung: Lyrics | null = null, line = -1, wanted = false;

/** Lyrics are asked for only while they are looked at. */
export function lookAtLyrics(on: boolean): void { wanted = on; if (on) void lyrics(); }

async function lyrics(): Promise<void> {
  if (!wanted) return;
  const uri = player()?.uri ?? '', box = $('[data-lyrics]');
  if (!uri.startsWith('spotify:track:')) { sung = null; return box.replaceChildren(make('p', { className: 'text-ink-3', textContent: uri ? 'Podcasts have no lyrics.' : 'Play a song to see its lyrics.' })); }
  if (!words.has(uri)) {
    box.replaceChildren(make('p', { className: 'text-ink-3', textContent: 'Asking Spotify for the lyrics…' }));
    const { ok, body } = await call<Lyrics>('GET', mine(`/api/me/lyrics/${uri.split(':')[2]}`));
    words.set(uri, ok && body.lines.length ? body : null);
  }
  if (player()?.uri !== uri) return;
  sung = words.get(uri) ?? null;
  line = -1;
  if (!sung) return box.replaceChildren(make('p', { className: 'text-ink-3', textContent: 'Spotify has no lyrics for this song.' }));
  const { synced } = sung;
  box.replaceChildren(...sung.lines.map(({ at_ms, words: said }) => {
    if (!synced) return make('p', { className: 'lyric', textContent: said || ' ' });
    const button = make('button', { type: 'button', className: 'lyric', textContent: said || '♪' });
    button.addEventListener('click', () => send('seek', { position_ms: at_ms }));
    return button;
  }), ...(sung.provider ? [make('p', { className: 'mt-6 text-sm text-ink-3', textContent: `Lyrics from ${sung.provider}` })] : []));
  box.scrollTop = 0;
  sing();
}

function sing(): void {
  if (!wanted || !sung?.synced || document.visibilityState !== 'visible') return;
  const at = where() + 150;
  let current = -1;
  sung.lines.forEach((l, n) => { if ((l.at_ms ?? Infinity) <= at) current = n; });
  if (current === line) return;
  line = current;
  const box = $('[data-lyrics]');
  [...box.children].forEach((child, n) => { child.toggleAttribute('data-sung', n < line); child.toggleAttribute('data-now', n === line); });
  const now = box.children[line] as HTMLElement | undefined;
  if (now && !box.matches(':hover')) box.scrollTo({ top: now.offsetTop - box.clientHeight / 2 + now.offsetHeight / 2, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
}
setInterval(sing, 200);

// ── the controls ────────────────────────────────────────────────────────────

function press(what: string): void {
  const seen = player();
  if (what === 'toggle') return send(seen?.now?.playing ? 'pause' : 'play', !seen?.now?.playing && !here.active && !devices().some((d) => d.active) && devices()[0] ? { device: devices()[0]!.id } : {});
  if (what === 'shuffle') return send('shuffle', { on: !seen?.shuffle });
  if (what === 'repeat') return send('repeat', { mode: ({ off: 'context', context: 'track', track: 'off' } as const)[seen?.repeat ?? 'off'] });
  send(what);
}
for (const button of document.querySelectorAll<HTMLButtonElement>('[data-do]')) button.addEventListener('click', () => press(button.dataset.do!));

const chosen = (): number => Math.round((seek.valueAsNumber / 1000) * (player()?.now?.duration_ms ?? 0));
seek.addEventListener('input', () => { dragging = 'seek'; setRange(seek, seek.valueAsNumber); text('[data-elapsed]', clock(chosen())); });
seek.addEventListener('change', () => { dragging = ''; send('seek', { position_ms: chosen() }); });
volume.addEventListener('input', () => { dragging = 'volume'; setRange(volume, volume.valueAsNumber); send('volume', { percent: volume.valueAsNumber }); });
volume.addEventListener('change', () => { dragging = ''; });
sleep.addEventListener('change', () => send('sleep', { seconds: Number(sleep.value) }));

addEventListener('keydown', (event) => {
  const field = event.target instanceof HTMLElement && event.target.closest('input:not([type="range"]), textarea, select, button, a, dialog, [contenteditable]');
  if (field || event.metaKey || event.ctrlKey || event.altKey || $('[data-view="admin"]').hidden) return;
  if (event.key === ' ') { event.preventDefault(); press('toggle'); }
});

// Under the big panel's place on a phone, the small bar keeps the controls in reach.
new IntersectionObserver(([entry]) => { $('[data-bar]').toggleAttribute('data-away', !entry!.isIntersecting); }, { rootMargin: '-64px 0px 0px' }).observe($('[data-controls]'));
$('[data-to-panel]').addEventListener('click', () => scrollTo({ top: 0, behavior: 'smooth' }));
// A picture that doesn't load leaves its plain square, not a broken image.
document.addEventListener('error', ({ target }) => { if (target instanceof HTMLImageElement) target.removeAttribute('src'); }, { capture: true });

watch(draw);
