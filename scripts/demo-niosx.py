#!/usr/bin/env python3
"""./niosx demo: build a customer demo in the Portal, and clear exactly what it made.

Each object goes into the run record before its create is sent, under a tag
only that object carries, and its id is filled in when the Portal answers.
Clear deletes by recorded id, newest first. It never builds or removes a VM.
"""
import ipaddress, json, os, re, secrets, socket, subprocess, time

import portal as shared
from portal import DDI, ENV, HERE, JSON_OUT, Parser, Stop, account, matching, portal, rows, save, say, words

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
    if c.server:        # the server must be in the Portal with DNS running, or the names would never answer
        host = rows("the NIOS-X server", "/api/infra/v1/detail_hosts", _filter='display_name=="%s"' % c.server)
        try:
            c.ip = str(ipaddress.ip_address(host[0].get("ip_address"))) if len(host) == 1 else None
        except ValueError:
            c.ip = None
        dns = rows("the server's DNS", DDI + "dns/host", _filter='address=="%s"' % c.ip) if c.ip else []
        if len(dns) != 1:
            raise Stop("%s is not running DNS in the Portal. Check it with ./niosx ready %s." % (c.server, c.vmid))
        body["internal_secondaries"] = [{"host": dns[0]["id"]}]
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
                               "the Portal. Check the server with ./niosx ready %s."
                               % (c.server, c.ip, c.names[0][0], c.zone, c.vmid))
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
    s.add_argument("--forget", metavar="MARK", help="drop the one object with this mark from the record, if it "
                   "cannot be found: only when you know its create never landed")
    sub.add_parser("status", help="demos not cleared yet").add_argument("--run", type=run_id)
    for s in sub.choices.values():
        s.add_argument("--json", action="store_true", help="one JSON object per line")
    return p.parse_args()


shared.finish(parse, {"plan": plan, "build": build, "clear": shared.clear, "status": shared.status}, ("build", "clear"),
              "Another demo build or clear is running. Try again when it finishes.")
