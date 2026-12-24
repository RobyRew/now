// Connected accounts, API tokens, and signing in to this page.
import { ago } from '../lib/live';
import { account, call, says, SignedOut, type Account } from './api';
import { $, copy, make, text } from './dom';

interface State { name: string; accounts: Account[]; tokens: { id: number; name: string; scope: string; created_at: string }[]; spotify_app: { client_id: string; from_env: boolean; usable: boolean; open_at: string; redirect_uri: string } }

const STATUS: Record<string, [string, string]> = {
  live: ['Connected', 'rw-badge--ok'], idle: ['Connected', 'rw-badge--ok'], connecting: ['Connecting', 'rw-badge--accent'], reconnecting: ['Reconnecting', 'rw-badge--warn'],
  waiting: ['Waiting for Spotify', 'rw-badge--warn'], expired: ['Connect it again', 'rw-badge--danger'], error: ['Trying again', 'rw-badge--warn'],
  locked: ['Its key is missing', 'rw-badge--danger'], stopped: ['Stopped', ''],
};
const RETURNED: Record<string, string> = {
  added: 'Connected.', cancelled: 'Spotify login cancelled.', expired: 'That login took too long. Try again.', no_room: says('no_room'),
  not_added: 'Spotify says this account may not use your app. Add it under User Management in the dashboard.', failed: 'Spotify didn’t complete the login. Try again.',
};
const SIGNIN: Record<string, string> = { failed: 'Sign-in didn’t complete. Try again.', refused: 'That account isn’t allowed here.', unavailable: 'The sign-in service didn’t answer. Try again in a minute.' };


let signedIn: () => unknown = () => undefined;
export const onSignIn = (next: typeof signedIn): void => void (signedIn = next);

export function show(view: string): void {
  for (const section of document.querySelectorAll<HTMLElement>('[data-view]')) section.hidden = section.dataset.view !== view;
}

export function signedOut(ways: { password: boolean; oidc: boolean } = { password: true, oidc: false }): void {
  show('signin');
  $('[data-password-form]').hidden = !ways.password;
  $('[data-oidc]').hidden = !ways.oidc;
  $('[data-oidc]').classList.toggle('rw-btn--primary', !ways.password);
  const reason = SIGNIN[new URLSearchParams(location.search).get('signin') ?? ''];
  if (reason) { const line = $('[data-signin-problem]'); line.textContent = reason; line.hidden = false; }
}

/** What Spotify's own login page said on the way back here, once. */
export function notice(): boolean {
  const words = RETURNED[new URLSearchParams(location.search).get('spotify') ?? ''];
  if (words) { const line = $('[data-notice]'); line.textContent = words; line.hidden = false; }
  if (location.search) history.replaceState(null, '', location.pathname + location.hash);
  return Boolean(words);
}

let count = -1;
export const connected = (): number => count;

export function drawAccounts(accounts: Account[]): void {
  count = accounts.length;
  $('[data-accounts]').replaceChildren(...accounts.map((entry) => {
    const row = copy('#account');
    text('[data-name]', entry.name || `Account ${entry.account}`, row);
    const last = entry.last;
    text('[data-last]', [entry.label ? entry.username : '', entry.kind === 'app' ? 'Spotify app' : '', last ? `${last.playing ? 'Playing' : last.paused ? 'Paused at' : 'Last played'} ${last.title}${last.playing || last.paused ? '' : `, ${ago(last.when)}`}` : 'Nothing played yet'].filter(Boolean).join(' · '), row);
    const [label, tone] = STATUS[entry.status] ?? [entry.status, ''];
    const badge = $('[data-badge]', row);
    badge.textContent = label;
    badge.className = `rw-badge ${tone}`;
    badge.title = entry.error;
    $('[data-rename]', row).addEventListener('click', async () => {
      const name = prompt('Name on your page', entry.label);
      if (name !== null) await call('PATCH', `/admin/api/accounts/${entry.account}`, { label: name });
    });
    $('[data-remove]', row).addEventListener('click', async () => {
      if (confirm(`Remove ${entry.name}? Its saved login is deleted here. Spotify itself stays logged in.`)) await call('DELETE', `/admin/api/accounts/${entry.account}`);
    });
    return row;
  }));
  $<HTMLDetailsElement>('[data-add]').open ||= accounts.length === 0;
  const pick = $<HTMLSelectElement>('[data-account]');
  $('[data-account-pick]').hidden = accounts.length < 2;
  pick.replaceChildren(new Option('Automatic', ''), ...accounts.map((a) => new Option(a.name, String(a.account))));
  pick.value = accounts.some((a) => String(a.account) === account) ? account : '';
}

export async function readState(): Promise<void> {
  const { ok, body: state } = await call<State>('GET', '/admin/api/state');
  if (!ok) throw new Error('no state');
  drawAccounts(state.accounts);

  $('[data-tokens]').replaceChildren(...state.tokens.map((token) => {
    const remove = make('button', { type: 'button', className: 'rw-btn rw-btn--sm', textContent: 'Remove' });
    remove.setAttribute('aria-label', `Remove the token ${token.name}`);
    remove.addEventListener('click', async () => { await call('DELETE', `/admin/api/tokens/${token.id}`); await readState(); });
    return make('li', { className: 'flex items-center gap-3 py-2.5' }, make('span', { className: 'min-w-0 flex-1 truncate', textContent: token.name }),
      make('span', { className: 'text-sm text-ink-3', textContent: token.scope === 'control' ? 'Read and control' : 'Read only' }), remove);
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
    if (ok) { form.reset(); await readState(); }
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
  if (ok) return void signedIn();
  problem.textContent = says(body.error);
  field.focus();
});

export { SignedOut };
