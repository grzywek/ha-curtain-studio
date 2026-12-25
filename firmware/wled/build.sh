#!/usr/bin/env bash
# Build WLED for the curtain (docs/adr/013). Needs git, node and uv; downloads WLED and its compilers into the folder given.
#
#   firmware/wled/build.sh ~/wled-hellofairy        # the images land in ~/wled-hellofairy/images
set -euo pipefail

main() {
  # The commit is fixed: official WLED at 5e852a8 plus 38 lines for this curtain, read on 2026-12-25.
  local commit=33ae8b830939fb9aec149b886ca04a84f27557fb
  local repo=https://github.com/muebau/WLED.git
  local here work
  here=$(cd "$(dirname "$0")" && pwd)
  mkdir -p "$1"
  work=$(cd "$1" && pwd)

  if [ ! -d "$work/src/.git" ]; then
    git init -q "$work/src"
    git -C "$work/src" remote add origin "$repo"
  fi
  if [ "$(git -C "$work/src" rev-parse -q --verify HEAD || true)" != "$commit" ]; then
    git -C "$work/src" fetch -q --depth 3 origin "$commit"
    git -C "$work/src" checkout -q --detach "$commit"
  fi
  cp "$here/platformio_override.ini" "$work/src/"

  cd "$work/src"
  npm ci --no-audit --no-fund
  PLATFORMIO_CORE_DIR="$work/pio" uvx --from 'platformio==6.1.19' platformio run

  mkdir -p "$work/images"
  local env esptool
  esptool='uvx --from esptool==5.1.0 esptool'
  for env in lolin_s3 lolin_s3_mini; do
    # One file for the first flash over USB, from address 0. boot_app0 marks the first of the two program slots.
    $esptool --chip esp32s3 merge-bin -o "$work/images/$env.bin" \
      0x0 ".pio/build/$env/bootloader.bin" 0x8000 ".pio/build/$env/partitions.bin" \
      0xe000 "$(find "$work/pio/packages" -name boot_app0.bin | head -1)" 0x10000 ".pio/build/$env/firmware.bin"
  done
  (cd "$work/images" && sha256sum -- *.bin | tee SHA256SUMS)
}

main "$@"
