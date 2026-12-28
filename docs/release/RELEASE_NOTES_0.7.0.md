# Branchglance 0.7.0 (alpha)

Insights now follows your real limit windows: how much of this 5 hours or this week is gone, what used it, and when you will run out.

## Highlights

- **This 5h and This week.** Insights counts each provider from the start of its own limit window and says whether it lasts until the reset.
- **When you will run out.** Insights and the widget say when a limit ends if you keep going at the same pace. A tick on each limit bar marks an even pace.
- **Agents and Runs.** Next to Work, see what each agent used, and each single run.
- **Cost per finished job.** Failed tries count towards the price; jobs with no result are left out.
- **What was different on limit days.** Once you have hit a limit on three days or more, and have at least five other days with a reading, click the red note to compare them with your other days.
- **Lighter.** The open chat list uses much less processor time, and the page no longer keeps a copy of every update it downloads.
- **No Git Bash needed.** Claude tracking on Windows works without it from Claude Code 2.1.139.

**Before going back to an older version:** turn Claude tracking off first. Older versions don't recognise the new hooks.

Full list: [CHANGELOG](https://github.com/apratxxm/branchglance/blob/v0.7.0/CHANGELOG.md).

## Install

- **Windows:** download `BranchglanceSetup.exe` and its `.sha256` file from this release, [verify the hash](https://github.com/apratxxm/branchglance/blob/v0.7.0/docs/INSTALL.md#verify-the-download), then run the installer as a normal user. Upgrading keeps your settings.
- **macOS:** clone this release with `git clone --branch v0.7.0 https://github.com/apratxxm/branchglance.git`, then run `./macos/build.sh install` inside it. Not yet tested on a real Mac. See the [macOS guide](https://github.com/apratxxm/branchglance/blob/v0.7.0/macos/README.md).

## Known limitations

- Windows is the primary platform. macOS is available from source only, and does not use the Keychain, so live Claude usage there works only if Claude Code keeps a credentials file; otherwise Claude limits come from local caches.
- Claude subagent coverage depends on the hook events Claude Code reports.
- Chats and work in Insights need usage history, which is off by default. Turn it on in Settings.
- Switching ranges in Insights uses more CPU for a moment, because the panels animate.
- Claude resets need Claude live usage, which is off by default. Turn it on in Settings.
- Resets that haven't loaded or can't be read show no icon. On macOS the widget shows the count but can't use one.
- Opening Insights widens the window, which can jitter sideways for a moment.
- The widget cannot be dragged while Resets, Claude and history is open.
- Using monitors with different display scaling has not been tested.
- Codex questions still open the chat in Codex; only Claude questions open in the widget. Choices are shown, not answered from the widget.

## Privacy

Branchglance reads local Codex and Claude Code data and serves its UI over a local loopback HTTP server. It has no Branchglance-hosted account, analytics or sync service. With Claude tracking and live usage enabled, it reads Claude Code's OAuth token in memory and asks `api.anthropic.com` for your usage; it never refreshes, logs or stores the token. If you confirm a limit reset, it uses the same sign-in to use it, or asks the local Codex app server for a Codex one. Greetings and queued Codex messages are off by default and, when enabled, are sent through the provider's own CLI. Details: [Privacy](https://github.com/apratxxm/branchglance/blob/v0.7.0/docs/PRIVACY.md).
