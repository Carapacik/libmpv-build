#!/bin/bash
# Build the combined OpenGL + MoltenVK video archives for media_kit.
set -euo pipefail
cd "$(dirname "$0")/.."
out="$PWD/dist/moltenvk"
for target in macos-amd64 macos-arm64 ios-arm64 ios-simulator-amd64 ios-simulator-arm64; do
  python3 build.py "$target" video --moltenvk
  slice="$out/slices/$target"
  mkdir -p "$slice"
  cp "$out/libmpv_${target/-/_}_video.zip" "$slice/"
done
bash scripts/combine-darwin.sh "$out/slices" "$out/universal" video
