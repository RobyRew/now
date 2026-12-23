# now

Your own Spotify API and page. See what's playing the moment it changes, search Spotify, and control your player from
the web or from scripts. A free Spotify account is enough, and you don't need a Spotify developer account.

**Live:** https://now-spotify.robyrew.com · **Setup guide, with the commands for your case:** https://now-spotify.robyrew.com/setup/

## Start

```bash
docker run -d --name now --restart unless-stopped -p 8080:8080 -v now-data:/data ghcr.io/robyrew/now
docker exec -it now now add
```

The first command starts it, the second connects your Spotify (it explains where to find the `sp_dc` cookie it asks
for). Then open http://localhost:8080. The image is built for amd64 and 64-bit ARM.

With your own domain and HTTPS, or public from home through a Cloudflare Tunnel: [compose.yaml](compose.yaml) has both,
and the [setup guide](https://now-spotify.robyrew.com/setup/) writes its `.env` for you.

## Two ways to run it

| | Read only (default) | With a login |
|---|---|---|
| Switch it on | nothing to do | `docker exec -it now now password`, then `docker restart now` |
| What's playing, the page, `card.svg`, search | open to anyone | open to anyone |
| Player page, control API, your library | don't exist (404) | your login, or an API token |
| Connect Spotify | `now add` on the server, or `SPOTIFY_SP_DC` | the same, or in the browser |

## The API

For anyone, on every install:

| | |
|---|---|
| `GET /api/now` | `{"now": {...}, "live": 1, "at": "..."}`: the song playing, or the last one |
| `GET /api/events` | the same as server-sent events (`now`), on every change |
| `GET /card.svg`, `GET /play` | a picture for a README, and a link that goes to the song |
| `GET /api/search?q=` | tracks, albums, artists, playlists; `type=` adds shows and episodes |
| `GET /api/tracks/{id}` | also `albums`, `artists`, `playlists`, `shows`, `episodes`, `users`; `?full=1` for everything Spotify sends |
| `GET /api/albums/{id}/tracks` | also `playlists/{id}/tracks`, `artists/{id}/top-tracks`, `/albums`, `/related`, `shows/{id}/episodes` |
| `GET /api/lookup?url=` | whatever a Spotify link points to |

With a login. Make a token on the player page or with `now token "My shortcut"`:

```bash
curl -X POST https://now.example.com/api/player/pause -H "Authorization: Bearer now_..."
curl -X POST https://now.example.com/api/player/volume -H "Authorization: Bearer now_..." \
     -H "Content-Type: application/json" -d '{"percent": 40}'
```

| | |
|---|---|
| `GET /api/player` | what plays, the devices, the queue, shuffle, repeat |
| `POST /api/player/{command}` | `play` (`uri`), `pause`, `next`, `previous`, `seek` (`position_ms`), `volume` (`percent`), `shuffle` (`on`), `repeat` (`mode`), `transfer` (`device`), `queue` (`uri`) |
| `GET /api/me/liked`, `/library`, `/top`, `/recent` | your library; `PUT` and `DELETE /api/me/liked` with `uris` |
| `POST /api/me/playlists` | make a playlist (`name`); `POST` and `DELETE .../{id}/tracks` with `uris` |

`?account=2` picks one of several accounts. Without it, commands go to the one `/api/now` shows. Each install describes
its own API at `/openapi.json`.

## Commands

`docker exec -it now now <command>`: `add`, `accounts`, `rename`, `remove`, `password`, `token`. The running service
notices changes by itself; only switching the login on or off needs a restart.

## Settings

All optional.

| Variable | Meaning |
|---|---|
| `PUBLIC_URL` | Your address, like `https://now.example.com`. Default: the address each visitor used. |
| `ADMIN_PASSWORD` | Switches the login on (10+ characters). `now password` does the same without a variable. |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_ALLOWED` | Login with an OpenID provider. `OIDC_ALLOWED` lists the user ids (`sub`); the redirect address is `<PUBLIC_URL>/admin/callback`. The older `LOGTO_*` and `ADMIN_SUBS` names still work. |
| `SPOTIFY_SP_DC`, `SPOTIFY_NAME` | An account and its name, for hosts without a terminal. More: `SPOTIFY_SP_DC_2` to `_9`. |
| `PUBLIC_CATALOGUE` | `off` closes search and lookups to visitors. They share 60 questions a minute otherwise. |
| `SPOTIFY_CLIENT_ID` | Your own Spotify app, for the official login (below). |
| `NOW_KEY`, `NOW_KEY_PREVIOUS` | 32 random bytes in base64: encrypts the saved Spotify logins. Without it a key is made in `/data/secret.key`, so a copy of the volume then holds both. The second one is for changing keys. |
| `DATA_DIR`, `PORT`, `SESSION_SECRET` | Defaults: `/data`, `8080`, derived from the key. |

## The page on GitHub Pages

Fork this repository, choose GitHub Actions as the source under Settings, Pages, add the repository variable `NOW_API`
with your service's https address, and run the workflow *Website on GitHub Pages*. The page is then served by GitHub and
reads your API.

## Good to know

- **It's unofficial.** Through SpotAPI it talks to Spotify like the web player does. Spotify's terms don't cover that;
  Spotify can change something and break it, or act against an account.
- **`sp_dc` is as good as being logged in.** It's encrypted before it is saved (AES-256-GCM), never sent back and never
  logged. Connect accounts that are yours, or whose owner agreed.
- **Prefer Spotify's official login?** With Premium and your own Spotify app: `now add --app`, or the player page. It
  covers the player, not the library, and notices a new song within ten seconds.
- **Memory:** 50 to 70 MB without accounts, up to about 30 MB more per account right after it connects.

## Development

```bash
python3 -m venv .venv.nosync
.venv.nosync/bin/pip install --require-hashes -r requirements.txt
.venv.nosync/bin/python -m unittest discover -s tests -t .
(cd site && npm ci --ignore-scripts && npm run build)
.venv.nosync/bin/python scripts/dev.py
```

The last line runs a read-only install and one with a login next to each other, with demo accounts that obey the
player. The tests never reach Spotify. How it is built and why: [docs/design.md](docs/design.md).

`requirements.txt` is generated from `requirements.in`:
`uv pip compile requirements.in --universal --generate-hashes --python-version 3.13 --no-header --annotation-style line -o requirements.txt`

## Credits

- **[SpotAPI](https://github.com/Aran404/SpotAPI)** by [Aran404](https://github.com/Aran404) does the hard part: the web
  player's sign-in, the live Connect connection, the player commands and the catalogue. It is licensed under the GNU GPL
  v3.0; the image ships it unchanged, with its license in `spotapi-2.1.3.dist-info/licenses/LICENSE`.
- **[wreq](https://github.com/0x676e67/wreq-python)** by 0x676e67 is the HTTP client underneath SpotAPI (Apache-2.0).

## License

Apache-2.0 for this repository's own code. SpotAPI, which it imports, is GPL-3.0; Apache-2.0 code can be combined with
GPL-3.0 code, and the combined image is distributed under the terms of both.
