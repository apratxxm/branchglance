<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/lockup-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/lockup-light.svg">
    <img alt="Branchglance" src="assets/brand/lockup-dark.svg" width="520">
  </picture>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <a href="https://github.com/apratxxm/branchglance/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/apratxxm/branchglance?include_prereleases&label=release"></a>
  <a href="https://github.com/apratxxm/branchglance/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/apratxxm/branchglance/ci.yml?branch=master&label=CI"></a>
  <img alt="Platform: Windows and macOS" src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS-lightgrey">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB">
</p>

<h3 align="center">See every Codex and Claude Code agent you have running, in one small widget.</h3>

<p align="center">
  <a href="#install">Install</a> &nbsp; <a href="docs/GUIDE.md">Guide</a> &nbsp; <a href="#privacy">Privacy</a> &nbsp; <a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center">
  <img alt="The Branchglance widget: a tree of Codex and Claude Code chats with their subagents, between the 5-hour and weekly limit bars" src="docs/images/widget.png" width="860">
</p>

You start five chats, each one starts three subagents, and soon you are clicking through windows to find the one that is stuck. Branchglance sits at the top of your screen and answers three questions:

- **What is running?** Every chat and its subagents, as a tree, with what each is doing.
- **What needs me?** Chats waiting for an answer turn yellow. Click the count to jump to the next one.
- **How much limit is left?** 5-hour and weekly limits for both tools, with a countdown to each reset.

The rest of the time it is a thin strip:

<p align="center">
  <img alt="The collapsed widget: clock, chat counts and limit bars" src="docs/images/widget-strip.png" width="860">
</p>

Hover over it, or press <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>T</kbd>, to open the tree.

## Install

Branchglance is in alpha. You need [Codex](https://github.com/openai/codex) or [Claude Code](https://github.com/anthropics/claude-code), or both.

**Windows 10 or 11**

1. Download `BranchglanceSetup.exe` from the [latest release](https://github.com/apratxxm/branchglance/releases).
2. Run it as your normal user, not as administrator. Current releases are unsigned, so SmartScreen may warn you; you can [check the download](docs/INSTALL.md#verify-the-download) first.
3. Open **Branchglance** from the Start menu.

Codex chats appear on their own. To see Claude Code chats, turn on Claude tracking in **Settings**.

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

To update, roll back or uninstall, see the [install guide](docs/INSTALL.md).

## Where your tokens go

Insights shows tokens or estimated cost over a day, a week or a month. Use the arrows to move between usage over time, models, and kinds of work.

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/insights.png">
    <img alt="Insights sliding from a cost bar for each day, to a ring of models, to a ring of kinds of work" src="docs/images/insights.webp" width="860">
  </picture>
</p>

Cost is what the same usage would cost at API prices. If a model has no published price, Branchglance says so instead of guessing. The kinds-of-work view needs usage history, which is off until you turn it on.

## More it can do

| | |
|---|---|
| **Link agents across tools** | A Codex job started from a Claude chat sits under that chat. [Set up your own launchers](docs/INTEGRATION.md) |
| **Search** | Press <kbd>/</kbd>, then type a name or a filter such as `is:needs` or `is:running` |
| **Keep working after a reset** | Send a greeting when your limit resets, or `continue` to the chats you pick. Off by default |
| **Adapt to what you use** | With only one tool, or a plan without a 5-hour limit, the widget gets smaller |

## Privacy

Branchglance runs on your computer. It has no account, no analytics and no sync, and it never uploads your transcripts.

| | When |
|---|---|
| Reads local Codex data, and T3 Code's if you use it | Always |
| Saves what it last showed on your computer, which can include chat titles and short excerpts | Always |
| Reads Claude Code chats and usage, and adds hooks to Claude Code | If you turn on Claude tracking |
| Sends your Claude Code sign-in token to Anthropic, to read your usage | If you turn on live usage |
| Sends a message through Codex or Claude Code | If you turn on reset actions or Codex sending |
| Saves a history of usage totals on your computer | If you turn on usage history |

Everything it reads, sends and stores is listed in [Privacy](docs/PRIVACY.md).

## How it works

1. A local service reads Codex and Claude Code data on your computer.
2. It links each subagent to its chat, only when there is proof of the link.
3. The widget shows the result, always on top, over a connection that never leaves your computer.

It is written in Python, with a plain HTML, CSS and JavaScript interface. See [Architecture](docs/ARCHITECTURE.md).

## Documentation

| Start here | Going further |
|---|---|
| [Guide](docs/GUIDE.md): every control, and a day of use | [Configuration](docs/CONFIGURATION.md): all options and environment flags |
| [Install](docs/INSTALL.md): setup, updates, troubleshooting | [Integration](docs/INTEGRATION.md): link your own launchers |
| [Privacy](docs/PRIVACY.md): what is read, sent and stored | [All documentation](docs/README.md) |

These pages describe the `master` branch. For a release, read them at its tag.

## Contributing

Bug reports, fixes and new providers are welcome. To run it from source on Windows, with Python 3.12 or later:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-token-tracker.txt
.\.venv\Scripts\python.exe -m token_tracker.widget
```

Then read [Contributing](docs/CONTRIBUTING.md), the [design rules](docs/DESIGN.md) if you change anything on screen, and [how to add a provider](docs/CONTRIBUTING.md#adding-a-provider). Found a bug? See [Support](SUPPORT.md). For a security problem, use the [security policy](SECURITY.md). Everyone follows the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

[MIT](LICENSE). Third-party parts keep [their own licenses](THIRD_PARTY_NOTICES.md). The Branchglance name and logo are not licensed as trademarks.
