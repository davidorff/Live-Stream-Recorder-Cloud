import { build } from "esbuild";
import { mkdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";

const here = new URL(".", import.meta.url);
const entryPoint = fileURLToPath(new URL("./remux_worker.js", here));
const outputFile = fileURLToPath(new URL("./dist/remux_worker.bundle.js", here));

await mkdir(fileURLToPath(new URL("./dist/", here)), { recursive: true });

await build({
  entryPoints: [entryPoint],
  outfile: outputFile,
  bundle: true,
  platform: "neutral",
  format: "esm",
  target: ["es2022"],
  mainFields: ["module", "main"],
  packages: "bundle",
  legalComments: "inline",
  sourcemap: false,
  logLevel: "info"
});

console.log("LSR HLS remux worker bundle created.");
