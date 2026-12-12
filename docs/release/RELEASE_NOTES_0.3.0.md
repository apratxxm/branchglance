# Branchglance 0.3.0 (alpha)

See what a waiting agent is asking without leaving the widget.

## Highlights

- **Questions open in place.** Click a waiting Claude chat and its question opens right under that chat's row, with its choices. The rows below move down to make room, and the panel scrolls with the list.
- **Steadier Insights readout.** The line above the bars stays in one place, with more space above it.
- **Fixed:** a chat that starts waiting for you now turns yellow at once instead of at the next refresh.

Full list: [CHANGELOG](https://github.com/apratxxm/branchglance/blob/v0.3.0/CHANGELOG.md).

## Install

- **Windows:** download `BranchglanceSetup.exe` and its `.sha256` file from this release, [verify the hash](https://github.com/apratxxm/branchglance/blob/v0.3.0/docs/INSTALL.md#verify-the-download), then run the installer as a normal user. Upgrading keeps your settings.
- **macOS:** clone the repository and run `./macos/build.sh install`. Not yet tested on a real Mac. See the [macOS guide](https://github.com/apratxxm/branchglance/blob/v0.3.0/macos/README.md).

## Known limitations

- Windows is the primary platform. macOS is available from source only, and does not use the Keychain, so live Claude usage there works only if Claude Code keeps a credentials file; otherwise Claude limits come from local caches.
- Claude subagent coverage depends on the hook events Claude Code reports.
- The Work graph needs usage history, which is off by default. Turn it on in Settings.
- The widget cannot be dragged while Resets, Claude and history is open.
- Using monitors with different display scaling has not been tested.
- Codex questions still open the chat in Codex; only Claude questions open in the widget. Choices are shown, not answered from the widget.

## Privacy

Branchglance reads local Codex and Claude Code data and serves its UI over a local loopback HTTP server. It has no Branchglance-hosted account, analytics or sync service. With Claude tracking and live usage enabled, it reads Claude Code's OAuth token in memory and asks `api.anthropic.com` for your usage; it never refreshes, logs or stores the token. Greetings and queued Codex messages are off by default and, when enabled, are sent through the provider's own CLI. Details: [Privacy](https://github.com/apratxxm/branchglance/blob/v0.3.0/docs/PRIVACY.md).
