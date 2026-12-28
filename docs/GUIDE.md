# Branchglance walkthrough

> These docs describe `master`. For the latest release, use the docs at its release tag; features in [Unreleased](../CHANGELOG.md) require a source build.

A guide to every part of Branchglance and how it fits a day of running several agents in parallel. It is written for power users: people who keep several chats going at once, delegate to subagents, and hit usage limits.

Behaviour below matches version 0.7.0. Where Branchglance only reports what it has observed, the guide says so.

## The idea

When work is spread across many chats and subagents, checking progress means opening each one. Branchglance keeps a small widget at the top of your screen and answers three questions at a glance:

1. **What is running?** Every chat and its agents, as a tree.
2. **What needs me?** Chats waiting for an answer are marked and counted, with a shortcut to the exact chat.
3. **How much room do I have?** Five-hour and weekly limits and their reset times, side by side for each provider.

It reads local data by default; the optional Claude live usage feature asks Anthropic for your usage (see [Privacy](PRIVACY.md)). It never answers for you, and never starts or stops work on its own. The exceptions are a [limit reset](#limits) you confirm, and reset actions, which you have to switch on yourself (see [Reset actions](#reset-actions)).

## A day with Branchglance

**Morning.** Open Branchglance from the Start menu, or let it start at sign-in. The collapsed widget shows the clock, live chat counts and both limit bands. If it was open before, the last snapshot appears immediately with a stale marker while fresh data loads. Stale data never shows live statuses or current limits.

**Starting work.** Kick off a few Codex chats and let them spawn workers. Each root chat appears with its subagents nested under it. Codex jobs launched from a Claude Code chat nest under that Claude chat.

**Heads-down.** Leave the widget collapsed. When something new starts or a chat asks a question, the widget can expand to show it, so you notice without switching windows.

**A chat needs you.** Its row turns yellow and shows Waiting, and the yellow `!` count in the toolbar goes up. Click the count to jump to it. On a Codex chat, click **Waiting** to open it in Codex and answer there.

**Limit check.** Glance at the 5-hour and weekly bands before starting something big. When you are close to a limit, open Insights to compare token use, models and cache reuse over time.

**End of the day.** If you are near the five-hour limit, you can arm a reset action: a greeting, or a one-time `continue` queued for selected chats after the next verified reset.

## The widget

### Collapsed

On Windows, the collapsed widget is 405 px wide at 100% scaling, the same width as when open. It has no panel behind it on Windows, so the desktop shows between its three strips:

- the local time (12- or 24-hour, set in Settings)
- live chat counts
- the **5-hour** limit band, and the **weekly** band beneath it

On macOS, the widget collapses into the notch instead. See the [macOS guide](../macos/README.md).

<p align="center"><img alt="The collapsed widget: clock, chat counts, and 5-hour and weekly limit bands for each provider" src="images/widget-collapsed.png" width="600"></p>

Hover over the widget to show its controls; when chats are active, hovering can also reveal the tree. Press the inspection shortcut (**Ctrl+Shift+T** by default) to open the tree directly. Move the pointer away and it collapses again, unless **Keep open** is on. The chats open as separate cards. The gaps between them are still part of the widget: a click there does not reach the window behind.

### Expanded

The toolbar starts with **Insights** and **Settings**, then **Keep open** and **Recenter**. Recenter is disabled while **Hold position** is on, in [Settings](#settings).

The widget also shows the local clock, chat counts and search. Window controls minimize, fit, maximize or hide the widget to the tray. Press `/` or `Ctrl+K` to search.

### Providers and colours

Codex and Claude share one list of cards. Codex uses a blue-violet accent and Claude uses orange. A soft light circles the cards that are working; it rests 10 seconds after the pointer leaves the widget, and is off under reduced motion. Both providers' limits share the 5-hour and weekly bands, each with its own reset time in its own colour. A provider with no data is left out.

### Tray and shortcut

The tray icon menu has **Show / hide**, **Inspection shortcut** (Ctrl+Shift+T, Ctrl+Alt+T or off), **Refresh** and **Quit**. Closing the widget hides it to the tray; it keeps monitoring.

## The chat tree

Each root chat is a card, ordered by recent activity, with its subagents on darker sheets under it, each nested under the agent that started it. Agents are folded away until the pointer rests on their chat, and one chat is open at a time. Keyboard focus opens them at once, on touch you tap, and a search shows them all. Long lists scroll, and a stopped chat stays visible for 15 minutes. Long titles are cut short.

**What a row shows**

- the title, tidied: brief-style prefixes like `# ` and `[Project]`, and a leading word that just repeats the model name, are dropped, so `# [Orchestrator] Terra · row layout` reads as `row layout`. Other titles are left as written
- its status, in colour: green is running, yellow is waiting for you
- the model, the time spent in the current state and what the chat is doing in a word or two, when available
- the git branch, or the drive and folder when there is no branch. Codex records the branch when a session starts, so it can be out of date there
- context and cache figures from the last observed request

**Cost warnings.** On a Claude row, a short warning takes the cache figure's place when a chat is about to cost more:

- **5x at 100K**, then **5x price**: Haiku 5.5 costs five times more per token once a prompt passes 100K tokens. The first shows from 80K
- **Past 200K**: a main chat this large is re-read with every message, so compact it or start a new one
- **Cold in 8m**: a finished chat of 100K tokens or more comes back into the list for the last ten minutes before its one-hour cache expires. After that, the next message re-reads the whole chat at full price. This needs Claude tracking, and never opens the widget by itself

**Status is only what was observed.** Branchglance shows a status only when it has seen evidence for it. Missing or old evidence is shown as unknown, never as "stopped".

**Lineage is strict.** A subagent is nested under a chat only when its parent link is exact. A Codex job started from a Claude Code session (`codex exec resume <thread>`) nests under that Claude chat only on exact ancestry or a receipt bound to that session and process. Links that conflict, are stale or can't be verified are left out, so you never see a wrong tree. If your own scripts start Codex jobs, see [INTEGRATION.md](INTEGRATION.md) for what they need to do so the jobs nest correctly.

**Acting on a row.** The widget is for watching, not driving: rows have no general menu. A waiting Codex chat can be opened in Codex from its status, and a Claude question may offer a command to resume that session.

## Needs you

A chat waiting on you shows a yellow Waiting status in the tree, and the yellow `!` count in the toolbar shows how many there are. Click the count to jump to the next one.

Clicking **Waiting** on a Codex chat opens it in Codex, where you answer.

A Claude question shows what was observed about it and may offer a resume command.

A subagent's question belongs to the chat that started it, which can often answer it. The subagent's own row turns yellow and opens the question; the parent shows **Agents running** and stays out of the count, and the widget does not open for it. The parent turns yellow when it asks you something itself. A subagent whose parent is not in the list counts as a chat of its own.

Branchglance never submits a structured answer itself. This keeps you in control when a question needs real judgment.

## Search

Press `/` or `Ctrl+K`, or click the search icon. Plain text matches titles, agent names, models and workspaces, plus the assignment, objective and latest request or update text when available. Filters:

| Filter | Shows |
|---|---|
| `is:needs` | chats and subagents waiting for input |
| `is:running` | chats running now |
| `is:failed` | failed runs |
| `is:hidden` | chats hidden in earlier versions |

Clear the query, or press Escape, to go back to the tree.

## Limits

Each provider has a **5-hour** band and a **weekly** band. Both show percent used, from 0 to 100%. Turning amber above 50% and red above 80%, they give you time to plan before you hit a limit.

- An arrow shows your pace: the share of the limit used against the share of the window gone. It reads **Too fast**, **On pace** or **Slow, room to spare**, and is hidden for the first 5% of a window.
- The white tick on each bar is where your use would be by now at an even pace. A bar past the tick is ahead of pace; a bar short of it has room to spare.
- The countdown shows when the provider said the limit resets. Zero on the countdown does not mean the limit has reset. Branchglance waits for a real sample that shows the reset.
- A Claude figure can go down before its reset time, for example after you use a limit reset. The newest reading tied to your account wins.
- Codex limits come from the local Codex app server. Claude limits come from Anthropic when [live usage](CONFIGURATION.md#claude-live-usage) is on, and otherwise from the usage cache Claude Code keeps locally, or the status line helper. Claude readings are tied to the signed-in account.
- Codex **banked resets** (unused limit resets Codex reports as available) appear as a count beside the weekly bar, and drop off when they expire.
- On Windows, when you can use a reset, that clock icon and count are a button, for Claude and Codex. It opens a panel listing each kind of reset, what it refills, how many are left and when it expires. **Use reset** is the confirmation; nothing is sent before it, and it ignores clicks for half a second after it appears.
- If a reply is lost, the panel says so and offers to repeat the same request or stop retrying. Closing the panel doesn't cancel a reset being used. Escape or **Cancel** closes it.
- When the weekly limit is used up, the 5-hour band reads **blocked** and counts down to the weekly reset.
- A red dot beside a 5-hour value means that provider's last greeting or quota check failed. Click it for details.

## Insights

Open **Insights** from the toolbar. The top line is the total for the range and metric you pick, the split between providers, and the split between **Output** (what the models wrote), **New input** (text sent the first time) and **Cached input** (old text sent again). A part past half the bar is drawn short, with a break mark. Point at a part for more: how much of the output was thinking, or what was sent again after breaks over 1 hour. For 30 days it also says how the total compares with the 30 days before, with the reason when one explains most of it.

Below it are three panels:

- **Each day** (or **Each hour** for This 5h and 24h) has one bar per day, split by provider, with a grid for the time of day. It marks days you hit a limit. From three such days up, a red note counts them: hover to see which limit, click to compare those days with your other days. With fewer, it says about how full your plan weeks get.
- **Chats** lists your chats, biggest first. The pale end of a bar is what long prompts added, for models that charge more for them.
- **Work** draws each model into the kinds of work it did, with how many agents did them. Where jobs were tagged, columns count how they ended, **Done**, **Partial** or **Blocked**, and one shows the cost (or tokens) per finished job. A review that asked for changes counts as done. The line above them says how many reviews asked for changes and how many problems were serious, and the jobs with no result when there are many. Work with no `kind:` line shows as **Your chats** when it came from your own chats, and as **No label** when nothing says what it was. In the same panel, **Agents** shows which agents did the work, how many runs each had and what a run cost on average, and **Runs** lists the biggest runs. Without tagged jobs only those two are there.

Click a day, time of day, provider, chat, model, agent or kind of work to filter the page. **Replay** plays the range hour by hour. With filters on, it plays only the time and work you picked, and keeps your filters when it ends.

Chats, work and results need [usage history](CONFIGURATION.md#usage-ledger-and-by-work). Without it you still see the days and model totals.

How to use it:

- Choose **This 5h**, **This week**, **24h**, **7d** or **30d**, and **Tokens** or **Cost**.
- **This 5h** and **This week** follow your limits. Each provider is counted from the start of its own current 5 hours or week, so two providers can begin at different times. The line under the total says when each one is counted from.
- That line also says how much is used and whether it lasts at the pace you are going: **lasts until it resets**, **may run out early**, or in red **at this pace you run out at** a time. Early in a window, or when the last reading is old, it gives only the reset time.
- Usage history is kept in whole hours, so these two ranges can include up to 59 minutes from before the window began.
- The dollars are all the usage recorded on this computer, whichever account it was on. The percentage is for the account you are signed in to. A provider you have hidden isn't counted.
- A provider with no current reading, or without that limit on its plan, isn't counted, and its line says so. **This 5h** is hidden when none of your providers has a 5-hour limit.
- In these two ranges, **Runs** lists whole runs by when they began. A run that began before the hour the window starts in isn't listed.
- Click a provider, day, chat, model or kind of work to filter the rest. Picks of the same type add up ("or"); different types narrow ("only"). **Clear**, or Escape, removes them.
- Point at anything for its numbers. **Replay** builds the period up again.
- **Settings > Insights** turns these extra figures off one by one: the change from the 30 days before, how full plan weeks get, limit days against other days, the extra cost of long prompts and the cost of unfinished jobs. The totals stay the same.
- The model list scrolls when it has more models than fit.
- Cost is an estimate at API prices, not a bill. A `+` marks a cost that could only partly be priced, so it is at least that much. Prices for other vendors' models used through Claude Code come from each vendor's own page, last checked on 2026-12-22; off-peak rates can differ. Gemini 3.6 Flash and 3.8 Flash use the launch discount that ends on 2026-12-31, so their cost is marked the same way.
- **Per finished job** adds up the jobs of one kind that finished or failed and divides by the ones that finished, so failed tries count towards the price. It shows from five finished jobs. A review that asks for changes has finished; `partial` and `blocked` have not. Jobs with no result, including ones still running, are left out. When they are more than a fifth of a kind its figure is dimmed and the panel counts them, even for a kind where nothing has finished yet. Lead jobs never report a result, so they aren't counted as missing one. A job counts whole, under its main model and the time it started, and doesn't include what its lead chat spent on it.
- **Extra over 100K** (272K for GPT models) under a model is what its long prompts cost on top of the normal price. It is already in the total.
- **Thinking** is known for Codex, and for Claude where its log records it.
- **After breaks over 1 hour** is old text a Claude chat or agent had to send again at full price because nothing was sent for more than an hour. It is part of **New input**. Shorter waits aren't counted, even though an agent's cache can run out after 5 minutes. Codex isn't covered. A `+` means less than 80% of the Claude requests in the range could be checked, or some couldn't be priced.
- After an update, Branchglance fills in thinking and breaks for older Claude use from logs changed in the last 31 days. It works slowly in the background, only while usage history has nothing newer to read, so these two figures can grow for a few hours of running time.
- **Plan value** is the last 30 days' cost at API prices over what you pay. It says "at least" when history or prices are missing. Set the price in Settings.

Use it to see what is eating your allowance: a long chat re-reading itself, a model you didn't mean to use, or a heavy day.

## Settings

The **Settings** tab sits next to Insights:

1. **Widget:** the monitor (when you have more than one), 12- or 24-hour time, **Hold position** (stops the widget being dragged or recentred), and the shortcut that opens the tree.
2. **Providers:** show or hide each provider's limits (**Auto** leaves out limits your plan doesn't have), and what you pay for it each month.
3. **More:** **Resets and tracking** opens a page inside Settings, with the [reset actions](#reset-actions), [Claude options](#claude-code) and saved usage history. **Report a bug** builds a privacy-filtered report to copy; see [Attaching a debug report](CONTRIBUTING.md#attaching-a-debug-report).

Keep open and Recenter are on the widget's own toolbar.

Close the panel with **×** or **Escape** to return to the widget. Focus returns to the button that opened it.

## Reset actions

Off by default. Set them in **Settings › Resets and tracking**. Each applies to a verified reset. The greeting recurs while enabled (Claude may send a first greeting to establish a window); `continue` is one-shot:

- **Greeting:** sends a short greeting through the provider's own CLI once a real reset is observed. This sends a request to that provider. A greeting does not reset your allowance and does not prove work finished.
- **Continue selected chats once:** with the needed Codex permissions, queues the exact message `continue` for eligible chats you pick, after the next verified reset. Chats that are active or can't be verified are skipped. Queued doesn't mean started.

Before acting, Branchglance checks again that the reset is real and records each delivery to avoid repeats. A greeting that fails can be retried.

## Claude Code

Claude collection is off until you turn it on in **Settings › Resets and tracking › Track Claude chats**.

- Turning it on backs up your existing Claude Code settings file, then adds Branchglance-owned hooks. Your other hooks stay as they are.
- The hooks record event metadata only: identifiers, model and tool categories, state, and the workspace drive and final folder name. They never record prompts, tool inputs or outputs, full paths or chat titles. Titles are read from local transcripts for display only.
- Branchglance uses `CLAUDE_CONFIG_DIR` if set, otherwise `~/.claude`. The settings file it edits is recorded, so turning tracking off or uninstalling edits that same file.
- Claude rows and subagents appear only when Claude Code reports hook events for them. Coverage across real sessions has not been fully established yet.
- Turning it off revokes consent and removes Branchglance's hooks. If removal isn't safe or fails, the hooks left behind are reported.

## Install, update and remove

Installing, updating, rolling back and uninstalling are covered in the [install guide](INSTALL.md). Setup installs per user, and the uninstaller removes only Branchglance's own hooks, shortcuts and program files, and keeps and reports anything it can't safely remove. Your settings and history stay unless you delete them.

## Power-user tips

- **Keep the widget collapsed.** The limit bands and counts are enough most of the time, and the widget expands when something needs you.
- **Bind the shortcut.** Ctrl+Shift+T opens the full tree without touching the mouse. If it clashes with another app, switch to Ctrl+Alt+T from the tray menu.
- **Search with filters.** `is:needs` gives you a queue of chats to answer. `is:failed` after a long run shows what to retry.
- **Plan around the weekly band,** not just the 5-hour one. Check Insights → This week before a big parallel run.
- **Arm `continue` before a limit hits.** After the next verified reset, Branchglance queues `continue` for the chats you picked, so they can pick up again without you.
- **Turn on Hold position** on a multi-monitor setup, and turn it off to use Recenter after docking or undocking a laptop.

## Limits of what it knows

- Statuses are observed, not inferred. Silence is not shown as idle.
- Reset times come from the provider; a countdown alone proves nothing.
- Cost is estimated from known prices only.
- Claude subagent coverage depends on hook events.
- Windows has an installer; macOS runs from source. See the [macOS guide](../macos/README.md).
- Environment overrides are listed in [Configuration](CONFIGURATION.md).

For how it works inside, see [ARCHITECTURE.md](ARCHITECTURE.md).
