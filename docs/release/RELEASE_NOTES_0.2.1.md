# Branchglance 0.2.1 (alpha)

Simpler Insights and Settings, a smaller widget when you use one tool, and a lot of fixes.

## Highlights

- **New Insights.** One total, a line of facts, and three graphs (usage, models and work) you slide between with the arrows. Point at a slice to see what is in it.
- **Simpler Settings.** Less text, and the page is only as tall as what is in it. On Windows, Resets, Claude and history opens inside Settings instead of in its own window.
- **Choose what each provider shows.** Auto, Show or Hide for Codex and Claude. With one provider on screen, the widget is a row shorter.
- **Quiet chats stay reachable.** A Claude chat that goes quiet while it may still be working folds into one grey line instead of vanishing.
- **Smoother on Windows.** Opening, closing and changing pages is faster, the text stays in place, and the chat list grows to the height of your monitor before it scrolls.
- **Fixed:** dragging the widget by its toolbar, pop-ups for subagents that had only gone quiet, a widget cut off after the display scaling changes, Codex plans whose monthly limit was shown as a 5-hour one, and settings lost when a file could not be read.

Full list: [CHANGELOG](https://github.com/apratxxm/branchglance/blob/v0.2.1/CHANGELOG.md).

## Install

- **Windows:** download `BranchglanceSetup.exe` and its `.sha256` file from this release, [verify the hash](https://github.com/apratxxm/branchglance/blob/v0.2.1/docs/INSTALL.md#verify-the-download), then run the installer as a normal user. Upgrading keeps your settings.
- **macOS:** clone the repository and run `./macos/build.sh install`. Not yet tested on a real Mac. See the [macOS guide](https://github.com/apratxxm/branchglance/blob/v0.2.1/macos/README.md).

## Known limitations

- Windows is the primary platform. macOS is available from source only, and does not use the Keychain, so live Claude usage there works only if Claude Code keeps a credentials file; otherwise Claude limits come from local caches.
- Claude subagent coverage depends on the hook events Claude Code reports.
- The Work graph needs usage history, which is off by default. Turn it on in Settings.
- The widget cannot be dragged while Resets, Claude and history is open.
- Using monitors with different display scaling has not been tested.

## Privacy

Branchglance reads local Codex and Claude Code data and serves its UI over a local loopback HTTP server. It has no Branchglance-hosted account, analytics or sync service. With Claude tracking and live usage enabled, it reads Claude Code's OAuth token in memory and asks `api.anthropic.com` for your usage; it never refreshes, logs or stores the token. Greetings and queued Codex messages are off by default and, when enabled, are sent through the provider's own CLI. Details: [Privacy](https://github.com/apratxxm/branchglance/blob/v0.2.1/docs/PRIVACY.md).
