// Copies the browser scripts from node_modules into Django's static folder,
// so the site serves them itself (no CDN).
import { cpSync, mkdirSync } from "node:fs";

const out = "src/static/vendor";
mkdirSync(out, { recursive: true });

const files = {
  "node_modules/htmx.org/dist/htmx.min.js": "htmx.min.js",
  "node_modules/alpinejs/dist/cdn.min.js": "alpine.min.js",
  "node_modules/basecoat-css/dist/js/all.min.js": "basecoat.min.js",
};
for (const [from, to] of Object.entries(files)) {
  cpSync(from, `${out}/${to}`);
}
console.log(`vendor: ${Object.keys(files).length} files -> ${out}`);
