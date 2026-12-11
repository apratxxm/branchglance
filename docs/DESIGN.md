# Design rules

How Branchglance looks and behaves. Read this before changing anything on screen. `tests/test_design_rules.mjs` checks the rules marked **(checked)**.

## The look

A quiet, near-black surface with light text. It sits on top of someone's work all day, so it should be read in a glance and then ignored.

- **Dark.** Panels run from `#0b0e15` to `#07090e`. Anything floating, like the chart readout, is darker than the page: `#05070b`.
- **Colour means something.** Violet is Codex and orange is Claude, everywhere. Green is running, yellow is waiting, red is wrong. Everything else is white or grey, including kinds of work in a chart.
- **Flat.** No cards, no boxes around sections, no new glows. Thin lines separate rows.
- **The only glow** is on the selected control and the provider bars.

## Marks

- **No round bullets or colour dots (checked).** To say which provider something is, colour its name or number. To key a chart, use a small bar that also shows the amount.
- **No "·" between words (checked).** Use a comma, a new column, or leave the second thing out.
- The joints in the chat tree are the one exception: each is a control and shows that chat's state.

## Text

- **Three sizes on Insights, Settings and their pages (checked):** 30 px for the one headline number, 14 px for everything you read, 12 px for notes and axis labels.
- **One weight step:** 600 for values and headings, 400 to 500 for the rest.
- **No eyebrows (checked).** No small capitals or letter-spaced labels above a heading.
- **No subtext that repeats the label.** Add a second line only for a consequence someone would not guess. Settings text is short or absent.
- Numbers use fixed-width digits, so they don't jitter.

## Layout

- A page is as tall as what is on it. Settings is short; Insights fits without scrolling.
- 20 px page margins, 40 px header, rows of about 42 px, 24 px between sections.
- Labels on the left, controls on the right, both on the same two edges all the way down.
- A late or changing status never pushes the layout. It replaces something, or it isn't shown.
- Nothing overlaps: axis labels, notes and bars each have their own space.
- A chart earns its space by answering a question. Numbers no one acts on come out.

## Motion

- Fast and smooth: 120 to 180 ms for feedback, up to about 320 ms for a slide.
- Opening and closing grow from the widget's own top centre. Text fades in and out and never moves around.
- A chart readout has one fixed place, centred above the bars with clear space around it. Only its text changes.
- Pages that sit side by side slide, with arrows and the Left and Right keys.
- Every animation stops under "reduce motion".

## Behaviour

- A submenu opens inside the page it came from, with a way back. It never opens another window.
- Empty toolbar space drags the widget, and Lock stops it.
- Finished and stopped chats fold away. They don't hold rows.
- A button's state is its colour and background, not an extra icon.

## Before you add something

1. Can an existing row, bar or size do it?
2. Does it still read at a glance on the widget's real size? Look at a render, not at the code.
3. Run `node tests/test_design_rules.mjs`.

If a change really needs a new size, colour or mark, change this page in the same pull request and say why.
