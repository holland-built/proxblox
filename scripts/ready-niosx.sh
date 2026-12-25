#!/usr/bin/env bash
# Read-only meeting checks. Keep going after each failure.
set -uo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
case "${1:-}" in -h|--help) echo "Usage: ./niosx ready [vmid]"; exit 0 ;; esac
[ "$#" -le 1 ] || { echo "Usage: ./niosx ready [vmid]"; exit 2; }
CONFIG=${NIOSX_CONFIG:-$HERE/config.env}
[ -f "$CONFIG" ] || { echo "Missing config.env. Copy config.env.example and fill it in."; exit 2; }
# shellcheck source=/dev/null
. "$CONFIG"
# shellcheck source=/dev/null
. "$HERE/scripts/lib.sh"
export NIOSX_DIE_CODE=2
[ "$#" = 0 ] || niosx_check_vmid "$1"
TF=$HERE/terraform
SEC=${NIOSX_SECRETS:-$TF/secrets.auto.tfvars}
CSP=${CSP_URL:-https://csp.infoblox.com}/api/infra/v1
count=0; unsure=0
ok()   { printf 'OK    %s\n' "$1"; }
look() { printf 'LOOK  %s\n' "$1"; unsure=$((unsure+1)); }
fix()  { printf 'FIX   %s\n      %s\n' "$1" "$2"; count=$((count+1)); }
have() { command -v "$1" >/dev/null 2>&1; }

for tool in ssh rsync curl python3 tofu; do
  if have "$tool"; then ok "$tool installed"
  elif [ "$tool" = rsync ] || [ "$tool" = tofu ]; then
    echo "LOOK  $tool missing (build only). Install it and put it on PATH."
  else fix "$tool missing" "Install $tool and put it on PATH."; fi
done

pve_ok=1
case "${PVE:-}" in ""|-*|*CHANGEME*|*[[:space:]]*|*@|@*) pve_ok=0 ;; esac
if ! (niosx_check_no_cr PVE IMG POOL BRIDGE OWNER LEFT_OFF) 2>/dev/null; then
  fix "Invalid config.env line endings" "Save config.env with LF line endings."
elif ! (niosx_check_owner "${OWNER:-}") 2>/dev/null; then
  fix "Invalid config.env OWNER" "Use your unique login or initials, 2 to 20 letters, digits or hyphens."
elif [ "$pve_ok" = 0 ]; then
  fix "Invalid config.env PVE" "Set PVE to your Proxmox login and host, like jsmith@pve1."
elif [ -z "${POOL:-}" ] || [ -z "${BRIDGE:-}" ]; then
  echo "LOOK  POOL or BRIDGE not set in config.env (build only). See config.env.example."
else
  ok "config.env"
fi
if [ -f "${IMG:-}" ] && [ -r "$IMG" ]; then ok "Image (build only)"
else echo "LOOK  Image missing (build only). Set IMG to your qcow2 file."; fi
case "${LEFT_OFF:-}" in *[!0-9\ ]*)
  fix "Invalid config.env LEFT_OFF" "List VM IDs with spaces between them, like LEFT_OFF=\"205 206\"."
  LEFT_OFF="" ;;
esac
token_file=${NIOSX_TOKEN_FILE:-$HOME/.config/niosx/jointoken}
token=${JOINTOKEN:-$(tr -d '\r\n' 2>/dev/null < "$token_file")}
case "${token%$'\r'}" in
  ?*.ibjt) ok "Join token (build only)" ;;
  *) echo "LOOK  Join token missing or invalid (build only). Save a .ibjt token in $token_file." ;;
esac

KEY=$(sed -nE 's/^[[:space:]]*infoblox_api_key[[:space:]]*=[[:space:]]*"(.*)"[[:space:]]*$/\1/p' \
        "$SEC" 2>/dev/null | tail -1 | tr -d '\r')
portal=0
replace="Get a key under your name > API Keys. Save it in terraform/secrets.auto.tfvars."
case "$KEY" in
  ""|REPLACE_WITH_CSP_API_KEY) fix "Portal API key missing" "$replace" ;;
  *.ibjt) fix "Portal API key is a join token" "$replace" ;;
  *[\"\\]*) fix "Portal API key has a stray quote or backslash" "$replace" ;;
  *)
    if have curl; then
      code=$(niosx_get -o /dev/null "$CSP/applications") || code=000
      code=${code##*$'\n'}
      case "$code" in
        200) ok "Portal accepted the API key"; portal=1 ;;
        401) fix "Portal rejected the API key (401)" "$replace" ;;
        403) fix "Portal access forbidden (403)" "Ask your Portal admin for infrastructure read access." ;;
        000) look "Portal unreachable. Check your connection and retry." ;;
        *) look "Portal returned HTTP $code. Retry later." ;;
      esac
    else look "Portal key unchecked without curl"; fi ;;
esac
echo "      A read cannot confirm write access."
[ "$portal" = 1 ] || echo "      Portal checks skipped for all hosts."

# One privileged read for every VM. ConnectTimeout alone cannot bound a
# stalled remote command. Python supplies a deadline on macOS and Linux.
proxmox=0
if [ "$pve_ok" = 1 ] && have ssh && have python3; then
  if vms=$(python3 - "$PVE" "$PVE_SUDO qm list" <<'PY'
import os, subprocess, sys
try:
    data = subprocess.check_output(["ssh", "-n", "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=5", *sys.argv[1:]], timeout=int(os.environ.get("NIOSX_SSH_TIMEOUT", 15)),
        stderr=subprocess.DEVNULL)
    print(data.decode())
except (OSError, subprocess.SubprocessError, UnicodeError):
    sys.exit(1)
PY
  ); then
    ok "Proxmox admin access"
    if [[ "$vms" == *VMID*NAME*STATUS* ]]; then proxmox=1
    else look "Cannot read the Proxmox VM list"; fi
  else
    fix "Proxmox unreachable or admin access denied" "Check SSH keys and passwordless sudo with: ssh $PVE $PVE_SUDO qm list"
  fi
elif [ "$pve_ok" = 1 ]; then look "Cannot check Proxmox without ssh and python3"; fi
[ "$proxmox" = 1 ] || echo "      Proxmox checks skipped for all VMs."

check_vm() {
  local row id state target other
  row=$(awk -v n="$name" '$2==n {print $1, $3}' <<< "$vms")
  case "$row" in *$'\n'*)
    look "$name is the name of more than one VM in Proxmox. Rename the extra one."; return ;;
  esac
  read -r id state <<< "$row"
  if [ -n "$one" ] && [ -n "$id" ] && [ "$id" != "$one" ]; then
    look "You asked for VM $one, but $name is VM $id in Proxmox. Check which one you mean."; return
  fi
  target="ssh $PVE ${PVE_SUDO:+$PVE_SUDO }qm"
  case "$state" in
    running) ok "$name VM $id running" ;;
    stopped) fix "$name VM $id stopped" "$target start $id" ;;
    "")
      # `add` accepts any name, so the VM may be there under another one
      other=$(awk -v id="${name##*-}" '$1==id {print $2}' <<< "$vms")
      if [ -n "$other" ]; then
        look "$name: no VM has this name. VM ${name##*-} is called $other. Check it is the right one."
      else fix "$name VM missing from Proxmox" "Run ./niosx list to check the VM name and ID."; fi ;;
    *) look "$name VM $id status: $state" ;;
  esac
}

query() {
  local reply
  reply=$(niosx_get -G --data-urlencode "_filter=$2" "$CSP/$1") || return 1
  [ "${reply##*$'\n'}" = 200 ] || return 1
  printf '%s' "${reply%$'\n'*}"
}

check_portal() {
  local host id status found service
  if ! host=$(query detail_hosts "display_name==\"$name\"" | python3 -c '
import json,sys
rows=json.load(sys.stdin).get("results") or []
if rows:
    if len(rows) != 1 or rows[0]["display_name"] != sys.argv[1]:
        sys.exit(1)
    h=rows[0]
    if not h.get("id"): sys.exit(1)
    print(h["id"], h.get("composite_status") or "?")
' "$name" 2>/dev/null); then look "$name Portal host lookup failed"; return; fi
  if [ -z "$host" ]; then
    fix "$name not registered in the Portal" "Check DHCP and outbound HTTPS on the VM, then run ./niosx list."
    return
  fi
  read -r id status <<< "$host"
  if [ "$status" = online ]; then ok "$name Portal host online"
  elif [ "$status" = "?" ]; then look "$name Portal status unknown"
  else fix "$name Portal host: $status" "Check the VM console and outbound HTTPS to the Portal."; fi
  [ -n "$services" ] || return
  if ! found=$(query services "name~\"$name-\"" | python3 -c '
import json,sys
for s in json.load(sys.stdin).get("results") or []:
    if any(c.get("host_id") == "infra/host/"+sys.argv[1] for c in s.get("configs") or []):
        print(s["name"])
' "$id" 2>/dev/null); then look "$name Portal service lookup failed"; return; fi
  for service in ${services//,/ }; do
    if grep -Fxq -- "$name-$service" <<< "$found"; then ok "$name-$service present"
    else fix "$name-$service missing" "Open $name in the Portal and check the $service assignment."; fi
  done
}

# Off on purpose: listed in LEFT_OFF, and Proxmox says that one VM is stopped.
# A running VM, or one named on the command line, still gets every check.
skip_left_off() {
  local row
  [ -z "$one" ] && [ "$proxmox" = 1 ] || return 1
  row=$(awk -v n="$name" '$2==n {print $1, $3}' <<< "$vms")
  case "$row" in *$'\n'*) return 1 ;; *" stopped") ;; *) return 1 ;; esac
  niosx_left_off "${row% *}" || return 1
  printf 'OFF   %s VM %s left off on purpose, not checked\n' "$name" "${row% *}"
}

one=${1:-}; vm_name=""; checked=0
if [ -n "$one" ] && [ "$proxmox" = 1 ]; then
  vm_name=$(awk -v id="$one" '$1==id {print $2}' <<< "$vms")
fi
if ! rows=$(niosx_inventory "$one" "$vm_name"); then look "Cannot read niosx_hosts.json with python3"
elif [ -z "$rows" ]; then
  if [ -n "$one" ]; then fix "No saved host for VM $one" "Run ./niosx list to find the VM ID."
  else fix "nothing built yet: ./niosx deploy" "Run ./niosx deploy and choose services."; fi
else
  while IFS='|' read -r name services; do
    ! skip_left_off || continue
    checked=$((checked+1))
    [ "$proxmox" = 0 ] || check_vm
    [ "$portal" = 0 ] || check_portal
  done <<< "$rows"
fi
if [ "$((count+unsure))" = 0 ]; then
  if [ "$checked" = 0 ]; then echo "READY (Portal only, every server is left off)"
  else echo READY; fi
  exit 0
fi
msg="NOT READY: $count to fix"
[ "$unsure" = 0 ] || msg="$msg, $unsure could not be checked"
echo "$msg"
exit 1
