// The player page: signing in, the tabs, and the account it is about. The parts are in player/.
import { forget, onSignedOut, SignedOut, useAccount } from './player/api';
import { connected, drawAccounts, notice, onSignIn, readState, show, signedOut } from './player/accounts';
import { browse, steppedOn, tabOf } from './player/browse';
import { follow, here } from './player/control';
import { $, text } from './player/dom';
import { draw, forgetLikes, lookAtLyrics } from './player/panel';

let running = false;

function route(): void {
  const tab = tabOf(location.hash);
  for (const item of document.querySelectorAll<HTMLAnchorElement>('[data-tab]')) {
    item.classList.toggle('is-active', item.dataset.tab === tab);
    if (item.dataset.tab === tab) item.setAttribute('aria-current', 'page'); else item.removeAttribute('aria-current');
  }
  for (const panel of document.querySelectorAll<HTMLElement>('[data-panel]')) panel.hidden = panel.dataset.panel !== tab;
  // What was opened starts at the top. Going back, the browser returns to where it was.
  const tabs = $('[data-tabs]'), top = tabs.getBoundingClientRect().top;
  if (steppedOn() && (top < 0 || (innerWidth < 1024 && location.hash !== '#/'))) tabs.scrollIntoView();
  lookAtLyrics(tab === 'lyrics');
  if (tab === 'library') void browse().catch(ended);
}
/** A signed-out answer has already shown the sign-in card. */
function ended(error: unknown): void { if (!(error instanceof SignedOut)) throw error; }

async function start(): Promise<void> {
  try {
    await readState();
  } catch (error) {
    if (!(error instanceof SignedOut)) text('[data-view="loading"]', 'The service isn’t answering.');
    return;
  }
  show('admin');
  if ((notice() || connected() === 0) && tabOf(location.hash) !== 'accounts') location.hash = '#/accounts';
  running = true;
  let had = connected();
  follow((accounts) => {
    drawAccounts(accounts);
    if (accounts.length === had) return;
    if (had === 0) location.hash = '#/';
    had = accounts.length;
    forget();
    forgetLikes();
  }, () => void start());
  draw();
  route();
}

onSignedOut((ways) => { running = false; here.stop(); signedOut(ways); });
onSignIn(start);
addEventListener('hashchange', () => { if (running) route(); });
$<HTMLSelectElement>('[data-account]').addEventListener('change', (event) => {
  useAccount((event.target as HTMLSelectElement).value);
  forgetLikes();
  follow();
  if (tabOf(location.hash) === 'library' && location.hash !== '#/') location.hash = '#/'; else route();
});
void start().catch(ended);
