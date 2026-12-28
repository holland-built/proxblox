#!/usr/bin/env bash
# Destroy one NIOS-X node: its services, its CSP host record, and its Proxmox VM.
#
#   ./teardown-niosx.sh <vmid> [--label NAME] [--dry-run]
#
# Read-only discovery first, then a typed confirmation, then journalled steps
# that are each safe to re-run. Deliberately handles ONE vmid: there is no
# --all, no ranges and no globs.
set -euo pipefail

usage() {
  cat <<'HELPEOF'
Destroy one NIOS-X node: services, Infoblox CSP host, and the Proxmox VM.

  ./niosx teardown <vmid> [--label NAME] [--dry-run]

  --label NAME   host name, if it is not <OWNER>-<VMID> (needed when the VM
                 is already gone and cannot be matched by MAC)
  --dry-run      show what would be destroyed, change nothing
  --confirm NAME non-interactive: NAME must equal the host name exactly
  --plan CODE    refuse if anything differs from what --dry-run showed with
                 that code (a retry may find less, never something else)
  -h, --help     this text

Never touches: the VMID counter (ids are never reused), the shared qcow2
image, or your join token file. There is no --all, by design.
HELPEOF
}

case "${1:-}" in -h|--help) usage; exit 0 ;; esac

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
CONFIG=${NIOSX_CONFIG:-$HERE/config.env}
[ -f "$CONFIG" ] || { echo "!! missing $CONFIG" >&2; exit 2; }
# shellcheck source=/dev/null
. "$CONFIG"
# shellcheck source=/dev/null
. "$HERE/scripts/lib.sh"
niosx_check_no_cr PVE OWNER
# shellcheck disable=SC2034  # read by niosx_die in lib.sh
NIOSX_DIE_CODE=2          # this script uses 2 for "refused before changing anything"

VMID=""; LABEL_OPT=""; DRY=0; CONFIRM_OPT=""; PLAN_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --label)   [ $# -ge 2 ] || { echo "!! --label needs a value" >&2; exit 2; }; LABEL_OPT=$2; shift 2 ;;
    --label=*) LABEL_OPT=${1#*=}; shift ;;
    --dry-run) DRY=1; shift ;;
    --confirm) [ $# -ge 2 ] || { echo "!! --confirm needs the exact host name" >&2; exit 2; }
               CONFIRM_OPT=$2; shift 2 ;;
    --confirm=*) CONFIRM_OPT=${1#*=}; shift ;;
    --plan=*)  PLAN_OPT=${1#*=}; shift ;;
    --plan)    [ $# -ge 2 ] || { echo "!! --plan needs the code from --dry-run" >&2; exit 2; }
               PLAN_OPT=$2; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    --all|--force|-y|--yes)
      echo "!! $1 is not supported. Tear down one VMID at a time, on purpose." >&2; exit 2 ;;
    -*)        echo "!! unknown option: $1" >&2; exit 2 ;;
    *)         [ -z "$VMID" ] && VMID=$1 || { echo "!! one VMID at a time" >&2; exit 2; }; shift ;;
  esac
done

[ -n "$VMID" ] || { usage; exit 2; }
case "$VMID" in ''|*[!0-9]*) echo "!! VMID must be a number (got '$VMID')" >&2; exit 2 ;; esac
# validate what the caller typed before it reaches a filter, a regex or a shell
[ -z "$LABEL_OPT" ] || niosx_check_label "$LABEL_OPT" "--label"
[ -z "$CONFIRM_OPT" ] || niosx_check_label "$CONFIRM_OPT" "--confirm"
: "${PVE:?set PVE in config.env}"
: "${OWNER:?set OWNER in config.env}"
case "$OWNER" in CHANGEME|"") echo "!! set a real OWNER in config.env" >&2; exit 2 ;; esac
for t in ssh curl python3 tofu; do
  command -v "$t" >/dev/null 2>&1 || { echo "!! missing required tool: $t" >&2; exit 2; }
done

TF=${NIOSX_TF_DIR:-$HERE/terraform}
SEC=${NIOSX_SECRETS:-$TF/secrets.auto.tfvars}
CSP=${CSP_URL:-https://csp.infoblox.com}
# One file, read by this script AND by Terraform: the override sets both.
JSON=${NIOSX_HOSTS_JSON:-$TF/niosx_hosts.json}
[ -z "${NIOSX_HOSTS_JSON:-}" ] || export TF_VAR_hosts_file="$NIOSX_HOSTS_JSON"
JOURNAL_DIR=${NIOSX_STATE_DIR:-$HOME/.config/niosx/teardown}
JOURNAL=$JOURNAL_DIR/$VMID.json

# A journal file only exists between the first destructive step and the last
# one, so finding one here means a previous teardown of this VMID was
# interrupted. Say what it recorded — every step below is safe to re-run.
J_LABEL=""; J_MAC=""; J_ID=""; J_POOL=""; J_PLAN=""; J_SERVICES=""; J_CONFIRM=""; J_BUILD=""; J_HOST=""
if [ -f "$JOURNAL" ]; then
  echo "!! a previous teardown of VMID $VMID did not finish" >&2
  python3 - "$JOURNAL" >&2 <<'PY'
import json, os, sys, time
path = sys.argv[1]
try:
    d = json.load(open(path))
except Exception:
    d = {}
print("   started : %s" % time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(path))))
for k in ("label", "pve", "mac", "csp_id", "pool"):
    if d.get(k):
        print("   %-8s: %s" % (k, d[k]))
print("   journal : %s" % path)
PY
  echo "   Continuing now finishes whatever is left; each step re-runs safely." >&2
  echo >&2
  IFS='|' read -r J_LABEL J_MAC J_ID J_POOL J_PLAN J_SERVICES J_CONFIRM J_BUILD J_HOST <<EOF1
$(python3 -c '
import json,sys
try: d=json.load(open(sys.argv[1]))
except Exception: d={}
print("|".join(str(d.get(k) or "") for k in ("label","mac","csp_id","pool","plan","services","confirm","build","host")))' "$JOURNAL")
EOF1
fi

KEY=$(sed -nE 's/^[[:space:]]*infoblox_api_key[[:space:]]*=[[:space:]]*"(.*)"[[:space:]]*$/\1/p' \
        "$SEC" 2>/dev/null | tail -1 | tr -d '\r' || true)
case "$KEY" in
  "") echo "!! no CSP API key in $SEC" >&2; exit 2 ;;
  REPLACE_WITH_CSP_API_KEY) echo "!! $SEC still has the placeholder" >&2; exit 2 ;;
  *.ibjt) echo "!! that is a JOIN TOKEN, not a CSP API key" >&2; exit 2 ;;
esac
rc=$(NIOSX_MAX_TIME=20 niosx_get -o /dev/null "$CSP/api/infra/v1/applications" | tail -n 1) || rc=000
[ "$rc" = "200" ] || { echo "!! CSP rejected the API key (HTTP $rc)" >&2; exit 2; }

# ---------------- phase 1: discover (read-only) ----------------
NAME_NOTE=""
VM_GONE=0
ssh -o BatchMode=yes -o ConnectTimeout=10 "$PVE" true >/dev/null 2>&1 \
  || { echo "!! cannot ssh to $PVE — refusing to guess whether VM $VMID exists" >&2; exit 2; }
# "Not here" on another Proxmox does not mean gone.
niosx_build_load "$VMID" || exit 2
if [ -z "$B_ID" ] && [ -n "$J_BUILD" ]; then            # only the journal still knows which machine it was
  B_ID=$J_BUILD; B_NAME=${J_LABEL:0:63}; B_MAC=$J_MAC; B_HOST=$J_HOST
  niosx_build_save "$VMID" "$B_ID" "$B_NAME" "$B_MAC" "$B_HOST"
elif [ "$B_ID|$B_HOST" != "$J_BUILD|$J_HOST" ]; then     # the journal is about another machine with this number
  J_LABEL=""; J_MAC=""; J_ID=""; J_POOL=""; J_PLAN=""; J_SERVICES=""; J_CONFIRM=""
fi
niosx_same_host "$VMID" || exit 2
if VMCONF=$(ssh "$PVE" "$PVE_SUDO qm config $VMID" 2>&1); then
  VM_NAME=$(printf '%s\n' "$VMCONF" | sed -n 's/^name: //p')
  MAC=$(printf '%s\n' "$VMCONF" | sed -nE 's/^net0:.*virtio=([0-9A-Fa-f:]{17}).*/\1/p' | tr 'A-Z' 'a-z')
  VM_LOCK=$(printf '%s\n' "$VMCONF" | sed -n 's/^lock: //p')
  VM_ISO=$(printf '%s\n' "$VMCONF" | sed -n 's/^ide2: //p')
  VM_STATUS=$(ssh "$PVE" "$PVE_SUDO qm status $VMID" 2>/dev/null | awk '{print $2}') || VM_STATUS=unknown
  [ -n "$MAC" ] || { echo "!! could not read a net0 MAC for VM $VMID — refusing" >&2; exit 2; }
  niosx_own "$VMID" || exit 2
  [ -z "$B_ID" ] || MAC=$B_MAC              # read together with the check of which machine it is
elif printf '%s' "$VMCONF" | grep -q 'does not exist'; then
  VM_GONE=1; VM_NAME=""; MAC=${B_MAC:-$J_MAC}; GUARD=""; VM_LOCK=""; VM_ISO=""; VM_STATUS="does not exist"
else
  echo "!! qm config $VMID failed on $PVE:" >&2; printf '   %s\n' "$VMCONF" >&2; exit 2
fi
[ -z "$VM_LOCK" ] || { echo "!! VM $VMID is locked ($VM_LOCK) — retry later" >&2; exit 2; }

if [ "$VM_GONE" = "0" ] && [ -n "$LABEL_OPT" ] && [ "$LABEL_OPT" != "$VM_NAME" ]; then
  echo "!! --label '$LABEL_OPT' does not match VM $VMID's name '$VM_NAME'." >&2
  echo "   --label is only for a VM that is already gone." >&2; exit 2
fi
if [ "$VM_GONE" = 1 ] && [ -z "$B_ID" ] && [ ! -f "$JOURNAL" ] && [ -n "${NIOSX_BUILD_REQUIRED:-}" ]; then
  echo "Nothing to tear down for VMID $VMID — no VM, and nothing on record here."; exit 0
fi
LABEL=${LABEL_OPT:-${VM_NAME:-${J_LABEL:-${B_NAME:-$OWNER-$VMID}}}}
niosx_check_label "$LABEL" "host name"

csp_lookup() {  # $1 = filter expression; prints ERR on any failure
  out=$(NIOSX_MAX_TIME=40 niosx_get -G \
        --data-urlencode "_filter=$1" "$CSP/api/infra/v1/detail_hosts" 2>/dev/null) || { printf 'ERR'; return 0; }
  printf '%s' "$out" | niosx_results | python3 -c '
import sys,json
r=json.load(sys.stdin)
h=r[0] if r else {}
US="\x1f"
print(US.join([str(len(r)), h.get("id") or "", h.get("display_name") or "",
               ((h.get("pool") or {}).get("pool_id") or ""), h.get("ip_address") or ""]))
' 2>/dev/null || printf 'ERR'
}

if [ -n "$MAC" ]; then MATCH=$(csp_lookup "mac_address==\"$MAC\"")
else                   MATCH=$(csp_lookup "display_name==\"$LABEL\""); fi
case "$MATCH" in
  ERR|"") echo "!! CSP lookup failed — refusing to assume this host is unregistered." >&2; exit 2 ;;
esac
IFS=$(printf '\037') read -r N_MATCH CSP_ID CSP_NAME CSP_POOL CSP_IP <<EOF2
$MATCH
EOF2
case "${N_MATCH:-}" in ''|*[!0-9]*) echo "!! unreadable CSP response — refusing." >&2; exit 2 ;; esac
[ "$N_MATCH" -le 1 ] || { echo "!! $N_MATCH CSP hosts matched — ambiguous, refusing. Clean up in the Portal." >&2; exit 2; }
if [ "$N_MATCH" = "1" ]; then
  [ -n "$CSP_ID" ] && [ -n "$CSP_NAME" ] && [ -n "$CSP_POOL" ] \
    || { echo "!! incomplete CSP record (id/name/pool missing) — refusing." >&2; exit 2; }
fi

# ---------------- phase 2: refuse on any mismatch ----------------
if [ "$N_MATCH" = "1" ]; then
  # Matched by MAC => identity is proven; a differing display name is cosmetic
  # (renamed in the Portal, or deployed before the naming convention). Show both
  # names in the confirmation and require the Portal name to be typed.
  if [ "$VM_GONE" = "0" ] && [ -n "$VM_NAME" ] && [ "$VM_NAME" != "$CSP_NAME" ]; then
    NAME_NOTE="   NOTE: Proxmox calls it '$VM_NAME', the Portal calls it '$CSP_NAME' (matched by MAC)."
  fi
  # add-services.sh keys niosx_hosts.json and the Terraform resources by the
  # CSP display name, so that is the authoritative label once we have a match.
  if [ -z "$LABEL_OPT" ] && [ -n "$CSP_NAME" ]; then LABEL=$CSP_NAME; niosx_check_label "$LABEL" "Portal host name"; fi
  if [ -z "$MAC" ]; then                    # by name only
    [ "$CSP_NAME" = "$LABEL" ] || { echo "!! name-only match '$CSP_NAME' != '$LABEL'. Nothing done." >&2; exit 2; }
    case "$CSP_NAME" in
      "$OWNER"-*) : ;;
      *) echo "!! '$CSP_NAME' does not start with '$OWNER-' — refusing to delete a host that may not be yours." >&2; exit 2 ;;
    esac
  fi
fi

# The services are on record under the name they were started with. The host may
# have another one in the Portal, so find that record by the pool.
AGAIN=0
if [ -n "$J_LABEL" ] && [ "$MAC" = "$J_MAC" ]; then LABEL=$J_LABEL; AGAIN=1
elif [ "$N_MATCH" = 1 ] && [ -z "$LABEL_OPT" ]; then
  BY_POOL=$(python3 -c '
import json,sys
try: d=json.load(open(sys.argv[1]))
except Exception: d={}
found=[k for k,v in d.items() if v.get("pool_id")==sys.argv[2]]
print(found[0] if len(found)==1 else "")' "$JSON" "infra/pool/$CSP_POOL" 2>/dev/null || true)
  if [ -n "$BY_POOL" ]; then LABEL=$BY_POOL; niosx_check_label "$LABEL" "name on record"; fi
fi

JSON_POOL=$(python3 -c '
import json,sys
try: d=json.load(open(sys.argv[1]))
except Exception: d={}
print((d.get(sys.argv[2]) or {}).get("pool_id",""))' "$JSON" "$LABEL" 2>/dev/null || true)
if [ -n "$JSON_POOL" ] && [ -n "$CSP_POOL" ] && [ "$JSON_POOL" != "infra/pool/$CSP_POOL" ]; then
  echo "!! local record ($JSON_POOL) disagrees with Portal (infra/pool/$CSP_POOL). Nothing done." >&2; exit 2
fi

if ! STATE_ALL=$(cd "$TF" && tofu state list 2>&1); then
  echo "!! could not read Terraform state — refusing:" >&2; printf '   %s\n' "$STATE_ALL" >&2; exit 2
fi
STATE_RES=$(printf '%s\n' "$STATE_ALL" | grep -E "^bloxone_infra_service\.svc\[\"$LABEL-[A-Za-z0-9_]+\"\]$" || true)

# The same ones as "address id". A name can be used again, an ID cannot.
OWNED=$(cd "$TF" && tofu state pull 2>/dev/null | python3 -c '
import json,sys
wanted=sys.argv[1].splitlines()
for r in json.loads(sys.stdin.read().strip() or "{}").get("resources") or []:
    for i in r.get("instances") or []:
        address="%s.svc[\"%s\"]" % (r.get("type"), i.get("index_key"))
        if address in wanted: print(address, i["attributes"]["id"].rsplit("/",1)[-1])' "$STATE_RES") ||
  { echo "!! could not read Terraform state — refusing" >&2; exit 2; }

# What the Portal itself says runs on this host. Anything that is not ours would
# be left behind, or was put there by somebody: stop. (Built before build IDs: as before.)
SERVICE_IDS=""
if [ -n "$B_ID" ] && [ "$N_MATCH" = 1 ]; then
  LIVE=$(niosx_services "$CSP_POOL") || { echo "!! CSP lookup failed for the services of this host — refusing." >&2; exit 2; }
  STRANGE=$(cd "$TF" && tofu state pull 2>/dev/null | python3 -c '
import json,sys
label,host,live,before=sys.argv[1:]
ours=set(before.split())        # an earlier try took these out of the state already
for r in json.load(sys.stdin).get("resources") or []:
    for i in r.get("instances") or []:
        if r.get("type")=="bloxone_infra_service" and (i["attributes"].get("tags") or {}).get("host")==label:
            ours.add(i["attributes"]["id"].rsplit("/",1)[-1])
for line in live.splitlines():
    id_,_,_,name,hosts=line.split("|")
    if id_ not in ours or set(filter(None,hosts.split(",")))-{host}: print(name)' "$LABEL" "${CSP_ID##*/}" "$LIVE" "$J_SERVICES") ||
    { echo "!! could not compare the services with Terraform state — refusing" >&2; exit 2; }
  if [ -n "$STRANGE" ]; then
    echo "!! this host runs services that were not started from here. Nothing removed:" >&2
    printf '%s\n' "$STRANGE" | sed 's/^/   /' >&2; exit 2
  fi
  SERVICE_IDS=$(printf '%s\n' "$LIVE" | cut -d'|' -f1 | sort | tr '\n' ' ')
fi
# In a retry only what that removal had on its list goes, or what runs on this very host.
# Anything else belongs to a newer host that got the same name.
if [ "$AGAIN" = 1 ]; then
  STAYS=$(printf '%s\n' "$STATE_RES" | sed '/^$/d')
  STATE_RES=""; MINE=""
  while read -r address id; do
    case " $J_SERVICES $SERVICE_IDS " in *" ${id:-none} "*) ;; *) continue ;; esac
    STATE_RES=$STATE_RES${STATE_RES:+$'\n'}$address; MINE=$MINE${MINE:+$'\n'}"$address $id"
    STAYS=$(printf '%s\n' "$STAYS" | grep -vxF -- "$address" || true)
  done <<EOF4
$OWNED
EOF4
  OWNED=$MINE
  [ -z "$STAYS" ] || echo ">> left alone, of a newer host with this name: $(printf '%s\n' "$STAYS" | sed 's/.*\["//; s/"\]$//' | paste -sd ' ' -)"
fi
PLAN=$(python3 -c 'import hashlib,sys; print(hashlib.sha256("|".join(sys.argv[1:]).encode()).hexdigest()[:32])' \
         "$VMID" "$B_ID" "$B_HOST" "$MAC" "$VM_GONE" "$CSP_ID" "$CSP_POOL" "$CSP_NAME" "$SERVICE_IDS" "$STATE_RES")

if [ "${NIOSX_ONLY_OFF:-}" = 1 ] && [ "$VM_GONE" = 0 ] && [ "$VM_STATUS" != stopped ]; then
  echo "!! machine is no longer stopped" >&2
  exit 3
fi

# nothing to do at all? (With a record or a journal the seed disk may still be there.)
if [ "$VM_GONE" = "1" ] && [ "$N_MATCH" = "0" ] && [ -z "$STATE_RES" ] && [ -z "$JSON_POOL" ] &&
   [ -z "$B_ID" ] && [ ! -f "$JOURNAL" ]; then
  echo "Nothing to tear down for VMID $VMID / '$LABEL' — no VM, no Portal host, no services."
  echo "If a seed ISO might remain: ssh $PVE $PVE_SUDO rm -f /var/lib/vz/template/iso/seed-niosx-$VMID.iso"
  exit 0
fi

# on the name-only path require local evidence this host is ours
if [ "$N_MATCH" = 1 ] && [ -z "$MAC" ] && [ -z "$LABEL_OPT" ] && [ -z "$JSON_POOL" ] && [ -z "$STATE_RES" ]; then
  echo "!! VM $VMID is gone and nothing local ties '$LABEL' to you." >&2
  echo "   Refusing to delete a Portal host on a name guess. Pass --label if you are sure." >&2
  exit 2
fi

# ---------------- confirmation ----------------
echo
echo "About to PERMANENTLY destroy — this cannot be undone."
echo
printf '  Proxmox   VM %s  "%s"  %s\n' "$VMID" "${VM_NAME:-<gone>}" "$VM_STATUS"
[ -n "$MAC" ] && printf '            MAC %s   seed %s\n' "$MAC" "${VM_ISO:-none}"
if [ "$N_MATCH" = "1" ]; then
  printf '  Portal    host "%s"  ip %s\n' "$CSP_NAME" "${CSP_IP:-?}"
  printf '            id %s\n' "$CSP_ID"
  [ -z "${NAME_NOTE:-}" ] || printf '%s\n' "$NAME_NOTE"
else
  printf '  Portal    not registered (nothing to delete)\n'
fi
if [ -n "$STATE_RES" ]; then
  echo "  Services  managed by you -> stopped and removed:"
  printf '%s\n' "$STATE_RES" | sed 's/^/              /' 
else
  echo "  Services  none of yours in Terraform state"
fi
echo "  Secrets   seed ISO for $VMID on the Proxmox host -> deleted"
echo
echo "  VMID $VMID is retired; the next deploy will NOT reuse it."
case "$STATE_RES" in *dhcp*) echo "  WARNING: this host serves DHCP — clients will lose leases." ;; esac
echo
echo "  Code      $PLAN"
if [ "$DRY" = "1" ]; then echo "(--dry-run: nothing changed)"; exit 0; fi
if [ -n "$CONFIRM_OPT" ]; then
  typed=$CONFIRM_OPT                       # non-interactive, but still double-keyed:
                                           # the exact host name must be given
else
  [ -r /dev/tty ] || { echo "!! confirmation needs a terminal, or pass --confirm '<host name>'" >&2; exit 2; }
  printf 'Type the host name exactly to continue: '
  read -r typed < /dev/tty || typed=""
fi
RETRY=0
if [ -n "$PLAN_OPT" ] && [ "$PLAN_OPT" != "$PLAN" ]; then
  # A removal that stopped part way finds less than the preview showed. Never something else.
  same=1
  [ "$PLAN_OPT" = "$J_PLAN" ] && [ "$typed" = "$J_CONFIRM" ] && [ "$MAC" = "$J_MAC" ] || same=0
  case "$CSP_ID" in   ""|"$J_ID") ;;   *) same=0 ;; esac
  case "$CSP_POOL" in ""|"$J_POOL") ;; *) same=0 ;; esac
  for id in $SERVICE_IDS; do case " $J_SERVICES " in *" $id "*) ;; *) same=0 ;; esac; done
  [ "$same" = 1 ] || { echo "!! this is not what the preview showed. Nothing changed." >&2; exit 2; }
  RETRY=1
fi
[ "$RETRY" = 1 ] || [ "$typed" = "${CSP_NAME:-$LABEL}" ] || { echo "Aborted — nothing changed." >&2; exit 2; }

# ---------------- phase 3: execute (journalled, each step re-runnable) ----------------
mkdir -p "$JOURNAL_DIR"; chmod 700 "$JOURNAL_DIR" 2>/dev/null || true
ALL_IDS=$({ printf '%s\n' "$SERVICE_IDS" | tr ' ' '\n'; printf '%s\n' "$OWNED" | cut -d' ' -f2
            [ "$AGAIN" = 0 ] || printf '%s\n' "$J_SERVICES" | tr ' ' '\n'; } | sed '/^$/d' | sort -u | paste -sd ' ' -)
[ "$RETRY" = 1 ] || python3 -c '
import json,sys
json.dump(dict(zip(["vmid","pve","label","mac","csp_id","pool","plan","services","confirm","build","host"],sys.argv[2:])), open(sys.argv[1],"w"), indent=2)
' "$JOURNAL" "$VMID" "$PVE" "$LABEL" "$MAC" "$CSP_ID" "$CSP_POOL" "$PLAN" "$ALL_IDS" "$typed" "$B_ID" "$B_HOST"
# The saved plan holds the API key: a private folder of its own, gone at any exit.
TDPLAN=$(mktemp -d "${TMPDIR:-/tmp}/niosx-plan.XXXXXX")
trap 'rm -rf "$TDPLAN"' EXIT; trap 'exit 1' HUP INT TERM

# Every step on the VM starts with the check that it is still the same machine,
# in the same script and with our own allocation locked out.
on_vm() {
  { printf '%s\n' 'set -eu' 'mkdir -p /etc/niosx; exec 9>/etc/niosx/.vmid.lock; flock 9' "$GUARD"; cat; } | ssh "$PVE" "$PVE_SUDO bash -s"
}
# For a removal that is only meant for a machine that is off: is it still? Asked again right before each thing that goes.
still_off() {
  if [ "${NIOSX_ONLY_OFF:-}" != 1 ] || [ "$VM_GONE" = 1 ]; then return 0; fi
  echo "qm status $VMID | grep -q stopped" | on_vm || { echo "!! machine is no longer stopped$1" >&2; exit 3; }
}

# A. services — scoped apply; refuse if the plan touches anything else
if [ -n "$STATE_RES" ] || { [ -n "$JSON_POOL" ] && [ "$AGAIN" = 0 ]; }; then
  echo ">> removing services for $LABEL"
  # exact set of resource addresses this teardown is allowed to delete
  EXPECT=""
  [ "$AGAIN" = 1 ] || EXPECT=$(python3 -c '
import json,sys
label=sys.argv[2]
try: d=json.load(open(sys.argv[1]))
except Exception: d={}
svcs=(d.get(label) or {}).get("services") or []
print("\n".join("bloxone_infra_service.svc[\"%s-%s\"]" % (label,s) for s in svcs))' "$JSON" "$LABEL")
  # anything already in state for this label must also be covered
  EXPECT=$(printf '%s\n%s\n' "$EXPECT" "$STATE_RES" | sed '/^$/d' | sort -u)
  [ -f "$JSON" ] || printf '{}\n' > "$JSON"
  [ -f "$JSON.bak" ] || cp "$JSON" "$JSON.bak"
  trap 'if [ -f "$JSON.bak" ]; then mv "$JSON.bak" "$JSON"; echo "!! aborted — $JSON restored" >&2; fi; rm -rf "$TDPLAN"' EXIT
  python3 -c '
import json,sys
p,label,gone=sys.argv[1],sys.argv[2],sys.argv[3].splitlines()
d=json.load(open(p)); host=d.pop(label,None) or {}
left=[s for s in host.get("services") or [] if "bloxone_infra_service.svc[\"%s-%s\"]" % (label,s) not in gone]
if left: d[label]=dict(host,services=left)
json.dump(d,open(p,"w"),indent=2); open(p,"a").write("\n")' "$JSON" "$LABEL" "$EXPECT"
  cd "$TF"
  if ! tofu plan -input=false -out="$TDPLAN/td.plan" >/dev/null 2>&1; then
    mv "$JSON.bak" "$JSON"; echo "!! tofu plan failed — JSON restored, nothing changed" >&2; exit 3
  fi
  if ! BAD=$(tofu show -json "$TDPLAN/td.plan" | python3 -c '
import sys,json
label=sys.argv[1]
expect=set(a for a in sys.argv[2].split("\n") if a)
d=json.load(sys.stdin)
bad=[]
seen=set()
for c in d.get("resource_changes",[]):
    acts=(c.get("change") or {}).get("actions") or []
    if acts==["no-op"]: continue
    addr=c.get("address","")
    before=(c.get("change") or {}).get("before") or {}
    ok = (acts==["delete"] and c.get("type")=="bloxone_infra_service"
          and addr in expect
          and (before.get("tags") or {}).get("host")==label)
    if ok: seen.add(addr)
    else:  bad.append(addr+" "+",".join(acts))
for missing in sorted(expect-seen):
    bad.append(missing+" EXPECTED-BUT-NOT-PLANNED")
print("\n".join(bad))' "$LABEL" "$EXPECT"); then
    echo "!! could not inspect the plan — refusing" >&2; exit 3
  fi
  if [ -n "$BAD" ]; then
    mv "$JSON.bak" "$JSON"
    echo "!! plan would touch more than $LABEL's services — refusing:" >&2
    printf '%s\n' "$BAD" | sed 's/^/   /' >&2
    echo "   Run 'tofu plan' yourself; your state has drifted." >&2; exit 3
  fi
  trap 'rm -rf "$TDPLAN"' EXIT
  if ! (still_off ""); then mv "$JSON.bak" "$JSON"; exit 3; fi
  if ! tofu apply -input=false "$TDPLAN/td.plan"; then
    echo "!! tofu apply failed part-way. $JSON already has $LABEL removed —" >&2
    echo "   re-run this teardown to finish, or run 'tofu plan' in $TF" >&2
    exit 3
  fi
  rm -f "$JSON.bak"
  cd "$HERE"
fi

if [ -n "$B_ID" ] && [ -n "$CSP_ID" ]; then
  for _ in 1 2 3 4 5 6; do
    LEFT=$(niosx_services "$CSP_POOL") || { echo "!! CSP lookup failed — stopped before touching the VM" >&2; exit 3; }
    [ -n "$LEFT" ] || break
    sleep "${NIOSX_POLL:-5}"
  done
  [ -z "$LEFT" ] || { echo "!! services are still on this host — stopped before touching the VM" >&2; exit 3; }
fi

# B. stop the VM BEFORE deleting the CSP record, so it cannot re-enrol
if [ "$VM_GONE" = "0" ] && [ "$VM_STATUS" != "stopped" ]; then
  echo ">> stopping VM $VMID"
  on_vm <<EOF || { echo "!! VM did not stop; nothing deleted in the Portal" >&2; exit 3; }
qm stop $VMID --timeout 60 >/dev/null 2>&1 || true
for i in \$(seq 1 30); do qm status $VMID | grep -q stopped && exit 0; sleep 2; done; exit 1
EOF
fi

still_off " after its services went"

# C. delete the CSP host
if [ -n "$CSP_ID" ]; then
  if [ -n "$B_ID" ]; then                   # still the same one, right before it goes?
    IFS=$(printf '\037') read -r n id _ pool _ <<EOF3
$(csp_lookup "mac_address==\"$MAC\"")
EOF3
    [ "$n|$id|$pool" = "1|$CSP_ID|$CSP_POOL" ] || { echo "!! the Portal host is not what the preview showed — left alone; VM is stopped but intact" >&2; exit 3; }
  fi
  code=$(NIOSX_MAX_TIME=40 niosx_get -o /dev/null -X DELETE "$CSP/api/infra/v1/hosts/$CSP_ID" | tail -n 1) || code=000
  case "$code" in
    204|200|404) echo ">> CSP host removed (HTTP $code)" ;;
    *) echo "!! failed to delete CSP host (HTTP $code); VM is stopped but intact" >&2; exit 3 ;;
  esac
fi

# D. destroy the VM
if [ "$VM_GONE" = "0" ]; then
  echo ">> destroying VM $VMID"
  echo "qm destroy $VMID --purge --destroy-unreferenced-disks 1 >/dev/null" | on_vm \
    || { echo "!! qm destroy failed — run it by hand on $PVE" >&2; exit 3; }
fi

# E. secrets: the seed carries the join token. Our VM is gone by now, so one with
# this number is a newer one, and the seed is its own. Making a VM takes the same lock.
# shellcheck disable=SC2087   # deliberate: the VMID is expanded locally
if ! ssh "$PVE" "$PVE_SUDO bash -s" <<EOF
set -eu
mkdir -p /etc/niosx; exec 9>/etc/niosx/.vmid.lock; flock 9
if said=\$(qm status $VMID 2>&1); then echo ">> VM $VMID is a new machine by now; its seed is left alone"; exit 0; fi
case "\$said" in *"does not exist"*) ;; *) echo "!! could not ask Proxmox about VM $VMID: \$said" >&2; exit 1 ;; esac
rm -f /var/lib/vz/template/iso/seed-niosx-$VMID.iso
rm -rf /tmp/niosx-seed-$VMID /tmp/niosx-seed-$VMID.*
test ! -e /var/lib/vz/template/iso/seed-niosx-$VMID.iso
EOF
then
  echo "!! could not remove the seed for $VMID — IT CONTAINS YOUR JOIN TOKEN." >&2
  echo "   Run: ssh $PVE $PVE_SUDO bash -c 'rm -f /var/lib/vz/template/iso/seed-niosx-$VMID.iso; rm -rf /tmp/niosx-seed-$VMID'" >&2
  exit 3
fi

# raise the never-reuse counter so a pinned VMID is retired too (monotonic)
ssh "$PVE" "$PVE_SUDO bash -c 'mkdir -p /etc/niosx; exec 9>/etc/niosx/.vmid.lock; flock 9; l=\$(cat /etc/niosx/last_vmid 2>/dev/null || echo 200); [ \"\$l\" -ge $VMID ] || echo $VMID > /etc/niosx/last_vmid'" >/dev/null 2>&1 || true

rm -f "$NIOSX_BUILDS/$VMID.json" "$JOURNAL"
echo
echo ">> DONE. $LABEL is gone from Proxmox and the Portal. VMID $VMID will not be reused."
