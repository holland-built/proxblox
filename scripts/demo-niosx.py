#!/usr/bin/env python3
"""./niosx demo: build a customer demo in the Portal, and clear exactly what it made.

Every object goes into the run record the moment it exists, so clear deletes
by recorded id, newest first, and never by searching.
"""
import argparse, functools, ipaddress, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV = os.environ.get
RUNS = ENV("NIOSX_RUNS_DIR") or os.path.expanduser("~/.config/niosx/runs")
CSP = ENV("CSP_URL") or "https://csp.infoblox.com"
DDI = "/api/ddi/v1/"
WAIT = int(ENV("NIOSX_DEMO_WAIT") or 180)   # seconds for a new server or zone to show up
NEW_KEY = "Get a key under your name > API Keys and save it in terraform/secrets.auto.tfvars."
STATE = {"ready": "ok", "failed": "fail", "clear-failed": "fail", "cleared": "skip"}
JSON_OUT = False
with open(os.path.join(HERE, "scripts", "demo-template.json")) as _f:
    TEMPLATE = json.load(_f)


class Stop(Exception):
    """A step failed. The text is what the person reads."""


def say(step, state, text, oid=""):
    if JSON_OUT:
        print(json.dumps({"step": step, "state": state, "text": text, "id": oid}), flush=True)
    elif state != "start":
        print("%-6s%s" % ({"ok": "OK", "fail": "FAIL", "skip": "--"}[state], text), flush=True)


def script(step, name, *args, seen=None):
    """Run another niosx script, showing its lines as they come. Returns its exit code."""
    p = subprocess.Popen([os.path.join(HERE, "scripts", name), *args], stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    for line in p.stdout:
        line = line.strip()
        if not line:
            continue
        if seen:
            seen(line)
        if JSON_OUT:
            say(step, "start", line)
        else:
            print("      " + line, flush=True)
    return p.wait()


def wait_for(check):
    """Ask until it is true or the wait runs out."""
    end = time.time() + WAIT
    while True:
        got = check()
        if got or time.time() >= end:
            return got
        time.sleep(10)


# ---- the run record ----
def record(run_id):
    return os.path.join(RUNS, run_id + ".json")


def save(run):
    os.makedirs(RUNS, mode=0o700, exist_ok=True)
    tmp = record(run["run"]) + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(run, f, indent=2)
    os.replace(tmp, record(run["run"]))


def load(run_id):
    try:
        with open(record(run_id)) as f:
            return json.load(f)
    except (OSError, ValueError):
        raise Stop("No readable run record for %s. List them with: ./niosx demo status" % run_id)


# ---- the Portal ----
@functools.lru_cache(None)
def key():
    try:
        with open(ENV("NIOSX_SECRETS") or os.path.join(HERE, "terraform", "secrets.auto.tfvars")) as f:
            found = re.findall(r'^\s*infoblox_api_key\s*=\s*"(.*)"\s*$', f.read(), re.M)
    except OSError:
        found = []
    k = found[-1] if found else ""
    if not k or k == "REPLACE_WITH_CSP_API_KEY" or k.endswith(".ibjt") or re.search(r'["\\\x00-\x1f]', k):
        raise Stop("No usable Portal API key. " + NEW_KEY)
    return k


def portal(method, path, body=None, flt=None):
    """One Portal call. The key goes in on stdin, never on the command line."""
    cmd = ["curl", "-q", "-s", "-K", "-", "--connect-timeout", "5", "--max-time", "30", "-w", "\n%{http_code}"]
    if method != "GET":
        cmd += ["-X", method]
    if flt:
        cmd += ["-G", "--data-urlencode", "_filter=" + flt]
    if body is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
    out = subprocess.run(cmd + [CSP + path], input='header = "Authorization: Token %s"\n' % key(),
                         capture_output=True, text=True).stdout
    text, _, code = out.rpartition("\n")
    try:
        data = json.loads(text)
    except ValueError:
        data = {}
    return int(code) if code.isdigit() else 0, data if isinstance(data, dict) else {}


def rows(what, path, flt):
    code, data = portal("GET", path, flt=flt)
    if code != 200:
        raise Stop("Could not read %s (the Portal answered %s)." % (what, code or "nothing"))
    return data.get("results") or []        # nothing matched comes back as a bare {}


def account():
    code, data = portal("GET", "/v2/current_user")
    acct = (data.get("result") or {}).get("account_id")
    if code == 401:
        raise Stop("The Portal rejected the API key. " + NEW_KEY)
    if code != 200 or not acct:
        raise Stop("Could not tell which account this API key is on (the Portal answered %s), "
                   "so nothing was changed." % (code or "nothing"))
    return acct


def make(c, step, text, kind, body):
    """Create one object and write its id to the run record before anything else happens."""
    code, data = portal("POST", DDI + kind, dict(body, tags=c.tags))
    oid = (data.get("result") or {}).get("id")
    if code in (200, 201) and oid:
        c.run["made"].append({"step": step, "id": oid, "text": text})
        save(c.run)
        return oid
    why = {409: "is already there, so it was left alone",
           0: "got no answer from the Portal, so check whether it was made"}.get(
               code, "was refused by the Portal (%s)" % code)
    if code in (200, 201):
        why = "was made, but the Portal gave no id for it, so remove it by hand"
    raise Stop("%s %s." % (text, why))


def dns_server(name):
    """The Portal's DNS id and the address of a NIOS-X server, once DNS runs on it."""
    def find():
        host = rows("the NIOS-X server", "/api/infra/v1/detail_hosts", 'display_name=="%s"' % name)
        ip = host[0].get("ip_address") if len(host) == 1 else None
        dns = rows("the server's DNS", DDI + "dns/host", 'address=="%s"' % ip) if ip else []
        return (dns[0]["id"], ip) if len(dns) == 1 else None
    found = wait_for(find)
    if not found:
        raise Stop("%s is not running DNS in the Portal yet. Check it with ./niosx ready." % name)
    return found


# ---- the steps, shared by plan and build ----
def steps(c):
    """Each step: its id, the plain words for it, and the call that does it (None = skipped)."""
    space, zone = "%s-%s" % (c.owner, c.name), "%s.%s" % (c.name, TEMPLATE["dns_parent"])
    block, names = ipaddress.ip_network(TEMPLATE["blocks"][c.region]), TEMPLATE["names"]
    first = "%s.%s" % (names[0], zone)

    def vm():
        def seen(line):
            # Past its own checks the deploy starts building, so from here the VM is this run's.
            if line.startswith(">> 1/6"):
                c.run["made"].append({"step": "vm", "id": c.vmid, "name": c.server,
                                      "text": "NIOS-X server " + c.server})
                save(c.run)
        if script("vm", "deploy-niosx.sh", "--vmid", c.vmid, "--services", "dns", seen=seen):
            raise Stop("The NIOS-X server was not built. The lines above say why.")
        return c.vmid

    def site():
        c.space = make(c, "site", "IP space " + space, "ipam/ip_space",
                       {"name": space, "comment": "Demo site for %s, %s" % (c.name, c.region)})
        return c.space

    def blk():
        return make(c, "block", "Address block %s" % block, "ipam/address_block",
                    {"address": str(block.network_address), "cidr": block.prefixlen, "space": c.space,
                     "name": c.name, "comment": "%s demo template" % c.region})

    def dns():
        view = rows("the DNS view", DDI + "dns/view", 'name=="%s"' % TEMPLATE["dns_view"])
        if not view:
            raise Stop("DNS view %s was not found." % TEMPLATE["dns_view"])
        body = {"fqdn": zone, "view": view[0]["id"], "primary_type": "cloud"}
        if c.server:
            host, c.ip = dns_server(c.server)
            body["internal_secondaries"] = [{"host": host}]
        zid = make(c, "dns", "DNS zone " + zone, "dns/auth_zone", body)
        for i, n in enumerate(names):
            make(c, "dns", "%s.%s -> %s" % (n, zone, block[10 + i]), "dns/record",
                 {"zone": zid, "name_in_zone": n, "type": "A", "rdata": {"address": str(block[10 + i])}})
        return zid

    def prove():
        def answered():
            try:
                out = subprocess.run(["dig", "+short", "+time=3", "+tries=1", "@" + c.ip, first, "A"],
                                     capture_output=True, text=True).stdout
            except OSError:
                raise Stop("dig is not installed, so the DNS query could not run.")
            return str(block[10]) in out.split()
        if not wait_for(answered):
            raise Stop("%s did not answer for %s. The names are in the Portal. "
                       "Check DNS on the server with ./niosx ready." % (c.ip, first))

    if not c.vmid:
        yield "vm", "No NIOS-X server asked for. Add --vmid N for one.", None
    elif c.built:
        yield "vm", "NIOS-X server %s is already built" % c.server, None
    else:
        yield "vm", "NIOS-X server %s on Proxmox, with DNS (about 10 minutes)" % c.server, vm
    yield "site", "Site in %s: IP space %s" % (c.region, space), site
    yield "block", "Address block %s from the %s template" % (block, c.region), blk
    yield "dns", "DNS names %s in %s" % (", ".join(names), zone), dns
    if c.server:
        yield "prove", "DNS query: %s answers %s with %s" % (c.server, first, block[10]), prove
    else:
        yield "prove", "No DNS query, because this demo has no NIOS-X server.", None


def context(c):
    """What plan and build both need: OWNER, and whether the server is already built."""
    config = ENV("NIOSX_CONFIG") or os.path.join(HERE, "config.env")
    if not os.path.isfile(config):
        raise Stop("Missing config.env. Copy config.env.example and fill it in.")
    p = subprocess.run(["bash", "-c", '. "$1"; . "$2"; niosx_check_no_cr OWNER; '
                        'niosx_check_owner "${OWNER:-}"; printf %s "$OWNER"',
                        "_", config, os.path.join(HERE, "scripts", "lib.sh")], capture_output=True, text=True)
    if p.returncode:
        raise Stop(" ".join(p.stderr.replace("!!", "").split()))
    c.owner, c.server, c.built = p.stdout, None, False
    if c.vmid:
        try:
            with open(ENV("NIOSX_HOSTS_JSON") or os.path.join(HERE, "terraform", "niosx_hosts.json")) as f:
                mine = [n for n in json.load(f) if n.rpartition("-")[2] == c.vmid]
        except (OSError, ValueError):
            mine = []
        c.server, c.built = (mine[0], True) if mine else ("%s-%s" % (c.owner, c.vmid), False)


# ---- the commands: each returns (ok, run id) ----
def plan(c):
    context(c)
    if not JSON_OUT:
        print("Plan for demo %s in %s. Nothing is made yet." % (c.name, c.region))
    for n, (step, text, do) in enumerate(steps(c), 1):
        if JSON_OUT:
            say(step, "ok" if do else "skip", text)
        else:
            print(("  %d. " % n if do else "  -  ") + text)
    return True, ""


def build(c):
    context(c)
    c.run = {"run": "%s-%s" % (c.name, time.strftime("%Y%m%d-%H%M%S")), "name": c.name, "region": c.region,
             "account": account(), "status": "building", "made": []}
    c.tags = {"Site": c.name, "Region": c.region, "Owner": c.owner, "niosx_demo": c.run["run"]}
    if os.path.exists(record(c.run["run"])):
        raise Stop("A demo with this name was started this very second. Try again.")
    save(c.run)
    try:
        for step, text, do in steps(c):
            if not do:
                say(step, "skip", text)
                continue
            say(step, "start", text)
            say(step, "ok", text, do() or "")
        c.run["status"] = "ready"
    except Stop as e:
        say(step, "fail", str(e))
        c.run["status"] = "failed"
    save(c.run)
    ok = c.run["status"] == "ready"
    if not JSON_OUT:
        print(("Demo %s is ready. Clear it with" if ok else "Stopped. Undo what demo %s made with")
              % c.name + ": ./niosx demo clear --run " + c.run["run"])
    return ok, c.run["run"]


def clear(c):
    run = load(c.run)
    if account() != run["account"]:
        raise Stop("This demo was built on a different account than this API key is on. Nothing was removed.")
    if not run["made"]:
        say("run", "skip", "Nothing left to remove.")
    for obj in reversed(list(run["made"])):         # newest first
        step, text, oid = obj["step"], obj["text"], obj["id"]
        if c.dry_run:
            say(step, "skip", "Would remove " + text, oid)
            continue
        say(step, "start", "Removing " + text, oid)
        if step == "vm":
            why = "The lines above say why." if script(step, "teardown-niosx.sh", oid, "--confirm", obj["name"]) else ""
        else:
            code = portal("DELETE", DDI + oid)[0]
            why = "" if code in (200, 204, 404) else "The Portal answered %s." % (code or "nothing")
        if why:
            run["status"] = "clear-failed"
            save(run)
            say(step, "fail", "%s was not removed. %s Nothing older was touched." % (text, why), oid)
            return False, c.run
        run["made"].remove(obj)
        save(run)
        say(step, "ok", "Removed " + text, oid)
    if not c.dry_run:
        run["status"] = "cleared"
        save(run)
    return True, c.run


def status(c):
    if c.run:
        runs = [load(c.run)]
    else:
        ids = [f[:-5] for f in os.listdir(RUNS) if f.endswith(".json")] if os.path.isdir(RUNS) else []
        runs = [r for r in map(load, sorted(ids, key=lambda i: i[-15:])) if r["status"] != "cleared"]
    for r in runs:
        say("run", STATE.get(r["status"], "start"), "%s  %s in %s: %s, %d to clear"
            % (r["run"], r["name"], r["region"], r["status"], len(r["made"])), r["run"])
        for obj in r["made"] if c.run else []:
            say(obj["step"], "ok", obj["text"], obj["id"])
    if not runs:
        say("run", "skip", "No demos to clear.")
    return True, runs[-1]["run"] if runs else ""


def matching(pattern, hint):
    def check(value):
        if not re.fullmatch(pattern, value):
            raise argparse.ArgumentTypeError(hint)
        return value
    return check


def main():
    global JSON_OUT
    p = argparse.ArgumentParser(prog="./niosx demo", description="Build a customer demo in the Portal "
                                "and clear exactly what that run made. Start with plan.")
    sub = p.add_subparsers(dest="cmd", required=True)
    run_id = matching(r"[a-z0-9-]+", "use the run id that build printed")
    for cmd, about in (("plan", "list what build would make, and make nothing"),
                       ("build", "a site, an address block, DNS names, then a DNS query")):
        s = sub.add_parser(cmd, help=about)
        s.add_argument("--name", required=True, help="customer or call name, like acme-bank", type=matching(
            r"[a-z0-9][a-z0-9-]{0,28}[a-z0-9]", "use lowercase letters, digits and hyphens, 2 to 30 long"))
        s.add_argument("--region", required=True, choices=list(TEMPLATE["blocks"]))
        s.add_argument("--vmid", type=matching(r"[1-9][0-9]{2,8}", "use a VM number, 100 or higher"),
                       help="NIOS-X server to answer the names: built if you do not have it yet")
    s = sub.add_parser("clear", help="remove what one run made, newest first")
    s.add_argument("--run", required=True, type=run_id)
    s.add_argument("--dry-run", action="store_true", help="show what would go, remove nothing")
    sub.add_parser("status", help="demos not cleared yet").add_argument("--run", type=run_id)
    for s in sub.choices.values():
        s.add_argument("--json", action="store_true", help="one JSON object per line")
    c = p.parse_args()
    JSON_OUT = c.json
    ok, run = False, getattr(c, "run", None) or ""
    try:
        ok, run = {"plan": plan, "build": build, "clear": clear, "status": status}[c.cmd](c)
    except Stop as e:
        say("check", "fail", str(e))
    if JSON_OUT:
        print(json.dumps({"done": True, "ok": ok, "run": run}))
    sys.exit(0 if ok else 1)


main()
