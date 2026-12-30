#!/usr/bin/env bash
set -euo pipefail

# Read-only fastboot queries for the Xiaomi Mi 2S / aries target.
# This helper intentionally does not accept boot, reboot, flash, or erase.
readonly target_fastboot_serial="433a63de"

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 <allowed-fastboot-variable>" >&2
  exit 2
fi

readonly requested_var="$1"
case "$requested_var" in
  product|unlocked|secure|version-bootloader|max-download-size|\
  partition-size:boot|partition-size:recovery|partition-size:system|partition-size:userdata|\
  partition-type:boot|partition-type:recovery)
    ;;
  *)
    echo "Refusing non-whitelisted fastboot variable: $requested_var" >&2
    exit 2
    ;;
esac

readonly fastboot_devices="$(fastboot -s "$target_fastboot_serial" devices)"
readonly target_count="$(printf '%s\n' "$fastboot_devices" | awk -v target="$target_fastboot_serial" '$1 == target { count++ } END { print count + 0 }')"
if [[ "$target_count" -ne 1 ]]; then
  echo "Refusing: expected fastboot serial $target_fastboot_serial exactly once; found $target_count." >&2
  exit 1
fi

if ! probe_output="$(fastboot -s "$target_fastboot_serial" getvar product 2>&1)"; then
  printf '%s\n' "$probe_output" >&2
  echo "Refusing: fastboot target $target_fastboot_serial did not answer." >&2
  exit 1
fi

if [[ "$probe_output" != *"MSM8960"* ]]; then
  printf '%s\n' "$probe_output" >&2
  echo "Refusing: target $target_fastboot_serial did not identify as MSM8960." >&2
  exit 1
fi

exec fastboot -s "$target_fastboot_serial" getvar "$requested_var"
