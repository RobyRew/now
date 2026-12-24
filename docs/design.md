# How now is built

Version 1 (2026-11-26) was a private helper for one GitHub profile. Version 2 (2026-12-23) turned it into something
anyone can run. 2.1 (2026-12-24) made the player page answer at once and gave it the library, playlists, search and
lyrics. This is what was decided and why.

## Shape

- **One Python process**: Starlette and uvicorn with one worker, because the live connections to Spotify live in it.
  SpotAPI and its Chrome-like HTTP client only exist in Python; the website is Astro, built to static files.
- **The same website in two places.** The service serves it from its own address. On GitHub Pages it's built with
  `PUBLIC_API`, so it reads a service somewhere else; the public routes answer with `Access-Control-Allow-Origin: *`.
- **Nothing is required to start.** A key is made on the first run, the address is taken from the request, and an
  account can come from the command line, the environment or the browser.

## Two modes, decided at start

Without a password or an OpenID provider there is no login, and `web.py` doesn't create the admin, player and library
routes. `observer.controller_class()` is then never called, so SpotAPI's `Player` isn't imported either: a read-only
install has no code path that sends Spotify a command.

With a login, a change needs an API token with the `control` scope, or the admin session plus the site's own `Origin`.
Tokens and the password are stored as hashes. Wrong passwords are limited for all visitors together, because behind a
proxy or tunnel they share one address.

## Two ways to connect an account

- **The web session (`sp_dc`), through SpotAPI**: works with free accounts, pushes changes at once, and covers the
  player, the library and playlists. This is the main way.
- **Your own Spotify app (official Web API, PKCE)**: for people with Premium who want Spotify's own login page. There
  is no push, so the player is polled every 10 seconds while something plays and every 30 to 60 otherwise. Spotify's
  personal tier counts requests against an unpublished quota; a 429 is obeyed for as long as it says.

`observer.Watcher` and `webapi.AppWatcher` have the same surface, so `hub.py` and the API don't care which one it is.

`observer._AlwaysOn` changes two things in SpotAPI's observer: an account with nothing loaded no longer reconnects every
30 seconds, and a player that went away stops counting as playing.

## The catalogue

Search and lookups use SpotAPI's anonymous access. A visitor's search never touches a connected account. The connection
opens at the first question and closes after 15 idle minutes; answers are kept for 10 minutes. `simple.py` turns
Spotify's nested answers (70 KB for one track) into flat ones, and `?full=1` skips that.

Search opens slowly the first time (3 seconds), so the connection is also opened when somebody opens the player page,
and kept for as long as they have it open.

## The player page

Up to 2.0 a click waited for Spotify's confirmation, then 350 ms, then for a second question, before anything changed
on the screen. SpotAPI's typed commands wait for that confirmation for up to 10 seconds.

- **The screen first.** `site/src/player/control.ts` lays what was asked for over the last state from Spotify. The
  layer goes away when the real state shows it, when Spotify refuses, or after 6 seconds (12 for the queue).
- **Commands with `?wait=0`** return when Spotify accepted them (`Controller.straight`). They go out one after the
  other, and only the last of several volume or position changes is sent.
- **The state is pushed** over `/api/player/events`, which checks the session or token again at every event.
- **Names for the queue.** Spotify sends a player's songs as bare URIs. The names, artists and covers come from one
  question for all of them (`DECORATE_CONTEXT_TRACKS`), kept per account. Before, songs without a name were dropped and
  the queue stayed empty.
- **After a transfer** SpotAPI keeps sending commands to the device it moved to, also when the music has moved on.
  `Controller._settle` clears that.

**Sound in the browser** is Spotify's embedded player in a frame (`site/src/player/here.ts`), created on a click. The
page speaks to it with the messages Spotify's iFrame API script sends, so no foreign script runs next to the admin
session; `frame-src` allows only open.spotify.com. Spotify's Web Playback SDK would give whole songs without the cookie
question, but needs Premium and an own Spotify app. SpotAPI has no audio, and the encrypted streams are left alone.

## The turntable

The record player on the live page (`site/src/deck/`) is a small WebGL 2 renderer of its own, without a library. Its
shapes are measured like a real deck: a 12-inch record in the middle, an arm of 230 mm that overhangs the spindle by
15 mm, and a cartridge bent by 22°.

- **Rays for the light.** Shapes are drawn as triangles; reflections and soft shadows are traced from each pixel to the
  lamps of a room (a window, a strip light, a bulb), the arm, the platter and the wood. A groove mirrors light far across
  itself and hardly along itself, which gives a record its two bright wedges.
- **Only what moves is drawn anew.** Matt surfaces are painted once, refined an eighth of the picture per frame, and
  projected back onto the shapes. Reflections in the record add up over a few frames. Before this split a frame took
  about 90 ms on an M1 at 1156 × 964; after it, 12 to 19 ms.
- **The record is bent.** Its surface is lifted by up to 6 mm in three waves (`warp()`), so the light sways once a turn
  and the needle rides up and down. Arm and needle are a weight on a spring; the platter needs a moment to start and stop.
- **Every song has its own grooves**, made from its title: loud and quiet parts as rings, the beat as spokes.
- **It stops when it can.** Nothing is drawn while the page is hidden, the deck is scrolled away or nothing moves. With
  reduced motion it's a still picture. When frames come late it draws coarser, and tries to be finer again later.
- **Without WebGL 2 or a graphics chip** a flat SVG drawing is shown (`site/src/lib/drawing.ts`).

## What is stored

One SQLite file on the `/data` volume: accounts, settings, token hashes. Spotify logins are sealed with AES-256-GCM, the
slot number bound in as associated data. The key is `NOW_KEY`, or `/data/secret.key` when that isn't set. The `now`
command writes to the same file; the service sees it through SQLite's `data_version` within two seconds.

Log lines carry an account number, an event, an error type and an HTTP status. SpotAPI's loggers are off and tracebacks
are dropped, because its messages and URLs can carry a cookie or a token.

## Measured

- vps01, 2026-11-26: about 45 to 70 MiB with no account, about 150 MiB right after 3 connected. One sign-in added 48 MB
  of anonymous memory in an isolated process, its observer 12 MB.
- vps01, 2026-12-23, after five days up: 67 MiB with 3 accounts. In that time each connection dropped about once a day
  and was back about a second later.

## Not included

Downloads, and anything that changes the Spotify account itself: password, profile, sessions, blends, following people.
