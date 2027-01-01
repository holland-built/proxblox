#!/usr/bin/env python3
"""./niosx demo: build a customer demo in the Portal, and clear exactly what it made.

Each object goes into the run record before its create is sent, under a tag
only that object carries, and its id is filled in when the Portal answers.
Clear deletes by recorded id, newest first. It never builds or removes a VM.
"""
import ipaddress, json, os, re, secrets, signal, socket, time

import portal as shared
import site_check
from site_network import demo_template
from portal import DDI, ENV, HERE, JSON_OUT, Parser, Stop, account, matching, owner, portal, rows, save, say, words

BAD_SETTING = None      # said inside main, so even this ends with the final JSON line
try:
    WAIT = int(ENV("NIOSX_DEMO_WAIT") or 180)       # seconds for a new zone to reach the server
    DNS_PORT = int(ENV("NIOSX_DNS_PORT") or 53)
    TEMPLATE = demo_template()
    TEMPLATE["blocks"], TEMPLATE["names"], TEMPLATE["dns_parent"], TEMPLATE["dns_view"]
except (OSError, ValueError, KeyError, TypeError) as _e:
    TEMPLATE = {"blocks": {}}
    BAD_SETTING = ("A setting cannot be used (%s). NIOSX_DEMO_WAIT and NIOSX_DNS_PORT take a number, and "
                   "scripts/demo-template.json needs blocks, names, dns_parent and dns_view." % _e)


# ---- what a build makes, shared by plan and build ----
HOSTS = "/api/infra/v1/detail_hosts"


def owned(name, who):
    return len(name) <= 63 and re.fullmatch(re.escape(who) + "-[0-9]+", name)


def address(host):
    try:
        return str(ipaddress.ip_address(host.get("ip_address")))
    except ValueError:
        return ""


def dns_hosts(ip):
    return shared.every("the server's DNS", DDI + "dns/host", _filter='address=="%s"' % ip) if ip else []


def servers(c):
    who, seen = owner(), {}
    for host in shared.every("NIOS-X servers", HOSTS):
        name = host.get("display_name") or ""
        if owned(name, who):
            if name in seen:
                raise Stop("More than one server is named %s. No server was picked." % name)
            seen[name] = host
    for name, host in sorted(seen.items()):
        ip, state = address(host), host.get("composite_status") or "unknown"
        dns = len(dns_hosts(ip)) == 1
        if JSON_OUT:
            print(json.dumps(dict(server=name, ip=ip, state=state, dns=dns)))
        else:
            print(name, ip, state, "DNS" if dns else "no DNS")
    return True, ""


def context(c):
    c.owner = owner()
    if not all(re.fullmatch(r"[a-z0-9.-]+", x) for x in TEMPLATE["names"] + [TEMPLATE["dns_parent"]]):
        raise Stop("demo-template.json: names and dns_parent take lowercase letters, digits, dots and hyphens only.")
    c.zone = "%s.%s" % (c.name, TEMPLATE["dns_parent"])
    c.block = ipaddress.ip_network(TEMPLATE["blocks"][c.region])
    c.names = [(n, c.block[10 + i]) for i, n in enumerate(TEMPLATE["names"])]
    c.ip = None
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
    if c.server and not owned(c.server, c.owner):
        raise Stop("Pick one of your servers, named %s followed by a hyphen and digits." % c.owner)
    name, want = c.names[0]
    c.proof = "DNS query: %s answers %s.%s with %s" % (c.server, name, c.zone, want)
    c.unproved = "Not proved: no server named. Add --vmid N to ask one."


def zone_body(c):
    view = rows("the DNS view", DDI + "dns/view", _filter='name=="%s"' % TEMPLATE["dns_view"])
    if not view:
        raise Stop("DNS view %s was not found." % TEMPLATE["dns_view"])
    body = {"fqdn": c.zone, "view": view[0]["id"], "primary_type": "cloud"}
    if c.server:        # the server must be in the Portal with DNS running, or the names would never answer
        host = shared.every("the NIOS-X server", HOSTS, _filter='display_name=="%s"' % c.server)
        if len(host) != 1 or host[0].get("display_name") != c.server:
            raise Stop("Expected one server named %s. Found %d." % (c.server, len(host)))
        if host[0].get("composite_status", "online") != "online":
            raise Stop("%s is not online." % c.server)
        c.ip = address(host[0])
        dns = dns_hosts(c.ip)
        if len(dns) != 1:
            raise Stop("%s is not running DNS in the Portal. Check it with ./niosx ready %s."
                       % (c.server, c.server.rpartition("-")[2]))
        body["internal_secondaries"] = [{"host": dns[0]["id"]}]
    return body


def look(c):
    space = c.owner + "-" + c.name
    if (rows("IP spaces", DDI + "ipam/ip_space", _filter='name=="%s"' % space)
            or rows("DNS zones", DDI + "dns/auth_zone", _filter='fqdn=="%s"' % c.zone)):
        raise Stop("%s is already in this account. Pick another name." % c.zone)
    # Keep --vmid's original order. A Portal name can be checked before the first write.
    c.zone_body = zone_body(c) if c.server and not c.vmid else None


def things(c):
    """Every object, in order: step, kind, plain words, and its body once earlier ids are known."""
    space = "%s-%s" % (c.owner, c.name)
    yield ("site", "ipam/ip_space", "IP space %s, the %s site" % (space, c.region),
           lambda ids: {"name": space, "comment": "Demo site for %s, %s" % (c.name, c.region)})
    yield ("block", "ipam/address_block", "Address block %s from the %s template" % (c.block, c.region),
           lambda ids: {"address": str(c.block.network_address), "cidr": c.block.prefixlen,
                        "space": ids["ipam/ip_space"], "name": c.name})
    yield "dns", "dns/auth_zone", "DNS zone " + c.zone, lambda ids: c.zone_body or zone_body(c)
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
            if ENV("HUB_DEMO") == "1":
                import practice
                s.connect(practice.resolver(c.ip))
            else:
                s.connect((c.ip, DNS_PORT))
            s.send(ident + b"\0\0\0\1\0\0\0\0\0\0" + question)   # flags all off: no recursion
            reply = s.recv(512)
        if (len(reply) < 12 or reply[:2] != ident or reply[3] & 15 or reply[2] & 0xfe != 0x84
                or reply[4:8] != b"\0\1\0\1" or reply[12:12 + len(question)] != question):
            return "wrong answer"
        at = 12 + len(question)
        # One authoritative A record for the name we asked about, compressed or in full.
        if reply[at:at + 2] == b"\xc0\x0c":
            at += 2
        elif reply[at:at + len(question) - 4] == question[:-4]:
            at += len(question) - 4
        else:
            return "wrong answer"
        if reply[at:at + 4] == b"\0\1\0\1" and reply[at + 8:at + 14] == b"\0\4" + want.packed:
            return "answered"
    except (OSError, IndexError):
        return "no answer yet. A new demo can take 2 minutes to reach the server. After that, check your VPN"
    return "wrong answer"


# ---- the commands: each returns (ok, run id) ----
def plan(c):
    context(c)
    if c.look:
        look(c)
    lines = [(step, "ok", text) for step, _, text, _ in things(c)]
    lines.append(("prove", "ok", c.proof) if c.server else ("prove", "skip", c.unproved))
    for n, (step, state, text) in enumerate(lines, 1):
        if JSON_OUT:
            say(step, state, text)
        else:
            print(("  %d. " % n if state == "ok" else "  -  ") + text)
    return True, ""


def build(c):
    request = ENV("NIOSX_DEMO_JOB")
    if request:     # finish holds the write lock, even across two app processes
        for filename in os.listdir(shared.RUNS):
            if filename.endswith(".json"):
                previous = shared.load(filename[:-5])
                if previous.get("demo_job") == request and previous["status"] != "cleared":
                    raise Stop("This demo is already on record. Look in Undo.")
    context(c)
    run = {"run": "%s-%s-%s" % (c.name, time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(2)), "name": c.name,
           "region": c.region, "account": account(), "status": "building", "created": time.time(), "made": []}
    if request:
        run["demo_job"] = request
    look(c)
    run.update(space=c.owner + "-" + c.name, block=str(c.block), zone=c.zone,
               names=[[n, str(ip)] for n, ip in c.names], server=c.server or "", ip=c.ip or "", links={})
    save(run)
    ids, step = {}, "check"
    try:
        for n, (step, kind, text, body) in enumerate(things(c)):
            say(step, "start", text)
            entry = {"step": step, "kind": kind, "mark": "%s-%d" % (run["run"], n), "text": text, "id": ""}
            body = dict(body(ids), tags={"Site": c.name, "Region": c.region, "Owner": c.owner,
                                         "niosx_demo": entry["mark"]})
            run["made"].append(entry)
            run["ip"] = c.ip or ""
            save(run)                               # on record before the create is sent
            code, data = portal("POST", DDI + kind, body)
            oid = (data.get("result") or {}).get("id")
            if 400 <= code < 500:                   # a plain refusal: it was not made
                run["made"].remove(entry)
                save(run)
                raise Stop(text + (" is already there, so it was left alone." if code == 409 else
                                   " was refused by the Portal (%d)." % code))
            if code not in (200, 201) or not oid:
                raise Stop("%s got no clear answer from the Portal (%s). Undo will look for it."
                           % (text, code or "none"))
            entry["id"] = ids[kind] = oid
            run["links"][link(kind, n)] = oid
            save(run)
            say(step, "ok", text, oid)
        step = "prove"
        if c.no_prove:
            say(step, "skip", "Ask the server separately." if c.server else c.unproved)
        elif not c.server:
            say(step, "skip", c.unproved)
        else:
            say(step, "start", c.proof)
            end = time.time() + WAIT
            while answers(c) != "answered":
                if time.time() >= end:
                    raise Stop("%s at %s did not answer for %s.%s from this machine. The names are in "
                               "the Portal. Check the server with ./niosx ready %s."
                               % (c.server, c.ip, c.names[0][0], c.zone, c.server.rpartition("-")[2]))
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


def link(kind, index):
    return {"ipam/ip_space": "site", "ipam/address_block": "block",
            "dns/auth_zone": "zone"}.get(kind, "record%d" % (index - 2))


def details(run):
    """Older records kept the expected values only in the description of each create."""
    info = dict(name=run["name"], region=run["region"], space="", block="", zone="", names=[],
                server=run.get("server", ""), ip=run.get("ip", ""), links={}, made=len(run["made"]))
    if all(k in run for k in ("space", "block", "zone", "names", "links")):
        info.update({k: run[k] for k in ("space", "block", "zone", "names", "links")})
        return info
    for i, obj in enumerate(run["made"]):
        kind, text = obj["kind"], obj["text"]
        info["links"][link(kind, i)] = obj["id"]
        if kind == "ipam/ip_space":
            info["space"] = text.split()[2].rstrip(",")
        elif kind == "ipam/address_block":
            info["block"] = text.split()[2]
        elif kind == "dns/auth_zone":
            info["zone"] = text.split()[2]
        elif kind == "dns/record":
            info["names"].append([text.split()[2].removesuffix("." + info["zone"]), text.split()[-1]])
    return info


def matches(info, i, obj, found):
    if i == 0:
        return obj["kind"] == "ipam/ip_space" and found.get("name") == info["space"]
    if i == 1:
        return (obj["kind"] == "ipam/address_block" and found.get("space") == info["links"]["site"]
                and "%s/%s" % (found.get("address"), found.get("cidr")) == info["block"])
    if i == 2:
        return obj["kind"] == "dns/auth_zone" and (found.get("fqdn") or "").rstrip(".") == info["zone"]
    name, ip = info["names"][i - 3]
    return (obj["kind"] == "dns/record" and found.get("zone") == info["links"]["zone"]
            and found.get("type") == "A" and found.get("name_in_zone") == name
            and (found.get("rdata") or {}).get("address") == ip)


def inspect_demo(c):
    if c.attempt:
        signal.alarm(40)  # Bound the whole read, including a stalled or paginated Portal.
        shared.FINAL["attempt"] = c.attempt
    if c.host_check:
        health, _ = site_check.host(c.host_check, c.required.split(","))
        shared.FINAL.update(health=health, server=c.host_check)
        return True, ""
    run = shared.load(c.run)
    if c.meeting and run["run"] != c.run:
        raise Stop("Check the run in Undo.")
    if c.meeting and run.get("job") == "office" and run["account"] == account():
        shared.FINAL.update(site_check.meeting(run, None, False, answers))
        return True, c.run
    if run.get("job") or run["account"] != account():
        raise Stop("Pick a demo built in this account.")
    info = details(run)
    missing = []
    ready = (run["status"] == "built" and info["made"] == len(info["names"]) + 3
             and len(info["names"]) == len(TEMPLATE["names"]))
    for i, obj in enumerate(run["made"]):
        try:
            if not obj["id"]:
                missing.append(dict(mark=obj["mark"], text=obj["text"]))
                raise Stop("Not confirmed: " + obj["text"])
            found = shared.held(obj, obj["id"], "niosx_demo")
            if not found or not matches(info, i, obj, found):
                raise Stop(("Changed: " if found else "Missing: ") + obj["text"])
            if found.get("disabled"):
                raise Stop("Turned off: " + obj["text"])
            say(obj["step"], "ok", obj["text"], obj["id"])
        except Stop as e:
            ready = False
            say(obj["step"], "fail", str(e), obj["id"])
    result = None
    if c.ask and (not c.meeting or c.name) and info["ip"] and info["names"]:
        c.ip, c.zone = str(ipaddress.ip_address(info["ip"])), info["zone"]
        name, ip = info["names"][0]
        if c.name:      # a name added since
            name, ip = c.name, c.value
        c.names = [(name, ipaddress.ip_address(ip))]
        result = answers(c)
        say("prove", "ok" if result == "answered" else "fail", "%s answered: %s.%s is at %s" % (
            info["server"], name, c.zone, ip) if result == "answered" else "%s: %s" % (info["server"], result))
    shared.FINAL.update(demo=info, ready=ready, unconfirmed=missing)
    if c.meeting:
        complete = ready and all(obj.get("mark") == "%s-%d" % (c.run, i) for i, obj in enumerate(run["made"]))
        shared.FINAL.update(site_check.meeting(run, info, complete, answers))
        if c.ask and c.name and result != "answered":
            shared.FINAL["ready"] = False
    return True, c.run


def check(c):
    try:
        return inspect_demo(c)
    except (Stop, KeyError, TypeError, IndexError, ValueError, AttributeError) as e:
        say("check", "fail", str(e) if isinstance(e, Stop) else "Run record cannot be read.")
        shared.FINAL.update(ready=False, unconfirmed=[])
        return False, c.run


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
        s.add_argument("--look" if cmd == "plan" else "--no-prove", action="store_true",
                       help="check for existing names" if cmd == "plan" else "skip the DNS query")
        target = s.add_mutually_exclusive_group()
        target.add_argument("--server", type=matching(r"[A-Za-z0-9-]{1,63}", "use the Portal server name"))
        target.add_argument("--vmid", type=matching(r"[1-9][0-9]{2,8}", "use a VM number, 100 or higher"),
                       help="a NIOS-X server you already built, to serve the names and answer the query")
    sub.add_parser("servers", help="list your NIOS-X servers")
    s = sub.add_parser("check", help="read a demo back from the Portal")
    target = s.add_mutually_exclusive_group(required=True)
    target.add_argument("--run", type=run_id)
    target.add_argument("--host-check")
    s.add_argument("--required", default="")
    s.add_argument("--attempt", type=matching(r"[0-9a-f]{32}", "invalid check identifier"))
    s.add_argument("--meeting", action="store_true", help="verify host, running services and a live DNS answer")
    s.add_argument("--ask", action="store_true", help="also ask the server once")
    s.add_argument("--name", type=matching(r"[A-Za-z0-9_.-]{1,200}", "use a name in the demo's zone"), help="ask for this name, with --value")
    s.add_argument("--value", type=ipaddress.IPv4Address, help="the address it should have")
    s = sub.add_parser("clear", help="remove what one run made, newest first")
    s.add_argument("--run", required=True, type=run_id)
    s.add_argument("--dry-run", action="store_true", help="show what would go, remove nothing")
    s.add_argument("--forget", metavar="MARK", help="drop the one object with this mark from the record, if it "
                   "cannot be found: only when you know its create never landed")
    sub.add_parser("status", help="demos not cleared yet").add_argument("--run", type=run_id)
    for s in sub.choices.values():
        s.add_argument("--json", action="store_true", help="one JSON object per line")
    return p.parse_args()


shared.finish(parse, {"servers": servers, "check": check, "plan": plan, "build": build, "clear": shared.clear, "status": shared.status}, ("build", "clear"),
              "Another demo build or clear is running. Try again when it finishes.")
