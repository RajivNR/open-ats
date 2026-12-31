# openats.in

The public openATS marketing website is static HTML, CSS and JavaScript, deployed
separately from the openATS application. It has no production runtime dependencies.

The owner chose a new product-led visual direction on 10 November 2026.
The original openATS wordmark and door symbol remain. Mist-white, deep teal and mint surfaces lead into a pale lilac
candidate journey and a dark teal section about ownership and human decisions.
See DESIGN.md for the implemented system.

## Visitor path

The homepage introduces the product and immediately shows the real hiring
pipeline. Visitors can switch to the daily workspace, inspect either screenshot,
or open the full image. The feature list links to the matching stage of an
interactive candidate story. Documentation and self-hosting guidance follow.

The website continues to say **Launching soon**. Source access is planned for
launch, without an announced date. There is no invented demo destination,
waitlist, customer quote or usage metric. The homepage has no GitHub links.
The founder section remains removed; old letter URLs redirect to the homepage.

## Documentation is held back

From 12 November 2026 the documentation is not published. Its guides tell people to
clone a repository that is still private, so `/docs/` waits for the public release.
The header and footer name Documentation with a "Coming soon" label instead of a link, `vercel.json` sends `/docs` and anything
under it to the homepage with a temporary redirect, and `.vercelignore` leaves the
built `docs/` directory out of a deployment. To publish it again, revert the commit
that made those three changes, build `docs-site/`, and deploy.

## Interactions and access

- Product and journey tabs support arrows, Home and End.
- Screenshot inspection supports click, touch, keyboard, pointer panning and
  Escape. Responsive WebP sources retain the original PNG fallback and retry.
- Feature links select and pause the matching journey stage. The tour also pauses
  on hover, focus, hidden tabs and when offscreen.
- Reduced motion starts the tour paused and removes spatial transitions.
- Mobile navigation supports Escape and restores focus. Native FAQ disclosures,
  readable content and navigation remain available without JavaScript.
- Launch-detail links open the relevant FAQ and focus its summary.

Product captures use synthetic demo data. Their existing content-versioned
WebP variants and original PNGs remain unchanged. They show the actual product,
not a drawn substitute. All fonts and images are self-hosted.

## Preview and publish

From this directory:

```powershell
node ../web/node_modules/vite/bin/vite.js --host 127.0.0.1 --port 4321
```

Production uses Vercel project `ta-62bc/openats` at **https://openats.in**.
Documentation is published under `/docs/`. Before deployment, build it from
`docs-site/` with `npm run build`; this regenerates 208 guide and API pages and
the search index into the ignored `website/docs/` directory.

Deploy **this directory only** using the existing Vercel link. `.vercelignore`
excludes credentials, deployment metadata, design documentation, local caches
and `.impeccable/` development files. Production security headers live in
`vercel.json`; preserve the separate documentation policy.

Verification covers 1440, 1280, 820, 390 and 320px viewports, 200% text, keyboard
controls, screenshot inspection, stage links, FAQs, mobile navigation, assets,
documentation links, no-JavaScript content and the production CSP.
