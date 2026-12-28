# Screenshot renderer

From the repository root, run `python scripts/screenshots/render.py` on Windows with Microsoft Edge installed in its usual location. The script starts an ephemeral loopback server, renders at the widget's native logical sizes with device scale factor 2, and writes the three PNGs to `docs/release/screenshots/`. It uses a temporary Edge profile and stops the server when finished.

All chats, workspaces, usage and limits are synthetic. No real accounts or local tracking data are read.

For 24-hour and 30-day Insights captures only, use `python scripts/screenshots/render.py --insights-only --output-dir <directory> --prefix <prefix>`.

For the pictures in the main README, run these one after the other:

```
python scripts/screenshots/readme_hero.py
python scripts/screenshots/readme_page.py
```

The first makes the opening animation, the second everything else on the page: the headline, the button and what Insights answers. The panels are the real Insights page on one made-up month with a fixed date, so the numbers stay the same from run to run. The flow chart is drawn from that month. `python scripts/screenshots/readme_images.py` makes the guide's picture of the closed widget. They need Playwright, Pillow and Microsoft Edge, use fictional data, and write to `docs/images/`.
