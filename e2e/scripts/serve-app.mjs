// Serves the e2e web build (`.app/`, from `build-app.mjs`) like the production nginx does:
// `$uri $uri.html $uri/ /index.html`. No dependencies; for the tests only.
import { createReadStream } from "node:fs";
import { stat } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, join, normalize, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(fileURLToPath(new URL("../.app", import.meta.url)));
const port = Number(process.env.FIREPLAN_E2E_APP_PORT ?? 8090);

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json",
  ".map": "application/json",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".svg": "image/svg+xml",
  ".ico": "image/x-icon",
  ".ttf": "font/ttf",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
};

async function isFile(path) {
  try {
    return (await stat(path)).isFile();
  } catch {
    return false;
  }
}

async function resolveFile(pathname) {
  const relative = normalize(decodeURIComponent(pathname)).replace(/^[/\\]+/, "");
  const base = join(root, relative);
  if (base !== root && !base.startsWith(root + sep)) return null; // path traversal
  for (const candidate of [base, `${base}.html`, join(base, "index.html")]) {
    if (await isFile(candidate)) return candidate;
  }
  return join(root, "index.html");
}

if (!(await isFile(join(root, "index.html")))) {
  console.error(`No web build in ${root}. Run "pnpm --filter @fireplan/e2e build-app" first.`);
  process.exit(1);
}

createServer(async (req, res) => {
  try {
    const file = await resolveFile(new URL(req.url ?? "/", "http://x").pathname);
    if (!file) {
      res.writeHead(404).end();
      return;
    }
    res.writeHead(200, { "Content-Type": TYPES[extname(file)] ?? "application/octet-stream" });
    createReadStream(file).pipe(res);
  } catch {
    res.writeHead(500).end();
  }
}).listen(port, "127.0.0.1", () => {
  console.log(`e2e app on http://127.0.0.1:${port}`);
});
