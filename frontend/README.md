# Krisinformation dashboard card

Use Node.js 22.12 or newer. From the repository root, install the locked dependencies and the Chromium headless shell.

```sh
npm ci --prefix frontend --ignore-scripts
frontend/node_modules/.bin/playwright install --only-shell chromium
```

Edit the files in `frontend/src`. The entry point registers the card and editor once. The normalizers adapt content and CAP records for the view. Vite builds a local ES module containing Lit and the license notices. The build writes only `custom_components/krisinformation/www/krisinformation-alert-card.js`. Include this file with source changes.

```sh
npm --prefix frontend run build
npm --prefix frontend run check
bash scripts/run_card_tests.sh
npm --prefix frontend test
npm --prefix frontend audit
```

The check rebuilds in memory and compares the output byte for byte. It rejects external imports, multiple outputs and a missing custom element registration. The Node tests work directly on the shipped file. Chromium runs the same module offline with fictional states and substitutes for Home Assistant UI components. A real Home Assistant dashboard is a separate runtime check. To exercise a packaged file in Chromium, set `KRISINFORMATION_CARD_MODULE_PATH` to its absolute path.

Keep the filename, both element names and saved configuration keys stable. Do not copy npm dependencies to Home Assistant. For dependency updates, review package changes and lockfile integrity, regenerate the bundle and repeat the checks above.
