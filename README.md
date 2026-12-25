<p align="center">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="docs/images/logo-light.svg">
    <img alt="Branchglance" src="docs/images/logo-dark.svg" width="300">
  </picture>
</p>

<p align="center">See every Codex and Claude Code agent you have running, in one small desktop widget.</p>

<p align="center"><b><a href="https://github.com/apratxxm/branchglance/releases">Download for Windows</a></b></p>

<p align="center">
  <a href="https://github.com/apratxxm/branchglance/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/apratxxm/branchglance?include_prereleases&label=release"></a>
  <a href="https://github.com/apratxxm/branchglance/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/apratxxm/branchglance/ci.yml?branch=master&label=CI"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
</p>

<p align="center">
  <picture>
    <source media="(max-width: 600px) and (prefers-reduced-motion: reduce)" srcset="docs/images/widget-phone.webp">
    <source media="(max-width: 600px)" srcset="docs/images/widget-phone.svg">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/widget.webp">
    <img alt="A desktop with the closed widget at the top of the screen. The view moves in, the widget opens into cards for the running chats, and one chat's agents open under it" src="docs/images/widget.svg" width="860">
  </picture>
</p>

<p align="center">Closed, it covers less than 2% of a 1080p screen. Point at a chat to see its agents.</p>

## What got lighter

<p>
<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: light)" srcset="docs/images/lighter-phone-light.webp">
  <source media="(max-width: 600px)" srcset="docs/images/lighter-phone-dark.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/lighter-light.webp">
  <img alt="240 MB of memory held by its window, was 482 MB. 2 KB sent to stay live, was 218 KB. Under 1% of one core when closed and idle, was 17%" src="docs/images/lighter-dark.webp" width="860">
</picture>
</p>

<!-- New CPU and memory numbers go into LIGHTER in scripts/screenshots/readme_features.py once they are measured against a release and reviewed. -->

Memory and data: 0.3.1 against the version before it, over 40 minutes and with 109 chats. Processor: 0.6.0 against 0.5.0, in a browser test. Your computer can differ.

## Yellow means it needs you

Read a Claude chat's question right there and copy the command that takes you back to it. On a Codex chat, click **Waiting** to open it in Codex. Branchglance never answers for you.

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/question-phone.webp">
  <img alt="A yellow chat marked Needs you, with its question open under it: How long should a session last? Thirty minutes or one hour. Below is a Copy resume command button" src="docs/images/question.webp" width="860">
</picture>
</p>

## Know if your limits will last

The arrow warns you when you're going too fast. On Windows, use a banked reset here.

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/limits-phone.webp">
  <img alt="Codex and Claude limits with pace arrows, and an open panel offering a banked 5-hour reset and a banked weekly reset, each with a Use reset button" src="docs/images/limits.webp" width="860">
</picture>
</p>

## Where your tokens and money go

Every day, chat, model and kind of work, at API prices. Click one to filter by it.

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/insights-phone.webp">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/insights.png">
  <img alt="Insights: a month's cost at API prices split between Codex and Claude, a bar for each day, the chats that cost the most, and which model did which work. Picking a day filters the rest" src="docs/images/insights.svg" width="860">
</picture>
</p>

Chats and kinds of work need [usage history](docs/CONFIGURATION.md#usage-ledger-and-by-work), which is off until you turn it on.

## In the next release: what was wasted

<p>
<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: light)" srcset="docs/images/month-phone-light.webp">
  <source media="(max-width: 600px)" srcset="docs/images/month-phone-dark.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/month-light.webp">
  <img alt="15% of the cost was old text, sent again after breaks over an hour. Two thirds of the cost came once a chat was past 100K tokens. 37% of Claude's output was thinking" src="docs/images/month-dark.webp" width="860">
</picture>
</p>

One person's 30 days, at API prices. Yours will differ. It also shows what a finished job costs (sample data):

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/waste-phone.webp">
  <img alt="Insights on sample data: the share of output that was thinking, the cost of text sent again after breaks over an hour, what a finished build, review and research job cost, and the longest chats" src="docs/images/waste.webp" width="860">
</picture>
</p>

Not in 0.6.0 yet. To try it now, [run it from source](docs/CONTRIBUTING.md). Job costs need [two short lines](docs/CONFIGURATION.md#usage-ledger-and-by-work) in your agent's brief and answer.

## Install

**Windows 10 or 11:** [download it](https://github.com/apratxxm/branchglance/releases) and run `BranchglanceSetup.exe`. It isn't signed yet, so Windows may [warn you](docs/INSTALL.md#verify-the-download).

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

## Private by default

Branchglance runs on your computer. No account, no analytics, and your transcripts are never uploaded. It reads Codex from the start. Reading Claude Code, using your Claude sign-in and sending messages stay off until you turn them on. [Exactly what it reads, sends and stores](docs/PRIVACY.md).

## More

[Guide](docs/GUIDE.md) &nbsp; [Settings](docs/CONFIGURATION.md) &nbsp; [How it works](docs/ARCHITECTURE.md) &nbsp; [Changelog](CHANGELOG.md) &nbsp; [All docs](docs/README.md)

Found a bug or want to help? See [Support](SUPPORT.md), [Contributing](docs/CONTRIBUTING.md) and the [security policy](SECURITY.md).

[MIT license](LICENSE). Third-party parts keep [their own](THIRD_PARTY_NOTICES.md). The name and logo aren't licensed as trademarks.
