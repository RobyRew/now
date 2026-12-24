// @ts-check
import { createHash } from 'node:crypto';
import { defineConfig } from 'astro/config';
import tailwindcss from '@tailwindcss/vite';
import { houseDefaults } from '@robyrew/web-config/astro';
import { themeBootstrap } from '@robyrew/web-config/theme-bootstrap';

// One static site, two homes:
// - inside the image, served by the service itself: same origin, nothing to configure;
// - on GitHub Pages (.github/workflows/pages.yml): PUBLIC_API is the address of a running service, SITE_BASE the
//   repository's folder.
const api = (process.env.PUBLIC_API || '').replace(/\/$/, '');
const apiOrigin = api ? ` ${new URL(api).origin}` : '';

// The pre-paint theme stamp is an inline script; its CSP hash is computed from the package's own string.
/** @type {`sha256-${string}`} */
const bootstrapHash = `sha256-${createHash('sha256').update(themeBootstrap).digest('base64')}`;

export default defineConfig({
  ...houseDefaults,
  site: process.env.SITE_URL || 'https://now-spotify.robyrew.com',
  base: process.env.SITE_BASE || '/',
  output: 'static',
  build: { ...houseDefaults.build, inlineStylesheets: 'never' },
  security: {
    csp: {
      directives: [
        "default-src 'self'",
        // Covers and pictures come from Spotify's image hosts; card.svg from the service.
        `img-src 'self' data: https://*.scdn.co https://*.spotifycdn.com${apiOrigin}`,
        "font-src 'self'",
        `connect-src 'self'${apiOrigin}`,
        // Spotify's own embedded player, loaded when somebody asks to hear something in the browser.
        'frame-src https://open.spotify.com',
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
      ],
      scriptDirective: { hashes: [bootstrapHash] },
    },
  },
  server: { port: 4352 },
  markdown: { syntaxHighlight: false },
  vite: {
    plugins: [tailwindcss()],
    build: { target: 'safari16', cssTarget: 'safari16' },
  },
});
