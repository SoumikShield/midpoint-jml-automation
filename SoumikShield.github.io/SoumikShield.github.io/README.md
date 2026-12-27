# SoumikShield.github.io

Portfolio site: one static page, no build step, no framework, no third-party requests.

## Publish (about 5 minutes)

1. On GitHub, create a **public** repository named exactly `SoumikShield.github.io`.
2. Upload the contents of this folder (`index.html`, `assets/`, `.nojekyll`, this README) to the `main` branch.
3. **Settings → Pages → Build and deployment:** Source *Deploy from a branch*, branch `main`, folder `/ (root)`, Save.
4. After a minute or two the site is live at <https://soumikshield.github.io>.

## Edit your details

Open `index.html` and change the `SITE` block near the top:

```js
const SITE = {
  name:      "Soumik",        // your full name
  location:  "India",         // e.g. "Kolkata, India"
  email:     "",              // empty = hidden
  linkedin:  "",
  resume:    "",              // e.g. "resume.pdf", placed next to index.html
  video:     "",              // demo video link; adds "Watch the demo" buttons
  ...
};
```

Empty values are hidden, so the page never shows a broken link. Also update the name in `<title>` and the
`og:title` tag, which link previews read before any script runs.

## Files

| File | What it is |
|---|---|
| `index.html` | the whole site, including the lifecycle demo data |
| `assets/architecture.png` | architecture card, also the link-preview image (`og:image`) |
| `assets/dashboard.png` | dashboard overview from the project's simulated sample |
| `assets/fonts/archivo-var.woff2` | Archivo variable font, SIL Open Font License (`assets/fonts/OFL.txt`) |
| `.nojekyll` | serve the files as they are |

When you add a second project, copy the *midPoint JML Automation* section and change its text and links.
