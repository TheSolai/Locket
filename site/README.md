# site/

Marketing assets for Locket that don't belong in the app bundle.

- `landing.html` — the Locket marketing landing page. Self-contained,
  single file, no build step. Deploy to GitHub Pages or a static host when
  ready to launch the public site.

The desktop app itself does NOT load this file — it has its own React-based
UI built from `src-ui/` and bundled into `dist/index.html` by Vite. The two
share the same brand but are otherwise independent surfaces.
