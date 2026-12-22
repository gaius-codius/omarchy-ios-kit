#!/usr/bin/env bash
# install.sh keeps the settings it doesn't ask about, however often it runs. It installs into
# a throwaway home, with no sudo step.
set -euo pipefail
KIT=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/.config/ios-run"
C="$T/.config/ios-run/config"
printf '%s\n' '# omarchy-ios-kit settings (written by install.sh; edit freely).' 'BUNDLE_PREFIX="com.me"' 'APPS_DIR="/a b"' \
    'APPLE_DEV_REPO="/r"' 'XCODE_DIR="/x"' '' '# The Mac.' 'SIM_HOST="me@mac"' 'PHONE_UDID="0000-1"' >"$C"
cp "$C" "$T/before"
for _ in 1 2; do
    # Every optional step is answered no.
    printf '\n\n\n\n%s' "$(yes n | head -20)" | env -i HOME="$T" PATH="$PATH" bash "$KIT/install.sh" --no-system >"$T/out" 2>&1 ||
        { cat "$T/out"; exit 1; }
    diff "$T/before" "$C" || { echo "FAIL: the settings changed"; exit 1; }
done
echo "ok: the settings are kept"
