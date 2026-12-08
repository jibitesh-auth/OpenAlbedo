# OpenAlbedo Maps for Android

The Android app is the `/maps` web app in a Trusted Web Activity (TWA): Chrome shows the site full
screen, with no address bar, under the app's own icon and name. There is no separate Android code to
keep up to date. A change to the website reaches the app the next time it opens. The project is
generated with [Bubblewrap](https://github.com/GoogleChromeLabs/bubblewrap) (`@bubblewrap/core`).

| File | What it is |
| --- | --- |
| `twa-manifest.json` | The app: package `org.openalbedo.maps`, name, colours, start page `/maps?source=android`, icons |
| `generate.mjs` | Writes the Android project into `build/twa` (not kept in git) |
| `debug.keystore` | The **debug** signing key. It is not secret (password `android`, alias `androiddebugkey`) and must never sign a Play Store build |

## Build in GitHub Actions (the usual way)

The workflow `.github/workflows/android_app.yml` runs on every pull request that touches the app,
and on demand (Actions → Android app (debug APK) → Run workflow). It:

1. generates the project with Bubblewrap,
2. builds it with Gradle (`assembleDebug`) and signs it with `debug.keystore` (`apksigner`),
3. checks that the APK's signature is the one the website lists in `/.well-known/assetlinks.json`,
4. keeps the APK as the run's artifact `openalbedo-maps-debug-apk` for 30 days.

The app opens the website named by the repository variable `OPENALBEDO_PUBLIC_ORIGIN`
(e.g. `https://maps.example.org`), or by the `origin` input of a manual run. Without one it builds
against a placeholder address, which proves the build but does not open a map.

## Build on your own computer

Needs Node 18+, JDK 17 and the Android SDK (`ANDROID_HOME` set).

```sh
cd apps/android
npm install
# serve the icons from this checkout, or leave ICON_ORIGIN out to read them from the website
python -m http.server 8099 --directory ../../openalbedo/web &
OPENALBEDO_PUBLIC_ORIGIN=https://maps.example.org ICON_ORIGIN=http://127.0.0.1:8099 node generate.mjs
cd build/twa && ./gradlew assembleDebug
# sign with the repository's debug key, the one the website's assetlinks.json lists
apksigner sign --ks ../../debug.keystore --ks-pass pass:android --ks-key-alias androiddebugkey   --key-pass pass:android --out openalbedo-maps-debug.apk app/build/outputs/apk/debug/app-debug.apk
adb install -r openalbedo-maps-debug.apk
```

## Full screen needs the website to vouch for the app

Android shows the site without an address bar only when the site lists the app's package and
signing key at `https://<host>/.well-known/assetlinks.json`. The OpenAlbedo server answers that
address itself (`android_asset_links` in `openalbedo/api/app.py`) with the debug key's SHA-256.
If the check fails (a different host, or the site is down) the app still works, with Chrome's
address bar on top.

For a release key later, add its SHA-256 to the server's `OPENALBEDO_ANDROID_CERT_SHA256`
environment variable (comma-separated); the debug key stays listed.

## Not done here

Publishing to the Play Store needs a paid developer account, a release key kept outside the
repository and an app bundle (`bundleRelease`). That is the founders' decision and is left out.
