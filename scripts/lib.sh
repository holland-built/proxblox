# shellcheck shell=bash
# Shared validators for the niosx scripts. Sourced, never run directly.
#
# These exist because every one of these strings ends up somewhere dangerous:
# NAME goes into a root shell on the Proxmox host and into a CSP host record,
# OWNER prefixes every object in a tenant shared by hundreds of people, and
# VMID is used unquoted in remote qm commands.

# Every remote command needs root on Proxmox. PVE="root@host" runs them
# directly; any other login runs them through passwordless sudo.
# shellcheck disable=SC2034  # used by the scripts that source this file
case "${PVE:-}" in
  root@*) PVE_SUDO="" ;;
  *)      PVE_SUDO="sudo -n" ;;
esac

niosx_die() {
  echo "!! $1" >&2
  shift
  for line in "$@"; do echo "   $line" >&2; done
  exit "${NIOSX_DIE_CODE:-1}"
}

# Letters, digits and hyphens only, 1-63 chars, no leading/trailing hyphen.
# That is the intersection of what Proxmox accepts as a VM name, what DNS
# accepts as a label, and what is safe to paste into a shell command.
niosx_check_name() {
  n=${1:-}; what=${2:-name}
  [ -n "$n" ] || niosx_die "$what is empty"
  [ ${#n} -le 63 ] || niosx_die "$what is too long (${#n} chars, max 63): $n"
  case "$n" in
    *[!A-Za-z0-9-]*)
      niosx_die "$what \"$n\" contains characters that are not allowed" \
                "Use letters, digits and hyphens only." \
                "This becomes a Proxmox VM name, a Portal host name and part of" \
                "every service name, and it is passed to a root shell on Proxmox." ;;
    -*|*-)
      niosx_die "$what \"$n\" must start and end with a letter or digit" ;;
  esac
}

# Proxmox reserves 1-99; the upper bound is Proxmox's own limit.
niosx_check_vmid() {
  v=${1:-}
  case "$v" in
    ''|*[!0-9]*) niosx_die "VMID must be a number (you gave: \"$v\")" \
                           "Leave it blank to get the next free id." ;;
  esac
  [ "$v" -ge 100 ] || niosx_die "VMID must be 100 or higher (Proxmox reserves 1-99)"
  [ "$v" -le 999999999 ] || niosx_die "VMID must be 999999999 or lower"
}

# OWNER prefixes every object in a SHARED tenant, so a generic value collides
# with another engineer's objects. Enforced, not just documented.
niosx_check_owner() {
  o=${1:-}
  case "$o" in
    ""|CHANGEME) niosx_die "set a real OWNER in config.env" \
                           "Use your corporate login or initials — it must be unique" \
                           "in the tenant, which everyone shares." ;;
  esac
  niosx_check_name "$o" "OWNER"
  [ ${#o} -ge 2 ] || niosx_die "OWNER \"$o\" is too short (2-20 chars)"
  [ ${#o} -le 20 ] || niosx_die "OWNER \"$o\" is too long (2-20 chars)"
  lower=$(printf '%s' "$o" | tr 'A-Z' 'a-z')
  case "$lower" in
    lab|labs|test|tests|demo|poc|temp|tmp|admin|user|users|home|niosx|infoblox|se|sales|eng|dev|prod|changeme|myname|name)
      niosx_die "OWNER \"$o\" is too generic for a shared tenant" \
                "Hundreds of engineers share this one Infoblox tenant. \"$o\" will" \
                "collide with someone else's hosts and services." \
                "Use your corporate login or initials in config.env." ;;
  esac
}

# Looser than niosx_check_name: an unrenamed host really is called
# ZTP_<token>_<digits>, so underscores and dots have to be allowed. Still
# blocks the characters that would break a shell command, a regex or a filter.
niosx_check_label() {
  n=${1:-}; what=${2:-host name}
  [ -n "$n" ] || niosx_die "$what is empty"
  [ ${#n} -le 128 ] || niosx_die "$what is too long (${#n} chars, max 128): $n"
  case "$n" in
    *[!A-Za-z0-9._-]*)
      niosx_die "$what \"$n\" contains characters that are not allowed" \
                "Letters, digits, dot, hyphen and underscore only." ;;
  esac
}

# Windows editors (Notepad, and any editor set to CRLF) leave a carriage return
# at the end of every line. Sourced into bash it becomes part of the value, and
# the failure that follows looks like anything but a line-ending problem:
# ssh to "root@host\r", a qcow2 path that "does not exist", a POOL Proxmox has
# never heard of. Name it instead of letting it surface three steps later.
niosx_check_no_cr() {
  cr=$(printf '\r')
  for var in "$@"; do
    eval "val=\${$var:-}"
    # shellcheck disable=SC2154  # assigned by the eval above
    case "$val" in
      *"$cr"*)
        niosx_die "$var in config.env ends with a carriage return (CRLF line endings)" \
                  "The file was saved by a Windows editor. Fix it with:" \
                  "  sed -i 's/\\r\$//' config.env" \
                  "In WSL, edit it with nano or vi rather than Notepad." ;;
    esac
  done
}

# Both demo commands read only the hosts Terraform knows about. There is no
# VMID field. Custom names without the usual suffix appear in the full list.
# $1 is the VMID to keep (empty = all), $2 that VM's name if Proxmox told us.
niosx_inventory() {
  python3 - "${NIOSX_HOSTS_JSON:-$HERE/terraform/niosx_hosts.json}" "$1" "${2:-}" <<'PY'
import json, re, sys
path, one, vm_name = sys.argv[1:]
try:
    with open(path) as f:
        hosts = json.load(f)
    for name, host in hosts.items():
        services = host["services"]
        if not re.fullmatch(r"[A-Za-z0-9-]+", name) or not isinstance(services, list):
            raise ValueError
        if any(not re.fullmatch(r"[A-Za-z0-9_-]+", s) for s in services):
            raise ValueError
        suffix = name.rpartition("-")[2]
        if not one or name == vm_name or suffix == one:
            print(name, ",".join(services), sep="|")
except FileNotFoundError:
    pass
except (OSError, ValueError, TypeError, KeyError, AttributeError):
    sys.exit(1)
PY
}

# The Portal lists it with the others, and refuses it on every NIOS-X server.
niosx_check_services() {
  case ",$1," in
    *,orpheus,*) niosx_die "NIOS Grid Connector (orpheus) runs only on NIOS appliances, not on a NIOS-X server." "Leave it out." ;;
  esac
}

# LEFT_OFF in config.env lists VM IDs that are switched off on purpose.
niosx_left_off() {
  case " ${LEFT_OFF:-} " in *" $1 "*) return 0 ;; esac
  return 1
}

# Feed the header on stdin. Reject config-file escapes and never put KEY
# on curl's command line. Return the HTTP code on a separate last line.
niosx_get() {
  case "$KEY" in *[\"\\[:cntrl:]]*) return 1 ;; esac
  printf 'header = "Authorization: Token %s"\n' "$KEY" |
    curl -q -s -K - --connect-timeout 5 --max-time "${NIOSX_MAX_TIME:-15}" -w '\n%{http_code}' "$@"
}

# ---- which machine is which ----
# deploy writes a random build ID into the description of the VM it makes, and
# keeps it here with the VM's MAC address and the Proxmox it is on. A VMID or a
# name can be used again by another machine. This cannot.
NIOSX_BUILDS=${NIOSX_BUILDS_DIR:-$HOME/.config/niosx/builds}

niosx_build_save() {        # VMID ID NAME MAC HOST
  python3 -c '
import json, os, sys
folder, vmid = sys.argv[1:3]
os.umask(0o077); os.makedirs(folder, exist_ok=True)
path = os.path.join(folder, vmid + ".json")
with open(path + ".tmp", "w") as f:
    json.dump(dict(zip(("vmid", "build", "name", "mac", "host"), sys.argv[2:])), f)
os.replace(path + ".tmp", path)' "$NIOSX_BUILDS" "$@"
}

# Sets B_ID, B_NAME, B_MAC and B_HOST. All empty: nothing is on record.
niosx_build_load() {        # VMID
  local rec
  B_ID=""; B_NAME=""; B_MAC=""; B_HOST=""
  [ -e "$NIOSX_BUILDS/$1.json" ] || return 0
  rec=$(python3 -c '
import json, re, sys
d = json.load(open(sys.argv[1]))
want = dict(vmid=re.escape(sys.argv[2]), build="[0-9a-f]{32}", name="[A-Za-z0-9-]{1,63}", mac="([0-9a-f:]{17})?", host="([0-9a-f]{32})?")
assert all(re.fullmatch(r, d[k]) for k, r in want.items())
print("|".join(d[k] for k in ("build", "name", "mac", "host")))' "$NIOSX_BUILDS/$1.json" "$1" 2>/dev/null) ||
    { echo "!! the record of VM $1 is damaged: $NIOSX_BUILDS/$1.json" >&2; return 1; }
  IFS='|' read -r B_ID B_NAME B_MAC B_HOST <<REC
$rec
REC
}

# Bash for Proxmox that stops unless VM $1 is the one on record. It goes in front
# of every step that changes the VM, in the same script. Sets mac for that script.
# No grep -q here: it stops reading early, which fails the pipe, and then our own VM looks like a stranger's.
niosx_guard() {
  [ -n "$B_ID" ] || return 0
  cat <<GUARD
own=\$(qm config $1 2>/dev/null) || { echo "!! VM $1 does not exist" >&2; exit 9; }
mac=\$(printf '%s\n' "\$own" | sed -nE 's/^net0:.*virtio=([0-9A-Fa-f:]{17}).*/\1/p' | tr 'A-Z' 'a-z')
if ! printf '%s\n' "\$own" | grep -E '^description: .*Proxblox build $B_ID' >/dev/null ||
   [ "\$mac" != "${B_MAC:-\$mac}" ] || [ "\$(cat /etc/machine-id)" != "${B_HOST:-\$(cat /etc/machine-id)}" ]; then
  echo "!! VM $1 is not the machine this tool built. Left alone." >&2; exit 9
fi
GUARD
}

# Is VM $1 the one on record? Sets GUARD for the steps that follow. Without a
# record there is nothing to compare: the Hub app refuses (NIOSX_BUILD_REQUIRED),
# the typed command goes by seed and name as it always did.
niosx_own() {
  local own
  GUARD=""
  niosx_build_load "$1" || return 1
  if [ -z "$B_ID" ]; then
    [ -n "${NIOSX_BUILD_REQUIRED:-}" ] || return 0
    echo "!! VM $1 has no build ID on record here. Left alone." >&2; return 1
  fi
  own=$(printf '%s\n' "$(niosx_guard "$1")" 'echo "OWNED $mac $(cat /etc/machine-id)"' | ssh "$PVE" "$PVE_SUDO bash -s") || return 1
  read -r own B_MAC B_HOST <<OWN
$(printf '%s\n' "$own" | grep '^OWNED ' || true)
OWN
  [ "$own" = OWNED ] && [ -n "$B_HOST" ] || { echo "!! could not check which machine VM $1 is" >&2; return 1; }
  niosx_build_save "$1" "$B_ID" "$B_NAME" "$B_MAC" "$B_HOST" || return 1
  # shellcheck disable=SC2034  # used by the scripts that source this file
  GUARD=$(niosx_guard "$1")
}

# A number that is free on this Proxmox can be a machine of ours on another one.
niosx_same_host() {         # VMID, after niosx_build_load
  local now
  [ -n "$B_HOST" ] || return 0
  now=$(ssh "$PVE" "cat /etc/machine-id") || { echo "!! cannot ssh to $PVE" >&2; return 1; }
  [ "$now" = "$B_HOST" ] || { echo "!! VM $1 is on record on another Proxmox. Nothing changed." >&2; return 1; }
}

# Bash for Proxmox that writes the cloud-init seed. The instance ID stays the
# same, so writing it again without the token is no new first boot.
niosx_seed() {              # VMID NAME TOKEN ("" = without)
  cat <<SEED
umask 077
D=\$(mktemp -d /tmp/niosx-seed-$1.XXXXXX)
trap 'rm -rf "\$D"' EXIT; trap 'exit 1' HUP INT TERM
cat > "\$D/user-data" <<'YAML'
#cloud-config
$([ -z "$3" ] || printf 'host_setup:\n  jointoken: "%s"\n' "$3")
YAML
cat > "\$D/meta-data" <<'YAML'
instance-id: niosx-$1-$B_ID
local-hostname: $2
YAML
genisoimage -quiet -output "\$D/seed.iso" -volid cidata -joliet -rock "\$D/user-data" "\$D/meta-data"
mv -f "\$D/seed.iso" /var/lib/vz/template/iso/seed-niosx-$1.iso
SEED
}

# The join token is only read at first boot. Once the host has joined, write the
# seed again without it. Nothing to do when it is off already. Fails when it may still be there.
niosx_drop_token() {        # VMID NAME, after niosx_own
  local iso=/var/lib/vz/template/iso/seed-niosx-$1.iso
  [ -n "$GUARD" ] || return 0
  { echo 'set -eu'; printf '%s\n' "$GUARD" "[ -e $iso ] || exit 0" "has=0; grep -aq jointoken $iso || has=\$?" '[ "$has" != 1 ] || exit 0'
    niosx_seed "$1" "$2" ""; } | ssh "$PVE" "$PVE_SUDO bash -s" ||
    { echo "!! the join token is still on the seed disk of VM $1" >&2; return 1; }
}

# What a Portal list holds, as JSON on one line. Reads "body, newline, HTTP code". Nothing found
# comes back as a bare {}. Any other answer without a list is a failed look, not an empty one.
niosx_results() {
  python3 -c '
import json, sys
body, _, code = sys.stdin.read().rpartition("\n")
try:
    data = json.loads(body)
    rows = [] if data == {} else data["results"]
    assert code.strip() == "200" and isinstance(rows, list) and all(isinstance(r, dict) for r in rows)
except (ValueError, KeyError, TypeError, AssertionError):
    sys.exit(1)
print(json.dumps(rows))'
}

# The services on one Portal host: id|type|state|name|host ids, one per line.
# "services" also lists two of the platform's own per host. This does not, and
# it takes the bare pool id. Fails on anything but a clear answer.
niosx_services() {          # POOL
  NIOSX_MAX_TIME=40 niosx_get -G --data-urlencode "_filter=pool_id==\"$1\"" --data-urlencode "_limit=500" \
      "$CSP/api/infra/v1/detail_services" | niosx_results | python3 -c '
import json, sys
for s in json.load(sys.stdin):
    print("|".join([s["id"].rsplit("/", 1)[-1], s["service_type"], s.get("composite_state") or "?", s.get("name") or "?",
                    ",".join(h["id"].rsplit("/", 1)[-1] for h in s.get("hosts") or [])]))' 2>/dev/null
}
