# Client integration

What a launcher, orchestrator script or other client has to do so that Branchglance can show its work correctly: Codex jobs nested under the Claude chat that started them, subagents under their parents, live statuses and clean titles.

Branchglance links rows only on exact evidence. A wrong parent is worse than no parent, so anything it can't prove is shown as a separate top-level chat. Most "this job shows up as its own parent" problems come from a client that didn't leave that evidence.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the data flow and link verification.

## Checklist

| You want | The client must | Fails closed when |
|---|---|---|
| Claude chats, statuses and subagents | Enable Claude Code collection in Branchglance (consent), and let Claude Code run its hooks | Collection is off, hooks are disabled, or a hook event never arrives |
| Any cross-provider link (Codex under Claude) | Have **both** Claude and Codex collection allowed by policy | Either provider's `collect` is off: the cross-provider process scan and receipt reading are skipped (each provider can still collect on its own) |
| A resumed Codex job under its Claude chat | Start it as `codex exec resume <thread-uuid>` from a process that descends from the Claude Code process | The thread id isn't the argument right after `exec resume`, the process chain is broken, or the session can't be matched |
| A **new** `codex exec` job under its Claude chat | Write a link receipt once the thread id is known: `Branchglance.exe --link-codex <thread-uuid> --codex-pid <pid>` | No receipt, `CLAUDE_CODE_SESSION_ID` missing, or the pid isn't that live `codex.exe` |
| Codex subagents under their Codex parent | Nothing. Codex records `thread_spawn` and `parent_thread_id` itself | Lineage records are missing or conflict |
| Clean titles | Name jobs with the task first (see [Titles](#titles)) | — |

## Claude Code hooks

Collection is off until the user enables it in Branchglance (Settings › Resets and tracking › Track Claude chats). Enabling it backs up Claude Code's `settings.json` and adds Branchglance-owned hook entries that run `Branchglance.exe --claude-hook`.

- **Config folder:** Branchglance uses `CLAUDE_CONFIG_DIR` if set, otherwise `~/.claude` (`product.claude_config_dir`). Transcripts are read from `<config dir>/projects`. If you switch config folders after enabling collection, enable it again so the hooks are in the folder Claude Code actually uses.
- **Events:** `SessionStart`, `SessionEnd`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `PermissionRequest`, `Notification`, `Stop`, `StopFailure`, `SubagentStart`, `SubagentStop`, `PreCompact`, `PostCompact` (`claude_hook._EVENTS`).
  - `UserPromptSubmit` starts a turn. Tool events record the current activity.
  - `Stop` (completed) and `StopFailure` (failed) end that turn. So does a `Notification` of type `idle_prompt`.
  - `PermissionRequest`, a `Notification` of type `permission_prompt` or `elicitation_dialog`, and a `PreToolUse` for a question tool mark the turn waiting. `SessionEnd` ends the session.
  - `SubagentStart` and `SubagentStop` bracket subagent rows.
  - Prompt ids and event times stop an older stop marker from ending a newer turn (`claude_events.py`).
- **Not recorded:** prompts, tool inputs or outputs, full paths and chat titles. Titles come from the local transcript, for display only.
- **Process associations:** when the Claude process can be identified, a hook event also records it as (pid, creation time), with first and last seen times. This is what lets the process scan match a `codex.exe` back to a Claude session. A session that hasn't fired any hook yet can't be matched.

## Linking Codex jobs to a Claude chat

There are two ways to link (`agent_links.py`). Both are display-only: they never mark a row as running and never grant collection.

### Process ancestry (for `codex exec resume`)

When it has new or unverified live runs to check, Branchglance looks at the current user's `codex.exe` processes and links one when all of these hold:

1. Its command line parses as `codex exec resume <thread-uuid>`, with the uuid as the argument right after `resume` (`parse_exec_invocation`). Prompt text is never used as an identity, even if it contains a uuid.
2. Walking its parent processes reaches a `claude.exe` within 16 steps. Every parent must be older than its child, and none can be missing, reused or owned by another user.
3. Exactly one Claude session was associated with that Claude process when the Codex process started.

**What this means for clients:**
- Run `codex exec resume <thread-uuid> …` directly, or through wrappers (`cmd`, PowerShell, `codex.cmd`) that stay in the same process tree.
- Detaching the job breaks the chain: `Start-Process` through Explorer, a scheduled task or a service all lose the ancestry.
- Wrapping the uuid in your own argument (for example `script.ps1 -Thread <uuid>`) is fine, as long as the final `codex.exe` command line is `exec resume <uuid>`.

### Link receipts (for new `codex exec` runs)

A new `codex exec` has no thread id on its command line, so ancestry can't identify it. Once you know the thread id (from the `thread.started` event in `codex exec --json` output), call:

```
"%LOCALAPPDATA%\Programs\Branchglance\Branchglance.exe" --link-codex <thread-uuid> --codex-pid <codex.exe pid>
```

**The helper** (`write_receipt`):
- Reads `CLAUDE_CODE_SESSION_ID` from its own environment, so call it from inside the Claude Code session.
- Checks the pid is a live `codex.exe` owned by the same user. For a resume, the command line must name the same thread.
- Records the process creation time, so the receipt binds to that run and not a later one that reuses the pid.
- Appends one bounded line to `%LOCALAPPDATA%\Branchglance\codex-link-receipts\receipts.jsonl`. Only the running widget reads that file, and only while both providers allow collection.
- Always exits with code 0, even when no receipt was written. Don't treat the exit code as confirmation.

Call it while the Codex process is alive. A receipt can't be added for a run that has already ended.

The launcher handles `--link-codex` directly, keeping the Claude session environment instead of relaunching through Explorer, so receipts work from Claude desktop sessions too. The running widget creates the inbox and `receipts.jsonl`; the helper only appends to that existing file, finds it through the real (unredirected) AppData folder, and refuses if the file is missing, the path has a reparse point, the file isn't the widget's, or a leftover copy exists inside an app package. Verified on Windows 11 from a Claude desktop session on 2026-10-29: a new `codex exec` nested under its chat; a planted package copy and a missing file were both refused without writing anything.

### Why a job shows up as its own parent

- It's a new `codex exec` with no receipt, or the receipt was refused (see the helper rules above). The widget must be running for the inbox to exist.
- The Claude session hadn't fired a hook yet, or Claude collection is off.
- Either provider's `collect` policy is off.
- The process chain to `claude.exe` is broken or more than 16 steps long.
- The thread had a newer turn that wasn't linked (for example, it was resumed from a plain terminal). That cancels the older parent.
- Two runs of the same thread claimed different Claude sessions at the same time.
- It was started by another client (another Claude session or a tool) that doesn't leave this evidence.

## Codex subagents

Codex writes the parent of a spawned thread itself (`thread_spawn` records and `parent_thread_id` in session metadata). Branchglance joins those to build the subtree. Clients don't need to do anything. Missing, conflicting or stale lineage is filtered rather than guessed.

## Titles

Branchglance shows the Codex thread name, or the first prompt line when there's no name. It tidies brief-style prefixes (`_tidy_codex_title`):

- A leading Markdown heading marker (`# `) and one bracketed tag of up to 40 characters (`[Project] `) are dropped.
- A leading word followed by ` · ` is dropped when that word is part of the model name. For example, `Terra · ` is dropped for `gpt-6.1-terra`.
- Anything else is kept, including `#123`, `#include` and short words that aren't part of the model name.

**Best practice:** make the first line of a brief the task itself in a few words (`Perf attribution`). Put the goal on the next line. Don't repeat the project or model name, since the row already shows workspace and model.

## Insights breakdown

`GET /api/ledger/breakdown?range=24h|7d|30d` returns the usage ledger split by hour, model, kind of work and chat, plus one row per tagged job. It reads the ledger only and changes nothing. It answers 400 for any other or repeated `range`, 503 `Ledger is off.` or `Ledger is starting.` like `/api/ledger`, and 403 to a request that isn't same-origin on a local host.

- `rows` and `jobs` are arrays; `columns` and `jobColumns` name their fields. `model`, `kind` and `chat` index into `models`, `kinds` and `chats`. `h` counts whole hours from `range.start` (epoch seconds, floored to the hour; `range.localStart` is the local boundary).
- `tokOut`, `tokNew` and `tokRead` are output, uncached input and cache-read tokens. `costOut`, `costNew` and `costRead` are whole micro-USD at list prices, or null for a model with no price.
- `past` is 1 or 0 for a Claude request above or within 100,000 prompt tokens, and -1 when unknown (Codex doesn't record it).
- `peak` is the largest prompt, in tokens, of the chat's own thread in that row, or null when unknown. It is Claude only and never includes subagents.
- `thinkTok` is output spent thinking and `thinkOf` is the output it is known for; both are 0 when nothing is known.
- In `jobs`, `cost` (whole micro-USD) and `tokens` cover the whole job, even when part of it falls outside the range. `cost` is null when no part is priced, and both are null when no use was recorded. `flags` uses the bits below. `end` is `finished` (`done`, or a review that reached a verdict), `unfinished` (`partial` or `blocked`) or null when the job left no result.
- `breaks` holds old text that Claude sent again after more than an hour without a response. Its `rows` follow its own `columns`: `h`, `model`, `kind`, `chat` and `past` as above, then `tokens`, `cost` (micro-USD or null) and `count`, the number of such requests. These tokens are already part of `tokNew`. `tracked` of the range's `requests` Claude requests could be checked.
- `flags` bits: 1 unpriced, 2 the price is a lower bound, 4 a cache field is missing, 8 the cache-write lifetime is unknown, 16 the prompt size is unknown. Bits 1 to 8 make the cost incomplete.
- `chats[0]` holds everything beyond the 1,000 largest chats by cost and by tokens. Subagents count under their chat. A subagent whose chat can't be found goes to its provider's `"group": "agents"` entry. A chat without a title keeps its id.

- `agents` lists `[agent, chat, model, kind, hours]`: one entry for each chat, model and kind a thread used, with the `h` values it was active in. A thread is one transcript (a lead chat counts as one). `agent` is a number that only means something within one response; count distinct values, and don't add the counts of different kinds or models together, since one thread can be in several. `chat`, `model` and `kind` index the same tables as `rows`. There is no `past` column, so these entries can't be filtered by prompt size. No thread ids are included.
- `agentTypes` lists `[provider, name, main]`, main entries first. `name` is null for a provider's own chats and for unnamed agents. Codex exec use has its own entry with `main` false. `type` (a column of `rows`) and `type` in `runs` are indexes into `agentTypes`. Each `agents` entry ends with the same index.
- `extra` (the last column of `rows`) is the part of the cost, in micro-USD, that a model charged only because the prompt was long: the long-prompt price minus the standard price of the same tokens. It is 0 when there was none and null when the model has no price. Requests with an unknown prompt size count as 0, so it is a lower bound.
- `kinds` can include `~own` (your own chats with no label) and `~none` (no label). Only this response uses them. `/api/ledger` and its exports keep the guessed kinds, so the two can differ on purpose.
- `runs` lists agent runs (subagents only, so Codex exec use is not one) as `columns` `h`, `provider`, `model`, `kind`, `chat`, `type`, `cost` (micro-USD or null), `tokens`, `flags`, `result`, `end`, `tagged`. `model`, `kind` and `chat` index `models`, `kinds` and `chats`. A tagged run is a job, with `result` and `end` as in `jobs`. The exception is a run tagged before jobs were recorded: it has no row in `jobs`, and its `result` and `end` are null. An untagged run has `result` and `end` null and `tagged` false.
- `previous` is set only for `range=30d`, and covers the 30 days before it. `start` and `end` are epoch seconds. `complete` is true only when both windows were read from the start and nothing is being caught up. `activeDays` counts local days with use. `byProvider` rows are `[provider, tokens, cost (micro-USD or null), flags]`. Otherwise `previous` is null, and the page shows nothing unless `complete` is true.

- `tagged` is true when any usage in the range came from a `kind:` line or there is a job row.
- `agents` is only in this response, not in `/api/ledger` or its exports.

`coverage`, in this response, in `/api/ledger` and in `/api/ledger/export?format=json`, includes:

- `verifyingSince`: ISO time at which the oldest file still waiting for its re-check started waiting, over providers that are both shown and collected, or null. A busy file is normally re-checked about 5 minutes after it starts waiting; with many large active files it can take longer.
- `omissions`: how many records were left out of the totals because they couldn't be read as usage.
- `readFailures`: failed reads since the ledger began. `lastReadFailureAt`: ISO time of the latest one, or null when there has been none since this was recorded.

Chat titles come from the last full scan, so they are null just after a start. Claude titles have path-like text removed and are at most 80 characters; Codex titles are at most 72. Archived Codex chats aren't titled. Paths, working folders, branches and message text are never included.

To recognise a Codex subagent after its transcript is deleted, each full scan runs one extra bounded read of the desktop thread index for subagent threads, archived ones included.

`/api/insights` also returns `limitDays`: the recorded daily five-hour and weekly peaks in the range, and whether a limit was hit that day.

## Use bg-codex

Branchglance installs `bg-codex.exe` in `%LOCALAPPDATA%\Programs\Branchglance` beside the app. Add that folder to your user PATH, or call the executable by its full path. Setup does not change PATH.

For the current PowerShell session, add it with `$env:Path += ";$env:LOCALAPPDATA\Programs\Branchglance"`. To make that available in new sessions, add the same folder to your user PATH in Windows Environment Variables.

From a Claude Code session, use `bg-codex` in place of `codex`:

```powershell
bg-codex exec --json "Your task"
bg-codex exec resume <thread-uuid> --json "Continue the task"
```

On macOS, `./macos/build.sh install` puts `bg-codex` in `~/Library/Application Support/Branchglance/runtime/bin`. Add it to PATH in `~/.zshrc`:

```sh
export PATH="$PATH:$HOME/Library/Application Support/Branchglance/runtime/bin"
```

It runs the first `codex` on PATH outside the current folder (Homebrew or npm installs both work) and links the `codex` process itself, not the npm launcher.

For a new job, `--json` lets Branchglance identify the Codex thread. Without it, a new job remains separate. A resume with a thread UUID can link without `--json`; resumes using `--last` or a name link only if the UUID appears in the JSON output. Keep Branchglance running and allow collection for both Claude and Codex. The commands and their output are otherwise passed through to Codex.

## Client-side requirements log

Running list of things clients must do, or must avoid, that we found in practice. Add new findings here.

- **2026-10-28.** Codex jobs started from scripts showed as separate parents. New `codex exec` runs had no receipt. Resumed runs linked only when the ancestry held. Use bg-codex from the Claude Code session (see above). Since 1eb47e0 this also works from Claude desktop sessions.
- **2026-10-28.** Brief titles like `# [Orchestrator] Terra · row layout` showed raw on the live view. Fixed in the product (tidying now applies on the live and indexed paths too). Clients should still put the task first in titles.
- **2026-10-28.** `CLAUDE_CONFIG_DIR` changes after enabling collection leave hooks in the old folder. Enable collection again after switching, and check the old folder for leftover hooks. Since 942f13f, enabling records the exact settings file, and turning tracking off or uninstalling edits only that file.
- **2026-10-29.** Running Codex jobs started from Claude chats showed as separate parents even though they were linked: a cached Claude parent lost its provider tag. Fixed in the product (938aae6, 2192a77); nothing for clients to change.
