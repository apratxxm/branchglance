// Canonical text of a static CSS file, for matching in tests only.
// The app's CSS files are not changed. Canonical form: LF newlines, no whitespace after a
// declaration colon, lower-case hex colours in declaration values. Selectors, strings,
// url(...) values and at-rule preludes (e.g. media queries) are copied unchanged.
// Python twin: tests/css_text.py. Keep the two in step.
import fs from "node:fs";

const CONTAINER = /^@(media|supports|container|layer|document|scope)\b/i;
const HEX = /^#[0-9A-Fa-f]{3,8}(?![\w-])/;

// Index of the quote that closes the string opened at i.
function skipString(css, i) {
  const q = css[i];
  for (let j = i + 1; j < css.length; j++) {
    if (css[j] === "\\") j++;
    else if (css[j] === q) return j;
  }
  return css.length - 1;
}

// Index of the ")" that closes the "(" at i (quotes respected).
function closeParen(css, i) {
  for (let j = i + 1; j < css.length; j++) {
    if (css[j] === '"' || css[j] === "'") j = skipString(css, j);
    else if (css[j] === ")") return j;
  }
  return css.length - 1;
}

// Does the statement starting at i end in "{" (a rule prelude) or in ";" / "}" (a declaration)?
function classify(css, from) {
  let depth = 0;
  for (let j = from; j < css.length; j++) {
    const ch = css[j];
    if (ch === '"' || ch === "'") j = skipString(css, j);
    else if (ch === "/" && css[j + 1] === "*") {
      const e = css.indexOf("*/", j + 2);
      j = e < 0 ? css.length : e + 1;
    } else if (ch === "(") depth++;
    else if (ch === ")") depth--;
    else if (depth <= 0 && ch === "{") return "prelude";
    else if (depth <= 0 && (ch === ";" || ch === "}")) return "decl";
  }
  return "decl";
}

export function canonCss(input) {
  const css = String(input).replace(/\r\n?/g, "\n");
  const n = css.length;
  const out = [];
  const stack = ["container"];
  const top = () => stack[stack.length - 1];
  let i = 0;
  let stmtStart = true;
  let stmtBegin = 0;
  let mode = "";
  let depth = 0;
  let valueStarted = false;

  while (i < n) {
    const c = css[i];
    if (c === "/" && css[i + 1] === "*") {
      const e = css.indexOf("*/", i + 2);
      const end = e < 0 ? n : e + 2;
      out.push(css.slice(i, end));
      i = end;
      continue;
    }
    if (/\s/.test(c)) {
      out.push(c);
      i++;
      continue;
    }
    if (stmtStart) {
      stmtStart = false;
      stmtBegin = i;
      depth = 0;
      valueStarted = false;
      mode = top() === "decl" ? classify(css, i) : "";
    }
    if (c === '"' || c === "'") {
      const e = skipString(css, i);
      out.push(css.slice(i, e + 1));
      i = e + 1;
      continue;
    }
    if (c === "(") {
      if (/url$/i.test(css.slice(Math.max(0, i - 3), i))) {
        const e = closeParen(css, i);
        out.push(css.slice(i, e + 1));
        i = e + 1;
        continue;
      }
      depth++;
      out.push(c);
      i++;
      continue;
    }
    if (c === ")") {
      depth--;
      out.push(c);
      i++;
      continue;
    }
    if (c === "{") {
      const prelude = css.slice(stmtBegin, i).trim();
      stack.push(CONTAINER.test(prelude) ? "container" : "decl");
      out.push(c);
      i++;
      stmtStart = true;
      continue;
    }
    if (c === "}") {
      if (stack.length > 1) stack.pop();
      out.push(c);
      i++;
      stmtStart = true;
      continue;
    }
    if (c === ";") {
      out.push(c);
      i++;
      stmtStart = true;
      continue;
    }
    if (mode === "decl" && top() === "decl") {
      if (c === ":" && depth === 0) {
        out.push(":");
        i++;
        while (i < n && /\s/.test(css[i])) i++;
        valueStarted = true;
        continue;
      }
      if (c === "#" && valueStarted) {
        const m = HEX.exec(css.slice(i, i + 9));
        if (m) {
          out.push(m[0].toLowerCase());
          i += m[0].length;
          continue;
        }
      }
    }
    out.push(c);
    i++;
  }
  return out.join("");
}

// Canonical text of a CSS file. Accepts a URL or a path.
export function readCss(file) {
  return canonCss(fs.readFileSync(file, "utf8"));
}
