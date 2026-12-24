<p align="center">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="docs/images/logo-light.svg">
    <img alt="Branchglance" src="docs/images/logo-dark.svg" width="300">
  </picture>
</p>

<p align="center">See every Codex and Claude Code agent you have running, in one small widget.</p>

<p align="center">
  <a href="https://github.com/apratxxm/branchglance/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/apratxxm/branchglance?include_prereleases&label=release"></a>
  <a href="https://github.com/apratxxm/branchglance/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/apratxxm/branchglance/ci.yml?branch=master&label=CI"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/widget.png">
    <img alt="The widget opens into cards for the running chats. One chat's agents open under it, one turns yellow because it needs an answer, and the widget closes again" src="docs/images/widget.svg" width="860">
  </picture>
</p>

- **What's running:** every chat and subagent, live.
- **What needs you:** waiting chats turn yellow.
- **What's left:** your limits, and when they reset.

## Install

**Windows 10 or 11:** [download Branchglance](https://github.com/apratxxm/branchglance/releases) and run `BranchglanceSetup.exe`. It isn't signed yet, so Windows may [warn you](docs/INSTALL.md#verify-the-download).

Codex chats show up on their own. For Claude Code, turn on Claude tracking in **Settings**.

<details>
<summary><b>macOS 14 or later</b> (build it yourself; not yet tested on a real Mac)</summary>

You need Python 3.12 and the Xcode command line tools.

```sh
git clone https://github.com/apratxxm/branchglance.git
cd branchglance
./macos/build.sh install
```

More in the [macOS guide](macos/README.md).
</details>

## See where your tokens go

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/insights.png">
    <img alt="Insights with three panels: each day, chats, and models with their work. Picking one day filters all three, then it is cleared" src="docs/images/insights.svg" width="860">
  </picture>
</p>

Tokens and estimated cost by day, chat, model and kind of work.

## Private by default

Branchglance runs on your computer. No account, no analytics, and your transcripts are never uploaded. It reads Codex from the start. Reading Claude Code, using your Claude sign-in and sending messages stay off until you turn them on. [Exactly what it reads, sends and stores](docs/PRIVACY.md).

## More

[Guide](docs/GUIDE.md) &nbsp; [Settings](docs/CONFIGURATION.md) &nbsp; [How it works](docs/ARCHITECTURE.md) &nbsp; [Changelog](CHANGELOG.md) &nbsp; [All docs](docs/README.md)

Found a bug or want to help? See [Support](SUPPORT.md), [Contributing](docs/CONTRIBUTING.md) and the [security policy](SECURITY.md).

[MIT license](LICENSE). Third-party parts keep [their own](THIRD_PARTY_NOTICES.md). The name and logo aren't licensed as trademarks.
