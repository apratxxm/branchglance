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
    <source media="(max-width: 600px) and (prefers-reduced-motion: reduce)" srcset="docs/images/widget-phone.png">
    <source media="(max-width: 600px)" srcset="docs/images/widget-phone.svg">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/widget.png">
    <img alt="The widget opens into cards for the running chats. One chat's agents open under it, one turns yellow because it needs an answer, and the widget closes again" src="docs/images/widget.svg" width="860">
  </picture>
</p>

## Every chat and agent, live

Each row shows what a chat is doing, how long it has been running and how full its context is. Rest the pointer on a chat to see its agents, and theirs.

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/chats-phone.webp">
  <img alt="A Claude chat with its agents nested under it. Each row shows the model, minutes running, what it is doing and context used. A Haiku agent at 88K is marked 5x at 100K" src="docs/images/chats.webp" width="860">
</picture>
</p>

Haiku 5.5 costs five times as much per token past 100K. Its row warns you from 80K.

## Yellow means it needs you

The chat turns yellow and the widget opens for a moment. Click a Claude chat to read its question and choices, then copy the command that takes you back to it. Click a Codex chat to open it in Codex.

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/question-phone.webp">
  <img alt="A yellow chat marked Needs you, with its question open under it: How long should a session last? Thirty minutes or one hour. Below is a Copy resume command button" src="docs/images/question.webp" width="860">
</picture>
</p>

Branchglance never answers for you.

## Know if your limits will last

Your 5-hour and weekly limits for Codex and Claude, with the time each one resets. The arrow says whether you're going too fast, on pace or slow. On Windows you can also use a banked reset here, once you confirm it.

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/limits-phone.webp">
  <img alt="Codex and Claude limits with pace arrows, and an open panel offering a banked 5-hour reset and a banked weekly reset, each with a Use reset button" src="docs/images/limits.webp" width="860">
</picture>
</p>

## Where your tokens and money go

Insights splits a day, a week or a month by provider, chat, model and kind of work, in tokens or estimated cost at API prices. Click a day, chat, model or kind of work to filter by it.

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/insights-phone.webp">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/insights.png">
  <img alt="Insights: a month's cost at API prices split between Codex and Claude, a bar for each day, the chats that cost the most, and which model did which work. Picking a day filters the rest" src="docs/images/insights.svg" width="860">
</picture>
</p>

Chats and kinds of work need [usage history](docs/CONFIGURATION.md#usage-ledger-and-by-work), which is off until you turn it on.

## What was wasted, and what a finished job costs

**In the next release.** It isn't in 0.6.0, so for now you'd have to [run it from source](docs/CONTRIBUTING.md).

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/waste-phone.webp">
  <img alt="Insights: 42% of output was thinking and $30 was sent again after breaks over an hour. A finished build cost $2.10, a review $1.00 and research $0.71. The longest chats reached 234K to 255K tokens" src="docs/images/waste.webp" width="860">
</picture>
</p>

- **Sent again after breaks:** what it cost to resend a Claude chat's old text after more than an hour away.
- **Thinking:** how much of the output went on thinking.
- **Longest chats:** how big each Claude chat grew. The lighter part is past 100K.
- **Per job:** what one finished job cost, with failed tries counted in. It needs [two short lines](docs/CONFIGURATION.md#usage-ledger-and-by-work): one in your agent's brief and one in its answer.

## Lighter than it was

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/lighter-phone.webp">
  <img alt="Before and after. Window memory in a 40-minute test: 482 MB before 0.3.1, 240 MB in 0.3.1. Data sent every 2 seconds for 109 chats: 218 KB before 0.3.1, about 2 KB in 0.3.1. Processor use when closed and left alone, in a browser test: about 17% of one core in 0.5.0, under 1% in 0.6.0" src="docs/images/lighter.webp" width="860">
</picture>
</p>

These are test results, so your computer can differ. At 100% scaling the open widget also went from 560 px wide in 0.5.0 to 405 px in 0.6.0.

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
