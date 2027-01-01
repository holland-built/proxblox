"""Network additions and a read-only comparison with the regional demo template."""
import ipaddress
import json
import os
import re
import time

import portal as shared
import site_check
import site_end
from portal import DDI, ENV, HERE, Stop, every, say


def demo_template():
    with open(os.path.join(HERE, "scripts", "demo-template.json")) as f:
        template = json.load(f)
    if ENV("HUB_DEMO") == "1":
        template["blocks"] = {"Americas": "192.0.2.0/24", "Europe": "198.51.100.0/24",
                              "Asia Pacific": "203.0.113.0/24"}
    return template


def arguments(parser):
    parser.add_argument("--space", required=True, help="IP space name")
    parser.add_argument("--address", required=True, help="network and size, such as 192.0.2.0/24")
    parser.add_argument("--name", required=True, help="name for the network")
    parser.add_argument("--kind", choices=("subnet", "block"), default="subnet")
    parser.add_argument("--range", help="optional DHCP range in a subnet, such as 192.0.2.10-192.0.2.40")


def space_named(name):
    if not re.fullmatch(r'[^"\\\x00-\x1f]{1,253}', name) or not name.strip():
        raise Stop("Use an IP space name without quotes, backslashes or control characters.")
    spaces = every("IP spaces", DDI + "ipam/ip_space", _filter='name=="%s"' % name)
    if len(spaces) != 1:
        raise Stop("There is no IP space named %s." % name if not spaces else
                   "%d IP spaces are named %s, so none was picked." % (len(spaces), name))
    return spaces[0]


def networks(space):
    query = 'space=="%s"' % space["id"]
    for kind in ("address_block", "subnet"):
        for row in every("networks", DDI + "ipam/" + kind, _filter=query):
            try:
                net = ipaddress.ip_network("%s/%s" % (row["address"], row["cidr"]))
            except (KeyError, ValueError):
                raise Stop("Could not read the address and size of a network in this IP space.")
            yield kind, net, row


def check_range(space, start, end):
    query = 'space=="%s"' % space["id"]
    for kind, low, high in (("range", "start", "end"), ("address", "address", "address")):
        for row in every("existing " + kind + " entries", DDI + "ipam/" + kind, _filter=query):
            try:
                first = ipaddress.ip_address(row[low])
                last = ipaddress.ip_address(row[high])
            except (KeyError, ValueError):
                raise Stop("Could not check an existing %s against this DHCP range." % kind)
            if first.version == last.version == 4 and first <= end and start <= last:
                raise Stop("The DHCP range overlaps an existing %s at %s." % (kind, first))


def network_survey(api, c):
    try:
        if "/" not in c.address or "%" in c.address:
            raise ValueError
        net = ipaddress.ip_network(c.address)
    except ValueError:
        raise Stop("Use the network's first address and size, such as 192.0.2.0/24.")
    if not c.name.strip() or re.search(r"[\x00-\x1f]", c.name):
        raise Stop("Give the network a name without control characters.")
    account = api.account()
    space = space_named(c.space)
    parents = []
    for kind, other, row in networks(space):
        if not net.overlaps(other):
            continue
        if kind == "address_block" and net != other and net.subnet_of(other):
            parents.append(row["id"])
        else:
            raise Stop("%s overlaps an existing %s %s in %s." % (net, kind.replace("_", " "), other, c.space))
    label, kind = ("Subnet", "ipam/subnet") if c.kind == "subnet" else ("Address block", "ipam/address_block")
    body = dict(space=space["id"], name=c.name, address=str(net.network_address), cidr=net.prefixlen)
    items = [("%s %s (%s) in %s" % (label, net, c.name, c.space), kind, body)]
    if c.range is not None:
        try:
            start, end = map(ipaddress.IPv4Address, c.range.split("-"))
            if (c.kind != "subnet" or net.version != 4 or
                    not net.network_address < start <= end < net.broadcast_address):
                raise ValueError
        except ValueError:
            raise Stop("The DHCP range must be a first and last address inside %s." % net if c.kind == "subnet" and net.version == 4 else
                       "Only an IPv4 subnet can have a DHCP range.")
        check_range(space, start, end)
        items.append(("DHCP range " + c.range, "ipam/range", dict(space=space["id"], start=str(start), end=str(end))))
    notes = [] if parents or kind == "ipam/address_block" else ["%s is not inside any address block in %s." % (net, c.space)]
    return dict(account=account, items=items, notes=notes, state=api.digest(c.space, items, parents))


def compare(api, c):
    """The demo is one block, a zone and A records. Never make a plan or take a write lock."""
    template = demo_template()
    regions = template["blocks"]
    if c.template and c.template not in regions:
        raise Stop("Choose a template from " + ", ".join(regions) + ".")
    space = space_named(c.space)
    live = list(networks(space))
    tags = space.get("tags") or {}
    region = c.template or tags.get("Region")
    if not region:
        matches = [r for r, cidr in regions.items() if any(k == "address_block" and str(n) == cidr
                                                           for k, n, row in live)]
        if len(matches) == 1:
            region = matches[0]
    if region not in regions:
        raise Stop("Could not identify the template. Use --template with " + ", ".join(regions) + ".")
    block = ipaddress.ip_network(regions[region])
    site = tags.get("Site") or c.space
    owner = tags.get("Owner")
    if owner and c.space.startswith(owner + "-"):
        site = c.space[len(owner) + 1:]
    elif not tags.get("Site"):
        names = [row.get("name") for kind, net, row in live if kind == "address_block" and net == block]
        if len(names) == 1 and names[0] and c.space.endswith("-" + names[0]):
            site = names[0]
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", site):
        raise Stop("Could not determine the DNS site name from the Site tag or IP space.")
    expected = {"Site": site, "Region": region}
    if c.space.endswith("-" + site):
        expected["Owner"] = c.space[:-(len(site) + 1)]
    findings, mine = [], api.recorded(api.account())     # what a job here made is told apart from what someone else added

    def extra(what, row):
        findings.append(("Added here: %s." if row.get("id") in mine else "Extra %s.") % what)

    def check_tags(label, row):
        for key, want in expected.items():
            value = (row.get("tags") or {}).get(key)
            if value != want:
                findings.append("%s tag %s on %s. Expected %s, found %s." %
                                ("Missing" if value is None else "Changed", key, label, want, value))

    check_tags(c.space, space)
    matched = False
    for kind, net, row in live:
        if kind != "address_block" or net != block or matched:
            extra("%s %s" % (kind.replace("_", " "), net), row)
            if row.get("id") in mine:
                continue
        else:
            matched = True
            if row.get("name") != site:
                findings.append("Changed block name. Expected %s, found %s." % (site, row.get("name") or "none"))
        check_tags(str(net), row)
    if not matched:
        findings.append("Missing address block %s." % block)

    fqdn = site + "." + template["dns_parent"]
    view = api.view_id(template["dns_view"])
    zones = every("DNS zones", DDI + "dns/auth_zone", _filter='fqdn=="%s" and view=="%s"' % (fqdn, view))
    if len(zones) > 1:
        raise Stop("More than one DNS zone matches " + fqdn + ".")
    if not zones:
        findings.append("Missing DNS zone %s." % fqdn)
    else:
        zone = zones[0]
        check_tags(fqdn, zone)
        if zone.get("disabled"):
            findings.append("Disabled DNS zone %s." % fqdn)
        if zone.get("primary_type") != "cloud":
            findings.append("Changed DNS zone %s. Expected a primary cloud zone." % fqdn)
        names = {name: str(block[10 + i]) for i, name in enumerate(template["names"])}
        records = every("DNS records", DDI + "dns/record", _filter='zone=="%s"' % zone["id"])
        for record in records:
            name = (record.get("name_in_zone") or "").lower()
            kind = record.get("type")
            if not name and kind in ("NS", "SOA") and record.get("source") == ["SYSTEM"]:
                continue
            if kind != "A" or name not in names:
                extra("%s record %s" % (kind, name or "@"), record)
                continue
            check_tags(name, record)
            want = names.pop(name)
            address = (record.get("rdata") or {}).get("address")
            if address != want or record.get("disabled"):
                findings.append("Changed A record %s. Expected %s, found %s." %
                                (name, want, "disabled" if record.get("disabled") else address))
        findings.extend("Missing A record %s (%s)." % item for item in names.items())

    for text in findings:
        say("compare", "skip", text)
    say("compare", "ok", "%s compared with %s. %d differences." % (c.space, region, len(findings))
        if findings else "%s matches the %s template." % (c.space, region))
    return True, ""


# A customer demo owns a block. Its optional DHCP step owns just two children,
# saved as a normal network job so even older versions can undo the whole demo.
def owned(run, index, kind, tag):
    obj = run["made"][index]
    if (obj["kind"] != kind or obj["mark"] != "%s-%d" % (run["run"], index)
            or not re.fullmatch(kind + "/[A-Za-z0-9_-]+", obj["id"])):
        raise Stop("Cannot identify this demo’s network. Check Undo.")
    row = shared.held(obj, obj["id"], tag)
    if not row or row.get("id") != obj["id"] or row.get("disabled"):
        raise Stop("Cannot confirm this demo’s network. Check Undo.")
    return row


def endpoints(names, space, records):
    if not all(names) or names[0] == names[1]:
        raise Stop("Choose two different hosts with DHCP.")
    ids = []
    for name in names:
        if any(r.get("job") == "office" and r.get("server") == name for r in records):
            raise Stop("An office uses %s. Pick a spare host." % name)
        state, host = site_check.host(name, ["dhcp"])
        if state == "offline":
            raise Stop("Turn on %s in Hosts or pick another host." % name)
        legacy = str(host.get("legacy_id") or "")
        if state != "passed" or not re.fullmatch("[A-Za-z0-9_-]+", legacy):
            raise Stop("DHCP is not running on %s. Pick a host with DHCP or build one in Hosts." % name)
        oid = "dhcp/host/" + legacy
        code, data = shared.portal("GET", DDI + oid)
        row = data.get("result") or {}
        if (code != 200 or row.get("id") != oid or row.get("name") != name or row.get("disabled")
                or row.get("type") != "bloxone_ddi" or oid in ids):
            raise Stop("Cannot confirm two separate NIOS-X DHCP hosts. Check the hosts in the Portal.")
        if row.get("ip_space") and row["ip_space"] != space:
            raise Stop("%s uses another IP space. Pick a spare host." % name)
        ids.append(oid)
    for pair in every("DHCP pairs", DDI + "dhcp/ha_group", _fields="id,hosts"):
        if not pair.get("hosts") or any(not h.get("host") or h["host"] in ids for h in pair["hosts"]):
            raise Stop("Check DHCP pairs in the Portal. Pick two hosts outside a pair.")
    return ids


def assignments(run, space, net, ids):
    if run["status"] != "built" or len(run["made"]) != 2:
        raise Stop("Setup stopped part way. Undo the practice network and prepare it again.")
    subnet, span = [owned(run, i, kind, "niosx_change") for i, kind in enumerate(("ipam/subnet", "ipam/range"))]
    if (subnet.get("space") != space or span.get("space") != space or span.get("parent") != subnet["id"]
            or subnet.get("address") != str(net[0]) or str(subnet.get("cidr")) != str(net.prefixlen)
            or span.get("start") != str(net[10]) or span.get("end") != str(net[20])
            or any(r.get("dhcp_host") not in ids for r in (subnet, span))
            or shared.strangers(run["made"][0], subnet["id"], {span["id"]}, subnet)):
        raise Stop("Cannot confirm the practice network and range. Check them in the Portal before continuing.")
    return [subnet["dhcp_host"], span["dhcp_host"]]


def own_host():
    return re.escape(shared.owner()) + "-[A-Za-z0-9]+"


def lesson_hosts(records):
    pattern = own_host()
    offices = {r.get("server") for r in records if r.get("job") == "office"}
    services = {r.get("name"): r for r in every("DHCP hosts", DDI + "dhcp/host", _fields="id,name,ip_space")}
    options = []
    for row in every("hosts", site_check.INFRA + "detail_hosts"):
        name = row.get("display_name") or ""
        if not re.fullmatch(pattern, name):
            continue
        reason = ("used by an office" if name in offices else "turn on in Hosts" if row.get("composite_status") != "online"
                  else "no DHCP" if name not in services else "another IP space" if services[name].get("ip_space") else "")
        options.append((reason, name))
    for reason, name in sorted(options):
        say("host", "ok", name + (" (%s)" % reason if reason else ""), name)
    return True, ""


def prepare_lesson(api, c, demo, net, names, ids):
    acct, sid = demo["account"], demo["made"][0]["id"]
    c.name, c.space, c.address, c.kind = "DHCP practice", demo["space"], str(net), "subnet"
    c.range = "%s-%s" % (net[10], net[20])
    survey = network_survey(api, c)
    items = survey["items"]
    if survey["account"] != acct or any(body["space"] != sid for _, _, body in items):
        raise Stop("The demo space changed. Check again.")
    state = api.digest(c.demo, names, ids, survey["state"])
    if c.cmd == "plan":
        for text, _, _ in items:
            say("add", "ok", text + " on " + names[0])
        say("note", "skip", "Move to %s later. Undo removes both items and keeps both hosts." % names[1])
        api.keep_plan("network", acct, state)
        return True, ""
    api.use_plan("network", c, acct, state)
    run = api.new_run("network", c.name, "", acct, c.ticket or "", lesson=dict(names=names, ids=ids))
    for text, kind, body in items:
        api.make(run, "add", kind, text, dict(body, dhcp_host=ids[0]), c.ticket)
    run["status"] = "built"
    shared.save(run)
    return True, run["run"]


def lesson(api, c):
    started = time.monotonic()
    demo = shared.load(c.demo)
    acct = shared.account()
    if demo["run"] != c.demo or demo["account"] != acct or demo["status"] != "built" or demo.get("job"):
        raise Stop("Open a finished customer demo on this account.")
    records = [r for r in site_end.records() if r["account"] == acct and r["status"] != "cleared"]
    jobs = [r for r in records if r.get("demo") == c.demo and r.get("job") == "network" and r.get("lesson")]
    if len(jobs) > 1:
        raise Stop("More than one practice network. Check Undo.")
    run = jobs[0] if jobs else None
    shared.FINAL["attempt"] = c.attempt or ""
    if c.cmd == "read" and not run:
        return lesson_hosts(records)
    space = owned(demo, 0, "ipam/ip_space", "niosx_demo")
    block = owned(demo, 1, "ipam/address_block", "niosx_demo")
    sid = space["id"]
    if block.get("space") != sid or space.get("name") != demo["space"] or (
            block["address"] + "/" + str(block["cidr"]) != demo["block"]):
        raise Stop("The demo block changed. Check the network in the Portal.")
    # Reserve the last /26, away from the demo names near the start of the block.
    net = ipaddress.IPv4Network((ipaddress.IPv4Network(demo["block"])[-64], 26))
    if not run and c.direction != "prepare":
        raise Stop("Prepare the practice network first.")
    names = run["lesson"]["names"] if run else [c.first, c.second]
    # The account is shared. The list offers only this engineer's hosts, so refuse any other name here too.
    if not run and not all(re.fullmatch(own_host(), name or "") for name in names):
        raise Stop("Choose two of your own hosts.")
    ids = endpoints(names, sid, records)
    if not run:
        return prepare_lesson(api, c, demo, net, names, ids)

    meta = run["lesson"]
    if ids != meta["ids"]:
        raise Stop("A host changed. Undo the practice network and prepare it again.")
    live = assignments(run, sid, net, ids)
    # A lost reply can leave the subnet on the destination and the range at home.
    # Continue only when the last attempted write can be read back. Never replay it.
    pending = meta.get("pending")
    if pending and live[pending["index"]] != pending["target"]:
        raise Stop("The Portal has not confirmed the last move. Check again or undo this demo. Nothing was resent.")
    if live[0] != live[1] and (not pending or pending["index"] != 0):
        raise Stop("The network and range disagree. Check the Portal or undo this demo.")
    target = ids[1 - ids.index(live[1])]  # The range is always the last to move.
    direction = "forward" if target == ids[1] else "back"
    network_host, range_host = [names[ids.index(oid)] for oid in live]
    if time.monotonic() - started > 120:
        raise Stop("The DHCP check took too long. Check again.")
    if c.cmd == "read":
        say("network", "ok", str(net) + " on " + network_host)
        say("range", "ok", "%s–%s on %s" % (net[10], net[20], range_host))
        say("direction", "ok", names[ids.index(target)], direction)
        return True, run["run"]
    if c.direction != direction:
        raise Stop("The practice network changed. Check again.")
    state = api.digest(c.demo, run["run"], run["made"], meta, live, target)
    if c.cmd == "plan":
        say("count", "skip", "Moves %d network%s and 1 DHCP range from %s to %s." % (
            int(live[0] != target), "s" if live[0] == target else "", range_host, names[ids.index(target)]))
        say("leases", "skip", "Only the setting changes. No device is tested. Undo keeps both hosts.")
        for obj, current in zip(run["made"], live):
            if current != target:
                say("move", "ok", obj["text"])
        api.keep_plan("network", acct, state)
        return True, ""
    api.use_plan("network", c, acct, state)
    for i, obj in enumerate(run["made"]):
        if live[i] == target:
            continue
        if assignments(run, sid, net, ids) != live:
            raise Stop("The practice network changed. Check again.")
        meta["pending"] = dict(index=i, target=target)
        shared.save(run)
        # The reply alone cannot prove success or failure, including a 503.
        shared.portal("PATCH", DDI + obj["id"], {"dhcp_host": target})
        live[i] = target
        if assignments(run, sid, net, ids) != live:
            raise Stop("Move not confirmed. Check again or undo this demo. Nothing will be resent.")
    if endpoints(names, sid, records) != ids or assignments(run, sid, net, ids) != [target, target]:
        raise Stop("Move not confirmed. Check again.")
    if time.monotonic() - started > 120:
        raise Stop("The DHCP check took too long. Check again.")
    meta.pop("pending")
    shared.save(run)
    say("before", "ok", "Network on %s, range on %s" % (network_host, range_host))
    say("after", "ok", "Network and range on %s with DHCP running" % names[ids.index(target)])
    return True, run["run"]
