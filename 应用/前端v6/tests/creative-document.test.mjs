import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { exerciseDocument } from "../creative-document.mjs";

test("exercise is self contained and sandboxed with matching CSP hashes", () => {
  const html = exerciseDocument();
  const policy = html.match(/Content-Security-Policy" content="([^"]+)"/)[1];
  assert.doesNotMatch(html, /<script src=|<link rel=/);
  for (const [kind, count] of [["script", 4], ["style", 1]]) {
    const blocks = [...html.matchAll(new RegExp("<" + kind + ">(.*?)</" + kind + ">", "gs"))];
    assert.equal(blocks.length, count);
    const hashes = blocks.map(([, body]) => "'sha256-" + createHash("sha256").update(body).digest("base64") + "'");
    assert.ok(policy.includes(kind + "-src " + hashes.join(" ") + ";"));
  }
  const source = readFileSync(new URL("../src/components/WorkspaceCatalog.tsx", import.meta.url), "utf8");
  assert.match(source, /sandbox="allow-scripts"\s+srcDoc=\{__CREATIVE_EXERCISE__\}/);
});
