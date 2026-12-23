// The setup guide: the commands follow the two choices and the domain.
const $ = <T extends Element = HTMLElement>(selector: string): T => document.querySelector<T>(selector)!;
const show = (selector: string, on: boolean): void => void ($(selector).hidden = !on);
const text = (selector: string, value: string): void => void ($(selector).textContent = value);

const COMPOSE = 'https://raw.githubusercontent.com/RobyRew/now/main/compose.yaml';
const form = $<HTMLFormElement>('[data-choices]');
const startText = $('[data-start-text]').innerHTML;

function env(...lines: string[]): string {
  return `mkdir now && cd now\ncurl -O ${COMPOSE}\ncat > .env <<'END'\n${lines.join('\n')}\nEND\ndocker compose up -d`;
}

function update(): void {
  const data = new FormData(form);
  const place = String(data.get('place'));
  const login = data.get('access') === 'login';
  const typed = String(data.get('domain') ?? '').trim().replace(/^https?:\/\//, '').replace(/\/.*$/, '');
  const valid = /^[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(typed);
  const domain = valid ? typed.toLowerCase() : 'now.example.com';
  const url = place === 'computer' ? 'http://localhost:8080' : `https://${domain}`;

  show('[data-domain]', place !== 'computer');
  show('[data-password]', login && place !== 'panel');
  show('[data-add]', place !== 'panel');
  show('[data-token]', login);
  show('[data-start-list]', false);

  const steps = (...items: string[]): void => {
    $('[data-start-list]').replaceChildren(...items.map((item) => Object.assign(document.createElement('li'), { textContent: item })));
    show('[data-start-list]', true);
  };
  switch (place) {
    case 'domain':
      text('[data-start-text]', `Point ${domain} at your server (an A record in your DNS), keep ports 80 and 443 open, and install Docker there. Caddy, which comes along, gets the HTTPS certificate.`);
      text('#start', env(`DOMAIN=${domain}`, `PUBLIC_URL=https://${domain}`, 'COMPOSE_PROFILES=https', 'NOW_PORT=127.0.0.1:8080'));
      break;
    case 'tunnel':
      text('[data-start-text]', 'Your domain has to be on Cloudflare (the free plan is enough). First make the tunnel in its dashboard:');
      steps('Open Zero Trust, Networks, Tunnels and create a tunnel. Copy the token from the command it shows.', `Give it the public hostname ${domain} with the service http://now:8080.`, 'Then, on the machine at home, with your token in place of the dots:');
      text('#start', env('TUNNEL_TOKEN=…', `PUBLIC_URL=https://${domain}`, 'COMPOSE_PROFILES=tunnel', 'NOW_PORT=127.0.0.1:8080'));
      break;
    case 'panel':
      text('[data-start-text]', 'Create an application from a Docker image with these values. The panel takes care of the domain and HTTPS.');
      text('#start', ['Image        ghcr.io/robyrew/now', 'Port         8080', 'Volume       now-data  ->  /data', 'Memory       320 MB is enough for 8 accounts', '', 'Environment', `  PUBLIC_URL=https://${domain}`, ...(login ? [`  ADMIN_PASSWORD=${password()}`] : ['  SPOTIFY_SP_DC=your sp_dc from step 2', '  SPOTIFY_NAME=the name to show'])].join('\n'));
      break;
    default:
      $('[data-start-text]').innerHTML = startText;
      text('#start', 'docker run -d --name now --restart unless-stopped \\\n  -p 8080:8080 -v now-data:/data ghcr.io/robyrew/now');
  }
  text('[data-paste-step]', place === 'panel'
    ? login ? `Open ${url}/admin/, sign in and paste it there.` : 'Put it into SPOTIFY_SP_DC above and deploy.'
    : login ? `Run this and paste it, or open ${url}/admin/ and paste it there.` : 'Run this and paste it. It stays hidden while you do.');
  text('[data-your]', url);
  text('#use', `curl ${url}/api/now`);
  text('#control', `docker exec -it now now token "My shortcut"\n\ncurl -X POST ${url}/api/player/pause \\\n  -H "Authorization: Bearer now_…"`);
}

let made = '';
/** A password made in this browser, so nobody runs the service with the one from an example. */
function password(): string {
  if (!made) {
    const letters = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789';
    made = [...crypto.getRandomValues(new Uint32Array(22))].map((n) => letters[n % letters.length]).join('');
  }
  return made;
}

form.addEventListener('input', update);
form.addEventListener('submit', (event) => event.preventDefault());
if (location.hash === '#login') $<HTMLInputElement>('input[value="login"]').checked = true;
update();
