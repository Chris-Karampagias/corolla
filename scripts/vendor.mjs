// Copies the browser scripts, the map library and the font from node_modules
// into Django's static folder, so the site serves them itself (no CDN).
import { cpSync, mkdirSync } from "node:fs";

const files = {
  "node_modules/htmx.org/dist/htmx.min.js": "vendor/htmx.min.js",
  "node_modules/alpinejs/dist/cdn.min.js": "vendor/alpine.min.js",
  "node_modules/basecoat-css/dist/js/all.min.js": "vendor/basecoat.min.js",
  "node_modules/leaflet/dist/leaflet.js": "vendor/leaflet/leaflet.js",
  "node_modules/leaflet/dist/leaflet.js.map": "vendor/leaflet/leaflet.js.map",
  "node_modules/leaflet/dist/leaflet.css": "vendor/leaflet/leaflet.css",
  "node_modules/leaflet/dist/images": "vendor/leaflet/images",
  "node_modules/leaflet.heat/dist/leaflet-heat.js": "vendor/leaflet/leaflet-heat.js",
  // Commissioner, by Kostas Bartsokas: Greek and Latin, variable weight.
  "node_modules/@fontsource-variable/commissioner/files/commissioner-greek-wght-normal.woff2": "fonts/commissioner-greek.woff2",
  "node_modules/@fontsource-variable/commissioner/files/commissioner-latin-wght-normal.woff2": "fonts/commissioner-latin.woff2",
};
for (const [from, to] of Object.entries(files)) {
  const target = `src/static/${to}`;
  mkdirSync(target.slice(0, target.lastIndexOf("/")), { recursive: true });
  cpSync(from, target, { recursive: true });
}
console.log(`vendor: ${Object.keys(files).length} items -> src/static`);
