// Writes the Android project for OpenAlbedo Maps (a Trusted Web Activity) into ./build/twa.
//
//   OPENALBEDO_PUBLIC_ORIGIN  the website the app opens, e.g. https://maps.example.org (required)
//   ICON_ORIGIN               where to read the icons while generating (default: the public origin);
//                             CI serves them from this checkout, so the build needs no live website
//
// Then: cd build/twa && ./gradlew assembleDebug  (see README.md)
import { readFile, rm } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { TwaGenerator, TwaManifest, ConsoleLog } from "@bubblewrap/core";

const here = path.dirname(fileURLToPath(import.meta.url));
const origin = (process.env.OPENALBEDO_PUBLIC_ORIGIN || "").replace(/\/+$/, "");
if (!/^https:\/\/[^/]+$/.test(origin)) {
  console.error("Set OPENALBEDO_PUBLIC_ORIGIN to the website's https origin, e.g. https://maps.example.org");
  process.exit(1);
}
const iconOrigin = (process.env.ICON_ORIGIN || origin).replace(/\/+$/, "");

const json = JSON.parse(await readFile(path.join(here, "twa-manifest.json"), "utf8"));
json.host = new URL(origin).host;
json.iconUrl = iconOrigin + json.iconUrl;
json.maskableIconUrl = iconOrigin + json.maskableIconUrl;
json.signingKey.path = path.join(here, "debug.keystore");

const out = path.join(here, "build", "twa");
await rm(out, { recursive: true, force: true });
const manifest = new TwaManifest(json);
await new TwaGenerator().createTwaProject(out, manifest, new ConsoleLog("twa"));
await manifest.saveToFile(path.join(out, "twa-manifest.json"));
console.log(`Android project for ${origin}${json.startUrl} written to ${out}`);
