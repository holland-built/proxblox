#!/usr/bin/env python3
"""A pretend Proxmox and Portal that really run what the scripts send. tests/stubs only record it.

make(folder) puts ssh, qm, curl, tofu and the rest in folder/bin. Everything they know is in files under
folder, so a test can change the world between two steps: folder/before/<program>-<command> is run first.
"""
import fcntl, json, os, re, subprocess, sys, time
from pathlib import Path

NAMES = "ssh ssh-keyscan curl tofu qm genisoimage flock zfs sudo pvesm rsync".split()
KEY = "AAAAC3NzaC1lZDI1NTE5AAAAIM" + "0" * 42        # not a real key
PATHS = {"/etc/niosx": "etc", "/etc/machine-id": "machine-id", "/etc/pve": "pve", "/var/lib/vz": "vz", "/tmp/niosx-seed": "tmp/niosx-seed",
         "/sys/class/net": "net"}


def make(folder):
    folder = Path(folder)
    for name in ("bin", "etc", "vz/template/iso", "vz/template/qcow", "tmp", "pve/qemu-server", "net/vmbr0", "before"):
        (folder / name).mkdir(parents=True)
    for name in NAMES:
        path = folder / "bin" / name
        path.write_text('#!/bin/sh\nexec "%s" -I -S "%s" "%s" %s "$@"\n' % (sys.executable, Path(__file__).resolve(), folder, name))
        path.chmod(0o755)
    (folder / "machine-id").write_text("a" * 32 + "\n")
    (folder / "vz/template/qcow/NIOS-X_lab.qcow2").write_text("image")
    (folder / "world.json").write_text(json.dumps(dict(vms={}, hosts={}, services={}, state={})))
    return folder


class World:
    def __init__(self, folder):
        self.folder, self.path = Path(folder), Path(folder) / "world.json"

    def __enter__(self):
        self.lock = open(self.folder / "world.lock", "w")       # two programs at once must not lose each other's changes
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.now = json.loads(self.path.read_text())
        return self.now

    def __exit__(self, *_):
        self.path.write_text(json.dumps(self.now, indent=1))
        for old in (self.folder / "pve/qemu-server").glob("*.conf"):
            old.unlink()
        for vmid, vm in self.now["vms"].items():
            note = "#%s\n" % vm["description"] if vm.get("description") else ""
            (self.folder / "pve/qemu-server" / (vmid + ".conf")).write_text(
                note + "".join("%s: %s\n" % (k, v) for k, v in vm.items() if k not in ("description", "status")))
        self.lock.close()


def log(folder, text):
    with open(folder / "log", "a") as f:
        f.write(text + "\n")


def ssh(folder, args):
    while args[0].startswith("-"):
        args = args[2:]
    if os.getenv("LAB_AWAY"):
        print("ssh: connect to host lab port 22: Operation timed out", file=sys.stderr)
        return 255
    command = " ".join(args[1:])
    def here(text):
        for real, pretend in PATHS.items():
            text = text.replace(real, str(folder / pretend))
        return text
    script = sys.stdin.read() if "bash -s" in command else ""
    log(folder, "ssh " + command)
    with open(folder / "scripts", "a") as f:
        f.write(script or command + "\n")
    return subprocess.run(["bash", "-c", here(command)], input=here(script), text=True).returncode


def qm(folder, args):
    command, vmid, rest = args[0], args[1], args[2:]
    log(folder, "qm " + command)
    with World(folder) as world:
        vms = world["vms"]
        vm = vms.get(vmid)
        options = dict(zip(rest[::2], rest[1::2]))
        if command == "create":
            assert vm is None and not re.search("smbios|uuid", " ".join(rest)), rest
            vms[vmid] = dict(name=options["--name"], description=options.get("--description", ""), status="stopped",
                             net0="virtio=02:00:5E:00:53:%02X,bridge=vmbr0" % (int(vmid) % 256))
            return 0
        if vm is None:
            print("Configuration file 'nodes/lab/qemu-server/%s.conf' does not exist" % vmid, file=sys.stderr)
            return 2
        if command == "config":
            print("".join("%s: %s\n" % pair for pair in vm.items() if pair[0] != "status" and pair[1]), end="")
        elif command == "status":
            print("status: " + vm["status"])
        elif command == "set":
            vm.update({k[2:]: v for k, v in options.items()})
        elif command in ("start", "stop"):
            vm["status"] = "running" if command == "start" else "stopped"
            seed = folder / "vz/template/iso" / ("seed-niosx-%s.iso" % vmid)
            mac = re.search("virtio=([^,]+)", vm["net0"])[1].lower()
            if command == "start" and "ide2" in vm and "jointoken" in seed.read_text() and mac not in [h["mac"] for h in world["hosts"].values()]:
                world["hosts"]["host" + vmid] = dict(mac=mac, name="ZTP_x_" + vmid, pool="pool" + vmid, status=os.getenv("LAB_HOST", "online"))
        elif command == "destroy":
            del vms[vmid]
    return 0


def curl(folder, args):
    if "Authorization" in " ".join(args):
        log(folder, "KEY-IN-ARGS")
    else:
        assert "-K" in args and "Authorization: Token " in sys.stdin.read()
    url, method = next(a for a in args if a.startswith("https://")), args[args.index("-X") + 1] if "-X" in args else "GET"
    want = re.search(r'_filter=(\w+)[=~]+"([^"]*)"', " ".join(args))
    code, body = 200, {}
    log(folder, "curl %s %s" % (method, url.rpartition("/v1/")[2]))
    if any(word and word in url for word in os.getenv("LAB_PORTAL_FAILS", "").split(",")):
        code = 500
    elif any(word and word in url for word in os.getenv("LAB_PORTAL_ODD", "").split(",")):
        body = dict(message="try later")            # 200, but not a list and not the bare {} that means nothing found
    else:
        with World(folder) as world:
            hosts, services = world["hosts"], world["services"]
            if url.endswith("/applications"):
                body = dict(results=dict(applications=["dns", "dhcp", "ntp"]))
            elif "/detail_hosts" in url:
                rows = [dict(id=i, display_name=h["name"], mac_address=h["mac"], ip_address="192.0.2.9", composite_status=h["status"],
                             pool=dict(pool_id=h["pool"])) for i, h in hosts.items()]
                rows = [r for r in rows if not want or r[want[1]] == want[2]]
                body = dict(results=rows) if rows else {}
            elif "/detail_services" in url:
                rows = [dict(id=i, name=s["name"], service_type=s["type"], composite_state=s["state"], pool=dict(pool_id=s["pool"]),
                             hosts=[dict(id=k) for k in s.get("hosts") or [k for k, h in hosts.items() if h["pool"] == s["pool"]]]) for i, s in services.items()]
                rows = [r for r in rows if not want or r["pool"]["pool_id"] == want[2]]
                body = dict(results=rows) if rows else {}
            elif url.endswith("/services"):
                body = dict(results=[dict(name=s["name"], service_type=s["type"], configs=[dict(host_id="infra/host/" + k)
                            for k, h in hosts.items() if h["pool"] == s["pool"]]) for s in services.values()
                            if s["name"].startswith(want[2])])
            elif "/hosts/" in url:
                host = url.rpartition("/")[2]
                if host not in hosts:
                    code = 404
                elif method == "DELETE":
                    del hosts[host]
                else:
                    hosts[host]["name"] = json.loads(args[args.index("-d") + 1])["display_name"]
    written = args[args.index("-w") + 1].replace("\\n", "\n").replace("%{http_code}", str(code)) if "-w" in args else ""
    print(("" if "/dev/null" in args else json.dumps(body)) + written, end="")
    return 0


def tofu(folder, args):
    address = 'bloxone_infra_service.svc["%s"]'
    try:
        kept = json.loads(Path(os.environ["NIOSX_HOSTS_JSON"]).read_text())
    except FileNotFoundError:
        kept = {}
    after = {"%s-%s" % (name, s): (name, s, host["pool_id"]) for name, host in kept.items() for s in host["services"]}
    with World(folder) as world:
        state, services = world["state"], world["services"]
        if args[:2] == ["state", "list"]:
            print("\n".join(address % key for key in state))
        elif args[:2] == ["state", "pull"]:
            print(json.dumps(dict(resources=[dict(type="bloxone_infra_service", instances=[
                dict(index_key=key, attributes=dict(id="infra/service/" + s["id"], tags=dict(host=s["host"]))) for key, s in state.items()])])))
        elif args[0] == "plan":
            out = next(a[5:] for a in args if a.startswith("-out="))
            log(folder, "plan %s" % Path(out).resolve())
            changes = [dict(address=address % key, type="bloxone_infra_service",
                            change=dict(actions=["delete" if key in state else "create"], before=dict(tags=dict(host=state.get(key, {}).get("host")))))
                       for key in sorted(set(state) ^ set(after))]
            Path(out).write_text(json.dumps(dict(resource_changes=changes)))
        elif args[0] == "show":
            print(Path(args[-1]).read_text())
        elif args[0] == "apply":
            if not args[-1].startswith("-"):
                Path(args[-1]).read_text()              # a plan that is gone cannot be applied
            for key in set(state) - set(after):
                gone = state.pop(key)["id"]
                if not os.getenv("LAB_SLOW_PORTAL"):
                    services.pop(gone, None)
            for key in set(after) - set(state):
                name, kind, pool = after[key]
                state[key] = dict(id="s-" + key, host=name)
                services["s-" + key] = dict(name=key, type=kind, pool=pool.rpartition("/")[2], state=os.getenv("LAB_SERVICE", "started"))
    return 0


def keyscan(folder, args):
    if not os.getenv("LAB_AWAY"):
        known = folder / "host-key"
        print("%s ssh-ed25519 %s" % (args[-1], known.read_text() if known.exists() else KEY))
    return 0


def genisoimage(folder, args):
    out = Path(args[args.index("-output") + 1])
    out.write_text("".join(Path(a).read_text() for a in args[-2:]))
    log(folder, "iso %o %s" % (out.stat().st_mode & 0o777, out.parent.stat().st_mode & 0o77))
    return 0


if __name__ == "__main__":
    folder, name, args = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
    before = folder / "before" / ("%s-%s" % (name, args[0] if args else ""))
    if before.exists():
        code = before.read_text()
        before.unlink()
        exec(code)
    if name == "sudo":
        os.execvp(args[1], args[1:])
    if name == "pvesm":
        print("Name Type\nlocal-zfs zfspool")
    run = dict(ssh=ssh, qm=qm, curl=curl, tofu=tofu, genisoimage=genisoimage)
    run["ssh-keyscan"] = keyscan
    sys.exit(run.get(name, lambda *_: 0)(folder, args))
