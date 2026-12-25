#!/usr/bin/env bash
# Offline notes for a shared screen. No credentials or live queries. config.env
# is optional and only says which servers are left off.
set -eu
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=/dev/null
. "$HERE/scripts/lib.sh"
HOSTS_MENU="Infrastructure > Hosts"
case "${1:-}" in -h|--help) echo "Usage: ./niosx show [vmid]"; exit 0 ;; esac
[ "$#" -le 1 ] || { echo "Usage: ./niosx show [vmid]"; exit 2; }
export NIOSX_DIE_CODE=2
[ "$#" = 0 ] || niosx_check_vmid "$1"

rows=$(niosx_inventory "${1:-}") || niosx_die "Cannot read niosx_hosts.json"
rc=0
if [ "$#" = 0 ]; then
  CONFIG=${NIOSX_CONFIG:-$HERE/config.env}
  # shellcheck source=/dev/null
  [ ! -f "$CONFIG" ] || . "$CONFIG"
fi
if [ -z "$rows" ]; then
  if [ "$#" = 0 ]; then echo "nothing built yet"
  else echo "No saved host for VM $1"; rc=1; fi
else
  while IFS='|' read -r name services; do
    if [ "$#" = 0 ] && niosx_left_off "${name##*-}"; then
      echo "Skipped $name: left off in config.env. To show it: ./niosx show ${name##*-}"
      echo
      continue
    fi
    echo "$name"
    echo "  1. Open Proxmox. Search for $name. The VM should be running."
    echo "  2. Open the Portal > $HOSTS_MENU. Find $name marked online."
    if [ -n "$services" ]; then
      echo "  3. Open $name. Look for these services on its page:"
      for service in ${services//,/ }; do echo "     $name-$service"; done
      echo "  Say: This VM runs the services you see here in the Portal."
    else
      echo "  Say: This VM reports its status to the Portal."
    fi
    echo
  done <<< "$rows"
fi
echo "run ./niosx ready first."
exit "$rc"
