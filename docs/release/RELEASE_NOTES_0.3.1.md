# Branchglance 0.3.1 (alpha)

Lighter on memory, and open questions stay open.

## Highlights

- **Much less memory over time.** The widget's window grew to about 400 MB over a few hours. In a 40-minute test on the same data it held about 240 MB instead of 480 MB. The live update every two seconds now sends only what changed, and the page runs in a lighter JavaScript mode.
- **Quieter background checks.** Branchglance no longer re-reads Claude Code's config or re-lists session folders when nothing changed.
- **Fixed:** an open question no longer closes when you open Insights or Settings, or when a search hides its chat. It comes back under its row when the list shows that chat again.

Full list: [CHANGELOG](https://github.com/apratxxm/branchglance/blob/v0.3.1/CHANGELOG.md).

## Install

- **Windows:** download `BranchglanceSetup.exe` and its `.sha256` file from this release, [verify the hash](https://github.com/apratxxm/branchglance/blob/v0.3.1/docs/INSTALL.md#verify-the-download), then run the installer as a normal user. Upgrading keeps your settings.
- **macOS:** clone this release with `git clone --branch v0.3.1 https://github.com/apratxxm/branchglance.git`, then run `./macos/build.sh install` inside it. Not yet tested on a real Mac. See the [macOS guide](https://github.com/apratxxm/branchglance/blob/v0.3.1/macos/README.md).

## Known limitations

- Windows is the primary platform. macOS is available from source only, and does not use the Keychain, so live Claude usage there works only if Claude Code keeps a credentials file; otherwise Claude limits come from local caches.
- Claude subagent coverage depends on the hook events Claude Code reports.
- The Work graph needs usage history, which is off by default. Turn it on in Settings.
- The widget cannot be dragged while Resets, Claude and history is open.
- Using monitors with different display scaling has not been tested.
- Codex questions still open the chat in Codex; only Claude questions open in the widget. Choices are shown, not answered from the widget.

## Privacy

Branchglance reads local Codex and Claude Code data and serves its UI over a local loopback HTTP server. It has no Branchglance-hosted account, analytics or sync service. With Claude tracking and live usage enabled, it reads Claude Code's OAuth token in memory and asks `api.anthropic.com` for your usage; it never refreshes, logs or stores the token. Greetings and queued Codex messages are off by default and, when enabled, are sent through the provider's own CLI. Details: [Privacy](https://github.com/apratxxm/branchglance/blob/v0.3.1/docs/PRIVACY.md).
