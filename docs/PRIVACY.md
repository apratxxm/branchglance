# Privacy

Branchglance runs on your machine. A local loopback HTTP server serves its UI. There is no Branchglance-hosted account, analytics or sync service, and nothing it reads is sent to its maintainers.

## What it reads

| Source | When |
|---|---|
| Codex session data, the Codex desktop thread index (`~/.codex/state_5.sqlite`: chat titles, including those Insights shows, and subagent threads, archived ones included) and the local Codex app server (chats, subagents, limits) | Always, if Codex is installed |
| T3 Code's local database, opened read-only (which chat started which, and Claude chat titles) | Only when its database files exist under `~/.t3/userdata` (the database itself is opened only when its `-wal` and `-shm` files are both present), and only for providers you track and show. The links and titles read from it are not saved to disk |
| Claude Code transcripts, the small `agent-<id>.meta.json` Claude Code writes beside each subagent's (its description and which agent started it) and Branchglance's hook events | Only after you turn on Claude tracking. Turning it on first reads Claude Code's version numbers from transcripts of the last 30 days, even if setup then can't finish |
| The usage cache Claude Code keeps in `~/.claude.json` | Only after you turn on Claude tracking |
| Claude Code's OAuth token in `.credentials.json` (see below) | Only when both Claude tracking and live usage are enabled, and only while Claude Code is signed in |

Complete transcript files are never copied or uploaded. Branchglance does keep a snapshot cache of what it displays, which can include chat titles, git branch names and short prompt or update excerpts, even without the ledger (see [What it stores](#what-it-stores)). Hook events carry allowlisted metadata only: identifiers, model and tool categories, state, and the workspace drive and final folder name (shortened when long). Hook events never include prompts, tool inputs or outputs, full paths or chat titles. Branch names come from the providers' own local session files, not from hooks.

## What it sends

On either platform, only four things can leave your machine, and all go to a provider you already use. The macOS notch adds one opt-in download (see [macOS media features](#macos-media-features)).

1. **Claude live usage.** With Claude tracking and live usage enabled and Claude Code signed in, Branchglance reads the OAuth token from `.credentials.json` in Claude Code's config folder (`CLAUDE_CONFIG_DIR`, otherwise `~/.claude`) into memory and sends it to `api.anthropic.com` to fetch the account's usage (about every 180 seconds, with up to 15 seconds of jitter; a fresh Claude Code cache skips a poll) and profile (when it first binds to an account, after a restart, when the credentials or account change, and just before it uses a limit reset you confirmed). It never refreshes, logs or stores the token. Polling persists only a retry-after timestamp. Limit resets are read in the same requests. It does not use the macOS Keychain; on macOS it works only if a credentials file exists, and otherwise falls back to the local caches. If Claude Code isn't signed in, nothing is sent.
2. **Reset greetings.** Off by default. If you enable one, Branchglance runs the provider's own CLI to send a short message after a verified limit reset, and repeats it while enabled to keep the window rolling; for Claude it may also send a first greeting to establish a window. That request goes to the provider. For Claude, Branchglance reads the limits Claude Code prints for the greeting; it does not run `claude auth status`.
3. **Queued Codex messages.** Off until you enable Codex sending (`TOKEN_TRACKER_CODEX_SEND=1`). Then a choice you queue on a Codex question, or the `continue` you arm for chosen chats after a reset, is sent to that chat through the local Codex CLI.
4. **Using a limit reset.** Only when you confirm one. For Claude, Branchglance re-checks the account, then sends one request to `api.anthropic.com` with the same sign-in, naming the reset. For Codex, it asks the local Codex app server to use it. A reset can't be returned, and another app can still spend the same one at the same moment.

A debug report is not on this list. Branchglance builds one only when you ask for it, from typed fields, and keeps it on your machine. It is never uploaded; you attach it yourself. **Open GitHub issue** only opens the issue page in your browser, with the version and OS filled in. The browser makes that request when you click it.

## What it stores

Settings, the last snapshot and (if you enable it) the usage ledger live under `%LOCALAPPDATA%\Branchglance` on Windows. On macOS, the app and settings are in `~/Library/Application Support/Branchglance` and saved state in `~/Library/Application Support/TokenTracker`. The uninstaller keeps them; on Windows delete the folder, and on macOS run `./macos/build.sh uninstall --purge`, to remove them. A provider's saved ledger history can be deleted in the reset-action settings. The ledger keeps token counts (including thinking tokens, and old text sent again after a break of over an hour), model names, times, the providers' chat and message IDs, hashed file paths, kinds of work and job outcome words (such as `done` or `changes_needed`) with findings counts. If one of your messages contains a job name such as `myapp-sonnet-fix-login`, it keeps that name, up to 120 characters. It also keeps the word on a `kind:` line, even one it doesn't recognise, and the type name of a Claude subagent. To spot breaks it also remembers, for each Claude log, the time, size and hashed message ID of the last response it read. After an update it may read Claude logs from the last 31 days once more to fill in those counts. It keeps no other prompt, answer or title text.

With usage history on, Branchglance also saves your limit readings: the percentage, when it resets, when it was read, when the previous value was last seen, which source gave it, the plan name the provider gives, and a short code that tells accounts apart. The code is made with a random secret kept on this computer, so it can't be matched to an email address without that secret. Readings stay on this computer, in a `limit-readings` folder next to the usage ledger. Files older than 13 months are removed while Branchglance is running and reading limits.

Deleting a provider's history deletes its limit readings too. To delete:

1. Turn collection off for that provider (Claude: in Settings; Codex: set `TOKEN_TRACKER_CODEX_COLLECT=0`).
2. Restart Branchglance.
3. If usage history is off, turn it on.
4. Delete the history.
5. Turn usage history off again if you don't want it. While it's on, the other provider's history is saved too if its collection is on.

Separately, Branchglance keeps each day's highest limit percentage for up to 366 days, even when usage history is off. Deleting history doesn't remove those.

A limit reset you confirm is saved before it is sent, so a lost reply can't quietly spend a second one: a hashed account key, the reset's id, the request id, its kind, title, description, expiry and count, and the time. It stays until the result is known; a short notice of the outcome stays until you have seen it. These ids are never shown, logged or put in a debug report. The reset log records only provider, kind, outcome and time.

The Insights page reads chat titles for up to the last 31 days, including older Codex titles that may quote the start of your first message. It also reads which agent belongs to which chat, to count agents under their chat. It shows both with your token counts, kinds of work and job outcomes. The titles and links are served only to this computer and are not written to disk by this feature. Insights also saves the range and metric you picked, which extra figures are switched on, and any plan prices you typed, in the app's browser storage. Insights shows agent type names and, for each agent run, its start hour, model, chat, cost, tokens and result, on this computer only.

Claude tracking changes Claude Code's `settings.json` by adding hooks. Connecting the status line is a separate explicit action and is refused if a status line already exists. Branchglance backs up existing settings before editing and removes only its own hooks and status line. It refuses observed concurrent edits; a write between its final comparison and replacement remains a possible race.

## macOS media features

The macOS notch can show what Spotify or Music is playing.

- **Now playing.** It reads the current track's title, artist and playback state from Spotify or Music through Apple Events, and can send play, pause and skip commands. macOS asks for Automation permission first. This stays on your machine.
- **Audio levels.** On macOS 14.2 and later, a Core Audio process tap reads only the player app's audio to animate the visualizer. macOS asks for audio capture permission. Levels are computed in memory and nothing is recorded or stored.
- **Artwork.** Music artwork is read locally from the Music app. Spotify only offers artwork as a web address, so downloading it from Spotify is off until you turn it on in the menu bar.

## Controls

Claude tracking, live usage, the usage ledger and greetings are all off until you enable them, and each can be turned off again. See [Configuration](CONFIGURATION.md). Security reports: [SECURITY.md](../SECURITY.md).
