# Branchglance 0.6.0 (alpha)

Chats are now cards with their agents tucked under them, and Insights fits on one screen.

## Highlights

- **Chat cards.** Rest the pointer on a chat to see its agents. A soft light circles cards that are working.
- **New Insights.** Days, chats, and models with their work and results sit side by side. Click one to filter the rest, or press Replay to watch the period build up. Ranges are 24h, 7d and 30d.
- **Pace arrows.** Each limit shows whether you are using it too fast, on pace or slowly.
- **Steadier widget.** Closed and open are the same width, so opening it no longer moves it sideways.
- **Less disk reading.** Branchglance reads its own history and T3 Code's database less often. A new agent link or a renamed chat can take up to 10 seconds to show.

**Moved:** Refresh is in the tray menu, and Lock is now **Hold position** in Settings. The All range in Insights is gone.

Full list: [CHANGELOG](https://github.com/apratxxm/branchglance/blob/v0.6.0/CHANGELOG.md).

## Install

- **Windows:** download `BranchglanceSetup.exe` and its `.sha256` file from this release, [verify the hash](https://github.com/apratxxm/branchglance/blob/v0.6.0/docs/INSTALL.md#verify-the-download), then run the installer as a normal user. Upgrading keeps your settings.
- **macOS:** clone this release with `git clone --branch v0.6.0 https://github.com/apratxxm/branchglance.git`, then run `./macos/build.sh install` inside it. Not yet tested on a real Mac. See the [macOS guide](https://github.com/apratxxm/branchglance/blob/v0.6.0/macos/README.md).

## Known limitations

- Windows is the primary platform. macOS is available from source only, and does not use the Keychain, so live Claude usage there works only if Claude Code keeps a credentials file; otherwise Claude limits come from local caches.
- Claude subagent coverage depends on the hook events Claude Code reports.
- Chats and work in Insights need usage history, which is off by default. Turn it on in Settings.
- Switching ranges in Insights uses more CPU for a moment than in 0.5.0, because the panels animate.
- Opening Insights widens the window, which can jitter sideways for a moment.
- The widget cannot be dragged while Resets, Claude and history is open.
- Using monitors with different display scaling has not been tested.
- Codex questions still open the chat in Codex; only Claude questions open in the widget. Choices are shown, not answered from the widget.

## Privacy

Branchglance reads local Codex and Claude Code data and serves its UI over a local loopback HTTP server. It has no Branchglance-hosted account, analytics or sync service. With Claude tracking and live usage enabled, it reads Claude Code's OAuth token in memory and asks `api.anthropic.com` for your usage; it never refreshes, logs or stores the token. Greetings and queued Codex messages are off by default and, when enabled, are sent through the provider's own CLI. Details: [Privacy](https://github.com/apratxxm/branchglance/blob/v0.6.0/docs/PRIVACY.md).
