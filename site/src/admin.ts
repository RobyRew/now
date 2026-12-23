// The admin page. Everything shown is set with textContent; nothing from the API is parsed as HTML.
import { ago, clock, listen, Progress, type Now } from './lib/live';
import { tintFrom } from './lib/tint';

interface Account { account: number; name: string; label: string; username: string; kind: 'session' | 'app'; status: string; error: string; last: { title: string; artist: string; playing: boolean; paused: boolean; when: string; device: string } | null }
interface State { name: string; accounts: Account[]; tokens: { id: number; name: string; scope: string; created_at: string }[]; spotify_app: { client_id: string; from_env: boolean; usable: boolean; open_at: string; redirect_uri: string } }
interface Player { account: number; now: Now | null; shuffle: boolean; repeat: 'off' | 'context' | 'track'; devices: { id: string; name: string; type: string; active: boolean; volume: number | null }[]; queue: { title: string; artist: string; uri: string }[] }
interface Found { kind: string; uri: string; title?: string; name?: string; cover?: string; image?: string; artists?: { name: string }[]; owner?: string }

const $ = <T extends Element = HTMLElement>(selector: string, root: ParentNode = document): T => root.querySelector<T>(selector)!;
const text = (selector: string, value: string, root: ParentNode = document): void => void ($(selector, root).textContent = value);
const copy = (id: string): HTMLElement => ($<HTMLTemplateElement>(id).content.firstElementChild!.cloneNode(true) as HTMLElement);

const STATUS: Record<string, [string, string]> = {
  live: ['Connected', 'rw-badge--ok'], idle: ['Connected', 'rw-badge--ok'], connecting: ['Connecting', 'rw-badge--accent'], reconnecting: ['Reconnecting', 'rw-badge--warn'],
  waiting: ['Waiting for Spotify', 'rw-badge--warn'], expired: ['Connect it again', 'rw-badge--danger'], error: ['Trying again', 'rw-badge--warn'],
  locked: ['Its key is missing', 'rw-badge--danger'], stopped: ['Stopped', ''],
};
const SAYS: Record<string, string> = {
  no_active_device: 'Spotify isn’t open anywhere. Open it on a device, or pick one below.',
  not_allowed_right_now: 'Spotify doesn’t allow that right now, for example during an ad or with skips used up.',
  no_confirmation_from_spotify: 'Sent, but Spotify didn’t confirm it.',
  premium_required: 'Spotify only allows this with Premium when you use your own app.',
  account_not_connected: 'That account isn’t connected at the moment.',
  spotify_quota_reached: 'Your Spotify app has reached its quota. Try again later.',
  no_account: 'Connect a Spotify account first.',
  invalid_sp_dc: 'That doesn’t look like an sp_dc value. Copy only the cookie’s value.',
  session_refused: 'Spotify didn’t accept it. Log in again in a private window and copy sp_dc again.',
  spotify_unreachable: 'Spotify couldn’t be reached. Try again in a minute.',
  no_room: 'All nine places are taken. Remove an account first.',
  invalid_client_id: 'A Client ID is 32 letters and digits.',
  wrong_password: 'That’s not the password.',
  too_many_attempts: 'Too many attempts. Wait five minutes.',
};
const says = (code?: string): string => SAYS[code ?? ''] ?? 'That didn’t work. Try again.';
const RETURNED: Record<string, string> = {
  added: 'Connected.', cancelled: 'Spotify login cancelled.', expired: 'That login took too long. Try again.', no_room: SAYS.no_room!,
  not_added: 'Spotify says this account may not use your app. Add it under User Management in the dashboard.', failed: 'Spotify didn’t complete the login. Try again.',
};
const SIGNIN: Record<string, string> = { failed: 'Sign-in didn’t complete. Try again.', refused: 'That account isn’t allowed here.', unavailable: 'The sign-in service didn’t answer. Try again in a minute.' };

class SignedOut extends Error {}

async function call<T>(method: string, path: string, body?: unknown): Promise<{ ok: boolean; body: T & { error?: string; signin?: { password: boolean; oidc: boolean } } }> {
  const response = await fetch(path, { method, ...(body === undefined ? {} : { headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }) });
  const raw = await response.text();
  const parsed = (raw ? JSON.parse(raw) : {}) as T & { error?: string; signin?: { password: boolean; oidc: boolean } };
  if (response.status === 401 && path !== '/admin/login') { signedOut(parsed.signin); throw new SignedOut(); }
  return { ok: response.ok, body: parsed };
}

function show(view: string): void {
  for (const section of document.querySelectorAll<HTMLElement>('[data-view]')) section.hidden = section.dataset.view !== view;
}

function signedOut(ways: { password: boolean; oidc: boolean } = { password: true, oidc: false }): void {
  show('signin');
  $('[data-password-form]').hidden = !ways.password;
  $('[data-oidc]').hidden = !ways.oidc;
  $('[data-oidc]').classList.toggle('rw-btn--primary', !ways.password);
}

// ── the player ──────────────────────────────────────────────────────────────

let player: Player | null = null;
let account = ''; // '' is the one your page shows
let dragging = false;
const query = (): string => (account ? `?account=${account}` : '');
const seek = $<HTMLInputElement>('[data-seek]');
const volume = $<HTMLInputElement>('[data-volume]');

const setRange = (range: HTMLInputElement, value: number): void => {
  range.value = String(value);
  range.style.setProperty('--rw-pct', `${((value - Number(range.min)) / (Number(range.max) - Number(range.min))) * 100}%`);
};
const progress = new Progress((ms, song) => {
  if (dragging) return;
  setRange(seek, song.duration_ms ? (ms / song.duration_ms) * 1000 : 0);
  text('[data-elapsed]', clock(ms));
});

async function readPlayer(): Promise<void> {
  const { ok, body } = await call<Player>('GET', `/api/player${query()}`);
  player = ok ? body : null;
  text('[data-player-status]', ok || body.error === 'no_account' ? '' : says(body.error));
  drawPlayer();
}

function drawPlayer(): void {
  const now = player?.now ?? null;
  const active = player?.devices.find((d) => d.active);
  const on = Boolean(now && (now.playing || now.paused));
  $('[data-player]').toggleAttribute('data-playing', Boolean(now?.playing));
  text('[data-title]', now?.title ?? 'Nothing playing');
  text('[data-artist]', now ? now.artist + (on ? '' : ` · last played ${ago(now.when)}`) : 'Start something in any Spotify app, or search below.');
  const cover = $<HTMLImageElement>('[data-cover]');
  cover.hidden = !now?.cover;
  if (now?.cover) cover.src = now.cover;
  tintFrom(now?.cover ?? '');
  text('[data-length]', clock(now?.duration_ms ?? 0));
  seek.disabled = !on;
  progress.set(now);
  $('[data-do="toggle"]').setAttribute('aria-label', now?.playing ? 'Pause' : 'Play');
  $('[data-do="shuffle"]').setAttribute('aria-pressed', String(player?.shuffle ?? false));
  const repeat = player?.repeat ?? 'off';
  $('[data-do="repeat"]').setAttribute('aria-pressed', String(repeat !== 'off'));
  $('[data-do="repeat"]').setAttribute('aria-label', `Repeat: ${{ off: 'off', context: 'all', track: 'this song' }[repeat]}`);
  $('[data-repeat-one]').hidden = repeat !== 'track';
  volume.disabled = active?.volume == null;
  if (active?.volume != null) setRange(volume, active.volume);
  $('[data-devices]').replaceChildren(...(player?.devices ?? []).map((device) => {
    const button = Object.assign(document.createElement('button'), { type: 'button', className: 'rw-chip', textContent: device.name || 'Unnamed device' });
    button.setAttribute('aria-pressed', String(device.active));
    button.addEventListener('click', () => void send('transfer', { device: device.id }));
    return button;
  }));
  const queue = (player?.queue ?? []).slice(0, 8).map((entry) => {
    const item = Object.assign(document.createElement('li'), { className: 'py-2.5' });
    item.append(Object.assign(document.createElement('span'), { className: 'block truncate font-medium', textContent: entry.title }), Object.assign(document.createElement('span'), { className: 'block truncate text-sm text-ink-3', textContent: entry.artist }));
    return item;
  });
  $('[data-queue]').replaceChildren(...(queue.length ? queue : [Object.assign(document.createElement('li'), { className: 'py-2.5 text-ink-3', textContent: 'The queue is empty.' })]));
}

async function send(action: string, body?: Record<string, unknown>): Promise<void> {
  text('[data-player-status]', '');
  const { ok, body: answer } = await call('POST', `/api/player/${action}${query()}`, body);
  if (!ok) text('[data-player-status]', says(answer.error));
  setTimeout(() => void readPlayer().catch(() => undefined), ok ? 350 : 0);
}

for (const button of document.querySelectorAll<HTMLButtonElement>('[data-do]')) {
  button.addEventListener('click', () => {
    const what = button.dataset.do!;
    if (what === 'toggle') return void send(player?.now?.playing ? 'pause' : 'play');
    if (what === 'shuffle') return void send('shuffle', { on: !player?.shuffle });
    if (what === 'repeat') return void send('repeat', { mode: { off: 'context', context: 'track', track: 'off' }[player?.repeat ?? 'off'] });
    void send(what);
  });
}
seek.addEventListener('input', () => { dragging = true; setRange(seek, seek.valueAsNumber); text('[data-elapsed]', clock((seek.valueAsNumber / 1000) * (player?.now?.duration_ms ?? 0))); });
seek.addEventListener('change', () => { dragging = false; void send('seek', { position_ms: Math.round((seek.valueAsNumber / 1000) * (player?.now?.duration_ms ?? 0)) }); });
volume.addEventListener('input', () => setRange(volume, volume.valueAsNumber));
volume.addEventListener('change', () => void send('volume', { percent: volume.valueAsNumber }));
$<HTMLSelectElement>('[data-account]').addEventListener('change', (event) => { account = (event.target as HTMLSelectElement).value; void readPlayer(); });

$<HTMLFormElement>('[data-find]').addEventListener('submit', async (event) => {
  event.preventDefault();
  const typed = $<HTMLInputElement>('#find-q').value.trim();
  const link = /^(https:\/\/open\.spotify\.com\/|spotify:)/.test(typed);
  text('[data-find-status]', 'Asking Spotify…');
  const { ok, body } = await call<object>('GET', link ? `/api/lookup?url=${encodeURIComponent(typed)}` : `/api/search?limit=5&type=track,album,playlist&q=${encodeURIComponent(typed)}`);
  const found = !ok ? [] : link ? [body as Found] : Object.values(body as Record<string, Found[]>).flat().filter((entry) => entry.uri);
  text('[data-find-status]', !ok ? (body.error === 'invalid_uri' ? 'That’s not a Spotify link this can play.' : 'Spotify couldn’t answer. Try again.') : found.length ? '' : 'Nothing found.');
  $('[data-found]').replaceChildren(...found.map((entry) => {
    const row = copy('#row');
    const image = $<HTMLImageElement>('img', row);
    if (entry.cover || entry.image) image.src = entry.cover || entry.image || '';
    text('[data-name]', entry.title || entry.name || '', row);
    text('[data-sub]', [entry.kind[0]!.toUpperCase() + entry.kind.slice(1), entry.artists?.map((a) => a.name).join(', ') || entry.owner].filter(Boolean).join(' · '), row);
    $<HTMLButtonElement>('[data-queue-it]', row).hidden = !['track', 'episode'].includes(entry.kind);
    $('[data-queue-it]', row).addEventListener('click', () => void send('queue', { uri: entry.uri }));
    $('[data-play-it]', row).addEventListener('click', () => void send('play', { uri: entry.uri }));
    return row;
  }));
});

// ── accounts and tokens ─────────────────────────────────────────────────────

async function readState(): Promise<void> {
  const { body: state } = await call<State>('GET', '/admin/api/state');
  $('[data-accounts]').replaceChildren(...state.accounts.map((entry) => {
    const row = copy('#account');
    text('[data-name]', entry.name || `Account ${entry.account}`, row);
    const last = entry.last;
    text('[data-last]', [entry.label ? entry.username : '', entry.kind === 'app' ? 'Spotify app' : '', last ? `${last.playing ? 'Playing' : last.paused ? 'Paused at' : 'Last played'} ${last.title}` : 'Nothing played yet'].filter(Boolean).join(' · '), row);
    const [label, tone] = STATUS[entry.status] ?? [entry.status, ''];
    const badge = $('[data-badge]', row);
    badge.textContent = label;
    badge.className = `rw-badge ${tone}`;
    badge.title = entry.error;
    $('[data-rename]', row).addEventListener('click', async () => {
      const name = prompt('Name on your page', entry.label);
      if (name === null) return;
      await call('PATCH', `/admin/api/accounts/${entry.account}`, { label: name });
      await readState();
    });
    $('[data-remove]', row).addEventListener('click', async () => {
      if (!confirm(`Remove ${entry.name}? Its saved login is deleted here. Spotify itself stays logged in.`)) return;
      await call('DELETE', `/admin/api/accounts/${entry.account}`);
      if (account === String(entry.account)) account = '';
      await Promise.all([readState(), readPlayer()]);
    });
    return row;
  }));
  $<HTMLDetailsElement>('[data-add]').open ||= state.accounts.length === 0;
  const pick = $<HTMLSelectElement>('[data-account]');
  $('[data-account-pick]').hidden = state.accounts.length < 2;
  pick.replaceChildren(new Option('Automatic', ''), ...state.accounts.map((a) => new Option(a.name, String(a.account))));
  pick.value = account;

  $('[data-tokens]').replaceChildren(...state.tokens.map((token) => {
    const row = Object.assign(document.createElement('li'), { className: 'flex items-center gap-3 py-2.5' });
    const name = Object.assign(document.createElement('span'), { className: 'min-w-0 flex-1 truncate', textContent: token.name });
    const scope = Object.assign(document.createElement('span'), { className: 'text-sm text-ink-3', textContent: token.scope === 'control' ? 'Read and control' : 'Read only' });
    const remove = Object.assign(document.createElement('button'), { type: 'button', className: 'rw-btn rw-btn--sm', textContent: 'Remove' });
    remove.setAttribute('aria-label', `Remove the token ${token.name}`);
    remove.addEventListener('click', async () => { await call('DELETE', `/admin/api/tokens/${token.id}`); await readState(); });
    row.append(name, scope, remove);
    return row;
  }));

  const app = state.spotify_app;
  text('#redirect', app.redirect_uri);
  const problem = $('[data-app-problem]');
  problem.hidden = app.usable;
  problem.textContent = app.open_at ? `Spotify doesn’t accept “localhost”. Open this page at ${app.open_at} instead.` : app.usable ? '' : 'Spotify only sends people back to an https address. Give this service a domain with HTTPS first.';
  $<HTMLInputElement>('#client_id').value = app.client_id;
  $<HTMLInputElement>('#client_id').disabled = app.from_env;
  $('[data-spotify]').hidden = !(app.client_id && app.usable);
}

$<HTMLFormElement>('[data-session]').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget as HTMLFormElement;
  const button = $<HTMLButtonElement>('button', form);
  const status = $('[data-session-status]');
  button.disabled = true;
  status.classList.remove('rw-hint--error');
  status.textContent = 'Asking Spotify whose it is…';
  try {
    const data = new FormData(form);
    const { ok, body } = await call<Account>('POST', '/admin/api/accounts', { sp_dc: data.get('sp_dc'), label: data.get('label') });
    status.textContent = ok ? `Connected: ${body.name}.` : says(body.error);
    status.classList.toggle('rw-hint--error', !ok);
    if (ok) { form.reset(); await Promise.all([readState(), readPlayer()]); }
  } finally {
    button.disabled = false;
  }
});

$<HTMLFormElement>('[data-app]').addEventListener('submit', async (event) => {
  event.preventDefault();
  const { ok, body } = await call('PUT', '/admin/api/spotify-app', { client_id: $<HTMLInputElement>('#client_id').value.trim() });
  if (ok) return void readState();
  const problem = $('[data-app-problem]');
  problem.hidden = false;
  problem.textContent = says(body.error);
});

$<HTMLFormElement>('[data-token-form]').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget as HTMLFormElement;
  const { ok, body } = await call<{ token: string }>('POST', '/admin/api/tokens', Object.fromEntries(new FormData(form)));
  if (!ok) return;
  $('[data-made]').hidden = false;
  text('#token', body.token);
  form.reset();
  await readState();
});

$<HTMLFormElement>('[data-password-form]').addEventListener('submit', async (event) => {
  event.preventDefault();
  const field = $<HTMLInputElement>('#password');
  const { ok, body } = await call('POST', '/admin/login', { password: field.value });
  const problem = $('[data-signin-problem]');
  problem.hidden = ok;
  field.value = '';
  if (ok) return void start();
  problem.textContent = says(body.error);
  field.focus();
});

// ── start ───────────────────────────────────────────────────────────────────

let listening = false;
async function start(): Promise<void> {
  try {
    await readState();
  } catch (error) {
    if (!(error instanceof SignedOut)) return void text('[data-view="loading"]', 'The service isn’t answering.');
    const reason = SIGNIN[new URLSearchParams(location.search).get('signin') ?? ''];
    if (reason) { const line = $('[data-signin-problem]'); line.textContent = reason; line.hidden = false; }
    return;
  }
  show('admin');
  const returned = RETURNED[new URLSearchParams(location.search).get('spotify') ?? ''];
  if (returned) { const notice = $('[data-notice]'); notice.textContent = returned; notice.hidden = false; }
  if (location.search) history.replaceState(null, '', location.pathname);
  await readPlayer();
  if (listening) return;
  listening = true;
  const refresh = (): void => void Promise.all([readPlayer(), readState()]).catch(() => undefined);
  listen(refresh, () => undefined);
}
void start();
