# Vendored static assets

`bulma.min.css` is the unmodified stylesheet from
[`bulma@1.0.4`](https://www.npmjs.com/package/bulma)
(`css/bulma.min.css`).

- Source: https://github.com/jgthms/bulma
- Homepage: https://bulma.io
- License: MIT (`bulma.LICENSE`, Copyright (c) 2023 Jeremy Thomas)
- SHA-256: `67fa26df1ca9e95d8f2adc7c04fa1b15fa3d24257470ebc10cc68b9aab914bee`

Bulma is CSS-only. This site loads the vendored file from `/static/bulma.min.css`
and keeps page layout in `app.css`. `/static/copy.js` is a small self-hosted
script used only to copy the onboarding bot prompts. No CDN or inline styles
are used.

Mingzat Regular is self-hosted as `mingzat-latin-400.woff2` and
`mingzat-latin-ext-400.woff2` (SIL Open Font License 1.1, `mingzat.OFL.txt`).
The family ships weight 400 only; headings request 700 and the browser
synthesizes a bold. Fonts are served from `/static/` so the Content-Security-Policy
can keep `font-src 'self'`.
