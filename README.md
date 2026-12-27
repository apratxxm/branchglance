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

<p align="center">Yellow means a chat needs you, and the arrows show if your limits will last.</p>

<br>

<h3 align="center">And see where it all went.</h3>

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/images/insights-phone.webp">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/insights.webp">
    <img alt="The whole Insights window on sample data: 30 days of cost by day, chat, model and kind of work" src="docs/images/insights.svg" width="838">
  </picture>
</p>

<p align="center">Sample data, at API prices.<br>
Cost per job comes in the next release.</p>

<br>

## Set up

1. Run `BranchglanceSetup.exe`, then open **Branchglance** from the Start menu.
2. Using Codex? Sign in to it, and its chats show up on their own.
3. Using Claude Code? In **Settings**, turn on **Track Claude chats**.
4. Want chats and work in Insights? In **Settings**, turn on **Track usage by work**.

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

It runs on your computer. No account, no analytics, no transcripts uploaded. [What it reads, sends and stores](docs/PRIVACY.md).

[Guide](docs/GUIDE.md) &nbsp; [Changelog](CHANGELOG.md) &nbsp; [All docs](docs/README.md) &nbsp; [Support](SUPPORT.md) &nbsp; [Contributing](docs/CONTRIBUTING.md) &nbsp; [Security](SECURITY.md)

[MIT license](LICENSE). Third-party parts keep [their own](THIRD_PARTY_NOTICES.md). The name and logo aren't licensed as trademarks.
