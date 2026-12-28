# Changelog

All notable changes to Branchglance are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html). Before 1.0, a minor version adds features or changes behaviour and a patch version only fixes bugs.

## [Unreleased]

## [0.7.0] - 2026-12-28

### Added

- Insights shows the cost per finished job for each kind of work. Failed tries count towards the price, and jobs with no result are left out.
- Insights has **This 5h** and **This week**, which count each provider from the start of its own current limit window. A line for each says how much is used and whether it lasts until the reset.
- Insights and the widget say when you will run out if you keep going at the same pace.
- Insights shows how much of your output was thinking, and what Claude sent again after breaks over 1 hour. Older use is filled in slowly from logs of the last 31 days.
- A tick on each limit bar marks how much you would have used by now at an even pace.
- With Claude tracking off and no chats, the widget offers **Track Claude**, which opens Settings at that switch.
- Insights has **Agents** and **Runs** next to **Work**: what each agent used, and each single run.
- Insights compares 30 days with the 30 days before (after about 59 days of history), marks days a limit was reached, and shows what long-prompt prices added. Switches in Settings turn these on or off.
- With usage history on, Branchglance now saves your limit readings on this computer, so a later version can show what used up a limit. Nothing shows them yet. Deleting a provider's history deletes them too; if you go back to 0.6.0, its delete leaves them. See [Privacy](docs/PRIVACY.md#what-it-stores).

### Changed

- Chats sit closer together, so less of the app behind shows between them. A chat with folded agents no longer runs into the chat below it.
- Claude tracking no longer needs Git Bash on Windows with Claude Code 2.1.139 or later. Before rolling back or installing an older Branchglance, turn Claude tracking off: older versions don't recognise the new hooks.
- On Windows, Branchglance records Claude Code events without starting Python each time.
- **Resets, Claude and history** in Settings is now called **Resets and tracking**.
- Branchglance's memory no longer climbs the longer it runs: the page used to keep a copy of every update it downloaded.
- Codex is the same violet in the widget, Insights and the Resets page.
- When a chat's context limit is unknown, its row shows only the tokens used.
- The open chat list uses much less processor time: with the pointer on it, about 11% of one core instead of about 31% in 0.6.0.
- Compressed Codex chats now count in token totals, so older days can go up. The first count after a start takes longer in heavy months.
- With Git Bash installed, Claude tracking checks every installed copy of Claude Code before choosing how its hooks start.
- Insights tooltips are a little wider, so fewer chat names are cut.
- The note that you hit a limit now appears from three such days up, when there is something to compare.

### Fixed

- Usage history no longer stops when a log file moves while it is being read.
- The provider bar in Insights fills its whole width when the total is under $1.
- Hours in Insights show their real start time in time zones that are off by half an hour, such as 10:30 instead of 10.
- On narrow widths, the Insights ranges have their own row instead of running into the tabs.

## [0.6.0] - 2026-12-25

### Added

- Insights shows your chats, the models and kinds of work they went to, how agent jobs ended (done, to fix or blocked) and how many serious problems reviews found. Click a day, chat, model or kind to filter the rest, and press Replay to watch that time build up with your filters on. Chats and work need [usage history](docs/CONFIGURATION.md#usage-ledger-and-by-work); without it Insights shows days and model totals.
- Insights splits your tokens or cost into output, new input and cached input, and marks days when you hit a limit.
- An arrow on each limit shows whether you are using it too fast, on pace or slowly. It is hidden for the first 5% of the window.
- Use a banked Claude or Codex limit reset from the widget: click the reset icon beside the weekly limit, pick one and confirm. Windows only.
- **Hold position** in Settings keeps the widget where it is.

### Changed

- Insights is rebuilt as three panels on one screen, replacing the three graphs you switched between. The ranges are 24h, 7d and 30d; All is gone.
- Each chat is a card, with its agents as darker sheets under it. A soft light circles cards that are working, and rests 10 seconds after the pointer leaves.
- A chat's agents open when the pointer rests on it, one chat at a time. Keyboard focus opens them at once, and a search shows them all.
- The open widget is over a quarter narrower, and everything in it is drawn a quarter smaller. At 100% scaling it is 405 px wide, closed or open, so opening it never moves it sideways. Settings is 405 px wide too. A widget you had placed keeps its centre, or stays against the side of the screen it touched.
- On Windows the widget has no background panel: the desktop shows between the limit rows, the toolbar and the chat cards. Clicks in those gaps stay on the widget. If Windows refuses, it looks as before.
- Insights text is larger: at 100% scaling, names and figures are at least 11 px on screen and notes at least 10.
- Settings text is larger too: at 100% scaling, labels are at least 11 px on screen and descriptions at least 10.
- The Insights window ends right under its last panel.
- Chat and agent rows are easier to scan: the time sits over the context size on one line, what the chat is doing is one or two short words over the window size, and a long branch wraps to three lines. File names no longer show in the row; screen readers still get them.
- The widget opens, closes and grows in smaller, more even steps on Windows. Insights no longer draws itself twice while it opens, and a new range fades in with its own numbers instead of over the old ones.
- The light on the bars rests 10 seconds after the pointer leaves, like the ones on the cards, so a widget left alone uses less processor time.
- A running chat with no known start time no longer shows two words on top of each other.
- The limit rows show only the time left; the small "resets in" line under **5-hour** and **Weekly** is gone.
- The chat list has no scroll bar. The wheel, touchpad and keyboard still scroll it.
- Tooltips are two short lines at most, on a near-black background, and only in Insights and Settings. The compact widget, closed and open, has none; screen readers still get the full names and details.
- An answer that could not be sent or queued says why in one line under the choices.
- Refresh and Lock left the toolbar. Refresh stays in the tray menu, and Lock is now **Hold position** in Settings.
- A partly priced cost is marked with `+`. A plan value that can only be a floor says "at least", and names the plan when another has no price.
- Usage history re-checks a transcript that stays busy after about five minutes, and Insights says what it is still checking.
- A chat turns yellow only for its own question. A waiting subagent stays yellow on its own row, and its parent shows **Agents running**; it no longer adds to the `!` count or opens the widget.
- Less disk work: a changing T3 Code database is read again at most every 10 seconds, so a new agent link or a renamed chat can take up to 10 seconds to show. An idle usage-history check reads its source table once instead of twice.

### Fixed

- Closing a long list of agents under a resting pointer no longer leaves an empty panel between the last chat and the weekly limits.
- Agents are nested under the agent that started them, and a chat over its context limit says so.
- A running T3 Code agent is linked to its parent sooner.
- A chat and its agents stay running through one long tool call. An interrupted chat no longer keeps its agents running.
- The open list closes when the pointer has left. It could stay open after a question or the reset panel closed, after using the keyboard in it, when it had opened by itself under a resting pointer, or when Windows did not report the pointer leaving.
- An agent starting or finishing opens the list for 2 seconds instead of 3, and at most once a minute, counted from the last time it was open. Questions still open it at once, for 3 seconds.
- Chat and agent cards have the same black background as the toolbar.
- The list no longer sits off to the side when the widget is opened just as the app starts.
- The widget no longer collapses under a resting pointer when the list gets shorter, and a drag no longer sticks if the page misses the release.
- A settings file rewritten twice in quick succession is noticed.
- A Claude limit that drops before its reset time, such as after a used limit reset, shows as soon as Claude Code or live usage reports it, instead of keeping the old figure.
- The line beside a nested subagent is drawn only when another card at that level follows.
- Usage history: a finished Codex file no longer holds back its chat's next file, and setting the clock back no longer stalls checks.

## [0.5.0] - 2026-12-22

### Added

- Prices and names for Claude Opus 5.6 and Sonnet 5.6, GPT-6.3 Astra, and current models from Alibaba, DeepSeek, Google, Meta, MiniMax, Mistral, Moonshot AI, StepFun, xAI, Xiaomi and Z.ai when they run through Claude Code. A model whose vendor lists no price gets its name but no cost. Usage already saved as an unknown model stays unknown.
- Cost warnings on Claude rows: a Haiku 5.5 chat nearing or past the 100K-token price jump, and a main chat past 200K tokens.
- A finished Claude chat of 100K tokens or more comes back into the list for the last ten minutes before its one-hour cache expires, with a countdown.

### Changed

- Rows show the git branch instead of the drive and folder. The folder is still in the tooltip, and shows when there is no branch.
- Search also matches branch names and model names as shown.

### Fixed

- GPT-5.6 Sol was priced too low. It now uses OpenAI's current list price.
- A folder name longer than 48 characters left the row's folder blank. It is now shortened.
- Temporary T3 Code folders show as `scratch` instead of a cut-off date.
- A compacting chat no longer shows a cache percentage without its token count.

## [0.4.0] - 2026-12-18

### Added

- With usage history on, the ledger records how each tagged agent job ended: a worker's `status:` line, or a reviewer's verdict and findings counts. Only those words and counts are saved. The app doesn't show them yet.

## [0.3.1] - 2026-12-16

### Changed

- Branchglance uses much less memory over time. Its window grew to about 400 MB over a few hours; in a 40-minute test on the same data it held about 240 MB instead of 480 MB. The live update every two seconds now sends only what changed, and the page runs in a lighter JavaScript mode.
- Background checks no longer re-read Claude Code's config or re-list session folders when nothing changed.

### Fixed

- An open question no longer closes when you open Insights or Settings, or when a search hides its chat. It comes back under its row when the list shows that chat again, unless it was answered or changed in the meantime. Escape, its close button or a click elsewhere still dismiss it.

## [0.3.0] - 2026-12-12

### Added

- Clicking a waiting Claude chat opens its question right under that chat's row, and the rows below move down to make room. The phone layout keeps the floating card.

### Changed

- The readout above the bars in Insights stays in one place, with more space above it.

### Fixed

- A chat that starts waiting for you turns yellow at once. The update could stop partway and only finish at the next refresh.

## [0.2.1] - 2026-12-11

### Added

- Settings → Providers has Auto, Show and Hide for each provider. Auto leaves out limits a provider does not have.
- With one provider on screen, the widget is a row shorter: both limits share the top row.

### Changed

- Insights is simpler: the total and the split between providers, a line of facts, and three graphs (usage, models and work) you slide between with the arrows or the Left and Right keys. The quota table, provider chips and Lines/Stacked switch are gone; click a provider name to hide it.
- The chart's readout is one dark line that slides along above the bars.
- Insights and Settings use three text sizes, and colour marks the provider instead of dots. The rules are in docs/DESIGN.md.
- Settings is shorter and opens only as tall as what is in it.
- A locked widget can no longer be dragged. Unlock it to move it.
- On Windows, opening, closing and changing pages is faster, and text stays in place while the window fades and resizes.
- On Windows, the chat list grows to the height of the monitor before it scrolls, instead of stopping at 420 px.
- On Windows, Resets, Claude and history opens as a page inside Settings, in the same style, instead of a separate window.
- Clicking the waiting count again goes to the next waiting chat.
- An old Claude limit reading says when it will refresh.
- A Claude chat that goes quiet while it may still be working folds into one grey "quiet" line under the list. Click it to see the chats, or the × to hide them until they do something new.
- Stopped subagents no longer reappear while their parent chat is quiet, and stopped runs join the same line instead of taking up rows.

### Fixed

- On Windows, the widget is no longer cut off on a display whose scaling differs from the one it started on.
- On Windows, the widget can be dragged by any free space in its toolbar again.
- A settings or window file that cannot be read for a moment no longer loses its other saved values on the next save.
- A failed Claude or Codex greeting shows a red dot beside that provider's 5-hour limit.
- A successful Claude greeting clears earlier failures.
- A subagent that only goes quiet, or whose connection drops, no longer opens the widget as if it had finished.
- With three counters showing, the close button of the small widget no longer runs past its edge.
- If a new hotkey cannot be saved, the old one keeps working.
- A Codex plan without a 5-hour or weekly limit no longer shows its monthly limit as a 5-hour one.
- A failure to link chats is recorded by error type for the debug report.

## [0.2.0] - 2026-12-10

Second public alpha.

### Added

- Live Claude usage. With Claude tracking and separately opted-in live usage enabled, Branchglance reads the account's 5-hour and weekly usage from Anthropic about every 180 seconds, using Claude Code's existing sign-in. It never refreshes or stores the token, honours Anthropic's retry-after across restarts, and only trusts readings for the account that is currently signed in.
- Claude limits also refresh from the usage cache Claude Code keeps in its own config, so they stay current without Claude Desktop or the status line helper. Readings are used only when they match the signed-in account.
- Banked Codex limit resets are shown beside the weekly bar; ones that expire while the widget is open are dropped.
- Opt-in Claude greetings keep the 5-hour window rolling. Branchglance reads the limits Claude Code prints for each greeting.
- Settings has a Report a bug section that previews a privacy-filtered debug report to copy into a GitHub issue. Nothing is sent automatically. From a source checkout, `--debug-report` writes the same report to a file.
- A resumed Codex thread shows a ↻N badge after two or more resumes.
- A separate Claude Code chat started from another Claude chat (for example with `claude -p`) nests under that chat when its process chain proves the parent. Agents started from a Codex thread stay top-level until Codex's per-thread environment can be verified.
- Chats that T3 Code started from another chat nest under it, across Codex and Claude. The links and T3's Claude titles are display-only: they are never stored, and pins, replies and limits still follow each provider's own chats.
- Runs whose process is verified to have exited show a muted **Stopped** instead of "Status unknown".
- Settings opens in its own window.
- Prices for GPT-6.2 Sol, GPT-6.2 Astra (with its long-context rule) and Claude Fable 5.2. Claude Haiku 5.5 requests over 100K prompt tokens are priced at the long-prompt rate.

### Changed

- Live Claude usage is now off by default for all installations, including existing ones; Settings enables it separately. Claude Desktop is no longer a limit source.
- Settings controls By work, Claude greetings, and status-line connection; an existing status line is left untouched.
- Removed routing alerts and their automatic widget expansion.
- Branchglance now finds Claude's settings in `CLAUDE_CONFIG_DIR` when set (same as Claude Code); the old `CLAUDE_HOME` variable no longer locates settings; if it is set, uninstalling an install from before targets were recorded leaves hooks in place rather than guess.
- A Codex job nests under a Claude chat only when its parent is proven by a receipt or verified process lineage. Unverifiable candidates now stay unresolved instead of being guessed.
- Subagent rows drop the status word: the dot beside the name carries the state, the timer takes the status column in the dot's colour with the current activity below it, and the name gets the freed width. A waiting subagent's timer opens its question.
- Insights uses one 30-day window throughout.
- Claude is drawn in the same orange everywhere.
- Claude greetings use Claude Haiku 5.5.
- Claude readings are tied to the account they came from. Switching accounts no longer shows the old account's limits, and a reset armed on one account is not carried to another.
- Privacy text is exact: Branchglance does read Claude Code's OAuth token, in memory, for live usage. See [Privacy](docs/PRIVACY.md).
- A resumed Codex thread is one tree row instead of one row per run.
- The per-parent "+N more" pager is gone: every child row shows in forest order, and the tree list scrolls within the window's maximum height.
- A stopped Codex run stays in the tree for 15 minutes after it stops, unless a row under it is still shown.
- Stopped child agents under a running parent are hidden unless a row under them is still shown.
- Running parent rows show their timer in the status column, like subagents.
- Timers and reset countdowns share one format that does not tick every second: `<1m`, `4m`, `1h 04m`, `2d 3h`.
- When the weekly limit is used up, the 5-hour meter reads "blocked" and counts down to the weekly reset.
- A parent's yellow title opens the question of the subagent waiting under it.
- The toolbar counts active chats and active subagents separately, and the pin and recenter icons are redrawn.

### Fixed

- Claude incremental reads are no longer treated as rewrites on Python 3.12+ on Windows.
- Live Claude usage requests honour the TLS context and have a whole-request deadline, and no longer fail when the response socket path is absent.
- Shutdown stops background services in parallel under a bounded budget.
- Quiet upgrades wait up to 60 seconds for a slow old instance (the quiet budget is now 90 seconds) and always give the relaunch its own health window.
- Claude limits no longer go blank while a snapshot is being published.
- Reset actions are more reliable: saves survive restarts, queued batches are reserved so they are not duplicated, and a failure before a message starts is told apart from one whose outcome is unknown.
- A slow background snapshot can no longer overwrite newer data or limit peaks after a source change.
- A run whose Claude parent is gone is no longer retained again, and an exec row keeps its status when it cannot be linked.
- Limit-reset detection handles stale baselines and candidate readings more strictly.
- Setup and uninstall are safer on unusual folders and names: Unicode paths are handled byte-exactly and a folder is only removed once it is proven to be Branchglance's own.
- Running agent rows show elapsed time from the first known start instead of a dash.
- Per-chat scratch folders show as "scratch" instead of their path, and POSIX paths no longer get a drive prefix.
- A rejected settings change (feature, status-line or greeting request) gets its error response instead of a dropped connection.
- The widget no longer settles at a stale height when the chat list opens.
- The usage ledger no longer re-reads growing transcripts from the start on every new line; exact verification runs once a file goes quiet. Cold start reads about half as much data as before.
- The first build after a start is faster: command and patch text is found by jumping between tokens (19% less time on a 3.4 GB history), and the token pass parses only lines that can matter (a further 10%).
- Idle ledger passes read their cursors in bulk, and a pass that keeps conflicting falls back to reading each source alone.
- A busy machine no longer refuses some of a page's requests: the server queues 128 pending connections instead of 5.
- A locked integrity check no longer quarantines a healthy usage ledger.
- A slow memory leak in the widget is fixed.

### Security

- Pillow 13.0.0 fixes the published Pillow 12.3.0 vulnerabilities that pip-audit reports. Pillow 13 needs Python 3.11 or newer, so source builds and contributors now need Python 3.12 or newer, and the Windows release is built on CPython 3.12.10 (previously 3.10.11).
- The installer deletes files through verified handles, and recovery fails closed when a folder's identity can't be proven.
- The launcher authenticates widget relaunch requests within one install, and release builds ship without the test report.
- The local avatar and limit-reset endpoints check the request origin.
- Codex processes Branchglance starts are contained from the moment they are created, and retention cleanup on macOS no longer follows links.
- Installing or removing Claude hooks refuses, before any backup or write, a change that would alter a setting or hook Branchglance does not own.
- Revoking live Claude usage cancels a request in progress, and no request is sent after the revocation.
- Queue, open and Settings writes go through the native bridge with sender, generation and admission checks; reset-action writes need the Settings capability.

## [0.1.0] - 2026-11-03

First public alpha.

### Added

- Compact Windows widget showing Codex and opt-in Claude Code chats and hook-reported subagents in one tree, with 5-hour and weekly usage meters and reset countdowns.
- Codex jobs started from a Claude Code chat nest under that chat; `bg-codex` is a drop-in `codex` that does this for you.
- Needs-you detection with a toolbar count, search and `is:needs`, `is:running` and `is:failed` filters.
- Insights view: 24h, 7d, 30d and all ranges, tokens or cost, provider shares, plan multiples, model table, hourly and daily charts, and limit peaks. Cost names the unpriced models it leaves out.
- Settings tab, including a 12- or 24-hour clock.
- macOS notch app built from source, with Insights, the tree, menu bar controls, `bg-codex`, rollback and uninstall.
- Optional Claude Code status line helper for quota display.
- Opt-in local usage ledger (`TOKEN_TRACKER_LEDGER=1`) with a By work view and per-provider history deletion.
- Opt-in reset greetings after a verified 5-hour reset, with explicit send permission and a signed-in provider CLI.
- Per-user installer with Start menu and Desktop shortcuts, an optional sign-in shortcut, an uninstaller and previous-release rollback.

### Changed

- Usage bars use colour for usage left; the clock and timers are green.
- The collapsed widget is narrower (328 px at 100% scaling).
- The live tree starts sooner and fills in older chat details in the background; reopening the widget shows the last snapshot instantly.
- `/api/live` is gzip-compressed (about 387 KB to 82 KB) and idle CPU dropped from about 29% to about 2% of a core.
- Codex row titles drop brief-style prefixes and a leading word that only repeats the model name.
- Subagents beyond three fold behind a +N more control.
- Claude Code settings follow `CLAUDE_HOME` or `CLAUDE_CONFIG_DIR` when set.
- Upgrades keep the existing start-at-sign-in choice.
- Claude Opus 5.5, Sonnet 5.5, Haiku 5.5 and Fable 5.1 are priced from exact model ids; models without a known price are never given a guessed one.

### Fixed

- Codex subagent usage is attributed to the correct work in the ledger.
- 24-hour Insights labels follow real local hours across daylight-saving changes, including half-hour zones.
- Claude subagents keep their parent in the live view between snapshots.
- Right after launch, limit bars show each window's last unexpired reading, marked last-known, instead of staying blank.
- On macOS, limit peaks are kept, `bg-codex` receipts are read and Claude hook events identify the Claude process.
- A finished earlier run of a resumed Codex thread no longer blocks the thread's current link.
- Choosing "No" for Startup removes legacy shortcuts.

### Security

- Claude Code hooks are installed only after you consent, and uninstall revokes consent first, backs up settings, removes only Branchglance's hooks and keeps the rest. Unreadable settings are left untouched and reported.
- Setup refuses redirected or inconclusive AppData locations, and uninstall verifies the install before changing anything.
- Branchglance does not upload transcripts to a Branchglance service; an enabled greeting sends a short request through the provider's own CLI.
- Known limitation: a concurrent Claude Code settings write can race the hook edit, because nothing serializes those writes.

[Unreleased]: https://github.com/apratxxm/branchglance/compare/v0.7.0...HEAD
[0.7.0]: https://github.com/apratxxm/branchglance/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/apratxxm/branchglance/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/apratxxm/branchglance/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/apratxxm/branchglance/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/apratxxm/branchglance/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/apratxxm/branchglance/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/apratxxm/branchglance/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/apratxxm/branchglance/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/apratxxm/branchglance/releases/tag/v0.1.0
