# Branchglance 0.4.0 (alpha)

Your agent jobs now record how they ended.

## Highlights

- **Job outcomes in usage history.** When a brief to an agent starts with a `kind:` line and the agent's answer starts with `status: done|partial|blocked` or `verdict: no_material_issues|changes_needed|blocked findings: H/M/L`, Branchglance records that outcome next to the job's cost. Only those words and counts are saved, never the text, and only on your machine. The widget doesn't show them yet; that comes next.
- Needs usage history turned on (Settings › Resets, Claude and history › Track usage by work).

Full list: [CHANGELOG](https://github.com/apratxxm/branchglance/blob/v0.4.0/CHANGELOG.md).

## Install

- **Windows:** download `BranchglanceSetup.exe` and its `.sha256` file from this release, [verify the hash](https://github.com/apratxxm/branchglance/blob/v0.4.0/docs/INSTALL.md#verify-the-download), then run the installer as a normal user. Upgrading keeps your settings.
- **macOS:** clone this release with `git clone --branch v0.4.0 https://github.com/apratxxm/branchglance.git`, then run `./macos/build.sh install` inside it. Not yet tested on a real Mac. See the [macOS guide](https://github.com/apratxxm/branchglance/blob/v0.4.0/macos/README.md).

## Known limitations

- Windows is the primary platform. macOS is available from source only, and does not use the Keychain, so live Claude usage there works only if Claude Code keeps a credentials file; otherwise Claude limits come from local caches.
- Claude subagent coverage depends on the hook events Claude Code reports.
- The Work graph needs usage history, which is off by default. Turn it on in Settings.
- The widget cannot be dragged while Resets, Claude and history is open.
- Using monitors with different display scaling has not been tested.
- Codex questions still open the chat in Codex; only Claude questions open in the widget. Choices are shown, not answered from the widget.

## Privacy

Branchglance reads local Codex and Claude Code data and serves its UI over a local loopback HTTP server. It has no Branchglance-hosted account, analytics or sync service. With Claude tracking and live usage enabled, it reads Claude Code's OAuth token in memory and asks `api.anthropic.com` for your usage; it never refreshes, logs or stores the token. Greetings and queued Codex messages are off by default and, when enabled, are sent through the provider's own CLI. Details: [Privacy](https://github.com/apratxxm/branchglance/blob/v0.4.0/docs/PRIVACY.md).
