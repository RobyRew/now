import { apiUrl } from './config';
import { about, ago, clock, listen, Progress, type About, type Answer } from './lib/live';
import { tintFrom } from './lib/tint';
import { Turntable } from './lib/turntable';

const $ = <T extends Element = HTMLElement>(selector: string): T => document.querySelector<T>(selector)!;
const text = (selector: string, value: string): void => void ($(selector).textContent = value);

const table = new Turntable($('[data-turntable]'));
let accounts = -1; // not known yet
let shown = '';

const progress = new Progress((ms, song) => {
  const done = song.duration_ms ? ms / song.duration_ms : 0;
  $<HTMLElement>('[data-bar]').style.setProperty('--done', String(done));
  text('[data-elapsed]', clock(ms));
  table.set(song.playing, song.playing || song.paused ? done : null);
});

function link(selector: string, url: string): void {
  const anchor = $<HTMLAnchorElement>(selector);
  anchor.hidden = !url;
  if (url) anchor.href = url;
}

function render({ now, live }: Answer): void {
  json({ now, live });
  $('[data-dot]').classList.toggle('bg-ok', Boolean(now?.playing));
  $('[data-empty]').hidden = Boolean(now) || accounts !== 0;
  $('[data-links]').hidden = !now;
  $('[data-progress]').hidden = !now?.duration_ms || !(now.playing || now.paused);
  if (!now) {
    text('[data-status]', accounts === 0 ? 'No account connected yet' : 'Nothing played yet');
    text('[data-title]', accounts === 0 ? 'The record is waiting' : 'Silence');
    text('[data-artist]', '');
    text('[data-context]', '');
    table.set(false, null);
    return;
  }
  text('[data-status]', now.playing ? `Playing now${now.device ? ` on ${now.device}` : ''}` : now.paused ? 'Paused' : `Last played ${ago(now.when)}`);
  text('[data-title]', now.title);
  text('[data-artist]', now.artist);
  text('[data-context]', now.context ? `from ${now.context}` : '');
  text('[data-length]', clock(now.duration_ms));
  link('[data-song]', now.song_url || now.play_url);
  link('[data-user]', now.user_url);
  text('[data-user]', now.user);
  document.title = `${now.title} · ${now.artist}`;
  table.setSong(`${now.title} ${now.artist}`, now.cover);
  tintFrom(now.cover);
  progress.set(now);
  if (!now.playing && !now.paused) table.set(false, null);
  const song = `${now.song_url}${now.playing}`;
  if (song !== shown) {
    shown = song;
    $<HTMLImageElement>('[data-card]').src = apiUrl(`/card.svg?theme=${document.documentElement.dataset.theme === 'light' ? 'light' : 'dark'}&${Date.now()}`);
    $<HTMLImageElement>('[data-card]').alt = `${now.title} by ${now.artist}`;
  }
}

/** Pretty-printed JSON with its keys and values told apart. Built from text nodes: a song title is never markup. */
function json(value: unknown): void {
  const box = $('[data-json]');
  box.textContent = '';
  for (const part of JSON.stringify(value, null, 2).split(/("(?:[^"\\]|\\.)*"(?:\s*:)?|\b(?:true|false|null|-?\d+)\b)/)) {
    const kind = part.endsWith(':') ? 'json-key' : part.startsWith('"') ? 'json-text' : /^(true|false|null|-?\d)/.test(part) ? 'json-other' : '';
    if (!kind) { box.append(part); continue; }
    const span = document.createElement('span');
    span.className = kind;
    span.textContent = part;
    box.append(span);
  }
}

function examples(): void {
  text('#curl', `curl ${apiUrl('/api/now')}`);
  text('#js', `const live = new EventSource("${apiUrl('/api/events')}");\nlive.addEventListener("now", (event) => {\n  const { now } = JSON.parse(event.data);\n  console.log(now.title, now.artist, now.playing);\n});`);
  text('#readme', `[![What I'm playing](${apiUrl('/card.svg')})](${apiUrl('/play')})`);
  $<HTMLAnchorElement>('[data-card-link]').href = apiUrl('/play');
}

interface Found { kind: string; title?: string; name?: string; url: string; cover?: string; image?: string; artists?: { name: string }[]; owner?: string; followers?: number | null }

function searching(service: About): void {
  if (!service.endpoints.search) return;
  $('[data-explorer]').hidden = false;
  const status = $('[data-search-status]');
  $<HTMLFormElement>('[data-search]').addEventListener('submit', async (event) => {
    event.preventDefault();
    const query = $<HTMLInputElement>('#q').value.trim();
    if (!query) return;
    const url = apiUrl(`/api/search?limit=4&q=${encodeURIComponent(query)}`);
    status.textContent = 'Asking Spotify…';
    const list = $('[data-results]');
    try {
      const response = await fetch(url);
      if (!response.ok) throw new Error(response.status === 429 ? 'Too many searches at once. Try again in half a minute.' : 'Spotify could not answer that. Try again.');
      const found = Object.values((await response.json()) as Record<string, Found[]>).flat().filter((entry) => entry.url);
      list.replaceChildren(...found.map(result));
      status.textContent = found.length ? url : 'Nothing found.';
    } catch (error) {
      list.replaceChildren();
      status.textContent = error instanceof Error ? error.message : 'The service did not answer.';
    }
  });
}

function result(entry: Found): Node {
  const row = $<HTMLTemplateElement>('#result').content.cloneNode(true) as DocumentFragment;
  row.querySelector('a')!.href = entry.url;
  const image = row.querySelector('img')!;
  const cover = entry.cover || entry.image || '';
  if (cover) image.src = cover;
  if (entry.kind === 'artist') image.classList.replace('rounded-md', 'rounded-full');
  row.querySelector('[data-name]')!.textContent = entry.title || entry.name || '';
  const by = entry.artists?.map((a) => a.name).join(', ') || entry.owner || '';
  row.querySelector('[data-sub]')!.textContent = [entry.kind[0]!.toUpperCase() + entry.kind.slice(1), by].filter(Boolean).join(' · ');
  return row;
}

let latest: Answer | null = null;
examples();
listen(
  (answer) => { latest = answer; render(answer); },
  (lost) => { if (lost) text('[data-status]', latest ? 'Reconnecting' : 'The service is not answering'); },
);
about()
  .then((service) => {
    accounts = service.accounts;
    const player = $<HTMLAnchorElement>('[data-admin-link]');
    player.hidden = service.mode !== 'login';
    player.href = apiUrl('/admin/');
    searching(service);
    if (latest) render(latest);
    if (accounts === 0) setInterval(async () => { if (accounts === 0) { accounts = (await about()).accounts; if (latest) render(latest); } }, 5000);
  })
  .catch(() => undefined);
