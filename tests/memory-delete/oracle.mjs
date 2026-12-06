// Reads notes the way mnemonic 1.0.0 does, for the delete tool's tests: its storage's parseNote (gray-matter, then
// validateRelatedTo from mnemonic's own build), so the tests take each note's relations from mnemonic itself.
//
// Usage: node oracle.mjs <mnemonic package folder> [read|write]
//   read (default): reads a JSON list of base64 notes on stdin, and prints a JSON list, one entry per note:
//     {"related": [ids...], "data": {...}, "content": "..."} for a note mnemonic reads, its relations in order and
//     every other front-matter field, or {"error": "..."} for a note mnemonic cannot read.
//   write: reads a JSON list of {"data", "content"} and prints the base64 of each note as mnemonic's storage writes
//     it (serializeNote: gray-matter's stringify of the content and the front matter, in that key order).
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import path from "node:path";
import fs from "node:fs";

const pkg = process.argv[2];
const require = createRequire(path.join(pkg, "package.json"));
const matter = require("gray-matter");
const { validateRelatedTo } = await import(pathToFileURL(path.join(pkg, "build", "validation.js")).href);
const notes = JSON.parse(fs.readFileSync(0, "utf8"));
console.error = () => {};   // validateRelatedTo reports skipped entries on stderr
// The process ends on its own once its output is written: an exit before then would cut a long output short
const write = (n) => Buffer.from(matter.stringify(n.content, n.data)).toString("base64");
const read = (b64) => {
  const raw = Buffer.from(b64, "base64").toString("utf8");
  try {
    if (!raw.trimStart().startsWith("---")) return { error: "malformed" };
    const parsed = matter(raw, {});   // options given, so gray-matter's cache of earlier notes is not used
    const related = validateRelatedTo(parsed.data["relatedTo"]) ?? [];
    const data = { ...parsed.data };
    delete data.relatedTo;
    return { related: related.map((r) => r.id), data: JSON.parse(JSON.stringify(data)), content: parsed.content };
  } catch (e) {
    return { error: String(e && e.name) };
  }
};
process.stdout.write(JSON.stringify(notes.map(process.argv[3] === "write" ? write : read)));
