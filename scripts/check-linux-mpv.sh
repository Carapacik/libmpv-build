#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../tests/flutter"
export LD_LIBRARY_PATH="$PWD/mpv_libs/linux/native"
lib="$LD_LIBRARY_PATH/libmpv.so.2"
# The bundled mimalloc must not interpose on the Dart VM's allocator.
exports=$(nm -D --defined-only --format=posix "$lib" | awk '{print $1}')
grep -qx mpv_create <<< "$exports"
if grep -Ex '(malloc|free)(@.*)?' <<< "$exports"; then
  echo '::error::libmpv exports its private allocator'
  exit 1
fi
readelf -d "$lib" | grep NEEDED
flutter pub get
MIMALLOC_VERBOSE=1 MIMALLOC_SHOW_STATS=1 dart tool/mimalloc_check.dart
