# Screenshot renderer

From the repository root, run `python scripts/screenshots/render.py` on Windows with Microsoft Edge installed in its usual location. The script starts an ephemeral loopback server, renders at the widget's native logical sizes with device scale factor 2, and writes the three PNGs to `docs/release/screenshots/`. It uses a temporary Edge profile and stops the server when finished.

All chats, workspaces, usage and limits are synthetic. No real accounts or local tracking data are read.

For 24-hour and 30-day Insights captures only, use `python scripts/screenshots/render.py --insights-only --output-dir <directory> --prefix <prefix>`.

For the pictures in the main README, run these one after the other:

```
python scripts/screenshots/readme_images.py
python scripts/screenshots/readme_features.py
```

The first makes the two films and their stills, the second the feature pictures and the chart of what got lighter. Both need Playwright and Pillow, use fictional data and write to `docs/images/`. The chart's numbers are measurements typed into `LIGHTER`, each with its release and how it was measured.
