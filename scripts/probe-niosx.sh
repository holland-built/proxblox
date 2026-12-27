#!/usr/bin/env bash
# Read-only: can this login build a host on Proxmox with these settings?
# The Hub app runs it after its Proxmox settings are saved. Changes nothing.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
CONFIG=${NIOSX_CONFIG:-$HERE/config.env}
# shellcheck source=/dev/null
. "$CONFIG"
# shellcheck source=/dev/null
. "$HERE/scripts/lib.sh"
: "${PVE:?set PVE in config.env}"; : "${POOL:?set POOL in config.env}"; : "${BRIDGE:?set BRIDGE in config.env}"
niosx_check_no_cr PVE POOL BRIDGE

ssh -o BatchMode=yes -o ConnectTimeout=10 "$PVE" "$PVE_SUDO bash -s" -- "$POOL" "$BRIDGE" <<'EOS'
# niosx probe
command -v qm >/dev/null || { echo "!! this is not a Proxmox host"; exit 1; }
bad=0
pvesm status --content images 2>/dev/null | awk 'NR > 1 {print $1}' | grep -qxF -- "$1" ||
  { echo "!! no storage named $1 for VM disks"; bad=1; }
[ -e "/sys/class/net/$2" ] || { echo "!! no bridge named $2"; bad=1; }
ls /var/lib/vz/template/qcow/NIOS-X*.qcow2 >/dev/null 2>&1 ||
  { echo "!! no NIOS-X image on Proxmox in /var/lib/vz/template/qcow"; bad=1; }
command -v genisoimage >/dev/null || { echo "!! genisoimage is missing on Proxmox"; bad=1; }
[ "$bad" = 0 ] && echo "OK ready to build"
exit "$bad"
EOS
