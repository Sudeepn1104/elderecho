# Third-party files

- `heykoala-client-0.2.0.js`: the HeyKoala browser SDK, `@heykoalaai/client` version 0.2.0 from npm (`dist/index.js`, unchanged). Its package.json says the license is MIT.
  It's saved here instead of being loaded from a CDN, so the demo still works if the venue network blocks CDNs, and the version can't change before the demo.
  To update it, download `https://cdn.jsdelivr.net/npm/@heykoalaai/client@<version>/dist/index.js` and change the file name in `web/api.js`.
