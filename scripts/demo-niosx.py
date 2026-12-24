#!/usr/bin/env python3
"""./niosx demo: build a customer demo in the Portal, and clear exactly what it made.

Each object goes into the run record before its create is sent, under a tag
only that object carries, and its id is filled in when the Portal answers.
Clear deletes by recorded id, newest first. It never builds or removes a VM.
"""
import argparse, fcntl, functools, ipaddress, json, os, re, secrets, socket, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV = os.environ.get
RUNS = ENV("NIOSX_RUNS_DIR") or os.path.expanduser("~/.config/niosx/runs")
CSP = ENV("CSP_URL") or "https://csp.infoblox.com"
DDI = "/api/ddi/v1/"
NEW_KEY = "Get a key under your name > API Keys and save it in terraform/secrets.auto.tfvars."
# What to read before a delete: the kinds that can sit inside, and the field that points back.
INSIDE = {"dns/auth_zone": [("dns/record", "zone")],
          "ipam/address_block": [("ipam/subnet", "parent"), ("ipam/address_block", "parent")],
          "ipam/ip_space": [("ipam/address_block", "space"), ("ipam/subnet", "space")]}
JSON_OUT = "--json" in sys.argv


class Stop(Exception):
    """A step failed. The text is what the person reads."""


class Usage(Stop):
    """A bad argument: exit 2, as argparse does."""


BAD_SETTING = None      # said inside main, so even this ends with the final JSON line
try:
    WAIT = int(ENV("NIOSX_DEMO_WAIT") or 180)       # seconds for a new zone to reach the server
    DNS_PORT = int(ENV("NIOSX_DNS_PORT") or 53)
    with open(os.path.join(HERE, "scripts", "demo-template.json")) as _f:
        TEMPLATE = json.load(_f)
    TEMPLATE["blocks"], TEMPLATE["names"], TEMPLATE["dns_parent"], TEMPLATE["dns_view"]
except (OSError, ValueError, KeyError, TypeError) as _e:
    TEMPLATE = {"blocks": {}}
    BAD_SETTING = ("A setting cannot be used (%s). NIOSX_DEMO_WAIT and NIOSX_DNS_PORT take a number, and "
                   "scripts/demo-template.json needs blocks, names, dns_parent and dns_view." % _e)


def words(error):
    return str(error) if isinstance(error, Stop) else "Stopped by an unexpected error: %r" % error


def say(step, state, text, oid=""):
    if JSON_OUT:
        print(json.dumps({"step": step, "state": state, "text": text, "id": oid}), flush=True)
    elif state != "start":
        print("%-6s%s" % ({"ok": "OK", "fail": "FAIL", "skip": "--"}[state], text), flush=True)


# ---- the run record ----
def lock():
    """One build or clear at a time. Returns the held lock, or None when another has it."""
    try:
        os.makedirs(RUNS, mode=0o700, exist_ok=True)
        held = open(os.path.join(RUNS, ".lock"), "w")
    except OSError as e:
        raise Stop("Could not use the run record folder (%s), so nothing was changed." % e.strerror)
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        held.close()
        return None
    return held


def save(run):
    try:
        fd, tmp = tempfile.mkstemp(dir=RUNS)             # its own temp file, private to this user
        with os.fdopen(fd, "w") as f:
            json.dump(run, f, indent=2)
        os.replace(tmp, os.path.join(RUNS, run["run"] + ".json"))
    except OSError as e:
        raise Stop("Could not write the run record (%s), so nothing more was made." % e.strerror)


def load(run_id):
    try:
        with open(os.path.join(RUNS, run_id + ".json")) as f:
            run = json.load(f)
        run["made"], run["account"], run["status"]      # a record without these is not one
        return run
    except (OSError, ValueError, KeyError, TypeError):
        raise Stop("No readable run record for %s. List them with: ./niosx demo status" % run_id)


# ---- the Portal ----
@functools.lru_cache(None)      # read once: the account check and every later call use this same key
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


def portal(method, path, body=None, **query):
    """One Portal call. The key goes in on stdin, never on the command line."""
    cmd = ["curl", "-q", "-s", "-K", "-", "--connect-timeout", "5", "--max-time", "30", "-w", "\n%{http_code}"]
    if method != "GET":
        cmd += ["-X", method]
    for name, value in query.items():
        cmd += ["-G", "--data-urlencode", "%s=%s" % (name, value)]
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


def rows(what, path, **query):
    code, data = portal("GET", path, **query)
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


# ---- what a build makes, shared by plan and build ----
def context(c):
    """OWNER from config.env, the template's values, and the server --vmid names."""
    config = ENV("NIOSX_CONFIG") or os.path.join(HERE, "config.env")
    if not os.path.isfile(config):
        raise Stop("Missing config.env. Copy config.env.example and fill it in.")
    p = subprocess.run(["bash", "-c", '. "$1"; . "$2"; niosx_check_no_cr OWNER; '
                        'niosx_check_owner "${OWNER:-}"; printf %s "$OWNER"',
                        "_", config, os.path.join(HERE, "scripts", "lib.sh")], capture_output=True, text=True)
    if p.returncode:
        raise Stop(" ".join(p.stderr.replace("!!", "").split()))
    c.owner = p.stdout
    if not all(re.fullmatch(r"[a-z0-9.-]+", x) for x in TEMPLATE["names"] + [TEMPLATE["dns_parent"]]):
        raise Stop("demo-template.json: names and dns_parent take lowercase letters, digits, dots and hyphens only.")
    c.zone = "%s.%s" % (c.name, TEMPLATE["dns_parent"])
    c.block = ipaddress.ip_network(TEMPLATE["blocks"][c.region])
    c.names = [(n, c.block[10 + i]) for i, n in enumerate(TEMPLATE["names"])]
    c.server = c.ip = None
    if c.vmid:
        try:
            with open(ENV("NIOSX_HOSTS_JSON") or os.path.join(HERE, "terraform", "niosx_hosts.json")) as f:
                mine = [n for n in json.load(f) if n.rpartition("-")[2] == c.vmid]
        except (OSError, ValueError):
            mine = []
        if len(mine) != 1:
            raise Stop("%d saved servers match VM %s, so none was picked. Build one with ./niosx deploy, "
                       "or see yours with ./niosx list." % (len(mine), c.vmid))
        c.server = mine[0]
    name, want = c.names[0]
    c.proof = "DNS query: %s answers %s.%s with %s" % (c.server, name, c.zone, want)
    c.unproved = "Not proved: no server named. Add --vmid N to ask one."


def zone_body(c):
    view = rows("the DNS view", DDI + "dns/view", _filter='name=="%s"' % TEMPLATE["dns_view"])
    if not view:
        raise Stop("DNS view %s was not found." % TEMPLATE["dns_view"])
    body = {"fqdn": c.zone, "view": view[0]["id"], "primary_type": "cloud"}
    c.ns = ""
    if c.server:        # the server must be in the Portal with DNS running, or the names would never answer
        host = rows("the NIOS-X server", "/api/infra/v1/detail_hosts", _filter='display_name=="%s"' % c.server)
        try:
            c.ip = str(ipaddress.ip_address(host[0].get("ip_address"))) if len(host) == 1 else None
        except ValueError:
            c.ip = None
        dns = rows("the server's DNS", DDI + "dns/host", _filter='address=="%s"' % c.ip) if c.ip else []
        if len(dns) != 1:
            raise Stop("%s is not running DNS in the Portal. Check it with ./niosx ready." % c.server)
        body["internal_secondaries"] = [{"host": dns[0]["id"]}]
        c.ns = (dns[0].get("absolute_name") or "").rstrip(".").lower()
    return body


def things(c):
    """Every object, in order: step, kind, plain words, and its body once earlier ids are known."""
    space = "%s-%s" % (c.owner, c.name)
    yield ("site", "ipam/ip_space", "IP space %s, the %s site" % (space, c.region),
           lambda ids: {"name": space, "comment": "Demo site for %s, %s" % (c.name, c.region)})
    yield ("block", "ipam/address_block", "Address block %s from the %s template" % (c.block, c.region),
           lambda ids: {"address": str(c.block.network_address), "cidr": c.block.prefixlen,
                        "space": ids["ipam/ip_space"], "name": c.name})
    yield "dns", "dns/auth_zone", "DNS zone " + c.zone, lambda ids: zone_body(c)
    for name, addr in c.names:
        yield ("dns", "dns/record", "DNS name %s.%s -> %s" % (name, c.zone, addr),
               lambda ids, name=name, addr=addr: {"zone": ids["dns/auth_zone"], "name_in_zone": name,
                                                  "type": "A", "rdata": {"address": str(addr)}})


def answers(c):
    """Ask the server itself over UDP, recursion off. Only an authoritative answer counts, never a cached one."""
    (name, want), ident = c.names[0], secrets.token_bytes(2)
    question = b"".join(bytes([len(part)]) + part.encode() for part in (name + "." + c.zone).split("."))
    question += b"\0\0\1\0\1"                                    # end of name, type A, class IN
    try:
        with socket.socket(socket.AF_INET6 if ":" in c.ip else socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(3)
            s.connect((c.ip, DNS_PORT))
            s.send(ident + b"\0\0\0\1\0\0\0\0\0\0" + question)   # flags all off: no recursion
            reply = s.recv(512)
        if reply[:2] != ident or reply[3] & 15 or not reply[2] & 4:    # not ours, refused, or not its own zone
            return False
        at = 12 + len(question)
        for _ in range(int.from_bytes(reply[6:8], "big")):         # each answer: name, type, ..., address
            while 0 < reply[at] < 192:
                at += reply[at] + 1
            at += 2 if reply[at] >= 192 else 1
            size = int.from_bytes(reply[at + 8:at + 10], "big")
            if reply[at:at + 2] == b"\0\1" and reply[at + 10:at + 10 + size] == want.packed:
                return True
            at += 10 + size
    except (OSError, IndexError):
        pass
    return False


# ---- the commands: each returns (ok, run id) ----
def plan(c):
    context(c)
    lines = [(step, "ok", text) for step, _, text, _ in things(c)]
    lines.append(("prove", "ok", c.proof) if c.server else ("prove", "skip", c.unproved))
    for n, (step, state, text) in enumerate(lines, 1):
        if JSON_OUT:
            say(step, state, text)
        else:
            print(("  %d. " % n if state == "ok" else "  -  ") + text)
    return True, ""


def build(c):
    context(c)
    run = {"run": "%s-%s-%s" % (c.name, time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(2)), "name": c.name,
           "region": c.region, "account": account(), "status": "building", "made": []}
    save(run)
    ids, step = {}, "check"
    try:
        for n, (step, kind, text, body) in enumerate(things(c)):
            say(step, "start", text)
            entry = {"step": step, "kind": kind, "mark": "%s-%d" % (run["run"], n), "text": text, "id": ""}
            body = dict(body(ids), tags={"Site": c.name, "Region": c.region, "Owner": c.owner,
                                         "niosx_demo": entry["mark"]})
            if kind == "dns/auth_zone":             # the server this run named: only its NS is the zone's own
                entry["ns"] = c.ns
            run["made"].append(entry)
            save(run)                               # on record before the create is sent
            code, data = portal("POST", DDI + kind, body)
            oid = (data.get("result") or {}).get("id")
            if 400 <= code < 500:                   # a plain refusal: it was not made
                run["made"].remove(entry)
                save(run)
                raise Stop(text + (" is already there, so it was left alone." if code == 409 else
                                   " was refused by the Portal (%d)." % code))
            if code not in (200, 201) or not oid:
                raise Stop("%s got no clear answer from the Portal (%s). Clear will look for it."
                           % (text, code or "none"))
            entry["id"] = ids[kind] = oid
            save(run)
            say(step, "ok", text, oid)
        step = "prove"
        if not c.server:
            say(step, "skip", c.unproved)
        else:
            say(step, "start", c.proof)
            end = time.time() + WAIT
            while not answers(c):
                if time.time() >= end:
                    raise Stop("%s at %s did not answer for %s.%s from this machine. The names are in "
                               "the Portal. Check the server with ./niosx ready."
                               % (c.server, c.ip, c.names[0][0], c.zone))
                time.sleep(10)
            say(step, "ok", c.proof)
        run["status"] = "built"
    except (Exception, KeyboardInterrupt) as e:
        say(step, "fail", words(e))
        run["status"] = "partial"
    save(run)
    ok = run["status"] == "built"
    if not JSON_OUT:
        print(("Demo %s is ready. Clear it with" if ok else "Stopped. Undo what demo %s made with")
              % c.name + ": ./niosx demo clear --run " + run["run"])
    return ok, run["run"]


def strangers(obj, oid, ours):
    """What sits inside this object that the run did not make. A zone's own records are its SOA, and
    the NS for the server this run named: nothing else, whenever it was added."""
    inside = [r for child, field in INSIDE.get(obj["kind"], [])
              for r in rows("what is inside it", DDI + child, _filter='%s=="%s"' % (field, oid))]
    if obj["kind"] == "dns/auth_zone":      # every zone: read it, then look for zones under it in its view
        code, data = portal("GET", DDI + oid)
        zone = data.get("result") or {}
        if code == 200 and zone.get("fqdn") and zone.get("view"):
            name = zone["fqdn"].rstrip(".")
            inside += [z for z in rows("the zones under it", DDI + "dns/auth_zone",
                                       _filter='fqdn~"%s" and view=="%s"' % (name, zone["view"]))
                       if z.get("fqdn", "").rstrip(".").endswith("." + name)]
        elif code != 404:                   # already gone needs no check; unreadable is not a reason to skip it
            raise Stop("Could not read %s (the Portal answered %s), so it was left alone."
                       % (obj["text"], code or "nothing"))

    def own(r):
        target = ((r.get("rdata") or {}).get("dname") or "").rstrip(".").lower()
        return not r.get("name_in_zone") and (r.get("type") == "SOA" or
                                              r.get("type") == "NS" and target == obj.get("ns") != "")
    return [" ".join(filter(None, [r.get("type"), r.get("absolute_name_spec") or r.get("fqdn")
                                   or "%s/%s" % (r.get("address"), r.get("cidr"))])).rstrip(".")
            for r in inside if r.get("id") not in ours and not own(r)]


def clear(c):
    run = load(c.run)
    if account() != run["account"]:
        raise Stop("This demo was built on a different account than this API key is on. Nothing was removed.")
    ours = {o["id"] for o in run["made"]}
    left = []
    if not run["made"]:
        say("run", "skip", "Nothing left to remove.")
    elif not c.dry_run:
        run["status"] = "clearing"      # stays so if this stops part way
        save(run)
    for obj in reversed(list(run["made"])):         # newest first
        step, text, oid, why = obj["step"], obj["text"], obj["id"], ""
        if not oid:     # its create got no clear answer: look for the tag only it carries
            code, data = portal("GET", DDI + obj["kind"], _tfilter='niosx_demo=="%s"' % obj["mark"])
            found = data.get("results") or []
            if code != 200 or len(found) > 1:
                why = "%s may be left in the Portal: it could not be looked up (the Portal answered %s)." % (
                    text, code or "nothing")
            elif not found:     # not there now, but a create that timed out can still land: keep it on record
                left.append(text)
                say(step, "fail", "%s may be left in the Portal: its create got no clear answer and there is "
                    "no sign of it yet. Run clear again later." % text)
                continue
            else:
                oid = found[0]["id"]
                ours.add(oid)
        if not why:
            inside = strangers(obj, oid, ours)
            if inside:
                why = "%s holds something this demo did not make: %s. It was left alone." % (text, ", ".join(inside))
        if c.dry_run and not why:
            say(step, "skip", "Would remove " + text, oid)
            continue
        if not why:
            say(step, "start", "Removing " + text, oid)
            code = portal("DELETE", DDI + oid)[0]
            if code not in (200, 204, 404):
                why = "%s was not removed (the Portal answered %s)." % (text, code or "nothing")
        if why:
            say(step, "fail", why + " Nothing older was touched.", oid)
            return False, c.run
        run["made"].remove(obj)
        save(run)
        say(step, "ok", "Removed " + text, oid)
    if not c.dry_run:
        run["status"] = "partial" if left else "cleared"
        save(run)
    return not left, c.run


def status(c):
    ids = [c.run] if c.run else sorted((f[:-5] for f in os.listdir(RUNS) if f.endswith(".json")),
                                       key=lambda i: i[-20:]) if os.path.isdir(RUNS) else []
    idle = lock() if ids else None      # nobody is building or clearing right now
    if idle:
        idle.close()
    shown = 0
    for run_id in ids:
        try:
            r = load(run_id)
        except Stop:
            r = {"run": run_id, "name": "", "region": "", "status": "", "made": []}
        left, state = len(r["made"]), r["status"]
        if state == "cleared":
            continue
        if state == "built":
            text = "Built, %d to clear" % left
        elif state == "clearing":
            text = "Clear stopped part way, %d left" % left if idle else "Clearing now"
        else:
            state = "partial"
            text = ("Building now" if r["status"] == "building" and not idle else
                    "Stopped part way, %d left to clear" % left if r["status"] else "Run record cannot be read")
        shown += 1
        if JSON_OUT:
            print(json.dumps({"run": r["run"], "name": r["name"], "region": r["region"], "state": state, "text": text}))
            continue
        print("%s  %s, %s: %s" % (r["run"], r["name"], r["region"], text))
        for obj in r["made"] if c.run else []:
            print("      " + obj["text"] + ("" if obj["id"] else " (not confirmed)"))
    if not shown and not JSON_OUT:
        print("No demos to clear.")
    return True, ""


class Parser(argparse.ArgumentParser):
    def error(self, message):       # with --json, a bad argument still ends with the final line
        if JSON_OUT:
            raise Usage(message)
        super().error(message)


def matching(pattern, hint):
    def check(value):
        if not re.fullmatch(pattern, value):
            raise argparse.ArgumentTypeError(hint)
        return value
    return check


def parse():
    if BAD_SETTING:
        raise Stop(BAD_SETTING)
    p = Parser(prog="./niosx demo", description="Build a customer demo in the Portal and clear exactly "
               "what that run made. Start with plan. VMs stay with ./niosx deploy and teardown.")
    sub = p.add_subparsers(dest="cmd", required=True)
    run_id = matching(r"[a-z0-9-]+", "use the run id that build printed")
    for cmd, about in (("plan", "list what build would make, and make nothing"),
                       ("build", "a site, an address block, DNS names, then a DNS query")):
        s = sub.add_parser(cmd, help=about)
        s.add_argument("--name", required=True, help="customer or call name, like acme-bank", type=matching(
            r"[a-z0-9][a-z0-9-]{0,28}[a-z0-9]", "use lowercase letters, digits and hyphens, 2 to 30 long"))
        s.add_argument("--region", required=True, choices=list(TEMPLATE["blocks"]))
        s.add_argument("--vmid", type=matching(r"[1-9][0-9]{2,8}", "use a VM number, 100 or higher"),
                       help="a NIOS-X server you already built, to serve the names and answer the query")
    s = sub.add_parser("clear", help="remove what one run made, newest first")
    s.add_argument("--run", required=True, type=run_id)
    s.add_argument("--dry-run", action="store_true", help="show what would go, remove nothing")
    sub.add_parser("status", help="demos not cleared yet").add_argument("--run", type=run_id)
    for s in sub.choices.values():
        s.add_argument("--json", action="store_true", help="one JSON object per line")
    return p.parse_args()


def main():
    ok, run, code, held = False, "", 1, None
    try:
        c = parse()
        run = c.run if c.cmd == "clear" else ""
        if c.cmd in ("build", "clear"):
            held = lock()
            if not held:
                raise Stop("Another demo build or clear is running. Try again when it finishes.")
        ok, run = {"plan": plan, "build": build, "clear": clear, "status": status}[c.cmd](c)
    except (Exception, KeyboardInterrupt) as e:
        say("check", "fail", words(e))
        code = 2 if isinstance(e, Usage) else 1
    if JSON_OUT:
        print(json.dumps({"done": True, "ok": ok, "run": run}))
    sys.exit(0 if ok else code)


main()
