// The rules in docs/DESIGN.md that can be checked from the source.
import assert from "node:assert/strict";
import fs from "node:fs";
import { readCss } from "./css_text.mjs";

const file=name=>new URL(`../token_tracker/static/${name}`,import.meta.url);
const pages=["dashboard.css","reset_actions.css"];
const rules=css=>[...css.replace(/\/\*[\s\S]*?\*\//g,"").matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([,selector,body])=>({selector:selector.trim(),body}));
// Parts of the widget itself that stay on screen above the pages keep the widget's own sizes.
const toolbar=/\.compact-toolbar/;
// Asked for by the user: panel summaries and the cost-part labels go one step down, never under 11 px.
const small=/^\.iw \.i-(h \.i-a|px span)$/;

for(const name of pages)for(const {selector,body} of rules(readCss(file(name)))){
  const where=`${name}: ${selector}`;
  assert.doesNotMatch(body,/border-radius:\s*50%/,`no round marks (${where})`);
  assert.doesNotMatch(body,/text-transform:\s*uppercase|letter-spacing:\s*0?\.\d+em/,`no eyebrow text (${where})`);
  if(toolbar.test(selector))continue;
  for(const [,weight] of body.matchAll(/font(?:-weight)?:\s*(\d00|\d50)\b/g))assert.ok(["400","450","500","600"].includes(weight),`text weight is 400 to 500, or 600, not ${weight} (${where})`);
  for(const [,time] of body.matchAll(/(?:transition|animation):[^;]*?(\d{3,})ms/g))assert.ok(Number(time)<=320,`motion takes 320 ms at most, not ${time} (${where})`);
  for(const [,size] of body.matchAll(/(?:font-size:\s*|font:[^;]*?)(\d*\.?\d+)px/g))assert.ok(["0","12","14","15","30"].includes(size)||(small.test(selector)&&Number(size)>=11&&Number(size)<12),`text is 12, 14, 15 or 30 px, not ${size} (${where})`);
}

// "·" may be matched in names that already contain it, never written out.
for(const name of ["dashboard.js","reset_actions.js","reset_actions.html"]){
  const source=fs.readFileSync(file(name),"utf8").replace(/\/\\s\*[·\\u0-9b]+\\s\*long context\$\/i/g,"");
  assert.doesNotMatch(source,/·|\\u00b7|&middot;|•|\\u2022|&bull;/,`no separator dots (${name})`);
}
console.log("design rules: ok");
