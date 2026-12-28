#!/usr/bin/env bash
# Read-only inventory for the Xiaomi Mi 2S / aries.
# Every ADB operation is pinned to the verified device serial; no reboot, su,
# fastboot, partition read, or write operation is performed by this script.
set -euo pipefail

readonly target_serial="433a63de"
readonly output_root="$(cd "$(dirname "$0")/.." && pwd)/out/device-info-$(date +%Y%m%d_%H%M%S)"

if ! command -v adb >/dev/null 2>&1; then
  echo "adb is missing from PATH" >&2
  exit 1
fi

state="$(adb -s "$target_serial" get-state 2>/dev/null || true)"
if [[ "$state" != "device" ]]; then
  echo "Refusing: ADB serial $target_serial is not in device state (got '${state:-none}')." >&2
  exit 1
fi

model="$(adb -s "$target_serial" shell getprop ro.product.model | tr -d '\r')"
product="$(adb -s "$target_serial" shell getprop ro.product.device | tr -d '\r')"
if [[ "$model" != "MI 2S" || "$product" != "aries" ]]; then
  echo "Refusing: serial $target_serial identifies as model='$model' device='$product'." >&2
  exit 1
fi

mkdir -p "$output_root"
collect() {
  local name="$1"
  shift
  echo "collecting $name"
  "$@" 2>&1 | tr -d '\r' > "$output_root/$name.txt"
}

collect identity adb -s "$target_serial" shell 'for p in ro.product.manufacturer ro.product.model ro.product.device ro.product.board ro.board.platform ro.build.version.release ro.build.version.sdk ro.build.fingerprint ro.bootloader; do printf "%s=" "$p"; getprop "$p"; done'
collect kernel adb -s "$target_serial" shell uname -a
collect cpuinfo adb -s "$target_serial" shell cat /proc/cpuinfo
collect meminfo adb -s "$target_serial" shell head -30 /proc/meminfo
collect partitions adb -s "$target_serial" shell cat /proc/partitions
collect aries-by-name adb -s "$target_serial" shell ls -l /dev/block/platform/msm_sdcc.1/by-name
collect cmdline adb -s "$target_serial" shell cat /proc/cmdline
sed -E 's/(androidboot\.)?serialno=[^ ]+/serialno=<redacted>/g' \
  "$output_root/cmdline.txt" > "$output_root/cmdline.txt.tmp"
mv "$output_root/cmdline.txt.tmp" "$output_root/cmdline.txt"

# These attribute reads return Linux's current mode. They are not an ABOOT
# scanout profile. In particular, do not read mdp/reg: its read callback also
# changes clock state, and selecting its offset would require a device write.
collect display-sysfs adb -s "$target_serial" shell '
for node in /sys/class/graphics/fb0/name /sys/class/graphics/fb0/msm_fb_type /sys/class/graphics/fb0/bits_per_pixel /sys/class/graphics/fb0/stride /sys/class/graphics/fb0/virtual_size /sys/class/graphics/fb0/mode /sys/class/graphics/fb0/modes; do
  printf "%s: " "$node"
  if [ -r "$node" ]; then cat "$node"; else printf "unavailable\n"; fi
done
for node in /sys/class/graphics/fb0/device /sys/class/graphics/fb0/device/driver /dev/block/platform/msm_sdcc.1/by-name/aboot; do
  ls -ld "$node" 2>&1 || true
done'
collect display-software-state adb -s "$target_serial" shell '
for node in /sys/kernel/debug/msm_fb/0/type /sys/kernel/debug/msm_fb/0/xres /sys/kernel/debug/msm_fb/0/yres /sys/kernel/debug/msm_fb/0/bpp /sys/kernel/debug/msm_fb/0/clk_rate /sys/kernel/debug/msm_fb/0/panel_power_on /sys/kernel/debug/msm_fb/0/frame_count; do
  printf "%s: " "$node"
  if [ -r "$node" ]; then cat "$node"; else printf "unavailable\n"; fi
done'

echo "inventory complete: $output_root"
