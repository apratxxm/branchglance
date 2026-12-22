import assert from "node:assert/strict";
import fs from "node:fs";

// Load runwayModelLabel from the shipped app.js without running the rest of the page.
const source = fs.readFileSync(new URL("../token_tracker/static/app.js", import.meta.url), "utf8");
const body = source.match(/const MODEL_NAMES=.*;\r?\nfunction runwayModelLabel\(chat\) \{[\s\S]*?\n\}/)?.[0];
assert.ok(body, "runwayModelLabel found in app.js");
const runwayModelLabel = new Function("isAutoReview", body.replace(/^function runwayModelLabel\(chat\)/m, "return function runwayModelLabel(chat)") + ";")(() => false);
const label = model => runwayModelLabel({model});

// Long-context tier: base model plus a tier note, never "Context" as a family.
assert.equal(label("gpt-6.1|long-context"), "GPT-6.1 · long context", "server pipe-suffixed tier key");
assert.equal(label("gpt-6.1-long-context"), "GPT-6.1 · long context", "hyphenated tier key");
assert.equal(label("gpt-6.1-sol|long-context"), "GPT-6.1 Sol · long context", "model family kept before tier");
assert.equal(label("gpt-6-luna|long-context"), "GPT-6 Luna · long context");
assert.equal(label("gpt-6-long-context"), "GPT-6 · long context");
for (const raw of ["gpt-6.1|long-context", "gpt-6.1-sol|long-context", "gpt-6-luna|long-context", "gpt-6.1-long-context"]) {
  assert.doesNotMatch(label(raw), /^GPT-[\d.]+ Context$/, `no bare Context family for ${raw}`);
}

// Unchanged labels: base models without a tier keep their existing output.
assert.equal(label("gpt-6.1-terra"), "GPT-6.1 Terra");
assert.equal(label("gpt-6.1-sol"), "GPT-6.1 Sol");
assert.equal(label("gpt-6-luna"), "GPT-6 Luna");
assert.equal(label("claude-opus-5-5"), "Opus 5.5");
assert.equal(label("claude-opus-4-1-20250805"), "Opus 4.1");
assert.equal(label("claude-3-5-sonnet-20241022"), "Sonnet 3.5", "legacy family-last ids keep their version");
assert.equal(label("claude-3-opus"), "Opus 3");
assert.equal(label("claude-opus-4.5"), "Opus 4.5", "dotted versions still parse");
assert.equal(label("claude-fable-5-2"), "Fable 5.2");
assert.equal(label("claude-opus-6-1"), "Opus 6.1", "unknown future versions use the generic family formatter");
assert.equal(label("claude-mythos-5-2-20261120"), "Mythos 5.2", "dated Claude ids omit the snapshot date");
assert.equal(label("claude-opus-5"), "Opus 5", "major-only ids retain their version");
assert.equal(label("claude-opus"), "Opus (no version)", "versionless aliases are explicit and remain distinguishable");
assert.equal(label("claude-3-5-sonnet-latest"), "Sonnet 3.5", "legacy family-last ids allow a trailing letter suffix");
assert.equal(label("claude-3-7-sonnet-latest"), "Sonnet 3.7", "newer legacy family-last ids allow a trailing letter suffix");
assert.equal(label("claude-opus-4-5-thinking"), "Opus 4.5", "family-first ids allow a trailing letter suffix");
assert.equal(label("codex"), "");
assert.equal(label(""), "");
assert.equal(label("some-unknown-model"), "some-unknown-model");

// Other vendors: the vendor's own spelling, from the generated table.
assert.equal(label("glm-5.4"), "GLM-5.4");
assert.equal(label("minimax-m4"), "MiniMax M4");
assert.equal(label("Kimi-K3"), "Kimi K3", "lookup ignores case");
assert.equal(label("gpt-oss-120b"), "gpt-oss-120b", "OpenAI writes this one in lower case");
assert.equal(label("constructor"), "constructor", "no inherited keys");
assert.equal(label("gpt-6.3-astra"), "GPT-6.3 Astra");
assert.equal(label("gpt-4o"), "GPT-4o");
assert.equal(label("gpt-4o-mini"), "GPT-4o Mini");
assert.equal(label("gpt-5.5-cyber-preview"), "GPT-5.5 Cyber Preview");
assert.equal(label("claude-sonnet-5-6"), "Sonnet 5.6");

console.log("Model label contracts passed");
