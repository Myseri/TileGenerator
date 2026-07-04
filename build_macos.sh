#!/usr/bin/env bash
# Build (and optionally sign + notarize) a standalone macOS .app so the tool
# launches without the command line. Run on macOS with deps installed.
#
#   ./build_macos.sh
#
# To sign + notarize (you have an Apple developer account), set:
#   export DEV_ID="Developer ID Application: Your Name (TEAMID)"
#   export NOTARY_PROFILE="tilegen-notary"   # from: xcrun notarytool store-credentials
#
# Output: dist/Tilegen.app  (drag to /Applications).
set -euo pipefail

DEV_ID="${DEV_ID:-}"
NOTARY_PROFILE="${NOTARY_PROFILE:-}"
APP="dist/Tilegen.app"

python3 -m pip install --upgrade pyinstaller
pyinstaller --noconfirm --windowed --name Tilegen \
    --osx-bundle-identifier com.tilegen.app \
    --collect-submodules tilegen \
    app.py
echo "Built $APP"

if [ -n "$DEV_ID" ]; then
    echo "Signing with hardened runtime: $DEV_ID"
    codesign --deep --force --options runtime --timestamp --sign "$DEV_ID" "$APP"
    codesign --verify --strict --verbose=2 "$APP"
    if [ -n "$NOTARY_PROFILE" ]; then
        ditto -c -k --keepParent "$APP" dist/Tilegen.zip
        xcrun notarytool submit dist/Tilegen.zip --keychain-profile "$NOTARY_PROFILE" --wait
        xcrun stapler staple "$APP"
        echo "Signed + notarized + stapled — ready to distribute."
    else
        echo "Signed. Set NOTARY_PROFILE to also notarize."
    fi
else
    echo "Unsigned (Gatekeeper: right-click ▸ Open on first launch). Set DEV_ID to sign."
fi
