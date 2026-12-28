"""Build, start and remove hosts. The scripts do the work, one job at a time. This keeps what happened, so the page can close."""
import base64, fcntl, hashlib, ipaddress, json, os, re, secrets, shutil, signal, subprocess, tempfile, threading, time, uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

APP = Path(__file__).resolve().parent
ROOT = APP.parent
SERVICES = dict(dns="DNS", dhcp="DHCP", ntp="NTP", anycast="Anycast", cdc="Data Connector", msad="MS AD Sync",
                dfp="DNS Forwarding Proxy", orpheus="NIOS Grid Connector", authn="Access Authentication",
                dgw="Discovery Gateway", discovery="Network Discovery")
ALONE = ("dgw", "discovery")        # the Portal refuses these beside other services
NOT_HERE = ("orpheus", "msad")      # existing hosts can still show these
DEMO_NAME = r"[a-z0-9][a-z0-9-]{0,28}[a-z0-9]"
REGION = "Americas|Europe|Asia Pacific"
MINIMUM = dict(cores=3, memory=4, disk=64)
SIZES = dict(default=MINIMUM, dgw=dict(MINIMUM, cores=4), discovery=dict(cores=8, memory=16, disk=100))
PRACTICE = dict(PVE="root@pve-lab", POOL="local-zfs", BRIDGE="vmbr0", IMG="proxmox:auto")
USUAL = [4, 39, 209, 1, 470]        # seconds per step of the first real build, until a build here has shown its own
WAIT = 30 * 60                      # how long a new machine may take to reach the Portal
NO_KEY = "Save the private SSH key for Proxmox in a file named .proxblox-proxmox-key in your home folder, then open Holland Hub again."
NO_TOKEN = "Save the Portal's join token in a file named .proxblox-join-token in your home folder, then open Holland Hub again."
LOCKED = ("Another build, copy or clear is running.", "Another demo build or clear is running.")
NOT_YET = re.compile(r"is not online|Expected one server named|is not running DNS in the Portal|Expected one host|Could not match this host|Could not find exactly one|Check that .* is running")
UNEXPECTED = "Proxblox stopped unexpectedly. Look at Your hosts before you try again."

# What the scripts and their tools say, and what a person can do about it. The first match counts.
EXPLAIN = [(re.compile(pattern), text) for pattern, text in (
    (r"runs only on NIOS appliances", "NIOS Grid Connector runs only on NIOS appliances, not on a host built here."),
    (r"not the machine this tool built|no build ID on record|the record of VM", "Proxblox did not build the machine that has this number now, so it left it alone."),
    (r"on record on another Proxmox", "This host is on another Proxmox. Put that address back in Proxmox settings first."),
    (r"not what the preview showed", "Something changed since you looked, so this stopped. Choose Remove again to see what is there now."),
    (r"not started from here", "This host runs services that were started outside Proxblox. Nothing was removed. Take those off in the Portal, then remove it here."),
    (r"nothing local ties|may not be yours", "The Portal has a host with this name that Proxblox did not build. Nothing was removed."),
    (r"services are still on this host", "The Portal still shows services on this host, so its machine was left alone. Try again in a minute."),
    (r"could not remove the seed", "Its small start disk is still on Proxmox, and it can hold the join token. Try again."),
    (r"IDENTIFICATION HAS CHANGED|Host key verification failed",
     "This is not the Proxmox that Proxblox knows. If you installed it again, type its new fingerprint in Proxmox settings."),
    (r"passphrase|Load key|error in libcrypto|invalid format",
     "The SSH key file cannot be used. Save the private half of a key without a passphrase."),
    (r"Permission denied", "Proxmox refused the key. Put its public half in the login's authorized keys on Proxmox."),
    (r"sudo: ", "The Proxmox login must be able to use sudo without a password."),
    (r"[Cc]ould not resolve|timed out during|Connection (timed out|refused|closed|reset)|No route to host|Operation timed out|cannot ssh to|unreachable",
     "Cannot reach Proxmox. Check its address and your VPN."),
    (r"not a Proxmox host", "That address answers, but it is not a Proxmox host."),
    (r"already exists in this shared tenant", "That name is already taken in the shared account. Build it again with another name."),
    (r"is not a service this tenant offers|is not offered by this tenant", "This account does not offer one of the services you picked."),
    (r"no storage named|storage '[^']*' does not exist", "Proxmox has no storage with that name for disks. Correct it in Proxmox settings."),
    (r"no bridge named|bridge '[^']*' does not exist", "Proxmox has no network bridge with that name. Correct it in Proxmox settings."),
    (r"no NIOS-X image on Proxmox", "The Infoblox server image is not on Proxmox yet. Download the NIOS-X QCOW2 image from the Portal and copy it to "
                                    "/var/lib/vz/template/qcow on Proxmox."),
    (r"genisoimage", "Proxmox misses the genisoimage program. Install it there, then try again."),
    (r"CSP rejected the API key|no CSP API key", "The Portal refused your API key. Get a new one there and save it again."),
    (r"does not look like a join token", "The file with the join token holds something else. A join token ends in .ibjt."),
    (r"out of space|No space left|not enough space", "Proxmox has no room left on that storage."),
    (r"is locked|can't lock|got timeout", "Proxmox is still busy with this machine. Wait a minute, then try again."),
    (r"CSP lookup failed|could not ask the Portal", "The Portal did not answer. Try again in a minute."),
    (r"matched — ambiguous|disagrees with Portal|plan would touch more", "The records of this host do not match the Portal, so nothing was removed. Remove it in the Portal and in Proxmox."),
    (r"could not start|tofu", "The host is in the Portal, but its services did not start. Try again. If it keeps failing, start them in the Portal."),
)]


class Failed(Exception):
    """A job stopped. The text is what the person reads."""


class Refused(ValueError):
    """Something the person can correct, and which field it is in."""
    def __init__(self, message, name=""):
        super().__init__(message)
        self.name = name


def explain(output, otherwise=UNEXPECTED):
    return next((text for pattern, text in EXPLAIN if pattern.search(output)), otherwise)


class Hosts:
    def __init__(self, hub, root, key):
        self.hub, self.root = hub, root
        self.key, self.token = key.with_name("proxmox-key"), key.with_name("join-token")
        self.path, self.known = root / "jobs.json", root / "known_hosts"
        self.pending, self.terraform, self.builds = root / "pending", root / "terraform", root / "builds"
        self.pause = float(os.getenv("PROXBLOX_PRACTICE_PAUSE") or 1) if hub.practice else float(os.getenv("PROXBLOX_POLL") or 20)
        self.lock, self.listing, self.running = threading.RLock(), threading.Lock(), threading.Lock()
        self.wake, self.closed, self.processes, self.held, self.last = threading.Event(), False, set(), {}, None
        self.kept = root / "kept.json"
        self.offered, self.replacing = None, set()
        self.private = Path(tempfile.mkdtemp(prefix="proxblox-"))
        self.terraform.mkdir(exist_ok=True)
        for source in [*(ROOT / "terraform").glob("*.tf"), ROOT / "terraform" / ".terraform.lock.hcl"]:
            if source.is_file():
                shutil.copyfile(source, self.terraform / source.name)
        # Removing a host refuses to go on without a record of services. Before the first one, that record is empty.
        if not list(self.terraform.glob("terraform.tfstate*")):
            (self.terraform / "terraform.tfstate").write_text(json.dumps(dict(
                version=4, terraform_version="1.6.0", serial=1, lineage=str(uuid.uuid4()), outputs={}, resources=[])))
        try:
            self.jobs = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.jobs = []
        if hub.practice and not self.known.exists():
            self.pin(PRACTICE["PVE"].partition("@")[2], next(iter(self.scan(PRACTICE["PVE"].partition("@")[2]).values())))
        self.thread = threading.Thread(target=self.work, daemon=True)
        self.thread.start()

    def close(self):
        """Stop now. The next start picks the job up again."""
        self.closed = True
        self.wake.set()
        for process in list(self.processes):
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(7)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.thread.join(5)
        shutil.rmtree(self.private, ignore_errors=True)

    # ---- settings ----
    def setup(self):
        values = self.hub.settings()
        user, _, address = values.get("PVE", "").partition("@")
        missing = []
        if not self.hub.practice:
            missing = [text for path, text in ((self.key, NO_KEY), (self.token, NO_TOKEN)) if not self.secret(path)]
        known = self.fingerprint(address)
        return dict(ready=bool(address and known) and not missing, missing=missing, address=address, user=user, pool=values.get("POOL", ""),
                    bridge=values.get("BRIDGE", ""), fingerprint=known)

    @staticmethod
    def secret(path):
        try:
            return path.read_text().strip()
        except (OSError, UnicodeDecodeError):
            return ""

    def fingerprint(self, address):
        if not address or not self.known.is_file():
            return ""
        out = subprocess.run(["ssh-keygen", "-l", "-F", address.lower(), "-f", str(self.known)], capture_output=True, text=True).stdout
        return " ".join(dict.fromkeys(re.findall(r"SHA256:\S+", out)))

    def scan(self, address):
        """The key that answers at this address now: fingerprint to key. Shown or compared, never trusted by itself.
        One kind of key is one connection: a newer SSH server shuts out an address that connects often without a login."""
        path = str(APP / "practice-bin") + os.pathsep + os.defpath if self.hub.practice else self.hub.env.get("PATH", os.defpath)
        out = subprocess.run([shutil.which("ssh-keyscan", path=path) or "ssh-keyscan", "-T", "10", "-t", "ed25519", address], capture_output=True, text=True).stdout
        found = re.findall(r"^\S+ (ssh-ed25519) ([A-Za-z0-9+/=]+)$", out, re.M)
        return {"SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(key)).digest()).decode().rstrip("="): kind + " " + key
                for kind, key in found if len(key) % 4 == 0}

    def pin(self, address, key):
        """Know this address by this key only. What is known of other addresses stays."""
        kept = self.known.read_text().splitlines() if self.known.is_file() else []
        kept = [line for line in kept if address.lower() not in line.split(" ")[0].split(",")]
        tmp = self.known.with_suffix(".tmp")
        tmp.write_text("\n".join([*kept, address.lower() + " " + key]) + "\n")
        tmp.replace(self.known)

    def save_settings(self, body, field):
        """Save what was typed, then ask Proxmox whether it is enough."""
        given = field(body, "fingerprint", r"\s*(SHA256:)?[A-Za-z0-9+/]{43}=?\s*", True).strip().rstrip("=")
        address = field(body, "proxmox", r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
        user = field(body, "user", r"[a-z_][a-z0-9_-]{0,31}")
        pool = field(body, "pool", r"[A-Za-z][A-Za-z0-9_.-]{0,62}")
        bridge = field(body, "bridge", r"[A-Za-z][A-Za-z0-9_.-]{0,14}")
        if self.active():
            raise Refused("Wait until your hosts are finished, then change this.")
        self.hub.save_settings(PVE=user + "@" + address, POOL=pool, BRIDGE=bridge, IMG="proxmox:auto")
        with self.lock:
            self.last = None
        if given or not self.fingerprint(address):
            keys = self.scan(address)
            if not keys:
                return dict(self.setup(), problem="Cannot reach Proxmox. Check its address and your VPN.")
            if not given:                   # the first time: a person compares it with what Proxmox itself shows
                return dict(self.setup(), problem="", confirm=next(iter(keys)))
            given = "SHA256:" + given.removeprefix("SHA256:")
            if given not in keys:
                raise Refused("That is not the fingerprint of the machine that answers at this address. Nothing was accepted.", "fingerprint")
            self.pin(address, keys[given])
        problem = "" if self.setup()["missing"] else self.probe()
        return dict(self.setup(), problem=problem)

    def probe(self):
        code, output = self.run([str(ROOT / "scripts" / "probe-niosx.sh")])
        if code == 0:
            return ""
        if code == 255:         # ssh itself failed
            return explain(output, "Cannot reach Proxmox. Check its address and your VPN.")
        return " ".join(dict.fromkeys(explain(line, "") for line in output.splitlines())).strip() or "Proxmox did not answer as expected."

    # ---- running the scripts ----
    def prepare(self):
        """Fresh copies of the keys, private to this process and gone with it."""
        key = self.hub.credential() or "practice"
        config = self.private / "ssh_config"
        files = {"secrets.tfvars": 'infoblox_api_key = "%s"\n' % key, "proxmox-key": (self.secret(self.key) or "none") + "\n",
                 "ssh_config": "Host *\n  IdentityFile %s\n  IdentitiesOnly yes\n  BatchMode yes\n  ConnectTimeout 10\n"
                               "  UserKnownHostsFile %s\n  StrictHostKeyChecking yes\n  ServerAliveInterval 15\n"
                               "  ServerAliveCountMax 4\n" % (self.private / "proxmox-key", self.known)}
        for name, text in files.items():
            tmp = self.private / (name + ".%d" % threading.get_ident())
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                f.write(text)
            os.replace(tmp, self.private / name)
        path = self.hub.env.get("PATH", os.defpath)
        return dict(self.hub.env, PATH=str(APP / ("practice-bin" if self.hub.practice else "bin")) + os.pathsep + path,
                    PROXBLOX_SSH=shutil.which("ssh", path=path) or "ssh", PROXBLOX_SSH_CONFIG=str(config),
                    NIOSX_SECRETS=str(self.private / "secrets.tfvars"), TF_VAR_infoblox_api_key=key,
                    NIOSX_TOKEN_FILE=str(self.practice_token() if self.hub.practice else self.token),
                    NIOSX_BUILDS_DIR=str(self.builds), NIOSX_BUILD_REQUIRED="1", TMPDIR=str(self.private),
                    NIOSX_PENDING_DIR=str(self.pending), NIOSX_STATE_DIR=str(self.root / "teardown"), NIOSX_TF_DIR=str(self.terraform),
                    TF_IN_AUTOMATION="1", CHECKPOINT_DISABLE="1", HOME=str(self.private))

    def practice_token(self):
        path = self.private / "join-token"
        path.write_text("practice.ibjt\n")
        return path

    def run(self, args, each=None, **env):
        """One script: its exit code and what it said. Its output is never logged or sent on as it is."""
        lines = []
        with subprocess.Popen(args if args[0].startswith("/") else ["./niosx", *args], cwd=ROOT, env=dict(self.prepare(), **env),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                              text=True, errors="replace") as process:
            self.processes.add(process)
            try:
                if self.closed:
                    process.kill()
                for line in process.stdout:
                    lines.append(line)
                    if each:
                        each(line)
            finally:
                self.processes.discard(process)
        return process.returncode, "".join(lines)

    # ---- the list ----
    def list(self):
        """Your hosts, as ./niosx list tells them. People who ask at the same time share one answer."""
        asked = time.monotonic()
        with self.listing:
            if not (self.last and self.last[0] > asked):
                self.last = time.monotonic(), self.read()
            now = self.last[1]
        # The numbers that hosts still waiting for their turn were shown with are spoken for.
        shown = [int(n) + 1 for n in (job.get("shown", "").rpartition("-")[2] for job in self.active() if not job["name"]) if n.isdigit()]
        return dict(now, next=str(max([int(now["next"]), *shown])) if now["next"] else "")

    def read(self):
        if self.hub.practice:
            self.seed()
        code, output = self.run(["list"], NIOSX_LIST_BUILDS="1")
        # One part after the prefix. With two, it can belong to somebody whose prefix is longer: alex-west-252.
        mine = re.compile(re.escape(self.hub.owner()) + "-[A-Za-z0-9]+")
        parts = re.split(r"^== (.+?) ==$", output, flags=re.M)
        parts = {name.split(" ")[0]: text for name, text in zip(parts[1::2], parts[2::2])}
        machines, portal = parts.get("Proxmox", ""), parts.get("Infoblox", "")
        if code or "cannot reach" in machines:
            return dict(hosts=[], next="", problem=self.probe() or "Your hosts could not be read. Look again in a minute.")
        rows = {}
        for line in portal.splitlines():
            match = re.fullmatch(r"  (\S+)\s+(\S+)\s+(\S+)\s+(\S+)", line)
            if match and mine.fullmatch(match[1]):
                services = [s for s in match[4].split(",") if s in SERVICES]
                rows[match[1]] = dict(vmid="", name=match[1], on=match[3] == "online", state=match[3],
                                      ip=match[2] if match[2] != "?" else "", services=sorted(services, key=list(SERVICES).index))
        for line in machines.splitlines():
            match = re.match(r"  (\d+)\s+(\S+)\s+([0-9a-f:]{17})\s+(\w+)(.*)", line)
            if match and mine.fullmatch(match[2]):
                row = rows.setdefault(match[2], dict(name=match[2], state="", ip="", services=[]))
                if row.get("vmid") or match[4] not in ("stopped", "running"):
                    row["uncertain"] = True
                size = re.search(r" disk:(\d+)", match[5])
                if size:
                    row["disk"] = int(size[1])
                record = self.record(match[1])
                row.update(vmid=match[1], on=match[4] == "running",
                           built=bool(record) and match[5].endswith("build:" + record["build"]) and record["mac"] in ("", match[3]))
        # Built here, but not there any more: what is left of it can still be removed.
        seen = set(re.findall(r"^  (\d+) ", machines, re.M))
        for path in self.builds.glob("*.json"):
            record = self.record(path.stem)
            if record and path.stem not in seen:
                taken = rows.get(record["name"], {}).get("vmid")        # by a newer host with the same name
                rows.setdefault(path.stem if taken else record["name"], dict(name=record["name"], state="", ip="", services=[])).update(
                    vmid=path.stem, on=False, built=True, gone=True)
        after = re.search(r"next VMID: (\d+)", machines)
        problem = re.search(r"^  \((Portal [^)]*)\)?$", portal, re.M)
        return dict(hosts=sorted((dict(row, built=row.get("built", False)) for row in rows.values()), key=lambda row: row["name"], reverse=True),
                    next=after[1] if after else "", problem="The Portal did not answer, so addresses and services are missing." if problem else "")

    def record(self, vmid):
        """What the build script wrote down about a machine it made here, or nothing."""
        try:
            return json.loads((self.builds / (vmid + ".json")).read_text())
        except (OSError, ValueError):
            return {}

    def services(self):
        """What this account offers, in the page's order. Asked once per start."""
        if self.hub.practice:
            return [(s, name) for s, name in SERVICES.items() if s not in NOT_HERE]
        if not self.offered:
            try:
                names = json.loads(self.hub.ask("/api/infra/v1/applications"))["results"]["applications"]
                self.offered = [(s, SERVICES.get(s, s)) for s in sorted(names, key=lambda s: list(SERVICES).index(s) if s in SERVICES else 99)
                                if re.fullmatch(r"[a-z0-9_]{1,40}", s) and s not in NOT_HERE]
            except (ValueError, TypeError, KeyError):
                return [(s, name) for s, name in SERVICES.items() if s not in NOT_HERE]
        return self.offered

    def state(self):
        with self.lock:
            jobs = [dict(job) for job in self.jobs]
        for job in jobs:
            if (job.get("office") or job.get("demo")) and job["state"] == "failed":
                try:
                    job["recorded"] = bool(self.demo_records(job) if job.get("demo") else self.office_records(job))
                except Refused:
                    job["recorded"] = True
        done = next((j["times"] for j in reversed(jobs) if j["kind"] == "build" and j["state"] == "done" and len(j["times"]) == 5
                     and all(t[1] for t in j["times"])), None)
        return dict(setup=self.setup(), services=self.services(), names=SERVICES, sizes=SIZES, jobs=jobs, now=time.time(),
                    usual=[max(1, round(t[1] - t[0])) for t in done] if done else USUAL)

    def rename(self):
        """May the owner's name change? Not while it is part of a host. Practice hosts start again with the new name."""
        with self.lock:
            try:
                kept = json.loads(Path(self.hub.env["NIOSX_HOSTS_JSON"]).read_text())
            except FileNotFoundError:
                kept = {}
            if self.active() or (not self.hub.practice and (kept or any(self.builds.glob("*.json")) or any(j["vmid"] and j["state"] == "failed" for j in self.jobs))):
                return False
            self.jobs, self.last = [], None
            self.save()
            if self.hub.practice:
                for name in ("machines.json", "hosts.json"):
                    (self.root / name).unlink(missing_ok=True)
                shutil.rmtree(self.builds, ignore_errors=True)
            return True

    # ---- asking for work ----
    def active(self):
        with self.lock:
            return [job for job in self.jobs if job["state"] in ("queued", "running")]

    def job(self, body):
        job = next((j for j in self.jobs if j["id"] == body.get("id")), None)
        if not job:
            raise Refused("That job is no longer in the list.")
        return job

    def save(self):
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.jobs))
            tmp.replace(self.path)

    def room(self):
        if len(self.active()) >= 5:
            raise Refused("Five are waiting already. Let some finish first.")

    def add(self, **job):
        return dict(id=self.enqueue([job])[0])

    def enqueue(self, entries):
        with self.lock:
            if len(self.active()) + len(entries) > 5:
                raise Refused("Up to five hosts at a time. Let some finish first.")
            if self.hub.practice:
                self.seed()
            batch = [dict(dict(id=secrets.token_hex(6), state="queued", vmid="", text="", times=[], asked=time.time(), ended=0), **job)
                     for job in entries]
            old = [j["id"] for j in self.jobs if j["state"] == "done"][:-20]         # what is not finished is never forgotten
            before = self.jobs
            self.jobs = [*(j for j in before if j["id"] not in old), *batch]
            try:
                self.save()
            except OSError:
                self.jobs = before
                raise
        self.wake.set()
        return [job["id"] for job in batch]

    def seed(self):
        subprocess.run(["python3", "-c", "import practice_host; practice_host.seed()"], cwd=APP, env=self.hub.env, check=True)

    def need_setup(self):
        setup = self.setup()
        if not setup["ready"]:
            raise Refused(" ".join(setup["missing"]) or "Fill in Proxmox settings first.")

    def build(self, body, field, **extra):
        request = field(body, "request", r"[0-9a-f]{16,64}", True)
        twice = next((job for job in self.jobs if request and job.get("request") == request), None)
        if twice:                   # the same press, sent again because the answer got lost
            return dict(id=twice["id"])
        owner = self.hub.owner()
        services = body.get("services")
        offered = dict(self.services())
        if isinstance(services, list) and "orpheus" in services:
            raise Refused(explain("runs only on NIOS appliances") + " Leave it out.", "services")
        if not isinstance(services, list) or not services or not all(isinstance(s, str) and s in offered for s in services):
            raise Refused("Tick at least one service.", "services")
        alone = next((s for s in ALONE if s in services), None)
        if alone and len(set(services)) > 1:
            raise Refused(SERVICES[alone] + " needs a host of its own. Untick it, or untick the others.", "services")
        name = field(body, "name", r"[A-Za-z0-9-]{1,63}", True)
        if name and not re.fullmatch(re.escape(owner) + r"-[A-Za-z0-9]+", name):
            raise Refused("Start the name with %s- and then use only letters and digits." % owner, "name")
        if "demo" in body:
            demo = body["demo"]
            if not isinstance(demo, dict):
                raise Refused("Give a demo name and region.")
            if "dns" not in services:
                raise Refused("A demo needs DNS.", "services")
            if name and not re.fullmatch(re.escape(owner) + r"-[0-9]+", name):
                raise Refused("For a demo, use %s- followed by digits." % owner, "name")
            extra["demo"] = dict(name=field(demo, "name", DEMO_NAME), region=field(demo, "region", REGION))
            self.demo_free(extra["demo"])
        size = {}
        start = SIZES.get(alone, MINIMUM)
        for key, high, what in (("cores", 64, "processors"), ("memory", 256, "GB of memory"), ("disk", 2048, "GB of disk")):
            low = MINIMUM[key]
            value = field(body, key, r"[0-9]{1,4}", True) or str(start[key])
            if not low <= int(value) <= high:
                raise Refused("Use %d to %d %s." % (low, high, what), key)
            size[key] = int(value)
        self.need_setup()
        shown = "" if name else field(body, "shown", r"[A-Za-z0-9-]{1,63}", True)
        self.check_free(name or shown)
        return self.add(kind="build", request=request, name=name, shown=shown, services=sorted(set(services), key=list(offered).index), **size, **extra)

    def demo_free(self, demo):
        if any(j.get("demo", {}).get("name") == demo["name"] for j in self.active()):
            raise Refused("That demo is being built already. Check Hosts.", "name")

    def office_runs(self):
        try:
            folder = self.root / "runs"
            for path in folder.iterdir() if folder.exists() else ():
                if path.name.startswith("office-") and path.suffix == ".json":
                    run = json.loads(path.read_text())
                    if isinstance(run, dict) and "job" not in run and run.get("run") == path.stem and "names" in run:
                        continue  # a demo named office or office-...
                    if run["job"] != "office" or not isinstance(run["made"], list) or not run["status"]:
                        raise ValueError
                    if run["run"] != path.stem or not isinstance(run["server"], str) or not all(isinstance(obj, dict) for obj in run["made"]):
                        raise ValueError
                    if run["status"] == "built" and (len(run["made"]) not in (6, 7) or
                                                     not all(o.get("id") and o.get("verified") for o in run["made"])):
                        raise ValueError
                    ipaddress.IPv4Network(run["block"])
                    yield run
        except (OSError, ValueError, TypeError, KeyError):
            raise Refused("Could not read the saved offices. Check Undo before trying again.")

    def office_options(self, body, field):
        mine = re.compile(re.escape(self.hub.owner()) + "-[A-Za-z0-9]+")
        used = [ipaddress.IPv4Network(r["block"]) for r in self.office_runs()
                if r["status"] != "cleared" and mine.fullmatch(r["server"])]
        choices = (map(ipaddress.IPv4Network, ("198.51.100.0/24", "203.0.113.0/24")) if self.hub.practice else
                   ipaddress.IPv4Network("10.64.0.0/12").subnets(new_prefix=24))
        network = next((str(net) for net in choices if not any(net.overlaps(other) for other in used)), "")
        template = json.loads((ROOT / "scripts/demo-template.json").read_text())
        return dict(network=network, parent=template["dns_parent"])

    def office(self, body, field):
        request = field(body, "request", r"[0-9a-f]{16,64}")
        for job in self.jobs:
            if job.get("request") == request:
                return dict(id=job["id"])
        server = field(body, "server", r"[A-Za-z0-9-]{1,63}", True)
        if not isinstance(body.get("name"), str) or not re.fullmatch(r"[A-Za-z0-9 .-]{2,40}", body["name"]):
            raise Refused("Use 2 to 40 letters, digits, spaces, dots or hyphens.", "name")
        office = dict(name=body["name"],
                      network=field(body, "network", r"[0-9./]{1,19}"),
                      zone=field(body, "zone", r"[A-Za-z0-9.-]{1,254}"))
        if any(j.get("office", {}).get("zone", "").lower() == office["zone"].lower() for j in self.active()):
            raise Refused("That office is being built already. Check Hosts.", "zone")
        if not server:
            return self.replace(body, lambda: self.build(dict(request=request, shown=body.get("shown", ""), services=["dns", "dhcp"]), field, office=office))
        now = self.list()
        rows = [h for h in now["hosts"] if h["name"] == server]
        if (now["problem"] or len(rows) != 1 or not rows[0]["on"] or rows[0]["state"] != "online"
                or not {"dns", "dhcp"}.issubset(rows[0]["services"])):
            raise Refused(now["problem"] or "Pick a host that is on and runs DNS and DHCP.", "server")
        return self.replace(body, lambda: self.add(kind="office", office=office, name=server, vmid=rows[0]["vmid"], request=request, host_ready=True, services=[]))

    def replace(self, body, add):
        """A corrected office takes the place of the one that failed. Once: a second correction of it is refused."""
        if not body.get("replaces"):
            return add()
        with self.lock:
            old = next((j for j in self.jobs if j["id"] == body["replaces"] and j.get("office") and j["state"] == "failed"), None)
            if not old or old["id"] in self.replacing or old["vmid"] and not old.get("host_ready") or self.office_records(old):
                raise Refused("That office was corrected, tried again or partly made already. Look at Hosts.")
            self.replacing.add(old["id"])
        try:
            new = add()
            with self.lock:
                self.jobs = [j for j in self.jobs if j is not old]
                self.save()
            return new
        finally:
            self.replacing.discard(old["id"])

    @contextmanager
    def office_lock(self):
        while not self.closed:
            if self.hub.busy.acquire(timeout=.5):
                try:
                    yield
                finally:
                    self.hub.busy.release()
                return
        raise Failed("")

    def office_command(self, job, action, *extra):
        args = ["office", action, "--json", "--server=" + (job["name"] or job.get("shown", ""))]
        args += ["--" + k + "=" + v for k, v in job["office"].items()]
        return self.portal_command(job, [*args, *extra], NIOSX_OFFICE_JOB=job["id"])

    def demo_command(self, job, action):
        args = ["demo", action, "--json", "--name=" + job["demo"]["name"], "--region=" + job["demo"]["region"]]
        args += ["--look"] if action == "plan" else ["--server=" + job["name"], "--no-prove"]
        return self.portal_command(job, args, NIOSX_DEMO_JOB=job["id"])

    def portal_command(self, job, args, **env):
        code, output = self.script(job, args, **env, NIOSX_KEY_HASH=hashlib.sha256(self.hub.credential().encode()).hexdigest())
        try:
            rows = [json.loads(line) for line in output.splitlines()]
            if not all(isinstance(row, dict) for row in rows):
                raise ValueError
        except ValueError:
            raise Failed("Could not read the answer. Check Undo before trying again.")
        if not code and rows and rows[-1].get("done") and rows[-1].get("ok"):
            return rows[-1]
        why = next((r["text"] for r in rows if r.get("state") == "fail" and isinstance(r.get("text"), str)), "Check Undo and try again.")
        why = why.partition(" Check it with ./niosx")[0]
        if "unexpected error" in why or "./niosx" in why or "--" in why:
            why = "Check the %s in Undo before trying again." % args[0]
        raise Failed(why)

    def office_turn(self, job, what):
        """Between other Portal jobs, never holding them up while this one waits. A host that was just built can take
        a few minutes to show up everywhere in the Portal."""
        start = time.monotonic()
        while True:
            try:
                with self.office_lock():
                    return what(job)
            except Failed as error:
                patience = WAIT if str(error).startswith(LOCKED) else 300 if job["kind"] == "build" and NOT_YET.search(str(error)) else 0
                if time.monotonic() - start >= patience:
                    raise
            self.wake.wait(self.pause)
            self.wake.clear()

    def demo_records(self, job):
        saved = []
        folder = self.root / "runs"
        try:
            for path in folder.iterdir() if folder.exists() else ():
                if path.suffix == ".json":
                    run = json.loads(path.read_text())
                    if not isinstance(run, dict) or run.get("run") != path.stem or not run.get("status"):
                        raise ValueError
                    if run.get("demo_job") == job["id"] and run["status"] != "cleared":
                        saved.append(run)
        except (ValueError, OSError):
            raise Refused("Could not read the saved demos. Check Undo before trying again.")
        return saved

    def make_demo(self, job):
        saved = self.demo_records(job)
        why = "This demo was started earlier."
        if not saved:
            try:
                self.demo_command(job, "build")
                why = "Could not confirm the demo. Check Undo before trying again."
            except Failed as error:
                why = str(error)
            saved = self.demo_records(job)  # the answer can be lost after the last write
        if len(saved) == 1 and saved[0]["status"] == "built":
            self.put(job, run=saved[0]["run"])
            return
        if saved:
            raise Refused(why + " Undo it, then try again.")
        raise Failed(why)

    def do_demo(self, job):
        self.step(job, 5)
        try:
            self.office_turn(job, self.make_demo)
        except (Failed, Refused) as error:
            raise Failed("The host is ready. " + str(error))

    def office_records(self, job):
        """What this job has made that is not undone."""
        return [r for r in self.office_runs() if r.get("office_job") == job["id"] and r["status"] != "cleared"]

    def make_office(self, job):
        saved = self.office_records(job)
        if saved:
            if len(saved) == 1 and saved[0]["status"] == "built":
                return
            raise Failed("This office was started earlier.")
        plan = self.office_command(job, "plan")
        result = self.office_command(job, "apply", "--check=" + plan["check"])
        saved = self.office_records(job)
        if len(saved) != 1 or saved[0]["run"] != result.get("run") or saved[0]["status"] != "built":
            raise Failed("Could not confirm the office. Check Undo before trying again.")

    def do_office(self, job):
        self.step(job, 5 if job["kind"] == "build" else 0)
        try:
            self.office_turn(job, self.make_office)
        except (Failed, Refused, ValueError, KeyError) as error:
            why = str(error) if isinstance(error, (Failed, Refused)) else "The Portal did not answer clearly."
            try:
                saved = self.office_records(job)
                if saved:
                    made = [o["text"] for o in saved[0]["made"] if o.get("verified")]
                    why += (" On record: " + ", ".join(made) + "." if made else "") + " Undo it, then try again."
            except Refused as problem:
                why = str(problem)
            raise Failed("The host is ready. " + why)

    def check_free(self, name, again=None):
        """One host per name, also when a second tab or a page that was loaded again asks. shown: the name the page
        suggested, for a host that only gets its number when its turn comes. again: the job that is tried again."""
        if not name:
            return
        other = "There is another host named %s by now. Close this one, and build a new host with another name." % name if again else ""
        if any(name in (job["name"], job.get("shown")) for job in self.active() if job["kind"] == "build"):
            raise Refused(other or "%s is being built already. Type another name for one more host." % name, "name")
        own = again["vmid"] if again else ""
        if any(self.record(path.stem).get("name") == name for path in self.builds.glob("*.json") if path.stem != own):
            now = self.list()
            row = next((r for r in now["hosts"] if r["name"] == name and r["vmid"] != own and not r.get("gone")), None)
            if row:
                raise Refused(other or "You have a host named %s already. Type another name for one more host." % name, "name")
            if not row and now["problem"]:
                raise Refused(now["problem"])

    def mine(self, vmid):
        """Only a machine this tool built for this person. Read again now, never taken from the page."""
        if not isinstance(vmid, str) or not re.fullmatch(r"[1-9][0-9]{2,8}", vmid):
            raise Refused("Choose a host from the list.")
        self.need_setup()
        if any(job["vmid"] == vmid for job in self.active()):
            raise Refused("Proxblox is still working on that host.")
        now = self.list()
        row = next((r for r in now["hosts"] if r["vmid"] == vmid), None)
        if row and row["built"]:
            return row
        started = next((j for j in self.jobs if j["vmid"] == vmid and j["state"] == "failed"), None)
        if started and not row and not now["problem"]:          # it stopped before there was a machine
            return dict(name=started["name"])
        raise Refused(now["problem"] or "Proxblox did not build that machine, so it leaves it alone.")

    def turn_on(self, body, field):
        vmid = body.get("vmid")
        return self.add(kind="start", name=self.mine(vmid)["name"], vmid=vmid, services=[])

    # ---- clear old hosts ----
    def kept_hosts(self):
        try:
            keys = json.loads(self.kept.read_text())
            if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
                raise ValueError
            return set(keys)
        except FileNotFoundError:
            return set()
        except ValueError:
            raise Refused("Could not read the hosts you kept. Check the saved list before trying again.")

    def keep(self, body, field):
        vmid = field(body, "vmid", r"[1-9][0-9]{2,8}")
        name = field(body, "name", r"[A-Za-z0-9-]{1,63}")
        if type(body.get("keep")) is not bool or not name.startswith(self.hub.owner() + "-"):
            raise Refused("Choose a host from the list.")
        with self.lock:
            keys = self.kept_hosts()
            (keys.add if body["keep"] else keys.discard)(vmid + ":" + name)
            tmp = self.kept.with_suffix(".tmp")
            tmp.write_text(json.dumps(sorted(keys)))
            tmp.replace(self.kept)
            if self.kept_hosts() != keys:
                raise Refused("Could not save that choice. Try again.")
        return dict(ok=True)

    def usage(self):
        code, output = self.run(["old", "--json"])
        try:
            rows = json.loads(output)
            if not code and isinstance(rows, list):
                found = {r["name"]: r for r in rows}
                if len(found) == len(rows):
                    return found
        except (ValueError, TypeError, KeyError):
            pass
        raise Refused("Could not check what uses your hosts. Check the Portal and try again.")

    def old(self, body=None, field=None, job=None):
        self.need_setup()
        uses = self.usage()
        now = self.list()
        if now["problem"] or not now["next"]:
            raise Refused(now["problem"] or "Could not read all your machines. Check Proxmox and try again.")
        busy = set()
        try:
            folder = self.root / "runs"
            if folder.exists():
                for path in folder.iterdir():
                    if path.suffix == ".json":
                        run = json.loads(path.read_text())
                        if not isinstance(run["status"], str) or not isinstance(run.get("server", ""), str):
                            raise ValueError
                        if run["status"] != "cleared":
                            busy.add(run.get("server", ""))
        except (KeyError, TypeError, ValueError, OSError):
            raise Refused("Could not check open demos and changes. Check their saved records first.")
        active = [j for j in self.active() if j is not job]
        kept, rows, used = self.kept_hosts(), [], []
        for row in now["hosts"]:
            name, vmid = row["name"], row["vmid"]
            if row.get("uncertain"):
                raise Refused("Check the names and power of your machines on Proxmox, then try again.")
            if not vmid or row.get("gone") or name in busy or row["on"]:
                continue
            if any(j["vmid"] == vmid or name in (j["name"], j.get("shown")) for j in active):
                continue
            host = uses.get(name, {})
            if host.get("uses") is None or not host.get("disconnected_at"):
                continue
            try:
                last = datetime.fromisoformat(host["disconnected_at"].replace("Z", "+00:00"))
                if not last.tzinfo:
                    raise ValueError
                stamp = last.timestamp()
            except (AttributeError, ValueError, OverflowError):
                raise Refused("Check the last connection time for %s in the Portal." % name)
            days = int((time.time() - stamp) // 86400)
            if days >= 7 and host["uses"]:
                used.append(dict(name=name, uses=list(dict.fromkeys(host["uses"]))))
            elif days >= 7:
                disk = row.get("disk") or next((j.get("disk") for j in reversed(self.jobs) if j["kind"] == "build"
                                                and j["vmid"] == vmid and j["name"] == name and row["built"]), None)
                rows.append(dict(row, days=days, last=stamp, disk=disk, kept=vmid + ":" + name in kept))
        if job and any(r["vmid"] == job["vmid"] and r["on"] for r in now["hosts"]):
            raise Refused(job["name"] + " is on again, so it was left alone.")
        return dict(hosts=sorted(rows, key=lambda r: (not r["built"], -r["days"])), used=used)

    def take(self, body, old=False):
        token = body.get("confirm")
        key = next((k for k in self.held if secrets.compare_digest(k, token)), None) if isinstance(token, str) and token.isascii() else None
        plan = self.held.pop(key, None)
        if not plan or plan["vmid"] != body.get("vmid") or plan["old"] != old or time.monotonic() >= plan["until"]:
            raise Refused("Check again what will be removed.")
        return plan

    def clear_old(self, body, field):
        items = body.get("hosts")
        if not isinstance(items, list) or not 1 <= len(items) <= 5 or not all(isinstance(i, dict) for i in items):
            raise Refused("Choose one to five hosts.")
        plans = [self.take(item, True) for item in items]
        rows = {r["vmid"]: r for r in self.old()["hosts"] if r["built"] and not r["kept"]}
        batch = []
        for plan in plans:
            row = rows.pop(plan["vmid"], None)
            if not row or row["name"] != plan["name"]:
                raise Refused("The list changed. Check again which hosts are unused.")
            fresh = self.preview(row["vmid"], row, True)
            if fresh["code"] != plan["code"]:
                raise Refused("What would be removed has changed. Check your hosts again.")
            batch.append(dict(kind="remove", old=True, name=row["name"], vmid=row["vmid"], services=fresh["services"], plan=plan["code"]))
        if any(time.monotonic() >= plan["until"] for plan in plans):
            raise Refused("Check again what will be removed.")
        return dict(ids=self.enqueue(batch))

    def remove(self, body, field):
        """First what goes. Then, with the one-use answer that came with it, the removal."""
        vmid = body.get("vmid")
        old = body.get("old") is True
        if "confirm" in body:
            held = self.take(body)
            if any(j["vmid"] == vmid for j in self.active()):
                raise Refused("Proxblox is still working on that host.")
            return self.add(kind="remove", name=held["name"], vmid=vmid, plan=held["code"], services=held["services"])
        row = self.mine(vmid)
        if old and row["name"] != body.get("name"):
            raise Refused("That host changed. Look at your hosts again.")
        preview = self.preview(vmid, row, old)
        if preview.get("gone"):
            return preview
        confirm = secrets.token_urlsafe(18)
        self.held = {k: v for k, v in self.held.items() if v["vmid"] != vmid and v["until"] > time.monotonic()}
        services = preview["services"]
        self.held[confirm] = dict(vmid=vmid, name=preview["portal"] or row["name"], code=preview.pop("code"),
                                  until=time.monotonic() + 300, services=services, old=old)
        return dict(preview, confirm=confirm, services=[SERVICES.get(s, s) for s in services])

    def preview(self, vmid, row, old):
        name = row["name"]
        code, output = self.run(["teardown", vmid, "--dry-run"])
        if not code and "Nothing to tear down" in output:
            if old:
                raise Refused("That host is gone. Look at your hosts again.")
            with self.lock:
                self.jobs = [j for j in self.jobs if j["vmid"] != vmid]
                (self.pending / (vmid + ".json")).unlink(missing_ok=True)
                self.save()
            return dict(gone=True, name=name)
        if code:
            raise Refused(explain(output, "Proxblox could not check what would be removed. Nothing was removed."))
        machine = re.search(r'^  Proxmox   VM %s  "(.*?)"  (.*)$' % vmid, output, re.M)
        portal = re.search(r'^  Portal    host "(.*?)"', output, re.M)
        plan = re.search(r"^  Code      (\w+)$", output, re.M)
        services = re.findall(r'bloxone_infra_service\.svc\["[A-Za-z0-9._-]+-([a-z0-9_]+)"\]', output)
        if not plan or old and (not machine or machine[1] != name or machine[2] != "stopped" or not portal or portal[1] != name):
            raise Refused("That host changed. Look at your hosts again.")
        return dict(name=name, code=plan[1], machine=bool(machine and machine[1] != "<gone>"), on="running" in machine[2] if machine else False,
                    portal=portal[1] if portal else "", services=[s for s in SERVICES if s in services] + [s for s in services if s not in SERVICES],
                    dhcp="dhcp" in services)

    def again(self, body, field):
        job = self.job(body)
        if job["kind"] == "build" and job["state"] == "failed" and not job.get("host_ready"):
            self.check_free(job["name"], job)
        if job.get("demo"):
            self.demo_free(job["demo"])
            if job["vmid"] and any(j["vmid"] == job["vmid"] for j in self.active()):
                raise Refused("Proxblox is still working on that host.")
        with self.lock:
            job = self.job(body)
            if job["state"] != "failed" or job["id"] in self.replacing:
                raise Refused("That job is not stopped.")
            self.room()
            if job["times"] and not job.get("built"):
                job["times"][-1] = [time.time(), 0]
            job.update(state="queued", text="")
            self.save()
        self.wake.set()
        return dict(id=job["id"])

    def dismiss(self, body, field):
        with self.lock:
            job = self.job(body)
            if job["state"] == "running":
                raise Refused("That job is running.")
            self.jobs.remove(job)
            self.save()
        return dict(ok=True)

    # ---- doing it ----
    def work(self):
        while not self.closed:
            with self.lock:             # taken and marked in one go, so it cannot be cancelled in between
                job = next(iter(self.active()), None)
                if job:
                    self.put(job, state="running")
            if not job:
                self.wake.wait()
                self.wake.clear()
                continue
            try:
                {"office": self.do_office, "build": self.do_build, "start": self.do_start, "remove": self.do_remove}[job["kind"]](job)
                if not self.closed:
                    self.step(job, None)
                    self.put(job, state="done", ended=time.time())
            except Failed as e:
                self.put(job, state="failed", text=self.hide(str(e)), ended=time.time())
            except Exception:
                self.put(job, state="failed", text=UNEXPECTED, ended=time.time())
            with self.lock:
                self.last = None

    def hide(self, text):
        for value in (self.hub.credential(), self.secret(self.token)):
            text = text.replace(value, "[hidden]") if value else text
        return text

    def put(self, job, **change):
        if not self.closed or change.get("state") == "running":
            with self.lock:
                job.update(change)
                self.save()

    def step(self, job, n):
        """Step n starts now and the one before it ends. None ends the last."""
        times, now = job["times"], time.time()
        if n is not None and len(times) > n:
            return
        if times and not times[-1][1]:
            times[-1][1] = now
        while n is not None and len(times) <= n:
            times.append([now, 0 if len(times) == n else now])
        self.put(job)

    def script(self, job, args, **env):
        code, output = self.run(args, **env)
        if self.closed:
            raise Failed("")            # not saved: the next start goes on from the record
        return code, output

    def do_build(self, job):
        finish = self.do_demo if job.get("demo") else self.do_office
        if job.get("host_ready"):
            return finish(job)
        if job.get("demo") and not job["vmid"]:
            self.office_turn(job, lambda job: self.demo_command(job, "plan"))
        if job.get("office") and not job["vmid"]:
            self.office_turn(job, lambda job: self.office_command(job, "plan", "--before-host"))
        record = self.pending / ("%s.json" % job["vmid"])
        if not (job["vmid"] and record.is_file()):
            self.deploy(job)
            record = self.pending / ("%s.json" % job["vmid"])
        self.step(job, 2)
        until = time.monotonic() + WAIT
        while record.is_file():
            code, output = self.script(job, ["check", job["vmid"], "--finish"], each=lambda line: self.follow(job, line), NIOSX_KEEP_PENDING="1")
            if "READY %s\n" % job["vmid"] in output:
                self.step(job, None)
                if job.get("office") or job.get("demo"):
                    self.put(job, host_ready=True)
                    if job.get("host_ready"):
                        record.unlink(missing_ok=True)
                    return finish(job)
                self.put(job, state="done", ended=time.time())
                if job["state"] != "done":
                    raise Failed("")        # stopping: not saved, so the record stays and the next start looks again
                record.unlink(missing_ok=True)
                return
            if "TOKEN LEFT %s\n" % job["vmid"] in output:
                self.step(job, None)
                self.put(job, built=True)
                raise Failed("The host is built and running. One step is left: taking the join token off its start disk on Proxmox. Try again.")
            if "vm:gone" in output:
                raise Failed("The machine is no longer on Proxmox. Remove what is left, then build it again.")
            if code or "could not start" in output or "Left alone." in output:
                raise Failed(explain(output))
            if time.monotonic() > until and len(job["times"]) > 3:
                raise Failed("The host is in the Portal, but it did not become ready within 30 minutes. Look at it in the Portal, then try again.")
            if time.monotonic() > until:
                raise Failed("%s did not reach the Portal within 30 minutes. Its network needs DHCP and a way out to csp.infoblox.com on port 443. "
                             "Also check that the join token still works. Then try again." % job["name"])
            self.wake.wait(self.pause)      # an early wake only means asking a little sooner
            if self.closed:
                raise Failed("")
            self.wake.clear()
        raise Failed(UNEXPECTED)

    def deploy(self, job):
        self.step(job, 0)
        size = dict(CORES=str(job["cores"]), RAM=str(job["memory"] * 1024), DISK="%dG" % job["disk"])
        args = ["deploy", "--no-wait", "--services=" + ",".join(job["services"])]
        each = lambda line: self.follow(job, line)
        if job["vmid"]:         # stopped part way: finish the same machine, never a second one
            code, output = self.script(job, [*args, "--resume=" + job["vmid"], "--confirm=" + job["name"]], each=each, **size)
            if "does not exist" in output:
                code, output = self.script(job, [*args, "--vmid=" + job["vmid"], "--name=" + job["name"]], each=each, **size)
        else:
            code, output = self.script(job, [*args, *(["--name=" + job["name"]] if job["name"] else [])], each=each, **size)
        if code or not (self.pending / ("%s.json" % job["vmid"])).is_file():
            raise Failed(explain(output))

    def follow(self, job, line):
        """The five steps, read from what the scripts say."""
        match = re.match(r">> allocated VMID (\d+)", line)
        if match:
            self.put(job, vmid=match[1], name=job["name"] or "%s-%s" % (self.hub.owner(), match[1]))
        for n, start in ((1, ">> 3/6"), (2, ">> 5/6"), (3, ">> registered."), (4, ">> starting services")):
            if line.startswith(start):
                self.step(job, n)
        if line.startswith("!! rename failed"):
            self.put(job, text="It works, but it kept a temporary name in the Portal.")

    def do_start(self, job):
        code, output = self.script(job, ["deploy", "--resume=" + job["vmid"], "--no-wait", "--services=none", "--confirm=" + job["name"]])
        if code:
            raise Failed(explain(output))
        (self.pending / (job["vmid"] + ".json")).unlink(missing_ok=True)      # it joined long ago: nothing to wait for

    def still_unused(self, job):
        """A removal that began before: part of the host can be gone, so it is not in the list of unused hosts any more."""
        now = self.list()
        if now["problem"] or not now["next"]:
            raise Refused(now["problem"] or "Could not read all your machines. Check Proxmox and try again.")
        if any(r["vmid"] == job["vmid"] and r["on"] for r in now["hosts"]):
            raise Refused(job["name"] + " is on again, so it was left alone.")
        if not self.hub.practice:
            # Renamed in the Portal, its use is not in the list under this name. Its id was written down when the removal began.
            begun = json.loads((self.root / "teardown" / (job["vmid"] + ".json")).read_text()).get("csp_id")
            found = json.loads(self.hub.ask("/api/infra/v1/detail_hosts?_filter=" + quote('id=="%s"' % begun)) or "null") if begun else {}
            if not isinstance(found, dict) or found and not isinstance(found.get("results"), list):
                raise Refused("The Portal did not answer. Try again in a minute.")
            if any(h.get("display_name") != job["name"] for h in found.get("results", [])):
                raise Refused(job["name"] + " has another name in the Portal by now, so it was left alone.")
        if job["vmid"] + ":" + job["name"] in self.kept_hosts() or self.usage().get(job["name"], {}).get("uses", []) != []:
            raise Refused(job["name"] + " is kept or in use by now, so it was left alone.")
        return True

    def do_remove(self, job):
        if not job.get("old"):
            return self.teardown(job)
        # The same lock as portal.lock: no demo or change here can take the host during the last check.
        folder = self.root / "runs"
        folder.mkdir(exist_ok=True)
        with (folder / ".lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Failed("A demo or change may be using this host. Check again when it finishes.")
            try:
                began = (self.root / "teardown" / (job["vmid"] + ".json")).exists() and self.still_unused(job)
                rows = [] if began else self.old(job=job)["hosts"]
            except (Refused, OSError, ValueError) as error:
                raise Failed(str(error) if isinstance(error, Refused) else "Could not check the host. Try again.")
            if not began and not any(r["vmid"] == job["vmid"] and r["name"] == job["name"] and r["built"] and not r["kept"] for r in rows):
                raise Failed(job["name"] + " could no longer be confirmed unused, so it was left alone.")
            self.teardown(job, NIOSX_ONLY_OFF="1")

    def teardown(self, job, **env):
        code, output = self.script(job, ["teardown", job["vmid"], "--confirm=" + job["name"], "--plan=" + job["plan"]], **env)
        if "no longer stopped after its services went" in output:
            raise Failed(job["name"] + " was turned on while it was being removed. It is still there, without its services. Turn it off and try again, "
                                       "or start its services in the Portal.")
        if "machine is no longer stopped" in output:
            raise Failed(job["name"] + " could not be confirmed off, so it was left alone.")
        if code or ("DONE." not in output and "Nothing to tear down" not in output):
            raise Failed(explain(output, "The removal stopped part way. Try again: it goes on where it stopped."))
        (self.pending / (job["vmid"] + ".json")).unlink(missing_ok=True)
        with self.lock:
            self.jobs = [j for j in self.jobs if j is job or j["vmid"] != job["vmid"]]
            self.save()
