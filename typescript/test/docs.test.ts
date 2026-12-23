/**
 * Documentation examples must type-check against the real API. Each ```ts block in README.md
 * and docs/*.md is compiled with the package's sources; names the example leaves undefined
 * (the reader's own functions and values) are ignored, everything else must be correct.
 */
import { existsSync, readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { describe, expect, it } from "vitest";
import * as dg from "../src/index.js";

const pkgDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const root = path.resolve(pkgDir, "..");
const docsDir = path.join(root, "docs");
// Missing name, missing shorthand value, implicit any from an unknown callback, top-level await notes.
const IGNORED = new Set([2304, 2552, 2580, 18004, 7006, 7031, 1375, 1378]);

function blocks(): Map<string, string> {
  const out = new Map<string, string>();
  if (!existsSync(docsDir)) return out;
  const files = ["README.md", ...readdirSync(docsDir).filter((f) => f.endsWith(".md")).map((f) => `docs/${f}`)];
  const names = Object.keys(dg);
  for (const file of files) {
    const md = readFileSync(path.join(root, file), "utf8");
    [...md.matchAll(/```ts\n([\s\S]*?)```/g)].forEach((m, i) => {
      let code = m[1] ?? "";
      if (!/from "@sanju-aiml\/devguard"/.test(code)) {
        const used = names.filter((n) => new RegExp(`\\b${n}\\b`).test(code));
        if (used.length) code = `import { ${used.join(", ")} } from "@sanju-aiml/devguard";\n${code}`;
      }
      out.set(path.join(pkgDir, ".doc-check", `${file.replace(/\W/g, "_")}_${i}.ts`), `${code}\nexport {};\n`);
    });
  }
  return out;
}

describe("documentation examples", () => {
  const sources = blocks();

  it.skipIf(sources.size === 0)("type-check against the API", () => {
    const options: ts.CompilerOptions = {
      strict: true, noEmit: true, skipLibCheck: true, types: ["node"],
      target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.NodeNext, moduleResolution: ts.ModuleResolutionKind.NodeNext,
      baseUrl: pkgDir,
      paths: { "@sanju-aiml/devguard": ["src/index.ts"], "@sanju-aiml/devguard/*": ["src/integrations/*.ts"] },
    };
    const host = ts.createCompilerHost(options);
    const getSourceFile = host.getSourceFile.bind(host);
    const fileExists = host.fileExists.bind(host);
    host.getSourceFile = (name, lang, ...rest) => {
      const text = sources.get(name);
      return text === undefined ? getSourceFile(name, lang, ...rest) : ts.createSourceFile(name, text, lang);
    };
    host.fileExists = (name) => sources.has(name) || fileExists(name);
    const program = ts.createProgram([...sources.keys()], options, host);
    const problems: string[] = [];
    for (const sf of program.getSourceFiles().filter((s) => sources.has(s.fileName))) {
      for (const d of [...program.getSyntacticDiagnostics(sf), ...program.getSemanticDiagnostics(sf)]) {
        if (IGNORED.has(d.code)) continue;
        const { line } = sf.getLineAndCharacterOfPosition(d.start ?? 0);
        problems.push(`${path.basename(sf.fileName)}:${line + 1} TS${d.code} ${ts.flattenDiagnosticMessageText(d.messageText, " ")}`);
      }
    }
    expect(problems).toEqual([]);
    expect(sources.size).toBeGreaterThan(5);
  }, 60_000);
});
