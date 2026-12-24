// Your library, a playlist, an album, an artist, and search: everything there is to play.
import { closePopover, openPopover, toast } from '@robyrew/ui/behaviors.js';
import { icon, type IconName } from '@robyrew/ui/icons';
import { clock } from '../lib/live';
import { call, forget, mine, says, show, songOf, type Entry, type Song } from './api';
import { play, player, send } from './control';
import { $, copy, make, text } from './dom';
import { isLiked, like, songInto } from './panel';

interface List extends Entry { items: Entry[]; total: number }
interface Shelf { items: Entry[]; total: number; filters: string[] }
const PAGE = 100;
const LIKED = 'spotify:collection:tracks';
const place = $('[data-place]');
const field = $<HTMLInputElement>('#find-q');
let turn = 0; // grows with every view: an answer for an older one is dropped

const go = (hash: string): void => { onward = true; location.hash = hash; };
/** Whether the last change of address was a step forward: a link or a choice, not the browser's Back. Read once. */
let onward = false;
document.addEventListener('click', ({ target }) => { if (target instanceof Element && target.closest('a[href^="#/"]')) onward = true; }, { capture: true });
export function steppedOn(): boolean { const was = onward; onward = false; return was; }
const KINDS: Record<string, string> = { playlist: 'Playlist', album: 'Album', artist: 'Artist', track: 'Song', show: 'Podcast', episode: 'Episode', folder: 'Folder', liked: 'Playlist' };
const nameOf = (entry: Entry): string => entry.title || entry.name || '';
const about = (entry: Entry): string => [
  entry.kind === 'album' && entry.type && entry.type !== 'album' ? entry.type[0]!.toUpperCase() + entry.type.slice(1) : KINDS[entry.kind] ?? '',
  entry.artists?.map((a) => a.name).join(', ') || entry.owner || entry.publisher || '',
  entry.kind === 'liked' && entry.tracks != null ? `${entry.tracks.toLocaleString('en')} songs` : entry.kind === 'folder' && entry.playlists ? `${entry.playlists} playlists` : '',
].filter(Boolean).join(' · ');
const addressOf = (entry: Entry): string => (entry.kind === 'liked' ? '#/liked' : entry.kind === 'folder' ? `#/folder/${encodeURIComponent(entry.uri)}` : `#/${entry.kind}/${entry.id}`);
const quiet = (words: string): HTMLElement => make('p', { className: 'py-3 text-ink-3', textContent: words });
const waiting = (): HTMLElement => { const box = make('div', { className: 'flex items-center gap-3 py-3 text-ink-3' }, make('span', { className: 'rw-spinner' }), 'Asking Spotify…'); box.setAttribute('role', 'status'); return box; };

// ── menus ───────────────────────────────────────────────────────────────────

type Choice = { icon: IconName; label: string; run: () => void; danger?: boolean; stay?: boolean } | 'line';
const menu = $<HTMLDialogElement>('#things');

function openMenu(anchor: HTMLElement, label: string, choices: Choice[]): void {
  fillMenu(choices);
  menu.setAttribute('aria-label', label);
  openPopover(menu, { anchor });
}
function fillMenu(choices: Choice[]): void {
  $('.rw-menu', menu).replaceChildren(...choices.map((choice) => {
    if (choice === 'line') return make('div', { className: 'rw-menu__sep' });
    const item = make('button', { type: 'button', className: `rw-menu__item${choice.danger ? ' rw-menu__item--danger' : ''}` },
      make('span', { className: 'rw-menu__icon' }, icon(choice.icon, { size: 17 })), make('span', { className: 'rw-menu__label', textContent: choice.label }));
    item.addEventListener('click', () => { if (!choice.stay) void closePopover(menu); choice.run(); });
    return item;
  }));
}

async function change(method: string, path: string, body: unknown, done: string): Promise<boolean> {
  const { ok, body: answer } = await call(method, mine(path), body);
  toast(ok ? { title: done, tone: 'ok', timeout: 2600, placement: 'bottom' } : { title: says(answer.error), tone: 'error', placement: 'bottom' });
  // After something was taken away, what was kept from before would show it again for a moment.
  if (ok && method !== 'POST' && method !== 'PUT') { forget('/api/me/library'); forget('/api/me/playlists'); }
  return ok;
}

async function choosePlaylist(song: Song): Promise<void> {
  const draw = ({ items }: Shelf): void => fillMenu([
    { icon: 'plus', label: 'New playlist', run: () => void newPlaylist([song.uri]) }, 'line',
    ...items.filter((p) => p.can_edit).map((p) => ({ icon: 'music' as const, label: nameOf(p), run: () => void change('POST', `/api/me/playlists/${p.id}/tracks`, { uris: [song.uri] }, `Added to ${nameOf(p)}`) })),
  ]);
  draw({ items: [], total: 0, filters: [] });
  await show<Shelf>(mine('/api/me/playlists?limit=100'), draw, () => menu.open);
}

async function newPlaylist(uris: string[] = []): Promise<void> {
  const name = prompt('Name of the new playlist')?.trim();
  if (!name) return;
  const { ok, body } = await call<Entry>('POST', mine('/api/me/playlists'), { name });
  if (!ok) return void toast({ title: says(body.error), tone: 'error', placement: 'bottom' });
  forget('/api/me/');
  if (uris.length) return void change('POST', `/api/me/playlists/${body.id}/tracks`, { uris }, `Added to ${name}`);
  go(`#/playlist/${body.id}`);
}

async function radio(uri: string): Promise<void> {
  const [, kind, id] = uri.split(':');
  const { ok, body } = await call<{ items: Entry[] }>('GET', `/api/${kind}s/${id}/radio`);
  if (ok && body.items[0]) go(`#/playlist/${body.items[0].id}`); else toast({ title: 'Spotify has no radio for this.', tone: 'warn', placement: 'bottom' });
}

function songMenu(anchor: HTMLElement, entry: Entry, song: Song, inside?: { list: List; row: HTMLElement }): void {
  const track = entry.kind === 'track';
  const choices = (kept?: boolean): Choice[] => [
    { icon: 'plus', label: 'Add to the queue', run: () => enqueue(song) },
    ...(track ? [{ icon: 'heart' as const, label: kept ? 'Remove from Liked Songs' : 'Save to Liked Songs', run: () => void like(song.uri, !kept) },
      { icon: 'list' as const, label: 'Add to a playlist', stay: true, run: () => void choosePlaylist(song) }] : []),
    ...(inside?.list.can_edit && song.uid ? [{ icon: 'trash' as const, label: 'Remove from this playlist', danger: true, run: () => void takeOut(inside.list, song, inside.row) }] : []),
    'line',
    ...(entry.artists ?? []).slice(0, 3).filter((a) => a.uri).map((a) => ({ icon: 'mic' as const, label: a.name, run: () => go(`#/artist/${a.uri.split(':')[2]}`) })),
    ...(entry.album?.uri ? [{ icon: 'music' as const, label: entry.album.title, run: () => go(`#/album/${entry.album!.uri.split(':')[2]}`) }] : []),
    ...(track ? [{ icon: 'zap' as const, label: 'Song radio', run: () => void radio(song.uri) }] : []),
    { icon: 'external', label: 'Open in Spotify', run: () => void open(entry.url, '_blank', 'noreferrer') },
  ];
  openMenu(anchor, song.title, choices());
  if (track) void isLiked(song.uri).then((kept) => { if (kept && menu.open && menu.getAttribute('aria-label') === song.title) fillMenu(choices(true)); }).catch(() => undefined);
}

async function takeOut(list: List, song: Song, row: HTMLElement): Promise<void> {
  row.hidden = true;
  if (await change('DELETE', `/api/me/playlists/${list.id}/tracks`, { uids: [song.uid] }, `Removed from ${nameOf(list)}`)) row.remove(); else row.hidden = false;
}

function enqueue(song: Song): void {
  send('queue', { uri: song.uri }, song);
  toast({ title: `${song.title} is in the queue`, tone: 'ok', timeout: 2200, placement: 'bottom' });
}

// ── rows ────────────────────────────────────────────────────────────────────

/** Rows of songs. `songs` is everything in the album or playlist they play from (`context`) and `from` where these rows
 *  start in it; `list` lets rows be taken out of it. */
function songRows(entries: Entry[], context: string, songs: Song[], list?: List, from = 0): HTMLElement[] {
  return entries.map((entry, n) => {
    const song = songs[from + n]!, row = copy('#song');
    songInto(row, song);
    text('[data-length]', entry.duration_ms ? clock(entry.duration_ms) : '', row);
    $('[data-play]', row).addEventListener('click', () => play(songs, from + n, context));
    $('[data-add]', row).addEventListener('click', () => enqueue(song));
    $('[data-more]', row).addEventListener('click', (event) => songMenu(event.currentTarget as HTMLElement, entry, song, list && { list, row }));
    return row;
  });
}

/** Rows of things that open: playlists, albums, artists, podcasts, folders. */
function thingRows(entries: Entry[]): HTMLElement[] {
  return entries.filter((entry) => KINDS[entry.kind]).map((entry) => {
    const row = copy('#thing'), image = $<HTMLImageElement>('img', row), from = entry.cover || entry.image;
    if (from) image.src = from;
    image.classList.toggle('rounded-full', entry.kind === 'artist');
    $<HTMLAnchorElement>('a', row).href = addressOf(entry);
    text('[data-name]', nameOf(entry), row);
    text('[data-sub]', about(entry), row);
    $('[data-pinned]', row).hidden = !entry.pinned;
    const button = $<HTMLButtonElement>('[data-play]', row);
    button.hidden = ['folder', 'show'].includes(entry.kind);
    button.setAttribute('aria-label', `Play ${nameOf(entry)}`);
    button.addEventListener('click', () => void playThing(entry));
    return row;
  });
}

const group = (title: string, rows: HTMLElement[], more?: string): HTMLElement[] => (rows.length ? [
  make('div', { className: 'mt-6 flex items-baseline justify-between first:mt-0' }, make('h3', { className: 'font-semibold', textContent: title }),
    ...(more ? [make('a', { className: 'text-sm text-ink-2 hover:text-ink', href: more, textContent: 'Show more' })] : [])),
  make('ul', { className: 'rows' }, ...rows),
] : []);

/** Where a thing's songs come from. */
function songsOf(kind: string, id: string, offset = 0, limit = PAGE): string {
  if (kind === 'playlist') return mine(`/api/me/playlists/${id}?limit=${limit}&offset=${offset}`);
  if (kind === 'liked') return mine(`/api/me/liked?limit=${limit}&offset=${offset}`);
  return `/api/${kind}s/${id}/${kind === 'artist' ? 'top-tracks' : 'tracks'}?limit=200`;
}

async function playThing(entry: Entry): Promise<void> {
  const context = entry.kind === 'liked' ? LIKED : entry.uri;
  const { ok, body } = await call<{ items: Entry[] }>('GET', songsOf(entry.kind, entry.id, 0, 50));
  if (!ok || !body.items.length) return void toast({ title: ok ? 'There’s nothing in it to play.' : says(body.error), tone: 'warn', placement: 'bottom' });
  play(body.items.map((item) => songOf(item, entry.cover)), 0, context);
}

// ── the library ─────────────────────────────────────────────────────────────

let filter = '', order = 'recent';
let shelf: Entry[] = []; // what the library showed last, to find something in it without asking

async function library(folder = ''): Promise<void> {
  const mark = ++turn, still = (): boolean => mark === turn;
  const rows = make('ul', { className: 'rows' }), chips = make('div', { className: 'flex flex-wrap items-center gap-2 pb-3' });
  place.replaceChildren(...(folder ? [back()] : []), chips, rows, waiting());
  const path = (offset = 0): string => mine(`/api/me/library?limit=${PAGE}&offset=${offset}&order=${order}${filter ? `&filter=${encodeURIComponent(filter)}` : ''}${folder ? `&folder=${encodeURIComponent(folder)}` : ''}`);
  const draw = (found: Shelf): void => {
    if (!filter && !folder) shelf = found.items;
    const sort = make('select', { className: 'rw-field ml-auto w-auto text-sm', id: 'sort' }, ...[['recent', 'Recent'], ['added', 'Recently added'], ['name', 'A to Z'], ['creator', 'Creator']].map(([value, label]) => new Option(label, value, false, value === order)));
    sort.setAttribute('aria-label', 'Sort by');
    sort.addEventListener('change', () => { order = sort.value; void library(folder); });
    const add = make('button', { type: 'button', className: 'rw-btn rw-btn--sm' }, icon('plus', { size: 15 }), 'New playlist');
    add.addEventListener('click', () => void newPlaylist());
    chips.replaceChildren(...(found.filters.length > 1 || filter ? ['', ...found.filters].map((name) => {
      const chip = make('button', { type: 'button', className: 'rw-chip', textContent: name || 'All' });
      chip.setAttribute('aria-pressed', String(name === filter));
      chip.addEventListener('click', () => { filter = name; void library(folder); });
      return chip;
    }) : []), add, sort);
    rows.replaceChildren(...thingRows(found.items));
    place.replaceChildren(...(folder ? [back()] : []), chips, rows, ...(found.items.length ? [] : [quiet('Nothing here yet. Search for something and save it.')]));
    if (found.total > found.items.length) more(rows, found.items.length, found.total, still, async (offset) => {
      const { ok, body } = await call<Shelf>('GET', path(offset));
      if (ok) rows.append(...thingRows(body.items));
      return ok ? body.items.length : 0;
    });
  };
  const code = await show<Shelf>(path(), draw, still);
  if (code && still()) failed(() => library(folder), code);
}

/** Loads the next page when the end of the list comes into view. */
function more(rows: HTMLElement, have: number, total: number, still: () => boolean, load: (offset: number) => Promise<number>): void {
  const end = waiting();
  rows.after(end);
  let busy = false;
  const observer = new IntersectionObserver(async ([entry]) => {
    if (!entry!.isIntersecting || busy) return;
    busy = true;
    const got = await load(have).catch(() => 0);
    busy = false;
    have += got;
    if (!still() || !got || have >= total) { observer.disconnect(); end.remove(); return; }
    observer.unobserve(end);
    observer.observe(end);
  }, { rootMargin: '600px' });
  observer.observe(end);
}

const back = (): HTMLElement => {
  const button = make('button', { type: 'button', className: 'rw-btn rw-btn--sm rw-btn--plain -ml-2 mb-2' }, '‹ Back');
  button.addEventListener('click', () => (history.length > 1 ? history.back() : go('#/')));
  return button;
};
function failed(again: () => unknown, code?: string): void {
  const button = make('button', { type: 'button', className: 'rw-btn rw-btn--sm mt-2', textContent: 'Try again' });
  button.addEventListener('click', () => again());
  place.replaceChildren(back(), quiet(says(code)), button);
}

// ── one playlist, album, artist or podcast ──────────────────────────────────

function head(entry: Entry, facts: string, songs: () => Song[], context: string): HTMLElement {
  const top = copy('#head'), image = $<HTMLImageElement>('img', top), from = entry.cover || entry.image;
  if (from) image.src = from;
  image.classList.toggle('rounded-full', entry.kind === 'artist');
  text('[data-kind]', KINDS[entry.kind] ?? '', top);
  text('[data-name]', nameOf(entry), top);
  text('[data-sub]', facts, top);
  text('[data-about]', (entry.description ?? '').replace(/<[^>]*>/g, ''), top);
  const start = (mix: boolean): void => {
    const list = songs();
    if (!list.length) return;
    if ((player()?.shuffle ?? false) !== mix) send('shuffle', { on: mix });
    play(list, mix ? Math.floor(Math.random() * list.length) : 0, context);
  };
  $('[data-start]', top).addEventListener('click', () => start(false));
  $('[data-mix]', top).addEventListener('click', () => start(true));
  $('[data-mix]', top).hidden = entry.kind === 'show';
  const keep = $<HTMLButtonElement>('[data-keep]', top), own = entry.kind === 'liked' || Boolean(entry.can_rename);
  keep.hidden = own;
  const label = (on: boolean): void => { keep.setAttribute('aria-pressed', String(on)); keep.textContent = entry.kind === 'artist' ? (on ? 'Following' : 'Follow') : on ? 'Saved' : 'Save'; };
  label(false);
  if (!own) void call<{ saved: Record<string, boolean> }>('GET', mine(`/api/me/saved?uris=${entry.uri}`)).then(({ ok, body }) => ok && label(body.saved[entry.uri] ?? false)).catch(() => undefined);
  keep.addEventListener('click', async () => {
    const on = keep.getAttribute('aria-pressed') !== 'true';
    label(on);
    if (!await change(on ? 'PUT' : 'DELETE', '/api/me/library', { uris: [entry.uri] }, on ? 'Saved to your library' : 'Removed from your library')) label(!on);
  });
  const dots = $<HTMLButtonElement>('[data-more]', top);
  dots.hidden = entry.kind === 'liked';
  dots.addEventListener('click', () => openMenu(dots, nameOf(entry), [
    ...(['album', 'artist'].includes(entry.kind) ? [{ icon: 'zap' as const, label: 'Radio', run: () => void radio(entry.uri) }] : []),
    ...(entry.can_rename ? [{ icon: 'pencil' as const, label: 'Rename', run: () => void rename(entry, top) }] : []),
    { icon: 'external', label: 'Open in Spotify', run: () => void open(entry.url, '_blank', 'noreferrer') },
    ...(entry.can_rename ? ['line' as const, { icon: 'trash' as const, label: 'Delete playlist', danger: true, run: () => void drop(entry) }] : []),
  ]));
  return top;
}

async function rename(entry: Entry, top: HTMLElement): Promise<void> {
  const name = prompt('Name of the playlist', nameOf(entry))?.trim();
  if (name && name !== nameOf(entry) && await change('PATCH', `/api/me/playlists/${entry.id}`, { name }, 'Renamed')) { entry.title = name; text('[data-name]', name, top); }
}
async function drop(entry: Entry): Promise<void> {
  if (!confirm(`Delete ${nameOf(entry)}? Spotify keeps deleted playlists for 90 days, under your account on spotify.com.`)) return;
  if (await change('DELETE', `/api/me/playlists/${entry.id}`, undefined, 'Deleted')) go('#/');
}

const plural = (n: number, word: string): string => `${n.toLocaleString('en')} ${word}${n === 1 ? '' : 's'}`;

async function playlist(id: string): Promise<void> {
  const mark = ++turn, still = (): boolean => mark === turn, is = id ? 'playlist' : 'liked';
  place.replaceChildren(back(), waiting());
  const draw = (found: List): void => {
    const list: List = id ? found : { ...found, kind: 'liked', id: '', uri: LIKED, url: '', title: 'Liked Songs' };
    const songs = found.items.map((item) => songOf(item)), rows = make('ul', { className: 'rows mt-4' }, ...songRows(found.items, list.uri, songs, list));
    place.replaceChildren(back(), head(list, [list.owner, plural(found.total, 'song')].filter(Boolean).join(' · '), () => songs, list.uri), rows, ...(songs.length ? [] : [quiet('No songs yet. Search for one and add it from its menu.')]));
    if (found.total > found.items.length) more(rows, found.items.length, found.total, still, async (offset) => {
      const { ok, body } = await call<List>('GET', songsOf(is, id, offset));
      if (!ok) return 0;
      const from = songs.length;
      songs.push(...body.items.map((item) => songOf(item)));
      rows.append(...songRows(body.items, list.uri, songs, list, from));
      return body.items.length;
    });
  };
  const code = await show<List>(songsOf(is, id), draw, still);
  if (code && still()) failed(() => playlist(id), code);
}

async function thing(kind: 'album' | 'artist' | 'show', id: string): Promise<void> {
  const mark = ++turn, still = (): boolean => mark === turn;
  place.replaceChildren(back(), waiting());
  const first = kind === 'show' ? `/api/shows/${id}/episodes?limit=50` : songsOf(kind, id);
  const [entry, listed] = await Promise.all([call<Entry>('GET', `/api/${kind}s/${id}`), call<{ items: Entry[] }>('GET', first)]);
  if (!still()) return;
  if (!entry.ok) return failed(() => thing(kind, id), entry.body.error);
  const it = entry.body, items = listed.ok ? listed.body.items : [];
  const songs = items.map((item) => ({ ...songOf(item, it.cover), ...(item.artists?.length ? {} : { artist: nameOf(it) }) }));
  const facts = kind === 'album' ? [it.artists?.map((a) => a.name).join(', '), it.released?.slice(0, 4), plural(items.length, 'song')] : kind === 'artist' ? [it.monthly_listeners ? `${it.monthly_listeners.toLocaleString('en')} monthly listeners` : ''] : [it.publisher];
  place.replaceChildren(back(), head(it, facts.filter(Boolean).join(' · '), () => songs, it.uri),
    ...(kind === 'artist' ? group('Popular', songRows(items, it.uri, songs)) : [make('ul', { className: 'rows mt-4' }, ...songRows(items, it.uri, songs))]));
  if (kind !== 'artist') return;
  const [releases, related] = await Promise.all(['albums?limit=30', 'related?limit=12'].map((rest) => call<{ items: Entry[] }>('GET', `/api/artists/${id}/${rest}`)));
  if (still()) place.append(...group('Albums and singles', releases!.ok ? thingRows(releases!.body.items) : []), ...group('Fans also like', related!.ok ? thingRows(related!.body.items) : []));
}

// ── search ──────────────────────────────────────────────────────────────────

const GROUPS = [['track', 'Songs'], ['artist', 'Artists'], ['album', 'Albums'], ['playlist', 'Playlists'], ['show', 'Podcasts'], ['episode', 'Episodes']] as const;

async function search(query: string, only = ''): Promise<void> {
  const mark = ++turn, still = (): boolean => mark === turn;
  if (/^(https:\/\/open\.spotify\.com\/|spotify:)/.test(query)) {
    place.replaceChildren(waiting());
    const { ok, body } = await call<Entry>('GET', `/api/lookup?url=${encodeURIComponent(query)}`);
    if (!still()) return;
    if (!ok) return failed(() => search(query), body.error);
    return void place.replaceChildren(make('ul', { className: 'rows' }, ...(['track', 'episode'].includes(body.kind) ? songRows([body], '', [songOf(body)]) : thingRows([body]))));
  }
  const words = query.toLowerCase().split(/\s+/);
  const own = only ? [] : shelf.filter((entry) => { const said = `${nameOf(entry)} ${about(entry)}`.toLowerCase(); return words.every((word) => said.includes(word)); }).slice(0, 4);
  // Your own things and the last results are there at once; Spotify's answer to a new question takes most of a second.
  const old = place.querySelector('[data-found]');
  if (old) { old.querySelector('[data-own]')!.replaceChildren(...group('In your library', thingRows(own))); old.toggleAttribute('data-old', true); }
  else place.replaceChildren(...group('In your library', thingRows(own)), waiting());
  const kinds = only || 'track,artist,album,playlist,show';
  const draw = (found: Record<string, Entry[]>): void => {
    const box = make('div');
    box.dataset.found = '';
    const top = make('div');
    top.dataset.own = '';
    top.append(...(only ? [back()] : group('In your library', thingRows(own))));
    box.append(top);
    for (const [kind, title] of GROUPS) {
      const entries = (found[kind] ?? []).filter((entry) => entry.uri), full = `#/search/${encodeURIComponent(query)}/${kind}`;
      const songs = entries.map((entry) => songOf(entry));
      box.append(...group(title, ['track', 'episode'].includes(kind) ? songRows(entries, '', songs) : thingRows(entries), !only && entries.length >= 5 ? full : undefined));
    }
    if (box.childElementCount === 1) box.append(quiet('Nothing found.'));
    place.replaceChildren(box);
  };
  const code = await show(`/api/search?limit=${only ? 50 : 5}&type=${kinds}&q=${encodeURIComponent(query)}`, draw, still);
  if (code && still()) failed(() => search(query, only), code);
}

let typing = 0;
field.addEventListener('input', () => {
  clearTimeout(typing);
  typing = window.setTimeout(() => {
    const query = field.value.trim();
    const hash = query.length > 1 ? `#/search/${encodeURIComponent(query)}` : '#/';
    // One entry in the history for the whole search, not one per letter.
    if (location.hash.startsWith('#/search/') && query.length > 1) { history.replaceState(null, '', hash); void browse(); } else if (location.hash !== hash) go(hash);
  }, 220);
});
$('[data-find]').addEventListener('submit', (event) => { event.preventDefault(); field.blur(); });

/** Show what the address says. False when it isn't something to browse. */
export async function browse(): Promise<void> {
  const [what = '', id = '', rest = ''] = location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);
  if (what !== 'search' && document.activeElement !== field) field.value = '';
  switch (what) {
    case 'search': if (document.activeElement !== field) field.value = id; return search(id, rest);
    case 'liked': return playlist('');
    case 'playlist': return playlist(id);
    case 'album': case 'artist': case 'show': return thing(what, id);
    case 'folder': return library(id);
    default: return library();
  }
}
export const tabOf = (hash: string): string => (/^#\/(queue|lyrics|accounts)$/.exec(hash)?.[1] ?? 'library');
