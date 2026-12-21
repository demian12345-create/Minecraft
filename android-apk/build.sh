#!/usr/bin/env bash
# Build NTNH-Phone-Installer.apk from framework-only sources + Android SDK.
# No Gradle, no AndroidX: javac + aapt2 + d8 + zipalign + apksigner.
#
# Env:
#   ANDROID_HOME / ANDROID_SDK_ROOT   SDK root (default: /usr/local/lib/android/sdk)
#   PACK_ZIP                          payload zip (default: ../dist-phone/NTNH-Phone-FCL.zip)
#   FCL_APK                           bundled FCL apk (default: assets-src/fcl.apk; optional)
#   KEYSTORE_PATH / KEYSTORE_PASS / KEY_ALIAS   signing (default: fresh debug keystore in build/)
# Java 17+ must be in PATH (for javac/d8/apksigner/keytool).
set -euo pipefail

cd "$(dirname "$0")"
SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/usr/local/lib/android/sdk}}"
PACK_ZIP="${PACK_ZIP:-../dist-phone/NTNH-Phone-FCL.zip}"
FCL_APK="${FCL_APK:-assets-src/fcl.apk}"
BUILD=build
rm -rf "$BUILD"
mkdir -p "$BUILD/classes" "$BUILD/dex" assets-src

# --- locate SDK pieces (highest versions available) -----------------------------
# Prefer the exact stable versions CI installs; never pick *-beta1 preview platforms.
if [ -x "$SDK/build-tools/34.0.0/aapt2" ]; then BT="$SDK/build-tools/34.0.0/";
else BT="$(ls -d "$SDK"/build-tools/*/ | grep -v beta | sort -V | tail -1)"; fi
if [ -f "$SDK/platforms/android-34/android.jar" ]; then PLATFORM="$SDK/platforms/android-34/";
else PLATFORM="$(ls -d "$SDK"/platforms/android-*/ | grep -v beta | sort -V | tail -1)"; fi
ANDROID_JAR="$PLATFORM/android.jar"
for t in aapt2 d8 zipalign apksigner; do
  [ -x "$BT/$t" ] || { echo "ERROR: $BT/$t not found (install build-tools in \$SDK=$SDK)"; exit 1; }
done
[ -f "$ANDROID_JAR" ] || { echo "ERROR: $ANDROID_JAR not found (install a platform in \$SDK)"; exit 1; }
[ -f "$PACK_ZIP" ] || { echo "ERROR: payload $PACK_ZIP missing — run: python3 ../android/build_phone_pack.py"; exit 1; }
echo "SDK=$SDK BT=$BT PLATFORM=$PLATFORM"
echo "PACK_ZIP=$PACK_ZIP ($(du -h "$PACK_ZIP" | cut -f1))"

# --- compile Java (framework only) ----------------------------------------------
echo "== javac =="
javac -source 8 -target 8 -nowarn -cp "$ANDROID_JAR" \
  -d "$BUILD/classes" src/com/ntnh/phoneinstaller/*.java
echo "== d8 =="
"$BT/d8" --min-api 26 --lib "$ANDROID_JAR" --output "$BUILD/dex" "$BUILD/classes"/com/ntnh/phoneinstaller/*.class

# --- resources + base apk ---------------------------------------------------------
echo "== aapt2 =="
"$BT/aapt2" compile --dir res -o "$BUILD/res.zip"
"$BT/aapt2" link -o "$BUILD/base.apk" -I "$ANDROID_JAR" \
  --manifest AndroidManifest.xml --min-sdk-version 26 --target-sdk-version 34 \
  --auto-add-overlay "$BUILD/res.zip"

# --- insert payload assets (STORED, so AssetManager.openFd works) -----------------
echo "== payload insert =="
python3 - "$BUILD/base.apk" "$BUILD/unsigned.apk" "$BUILD/dex/classes.dex" "$PACK_ZIP" "$FCL_APK" <<'PY'
import sys, zipfile, os
base, out, dex, pack, fcl = sys.argv[1:6]
extra = [("classes.dex", dex), ("assets/pack.zip", pack)]
if os.path.isfile(fcl) and os.path.getsize(fcl) > 1_000_000:
    extra.append(("assets/fcl.apk", fcl))
    print(f"bundling FCL apk: {fcl} ({os.path.getsize(fcl)/1048576:.1f} MB)")
else:
    print("WARNING: no FCL apk bundled (app will link to GitHub downloads instead)")
with zipfile.ZipFile(base) as zin, zipfile.ZipFile(out, "w") as zout:
    for item in zin.infolist():
        zout.writestr(item, zin.read(item.filename))
    for arc, path in extra:
        print(f"adding {arc} <- {path}")
        zi = zipfile.ZipInfo(arc)
        zi.compress_type = zipfile.ZIP_STORED
        with open(path, "rb") as fh:
            zout.writestr(zi, fh.read())
PY

# --- align + sign -------------------------------------------------------------------
echo "== zipalign =="
"$BT/zipalign" -p -f 4 "$BUILD/unsigned.apk" "$BUILD/aligned.apk"
if [ -n "${KEYSTORE_PATH:-}" ]; then
  KS="$KEYSTORE_PATH"; KP="${KEYSTORE_PASS:-android}"; KA="${KEY_ALIAS:-ntnh}"
else
  KS="$BUILD/debug.keystore"; KP="android"; KA="ntnh"
  keytool -genkeypair -keystore "$KS" -alias "$KA" -keyalg RSA -keysize 2048 \
    -validity 10000 -storepass "$KP" -keypass "$KP" -dname "CN=NTNH Phone Installer, O=NTNH" >/dev/null 2>&1
  echo "generated fresh signing keystore in $KS (note: each build = new signature; uninstall old APK before updating)"
fi
echo "== sign =="
"$BT/apksigner" sign --ks "$KS" --ks-pass "pass:$KP" --key-pass "pass:$KP" \
  --ks-key-alias "$KA" --out "NTNH-Phone-Installer.apk" "$BUILD/aligned.apk"
"$BT/apksigner" verify --print-certs "NTNH-Phone-Installer.apk" | head -5
ls -lh NTNH-Phone-Installer.apk
echo "OK: android-apk/NTNH-Phone-Installer.apk"
