import { copyFileSync, mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const here = dirname(fileURLToPath(import.meta.url));
const worker = require.resolve("pdfjs-dist/build/pdf.worker.min.mjs");
const destination = join(here, "..", "public", "pdf.worker.min.mjs");
mkdirSync(dirname(destination), { recursive: true });
copyFileSync(worker, destination);
