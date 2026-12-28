<p align="center">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="docs/images/logo-light.svg">
    <img alt="Branchglance" src="docs/images/logo-dark.svg" width="300">
  </picture>
</p>

<p align="center"><picture><source media="(max-width: 600px) and (prefers-color-scheme: light)" srcset="docs/images/headline-phone-light.svg"><source media="(max-width: 600px)" srcset="docs/images/headline-phone-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/images/headline-light.svg"><img alt="Know what your agents are up to. Around the word agents: the Claude, OpenAI, Gemini and Grok logos" src="docs/images/headline-dark.svg" width="838"></picture></p>

<!-- The launch film replaces this picture once it is approved. -->
<p align="center">
  <picture>
    <source media="(max-width: 600px) and (prefers-reduced-motion: reduce)" srcset="docs/images/widget-phone.webp">
    <source media="(max-width: 600px)" srcset="docs/images/widget-phone.svg">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/widget.webp">
    <img alt="The closed widget opens into cards for the running chats, and one chat's agents open under it. Will your limits last? Each bar's white mark is an even pace" src="docs/images/widget.svg" width="860">
  </picture>
</p>

<p align="center"><a href="https://github.com/apratxxm/branchglance/releases/latest/download/BranchglanceSetup.exe"><img alt="Download for Windows" src="docs/images/download.webp" width="330"></a></p>

<p align="center"><b>Mac coming soon</b><br>The Windows app isn't signed yet, so <a href="docs/INSTALL.md#if-windows-warns-you">Windows may warn you</a>. Yellow&nbsp;means&nbsp;a&nbsp;chat&nbsp;needs&nbsp;you.<br>It reads Claude Code and Codex. Gemini&nbsp;and&nbsp;Grok&nbsp;aren't&nbsp;tracked&nbsp;yet.</p>

<br>

<p align="center"><picture><source media="(max-width: 600px) and (prefers-color-scheme: light)" srcset="docs/images/asktitle-phone-light.webp"><source media="(max-width: 600px)" srcset="docs/images/asktitle-phone-dark.webp"><source media="(prefers-color-scheme: light)" srcset="docs/images/asktitle-light.webp"><img alt="What eats your limits? Limit days average $70, other days $35" src="docs/images/asktitle-dark.webp" width="838"></picture><br><picture><source media="(max-width: 600px)" srcset="docs/images/limit-phone.webp"><source media="(prefers-reduced-motion: reduce)" srcset="docs/images/limit.webp"><img alt="Each day and the chats, before and after clicking the days that hit a limit" src="docs/images/limit-play.webp" width="838"></picture></p>

<br>

<p align="center"><picture><source media="(max-width: 600px) and (prefers-color-scheme: light)" srcset="docs/images/river-phone-light.webp"><source media="(max-width: 600px)" srcset="docs/images/river-phone-dark.webp"><source media="(prefers-color-scheme: light)" srcset="docs/images/river-light.webp"><img alt="Where did $1,250 go? Cost flowing from each agent to its models, then to building, reviewing, leading, research, checks and other work" src="docs/images/river-dark.webp" width="838"></picture></p>

<br>

<p align="center"><picture><source media="(max-width: 600px) and (prefers-color-scheme: light)" srcset="docs/images/work-phone-light.webp"><source media="(max-width: 600px)" srcset="docs/images/work-phone-dark.webp"><source media="(prefers-color-scheme: light)" srcset="docs/images/work-light.webp"><img alt="Which model works where? Opus 5.6 picked in the Work panel" src="docs/images/work-dark.webp" width="416"></picture> <picture><source media="(max-width: 600px) and (prefers-color-scheme: light)" srcset="docs/images/new-phone-light.webp"><source media="(max-width: 600px)" srcset="docs/images/new-phone-dark.webp"><source media="(prefers-color-scheme: light)" srcset="docs/images/new-light.webp"><img alt="What is new in 0.7.0: the open chat list uses 11% of one core, 31% in 0.6.0; Insights for This 5h and This week; the time you run out at this pace; what was different on limit days" src="docs/images/new-dark.webp" width="416"></picture></p>

<p align="center"><a href="CHANGELOG.md">Everything that changed</a>. Sample data, at API prices. The flow chart is a drawing,&nbsp;not&nbsp;a&nbsp;screenshot.</p>

## Set up

1. Run `BranchglanceSetup.exe`, then open **Branchglance** from the Start menu.
2. Using Codex? Sign in to it, and its chats show up on their own.
3. Using Claude Code? In **Settings**, turn on **Track Claude chats**. For Insights, turn on **Track usage by work** too.

<details>
<summary><b>Mac app coming soon</b>. Until then, build it yourself on macOS 14 or later (not yet tested on a real&nbsp;Mac)</summary>

You need Python 3.12 and the Xcode command line tools.

```sh
git clone https://github.com/apratxxm/branchglance.git
cd branchglance
./macos/build.sh install
```

More in the [macOS guide](macos/README.md).
</details>

## Add your agent

Use something else? Fork Branchglance and [add it as a provider](docs/CONTRIBUTING.md#adding-a-provider). The guide shows how.

## Private by default

It runs on your computer. No account, no analytics, no transcripts uploaded. [What it reads, sends and stores](docs/PRIVACY.md).

[Guide](docs/GUIDE.md) &nbsp; [Changelog](CHANGELOG.md) &nbsp; [All docs](docs/README.md) &nbsp; [Support](SUPPORT.md) &nbsp; [Contributing](docs/CONTRIBUTING.md) &nbsp; [Security](SECURITY.md)

[MIT license](LICENSE). Third-party parts keep [their own](THIRD_PARTY_NOTICES.md). The name and logo aren't licensed as trademarks.
