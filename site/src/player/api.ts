// The service's API as the player page uses it, with the admin session's cookie.
import type { Now } from '../lib/live';

export interface Song { uri: string; title: string; artist: string; cover: string; duration_ms: number; uid?: string; queued?: boolean }
export interface Device { id: string; name: string; type: string; active: boolean; volume: number | null }
export interface Player {
  account: number; now: Now | null; uri: string; context_uri: string; shuffle: boolean; repeat: 'off' | 'context' | 'track';
  devices: Device[]; queue: Song[]; sleep_seconds: number | null;
  /** performance.now() when progress_ms was true. Set here, not by the API. */
  at: number;
}
export interface Entry {
  kind: string; id: string; uri: string; url: string; title?: string; name?: string; cover?: string; image?: string; artists?: { name: string; uri: string }[];
  album?: { title: string; uri: string } | null; show?: { title: string; uri: string }; owner?: string; publisher?: string; description?: string; released?: string; type?: string;
  duration_ms?: number | null; tracks?: number | null; playlists?: number | null; monthly_listeners?: number | null; explicit?: boolean;
  uid?: string; pinned?: boolean; can_edit?: boolean; can_rename?: boolean;
}
export interface Account {
  account: number; name: string; label: string; username: string; kind: 'session' | 'app'; status: string; error: string;
  last: { title: string; artist: string; playing: boolean; paused: boolean; when: string; device: string } | null;
}
export type Failure = { error?: string; signin?: { password: boolean; oidc: boolean } };

export class SignedOut extends Error {}
let whenSignedOut: (ways?: Failure['signin']) => void = () => undefined;
export const onSignedOut = (handler: typeof whenSignedOut): void => void (whenSignedOut = handler);

export async function call<T>(method: string, path: string, body?: unknown): Promise<{ ok: boolean; body: T & Failure }> {
  let response: Response;
  try {
    response = await fetch(path, { method, ...(body === undefined ? {} : { headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }) });
  } catch {
    return { ok: false, body: { error: 'service_unreachable' } as T & Failure };
  }
  let parsed = {} as T & Failure;
  try { parsed = JSON.parse(await response.text()) as T & Failure; } catch { /* an empty answer, or a proxy's error page */ }
  if (response.status === 401 && path !== '/admin/login') { whenSignedOut(parsed.signin); throw new SignedOut(); }
  return { ok: response.ok, body: parsed };
}

/** '' is the account your page shows; a number is one that was picked. */
export let account = '';
export const useAccount = (value: string): void => void (account = value);
export const mine = (path: string): string => (account ? `${path}${path.includes('?') ? '&' : '?'}account=${account}` : path);

const kept = new Map<string, unknown>();
/** Draws the answer kept from last time at once, then Spotify's own when it differs. Gives the error when there is neither. */
export async function show<T>(path: string, draw: (answer: T) => void, still: () => boolean): Promise<string> {
  const before = kept.get(path) as T | undefined;
  if (before !== undefined) draw(before);
  const { ok, body } = await call<T>('GET', path);
  if (!ok) return before !== undefined ? '' : body.error ?? 'failed';
  const same = before !== undefined && JSON.stringify(before) === JSON.stringify(body);
  kept.set(path, body);
  if (!same && still()) draw(body);
  return '';
}
export const forget = (start = ''): void => { for (const path of kept.keys()) if (path.startsWith(start)) kept.delete(path); };

export function songOf(entry: Entry, cover = ''): Song {
  return { uri: entry.uri, title: entry.title ?? entry.name ?? '', artist: entry.artists?.map((a) => a.name).join(', ') || entry.show?.title || '', cover: entry.cover || cover, duration_ms: entry.duration_ms ?? 0, ...(entry.uid ? { uid: entry.uid } : {}) };
}

const SAYS: Record<string, string> = {
  no_active_device: 'Spotify isn’t open anywhere. Open it on a device, or play in this browser.',
  not_allowed_right_now: 'Spotify doesn’t allow that right now, for example during an ad or with skips used up.',
  no_confirmation_from_spotify: 'Sent, but Spotify didn’t confirm it.',
  not_in_the_queue: 'That song has already left the queue.',
  premium_required: 'Spotify only allows this with Premium when you use your own app.',
  needs_web_session: 'This needs an account connected with sp_dc, not with a Spotify app.',
  account_not_connected: 'That account isn’t connected at the moment.',
  spotify_quota_reached: 'Your Spotify app has reached its quota. Try again later.',
  spotify_rate_limit: 'Spotify asks for a break. Try again in a minute.',
  spotify_too_slow: 'Spotify took too long to answer. Try again.',
  service_unreachable: 'The service isn’t answering. Check your connection.',
  no_account: 'Connect a Spotify account first.',
  invalid_uri: 'That’s not a Spotify link this can open.',
  invalid_sp_dc: 'That doesn’t look like an sp_dc value. Copy only the cookie’s value.',
  session_refused: 'Spotify didn’t accept it. Log in again in a private window and copy sp_dc again.',
  spotify_unreachable: 'Spotify couldn’t be reached. Try again in a minute.',
  no_room: 'All nine places are taken. Remove an account first.',
  invalid_client_id: 'A Client ID is 32 letters and digits.',
  wrong_password: 'That’s not the password.',
  too_many_attempts: 'Too many attempts. Wait five minutes.',
};
export const says = (code?: string): string => SAYS[code ?? ''] ?? 'That didn’t work. Try again.';
