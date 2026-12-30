import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const read = file => readFileSync(new URL("./public/creative/" + file, import.meta.url), "utf8").replace(/\r\n?/g, "\n");
const hash = text => "'sha256-" + createHash("sha256").update(text).digest("base64") + "'";

// A sandboxed srcDoc has an opaque origin. Inline only the pinned local assets.
export function exerciseDocument() {
  let page = read("index.html");
  const css = read("preview.css");
  const scripts = ["samples.js", "preview.js", "description.js", "exercise.js"].map(file => {
    const tag = '<script src="./' + file + '" defer></script>';
    if (!page.includes(tag)) throw new Error("Missing exercise script " + file);
    page = page.replace(tag, "");
    return read(file);
  });
  if (/<\/style/i.test(css) || scripts.some(js => /<\/script/i.test(js)) || /<script\b/i.test(page))
    throw new Error("Unexpected tag in exercise");
  return page.replace("script-src 'self'", "script-src " + scripts.map(hash).join(" "))
    .replace("style-src 'self'", "style-src " + hash(css))
    .replace('<link rel="stylesheet" href="./preview.css">', () => "<style>" + css + "</style>")
    .replace("</body>", () => scripts.map(js => "<script>" + js + "</script>").join("\n") + "</body>");
}
