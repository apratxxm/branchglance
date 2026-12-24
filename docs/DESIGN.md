# Design rules

How Branchglance looks and behaves. Read this before changing anything on screen. `tests/test_design_rules.mjs` checks the rules marked **(checked)**.

## The look

A quiet, near-black surface with light text. It sits on top of someone's work all day, so it should be read in a glance and then ignored.

- **Dark.** Panels run from `#0b0e15` to `#07090e`. Anything floating, like the chart readout, is darker than the page: `#05070b`.
- **No panel behind the widget on Windows.** The limit rows, the toolbar and the chat cards are solid and the desktop shows between them. Anything with text on it keeps its own solid backing. Settings and Insights are solid pages. Where Windows can't do this, and on macOS, the widget keeps one dark panel.
- **Colour means something.** Violet is Codex and orange is Claude, everywhere. Green is running, yellow is waiting, red is wrong. Yellow means you are needed: a parent turns yellow only for its own question, never for a subagent's. A work result uses soft blue for done, white for "to fix" and red for blocked, so green keeps meaning running. Everything else is white or grey, including kinds of work.
- **Cards for chats and Insights panels.** Each chat is a near-black card, with its subagents as darker sheets under it, so it is clear whose agents are whose. A thin line runs beside a nested sheet only when another sheet at its parent's level follows. Insights is three cards, one per question. Settings has no cards: its rows are separated by thin lines.
- **Glow is soft, moving and limited.** A light circles the edge of each working card, so work shows without reading. On Insights a light follows the pointer and runs along the flows, to show where you are and what is linked. The selected control and the provider bars also glow. Nothing else does.
- **Glow rests.** Card lights pause 10 seconds after the pointer leaves the widget, so a widget nobody is using stays calm.

## Marks

- **No round bullets or colour dots (checked).** To say which provider something is, colour its name or number. To key a chart, use a small bar that also shows the amount.
- **No "·" between words (checked).** Use a comma, a new column, or leave the second thing out.

## Text

- **Four sizes on Insights, Settings and their pages (checked):** 30 px for the one headline number, 15 px for the Insights header buttons and for names and headings on Settings, 14 px for everything you read, 12 px for notes and axis labels.
- **On screen at 100% scaling (measured):** Insights names and figures are at least 11 px, secondary text at least 10. The page is drawn at three quarters and Insights zooms 1.12 on top, so 14 px reads as 11.8 and 12 px as 10.1. Header and tooltip text skip that zoom. Settings has no zoom: labels and headings are 15 px (11.25 on screen), descriptions, notes and errors 14 px (10.5).
- The widget's chat list has its own sizes.
- **One weight step:** 600 for values and headings, 400 to 500 for the rest.
- **No eyebrows (checked).** No small capitals or letter-spaced labels above a heading.
- **No subtext that repeats the label.** Add a second line only for a consequence someone would not guess. Settings text is short or absent.
- Numbers use fixed-width digits, so they don't jitter.

## Tooltips

- **None anywhere in the compact widget, closed or open, or in its question sheet (checked).** What can't be shown goes to the screen-reader label or description. A failure the user must act on is a visible line.
- **Two lines at most:** the name with its figure in bold, then one or two facts. Commas, short words, no sentences that fit in fewer.
- Near-black, only as wide as its text and at most 200 px. It does not cover what it describes or leave the page.
- Insights and Settings use the page's own tooltip, never a `title` attribute.
- Don't repeat what is already on screen.

## Layout

- A page is as tall as what is on it. Settings is short; Insights folds long lists so it stays on one screen.
- The compact widget and Settings are drawn at three quarters of their page size (`UI_SCALE` in `widget.py`, `uiScale` on macOS). Write sizes in page pixels. In the widget, names and limit figures are at least 15 page px (11 on screen) and other text at least 13.5 (10 on screen). The phone page is not scaled.
- A chat or agent row reads left to right: name over model, time over context, what it is doing over the window size, then the branch. The time and the context number share one centre line. The status is one or two quiet words, smaller than the time. A long branch wraps to three lines.
- On Settings: 20 px page margins, 40 px header, rows of about 42 px, 24 px between sections.
- Labels on the left, controls on the right, both on the same two edges all the way down.
- A late or changing status never pushes the layout. It replaces something, or it isn't shown.
- Nothing overlaps: axis labels, notes and bars each have their own space.
- A chart earns its space by answering a question. Numbers no one acts on come out.

## Motion

- Fast and smooth: 120 to 180 ms for feedback, up to about 320 ms for a slide.
- Opening and closing grow from the widget's own top centre. Text fades in and out and never moves around.
- A chart readout follows the pointer, so it sits next to what it describes. It stays inside the page and closes on scroll.
- The card lights are slow loops, the only motion that does not end by itself.
- Every animation stops under "reduce motion".

## Behaviour

- A submenu opens inside the page it came from, with a way back. It never opens another window.
- Empty toolbar space drags the widget. **Hold position** in Settings stops it.
- One chat's agents are open at a time, after the pointer rests on it for 200 ms. Keyboard focus opens them at once.
- Finished and stopped chats fold away. They don't hold rows.
- A button's state is its colour and background, not an extra icon.
- Spending something that can't be taken back is asked in the widget, under the weekly limits: a title, one row per choice, one quiet line. Cancel has focus, the confirming button ignores activation for half a second, and every button locks on the first press. Provider colour is only on the provider's name and that button.

## Before you add something

1. Can an existing row, bar or size do it?
2. Does it still read at a glance on the widget's real size? Look at a render, not at the code.
3. Run `node tests/test_design_rules.mjs`.

If a change really needs a new size, colour or mark, change this page in the same pull request and say why.
