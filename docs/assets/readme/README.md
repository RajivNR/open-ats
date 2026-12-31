# README assets

- `hero.svg` and `hiring-flow.svg` are editable, original vector artwork.
- `hero.gif` keeps the headline fixed while an illustrated handoff moves through
  the small workspace. The still SVG banner is linked directly below it.
- `hiring-flow.gif` illustrates a fictional candidate's journey and appears
  directly in the README. A static diagram is linked beside it and available
  in a disclosure for readers who prefer a still image.
- `workspace.png`, `pipeline.png` and `candidates.png` show the actual frontend
  running against a disposable database and invented demo people. They are not
  evidence of live hiring activity or capacity.
- `workspace-tour.gif` slides between those three actual screenshots, with a
  pause to read each view. It is a screenshot tour, not a recording of clicks.
  All three still images remain linked and available in a README disclosure.
  The caption strip along the top is drawn on every frame and never moves;
  only each view's own heading travels with its screenshot. Sliding the strip
  as well, as this once did, left a frame holding half a title, a band of
  empty paper and the page dots over nothing.

Regenerate all three GIFs from the repository root:

```sh
python scripts/readme_assets.py
```

It uses the existing Pillow dependency and Segoe UI on Windows or DejaVu Sans on
Linux. The vector artwork has no external fonts, scripts or image requests.
The GIFs loop without flashing; their text stays fixed within each scene.
For a completely still view, follow the static-image links. GIF files do not
adapt to a reader's reduced-motion preference.

Regenerate screenshots after installing backend/web dependencies, browser-test
PostgreSQL binaries and Chromium:

```sh
cd web
npm run build
npx playwright install chromium
E2E_PRODUCTION=1 E2E_BROWSER_CHANNEL=chromium npm run showcase
```

In PowerShell, set `$env:E2E_PRODUCTION = '1'` and
`$env:E2E_BROWSER_CHANNEL = 'chromium'` before `npm run showcase`.
The command creates and drops its local `ats_e2e` database. Never supply a real
installation through `E2E_DATABASE_URL`.
The capture seeds 60 invented people using `db/seed_demo_people.py` and runs only
the opt-in `web/showcase` capture, outside the ordinary end-to-end suite.
Run `python scripts/readme_assets.py` again after refreshing screenshots to
update the animated tour.
