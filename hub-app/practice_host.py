"""Practice mode's Proxmox, and the server side of its Portal. The real scripts run; ssh, curl and tofu end up here."""
import hashlib, json, os, re, sys, time
from pathlib import Path

CONFIG = Path(os.environ.get("NIOSX_CONFIG", "config.env"))
STORE, BUILDS = CONFIG.with_name("machines.json"), CONFIG.with_name("builds")
HERE = hashlib.md5(b"practice").hexdigest()         # which Proxmox this is
PAUSE = float(os.environ.get("PROXBLOX_PRACTICE_PAUSE") or 1)
SERVICES = "dfp dns dhcp cdc anycast orpheus msad authn ntp discovery dgw".split()
APPLIED = 'bloxone_infra_service.svc["%s"]'


def owner():
    return re.search(r"^OWNER=(.*)$", CONFIG.read_text(), re.M).group(1)


def host_id(number):
    return str(number - 250 if number > 250 else number + 1000)


def machine(number, name, services, status="running", **more):
    return dict(dict(id=number, name=name, mac="02:00:5e:00:53:%02x" % (number % 256), ip="192.0.2.%d" % (number - 220 if number > 220 else number),
                     status=status, services=services, disk=True, seed=True, portal=name, started=0,
                     build=hashlib.md5(name.encode()).hexdigest()), **more)


def load():
    if STORE.exists():
        return json.loads(STORE.read_text())
    me = owner()
    return dict(last=254, machines=[machine(251, me + "-251", ["dns"], build=""), machine(253, me + "-253", ["dns", "dhcp"], "stopped"),
                                    machine(254, me + "-254", ["dhcp"]), machine(249, me + "-249", ["dns"], "stopped"),
                                    machine(207, me + "-207", ["dns", "dhcp"], "stopped", build=""),
                                    machine(208, me + "-208", ["dhcp"], "stopped")])


def save(state):
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(STORE)


def seed():
    """The practice hosts were built earlier, so they are on record too. All but the first, which came from outside the app."""
    path = Path(os.environ["NIOSX_HOSTS_JSON"])
    if not STORE.exists():
        state = load()
        save(state)
        path.write_text(json.dumps({m["name"]: dict(pool_id="infra/pool/p%d" % m["id"], services=m["services"])
                                    for m in state["machines"]}, indent=2) + "\n")
        BUILDS.mkdir(exist_ok=True)
        for m in state["machines"]:
            if m["build"]:
                (BUILDS / ("%d.json" % m["id"])).write_text(json.dumps(dict(vmid=str(m["id"]), build=m["build"], name=m["name"], mac=m["mac"], host=HERE)))


def in_portal(m):
    """The name in the Portal, or nothing before it has joined."""
    if m["portal"]:
        return m["portal"]
    joined = m["status"] == "running" and m["seed"] and time.time() > m["started"] + 4 * PAUSE
    return "ZTP_practice_%d" % m["id"] if joined else ""


def hosts():
    for m in load()["machines"]:
        name = in_portal(m)
        if name:
            days = 61 if m["id"] == 249 else 105
            last = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400)) if m["status"] == "stopped" else None
            yield dict(id=host_id(m["id"]), legacy_id=host_id(m["id"]), disconnected_at=last, display_name=name, ip_address=m["ip"], mac_address=m["mac"],
                       composite_status="online" if m["status"] == "running" else "offline",
                       pool=dict(pool_id="p%d" % m["id"]), services=m["services"])


# ---- ssh: Proxmox ----
def ssh(args):
    command = args[-1] if "--" not in args else " ".join(args[args.index("--") - 1:])
    script = sys.stdin.read() if "bash -s" in command else ""
    text = script or command
    state = load()
    machines = state["machines"]

    def found(pattern):
        match = re.search(pattern + r" (\d+)", text)
        return next((m for m in machines if match and m["id"] == int(match[1])), None)

    if "machine-id" in text and "qm config" not in text:
        print(HERE)
        return 0
    guard = re.search(r"Proxblox build ([0-9a-f]{32})' ", text)
    if guard:                       # the script starts with the check that this is the right machine
        m = found("qm config")
        if not m or m["build"] != guard[1]:
            print("!! VM %s" % ("is not the machine this tool built. Left alone." if m else "does not exist"), file=sys.stderr)
            return 9
        if "echo \"OWNED" in text:
            print("OWNED %s %s" % (m["mac"], HERE))
            return 0

    if "last_vmid" in text and "printf" in text and "qemu-server" not in text:
        state["last"] += 1
        save(state)
        print(state["last"])
    elif "qemu-server" in text:
        for m in machines:
            print("  %-6s %-22s %-18s %s disk:64 build:%s" % (m["id"], m["name"], m["mac"], m["status"], m["build"]))
        print("  next VMID: %d" % (state["last"] + 1))
    elif "niosx probe" in text:
        print("OK ready to build")
    elif "ls -1v" in text:
        print("/var/lib/vz/template/qcow/NIOS-X_practice.qcow2")
    elif "qm create" in text:
        time.sleep(PAUSE)
        number, name = re.search(r'qm create (\d+) --name "([^"]+)"', text).groups()
        machines.append(machine(int(number), name, [], "stopped", disk=False, seed=False, portal="", build=re.search(r"Proxblox build (\w+)", text)[1]))
        save(state)
    elif "qm importdisk" in text:
        time.sleep(2 * PAUSE)
        found("qm importdisk")["disk"] = True
        save(state)
    elif "genisoimage" in text:
        found("qm set" if "qm set" in text else "qm config")["seed"] = True
        save(state)
    elif "qm config" in text and not guard:
        m = found("qm config")
        if not m:
            print("Configuration file 'nodes/pve-lab/qemu-server/x.conf' does not exist", file=sys.stderr)
            return 2
        print("name: " + m["name"])
        if m["disk"]:
            print("scsi0: local-zfs:vm-%d-disk-0,size=64G" % m["id"])
        if m["seed"]:
            print("ide2: local:iso/seed-niosx-%d.iso,media=cdrom" % m["id"])
        print("net0: virtio=%s,bridge=vmbr0" % m["mac"])
        print("description: Proxblox build " + m["build"])
    elif "qm start" in text:
        found("qm start").update(status="running", started=time.time())
        save(state)
    elif "qm stop" in text:
        found("qm stop")["status"] = "stopped"
        save(state)
    elif "qm destroy" in text:
        time.sleep(PAUSE)
        machines.remove(found("qm destroy"))
        save(state)
    elif "is a new machine by now" in text:      # the seed of a machine that is gone
        pass
    elif "grep -q stopped" in text and "for i in" not in text:
        return 0 if found("qm status")["status"] == "stopped" else 1
    elif "qm status" in text and "for i in" not in text:
        m = found("qm status")
        if not m:
            return 2
        print("status: " + m["status"])
    return 0


# ---- curl: the servers in the Portal ----
def curl(args):
    url = next(a for a in args if a.startswith("https://"))
    query = " ".join(args)
    method = args[args.index("-X") + 1] if "-X" in args else "GET"
    code, body = 200, {}
    if url.endswith("/applications"):
        body = dict(results=dict(applications=SERVICES))
    elif "/detail_hosts" in url:
        want = re.search(r'_filter=(\w+)=="([^"]*)"', query)
        rows = [h for h in hosts() if not want or h.get(want[1]) == want[2]]
        body = dict(results=rows) if rows else {}
    elif "/detail_services" in url:
        want = re.search(r'pool_id=="([^"]*)"', query)[1]
        body = dict(results=[dict(id="s-%s-%s" % (h["display_name"], s), name="%s-%s" % (h["display_name"], s), service_type=s,
                                  composite_state="started" if h["composite_status"] == "online" else "stopped", hosts=[dict(id=h["id"])])
                             for h in hosts() if h["pool"]["pool_id"] == want for s in h["services"]])
    elif url.endswith("/services"):
        body = dict(results=[dict(name="%s-%s" % (h["display_name"], s), service_type=s, configs=[dict(host_id="infra/host/" + h["id"])])
                             for h in hosts() for s in h["services"]])
    elif "/hosts/" in url:
        state = load()
        m = next((m for m in state["machines"] if host_id(m["id"]) == url.rpartition("/")[2]), None)
        if not m:
            code = 404
        else:
            m["portal"] = json.loads(args[args.index("-d") + 1])["display_name"] if method == "PUT" else ""
            save(state)
    written = args[args.index("-w") + 1].replace("\\n", "\n").replace("%{http_code}", str(code)) if "-w" in args else ""
    print(("" if "/dev/null" in args else json.dumps(body)) + written, end="")
    return 0


# ---- tofu: starts and stops services ----
def tofu(args):
    state = load()
    try:
        wanted = json.loads(Path(os.environ["NIOSX_HOSTS_JSON"]).read_text())
    except FileNotFoundError:
        wanted = {}
    running = {(m["name"], s) for m in state["machines"] for s in m["services"]}
    after = {(name, s) for name, host in wanted.items() for s in host["services"]}
    if args[:2] == ["state", "list"]:
        print("\n".join(sorted(APPLIED % "-".join(pair) for pair in running)))
    elif args[:2] == ["state", "pull"]:
        print(json.dumps(dict(resources=[dict(type="bloxone_infra_service", instances=[
            dict(index_key="%s-%s" % pair, attributes=dict(id="infra/service/s-%s-%s" % pair, tags=dict(host=pair[0]))) for pair in sorted(running)])])))
    elif args[0] == "plan":
        Path(next(a[5:] for a in args if a.startswith("-out="))).write_text(json.dumps(dict(resource_changes=[
            dict(address=APPLIED % "-".join(pair), type="bloxone_infra_service",
                 change=dict(actions=["delete" if pair in running else "create"], before=dict(tags=dict(host=pair[0]))))
            for pair in sorted(running ^ after)])))
    elif args[0] == "show":
        print(Path(args[-1]).read_text())
    elif args[0] == "apply":
        time.sleep(PAUSE)
        for m in state["machines"]:
            m["services"] = [s for s in SERVICES if (m["name"], s) in after]
        save(state)
    return 0


# ---- ssh-keyscan: which machine answers ----
def keyscan(args):
    print(args[-1] + " ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHByYWN0aWNlIG1vZGUuLi4uLi4uLi4uLi4uLi4uLi4u")
    return 0


if __name__ == "__main__":
    sys.exit(dict(ssh=ssh, curl=curl, tofu=tofu, keyscan=keyscan)[sys.argv[1]](sys.argv[2:]))
