# Branchglance 0.5.0 (alpha)

The widget now warns you before a chat gets expensive, and rows show the branch you're on.

## Highlights

- **Cost warnings.** A Claude row says when Haiku 5.5 is close to or past its 5x price jump at 100K tokens, and when a main chat passes 200K.
- **Cold in 8m.** A big finished Claude chat comes back into the list for the last ten minutes before its one-hour cache expires, so you can reply while it is still cheap. Needs Claude tracking.
- **Branch names.** Rows show the git branch instead of the folder. The folder is in the tooltip, and shows when there is no branch.
- **Current models.** Prices and names for Opus 5.6, Sonnet 5.6, GPT-6.3 Astra, and current models from eleven other vendors when they run through Claude Code.
- **Fixed prices.** GPT-5.6 Sol was priced too low, so its past cost in Insights goes up.

Full list: [CHANGELOG](https://github.com/apratxxm/branchglance/blob/v0.5.0/CHANGELOG.md).

## Install

- **Windows:** download `BranchglanceSetup.exe` and its `.sha256` file from this release, [verify the hash](https://github.com/apratxxm/branchglance/blob/v0.5.0/docs/INSTALL.md#verify-the-download), then run the installer as a normal user. Upgrading keeps your settings.
- **macOS:** clone this release with `git clone --branch v0.5.0 https://github.com/apratxxm/branchglance.git`, then run `./macos/build.sh install` inside it. Not yet tested on a real Mac. See the [macOS guide](https://github.com/apratxxm/branchglance/blob/v0.5.0/macos/README.md).

## Known limitations

- Windows is the primary platform. macOS is available from source only, and does not use the Keychain, so live Claude usage there works only if Claude Code keeps a credentials file; otherwise Claude limits come from local caches.
- Claude subagent coverage depends on the hook events Claude Code reports.
- The Work graph needs usage history, which is off by default. Turn it on in Settings.
- The widget cannot be dragged while Resets, Claude and history is open.
- Using monitors with different display scaling has not been tested.
- Codex questions still open the chat in Codex; only Claude questions open in the widget. Choices are shown, not answered from the widget.

## Privacy

Branchglance reads local Codex and Claude Code data and serves its UI over a local loopback HTTP server. It has no Branchglance-hosted account, analytics or sync service. With Claude tracking and live usage enabled, it reads Claude Code's OAuth token in memory and asks `api.anthropic.com` for your usage; it never refreshes, logs or stores the token. Greetings and queued Codex messages are off by default and, when enabled, are sent through the provider's own CLI. Details: [Privacy](https://github.com/apratxxm/branchglance/blob/v0.5.0/docs/PRIVACY.md).
