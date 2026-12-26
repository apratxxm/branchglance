<p align="center">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="docs/images/logo-light.svg">
    <img alt="Branchglance" src="docs/images/logo-dark.svg" width="300">
  </picture>
</p>

<p align="center">Know what your agents are up to.</p>

<!-- The launch film replaces this picture once it is approved. -->
<p align="center">
  <picture>
    <source media="(max-width: 600px) and (prefers-reduced-motion: reduce)" srcset="docs/images/widget-phone.webp">
    <source media="(max-width: 600px)" srcset="docs/images/widget-phone.svg">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/widget.webp">
    <img alt="The closed widget opens into cards for the running chats, and one chat's agents open under it" src="docs/images/widget.svg" width="860">
  </picture>
</p>

<!-- This link works only once a normal release (not a pre-release) is published. Don't merge the page before that. -->
<p align="center"><b><a href="https://github.com/apratxxm/branchglance/releases/latest/download/BranchglanceSetup.exe">Download for Windows</a></b></p>

<p align="center">It isn't signed yet, so <a href="docs/INSTALL.md#if-windows-warns-you">Windows may warn you</a>.</p>

<p align="center">Works with Codex and Claude Code.</p>

## Yellow means it needs you

See which chat is waiting for an answer, then jump back to it.

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/question-phone.webp">
  <img alt="A yellow chat marked Needs you, with its question open under it: How long should a session last? Thirty minutes or one hour. Below is a Copy resume command button" src="docs/images/question.webp" width="860">
</picture>
</p>

## Know if your limits will last

The arrow warns you when you're going too fast. On Windows, you can use a banked reset right here.

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/limits-phone.webp">
  <img alt="Two limits with pace arrows, and an open panel offering a banked 5-hour reset and a banked weekly reset, each with a Use reset button" src="docs/images/limits.webp" width="860">
</picture>
</p>

## In the next release: what a job cost

See which model did which work, and what each finished job cost. Sample data at API prices.

<p>
<picture>
  <source media="(max-width: 600px)" srcset="docs/images/jobs-phone.webp">
  <img alt="Insights on sample data: what each model cost, which kinds of work it did, and for builds, reviews and research the cost per finished job and how many were done, need fixing or are blocked" src="docs/images/jobs.webp" width="860">
</picture>
</p>

Not in 0.6.0 yet. It needs usage history on, and [two short lines](docs/CONFIGURATION.md#usage-ledger-and-by-work) in your agent's brief and answer.

## Set up in three steps

1. Run `BranchglanceSetup.exe`, then open **Branchglance** from the Start menu.
2. Using Codex? Sign in to it, and its chats show up on their own.
3. Using Claude Code? Open **Settings** in the widget and turn on **Track Claude chats**.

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

It runs on your computer: no account, no analytics, and your transcripts are never uploaded.<br>
[See exactly what it reads, sends and stores](docs/PRIVACY.md).

## More

[Guide](docs/GUIDE.md) &nbsp; [Settings](docs/CONFIGURATION.md) &nbsp; [How it works](docs/ARCHITECTURE.md) &nbsp; [Changelog](CHANGELOG.md) &nbsp; [All docs](docs/README.md)

[Support](SUPPORT.md) &nbsp; [Contributing](docs/CONTRIBUTING.md) &nbsp; [Security](SECURITY.md) &nbsp; [Code signing](docs/CODE_SIGNING_POLICY.md)

[MIT license](LICENSE). Third-party parts keep [their own](THIRD_PARTY_NOTICES.md). The name and logo aren't licensed as trademarks.
