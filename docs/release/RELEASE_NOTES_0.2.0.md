# Branchglance 0.2.0 (alpha)

Live Claude limits, banked Codex resets and a more trustworthy agent tree.

## Highlights

- **Live Claude usage.** Opt in from Settings and Branchglance reads your 5-hour and weekly usage from Anthropic about every 180 seconds, using Claude Code's existing sign-in. It is off by default; without it, limits come from the usage cache Claude Code keeps or the status line helper.
- **Banked Codex resets** appear beside the weekly bar.
- **Claude greetings** (opt-in) keep the 5-hour window rolling.
- **A tree you can trust.** Codex jobs nest under a Claude chat only when the link is proven, chats started from T3 Code nest under the chat that started them, and stopped Codex runs stay visible for 15 minutes.
- **Account-aware limits.** Claude readings are tied to the signed-in account, so switching accounts never shows the old account's numbers.
- **Calmer rows.** Timers no longer tick every second, parents and subagents share one status column, and a used-up week shows on the 5-hour meter.
- **Safer installer.** Deletion goes through verified handles and fails closed when a folder can't be proven to be Branchglance's own.

Full list: [CHANGELOG](https://github.com/apratxxm/branchglance/blob/master/CHANGELOG.md).

## Install

- **Windows:** download `BranchglanceSetup.exe` and its `.sha256` file from this release, verify the hash, then run the installer as a normal user. Upgrading from 0.1.0 keeps your settings, but live Claude usage stays off until you turn it on.
- **macOS:** clone the repository and run `./macos/build.sh install`. See the [macOS guide](https://github.com/apratxxm/branchglance/blob/master/macos/README.md).

## Known limitations

- Windows is the primary platform. macOS is available from source only, and does not use the Keychain, so live Claude usage there works only if Claude Code keeps a credentials file; otherwise Claude limits come from local caches.
- Claude subagent coverage depends on the hook events Claude Code reports.
- The usage ledger is off by default. Turn on By work in Settings to save usage locally.

## Privacy

Branchglance reads local Codex and Claude Code data and serves its UI over a local loopback HTTP server and has no Branchglance-hosted account, analytics or sync service. With Claude tracking and live usage enabled, it reads Claude Code's OAuth token in memory and asks `api.anthropic.com` for your usage; it never refreshes, logs or stores the token. Greetings and queued Codex messages are off by default and, when enabled, are sent through the provider's own CLI. Details: [Privacy](https://github.com/apratxxm/branchglance/blob/master/docs/PRIVACY.md).
