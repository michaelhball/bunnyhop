#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
case "$(uname -m)" in
  arm64) arch=aarch64; sha=268742d897c489ab565f7d6d00079ddf27cf5960abae4901dfb9abe51a774474 ;;
  x86_64) arch=x86_64; sha=da5273ffab2c8ea9dcade58c3f9fbf9df8cc43c7838b7d1e65b0a00b8c2e4e06 ;;
  *) exit 1 ;;
esac
# Use a repeatable identity for local installs so macOS can recognize updates.
# CI verifies build artifacts without access to a developer's signing key.
identity="${BUNNYHOP_MAC_SIGN_IDENTITY:-}"
if [[ -z "$identity" && "${CI:-}" != true ]]; then
  identities=()
  while IFS= read -r fingerprint; do
    identities+=("$fingerprint")
  done < <(security find-identity -v -p codesigning | awk '/^[[:space:]]*[0-9]+\) [[:xdigit:]]+ "Apple Development:/ {print $2}')
  if [[ ${#identities[@]} -gt 1 ]]; then
    echo "Choose your Apple Development certificate with BUNNYHOP_MAC_SIGN_IDENTITY." >&2
    exit 1
  fi
  identity="${identities[0]:-}"
fi
mkdir -p build
stage="$(mktemp -d build/package.XXXXXXXX)"
trap 'rm -rf "$stage"' EXIT
out="$stage/bunnyhop.app/Contents"
cache="build/cpython-3.13.18-$arch.tar.gz"
mkdir -p "$out/MacOS" "$out/Resources/bridge/apps" "$out/Resources/runtime"
if [[ ! -f "$cache" ]]; then
  curl -fL --retry 3 "https://github.com/astral-sh/python-build-standalone/releases/download/20261201/cpython-3.13.18%2B20261201-$arch-apple-darwin-install_only_stripped.tar.gz" -o "$cache.tmp"
  mv "$cache.tmp" "$cache"
fi
echo "$sha  $cache" | shasum -a 256 -c -
tar -xzf "$cache" --strip-components=1 -C "$out/Resources/runtime"
cp app/Info.plist "$out/"
cp app/Assets/BunnyHop.icns app/Assets/BunnyHopMenuTemplate*.png "$out/Resources/"
cp ./*.py ./*.js "$out/Resources/bridge/"
cp apps/*.js "$out/Resources/bridge/apps/"
xcrun swiftc -O -target "$(uname -m)-apple-macos13.0" app/*.swift -o "$out/MacOS/BunnyHop"
sign=(codesign --force --sign "${identity:--}")
if [[ -n "$identity" ]]; then
  # Notarization requires the hardened runtime on every program. A certificate signs with it so local
  # builds run the way a notarized release does. Ad hoc CI builds leave it off.
  sign+=(--options runtime)
  # Notarization also requires a secure timestamp from Apple's server on every signature.
  if [[ "${BUNNYHOP_MAC_TIMESTAMP:-}" == 1 ]]; then sign+=(--timestamp); fi
fi
# The app's signature covers the bundled Python, so its programs and libraries are signed first.
while IFS= read -r -d '' file; do
  "${sign[@]}" "$file"
done < <(find "$out/Resources/runtime" -type f \( -name '*.dylib' -o -name '*.so' \) -print0)
"${sign[@]}" --entitlements app/bunnyhop.entitlements "$out/Resources/runtime/bin/python3.13"
"${sign[@]}" --entitlements app/bunnyhop.entitlements "$stage/bunnyhop.app"
codesign --verify --strict "$stage/bunnyhop.app"
# Every program file in the app must carry this build's signature, or notarization rejects the app.
while IFS= read -r -d '' file; do
  if [[ "$(head -c 4 "$file" | xxd -p)" =~ ^(cffaedfe|cafebabe)$ ]]; then
    codesign --verify --strict "$file"
    if [[ -n "$identity" && "$(codesign -dv "$file" 2>&1)" != *"(runtime)"* ]]; then
      echo "Signed without the hardened runtime: ${file#"$stage/"}" >&2
      exit 1
    fi
  fi
done < <(find "$stage/bunnyhop.app" -type f -print0)
installed="$HOME/Applications/bunnyhop.app"
if [[ "${CI:-}" != true && -d "$installed" ]]; then
  # The first update from ad hoc signing needs fresh consent. Every later
  # local build must also satisfy the installed companion’s own requirement.
  previous=$(codesign -d -r- "$installed" 2>&1 | sed -En 's/^(# )?designated => //p')
  if [[ -n "$previous" && "$previous" != cdhash\ * ]]; then
    codesign --verify --strict -R "=$previous" "$stage/bunnyhop.app"
  fi
fi
"$out/Resources/runtime/bin/python3" -I -B -c 'import ssl, hashlib'
if [[ -d "build/bunnyhop.app" ]]; then mv "build/bunnyhop.app" "$stage/previous.app"; fi
mv "$stage/bunnyhop.app" "build/bunnyhop.app"
