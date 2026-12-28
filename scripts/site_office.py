"""One branch office on a DNS and DHCP server."""
import ipaddress
import os
import re
from types import SimpleNamespace

import site_end
import site_network
from portal import DDI, ENV, RUNS, Stop, every, held, lock, owner, portal, save, say


def arguments(parser):
    for field in ("name", "server", "network", "zone"):
        parser.add_argument("--" + field, required=True)


def read(oid, what):
    code, data = portal("GET", DDI + oid)
    row = data.get("result")
    if code != 200 or not isinstance(row, dict) or row.get("id") != oid:
        raise Stop("Could not check %s. Check the host in the Portal and try again." % what)
    return row


def services(server, who):
    if not re.fullmatch(re.escape(who) + "-[A-Za-z0-9]+", server) or len(server) > 63:
        raise Stop("Pick one of your own hosts.")
    hosts = every("the host", "/api/infra/v1/detail_hosts", _filter='display_name=="%s"' % server)
    if len(hosts) != 1 or hosts[0].get("display_name") != server or not hosts[0].get("id"):
        raise Stop("Expected one host named %s. Check the name in the Portal." % server)
    host = hosts[0]
    if host.get("composite_status") != "online":
        raise Stop("%s is not online. Pick another host." % server)
    legacy = str(host.get("legacy_id") or "")
    if not re.fullmatch("[A-Za-z0-9_-]+", legacy):
        raise Stop("Could not match this host to its services. Check it in the Portal.")
    dns, dhcp = "dns/host/" + legacy, "dhcp/host/" + legacy
    for oid in (dns, dhcp):
        label = oid.split("/")[0].upper()
        matches = every(label + " hosts", DDI + oid.rpartition("/")[0], _filter='name=="%s"' % server)
        if len(matches) != 1 or matches[0].get("id") != oid or matches[0].get("name") != server:
            raise Stop("Could not find exactly one %s service for %s. Pick another host." % (label, server))
        row = read(oid, label)
        if row.get("name") != server or row.get("disabled"):
            raise Stop("Check that %s is running on %s." % (label, server))
    if row.get("ip_space") != matches[0].get("ip_space") or not isinstance(row.get("ip_space"), (str, type(None))):
        raise Stop("The host’s IP space changed. Try again.")
    for pair in every("DHCP pairs", DDI + "dhcp/ha_group", _fields="id,hosts"):
        if not pair.get("id") or not isinstance(pair.get("hosts"), list) or not pair["hosts"]:
            raise Stop("Could not check all DHCP pairs. Try again.")
        for member in pair["hosts"]:
            if not isinstance(member, dict) or not re.fullmatch("dhcp/host/[A-Za-z0-9_-]+", member.get("host") or ""):
                raise Stop("Could not check all DHCP pairs. Try again.")
            if member["host"] == dhcp:
                raise Stop("%s belongs to a DHCP pair. Pick another host." % server)
    return host["id"], dns, dhcp, row.get("ip_space") or ""


def survey(api, c):
    slug = re.sub("[^a-z0-9]+", "-", c.name.lower())[:30].strip("-")
    if not slug or not re.fullmatch("[A-Za-z0-9 .-]{2,40}", c.name):
        raise Stop("Give the office a name of 2 to 40 letters, digits, spaces, dots or hyphens.")
    try:
        net = ipaddress.IPv4Network(c.network)
        if not 16 <= net.prefixlen <= 27 or str(net) != c.network:
            raise ValueError
    except ValueError:
        raise Stop("Use the network’s first address and a size from /16 to /27, such as 192.0.2.0/24.")
    zone = c.zone.lower().removesuffix(".")
    if len(zone) > 245 or not all(re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in zone.split(".")):
        raise Stop("Give a DNS zone name such as branch.example.com.")
    acct, who = api.account(), owner()
    view = api.view_id(site_network.demo_template()["dns_view"])
    if not re.fullmatch("dns/view/[A-Za-z0-9_-]+", view or ""):
        raise Stop("Could not check the DNS view. Try again.")
    if every("DNS zones", DDI + "dns/auth_zone", _filter='fqdn=="%s" and view=="%s"' % (zone, view)):
        raise Stop("That DNS zone is taken. Type another DNS zone.")
    space = who + "-" + slug
    items = []
    preview = getattr(c, "before_host", False)
    host, dns, dhcp, sid = ("", "", "", "") if preview else services(c.server, who)
    low, high = (str(net[net.num_addresses * n // 256]) for n in (100, 199))
    span = low + "-" + high
    if sid:
        if not re.fullmatch("ipam/ip_space/[A-Za-z0-9_-]+", sid):
            raise Stop("Could not identify this host’s IP space. Check it in the Portal.")
        space = read(sid, "the IP space").get("name")
        if not space:
            raise Stop("Could not read the name of this host’s IP space.")
        check = site_network.network_survey(api, SimpleNamespace(space=space, address=c.network, name=c.name + " office",
                                                                kind="subnet", range=span))
        if check["account"] != acct or check["items"][0][2]["space"] != sid:
            raise Stop("The IP space changed. Check again.")
    else:
        if every("IP spaces", DDI + "ipam/ip_space", _filter='name=="%s"' % space):
            raise Stop("That IP space is taken. Type another office name.")
        items.append(("IP space " + space, "ipam/ip_space", dict(name=space)))
    items.extend([
        ("Network %s in %s%s" % (net, space, " (this host’s IP space)" if sid else ""), "ipam/subnet",
         dict(name=c.name + " office", address=str(net[0]), cidr=net.prefixlen, dhcp_host=dhcp, space=sid)),
        ("DHCP range " + span + " on " + c.server, "ipam/range", dict(start=low, end=high, dhcp_host=dhcp, space=sid)),
        ("DNS zone " + zone + " on " + c.server, "dns/auth_zone",
         dict(fqdn=zone, view=view, primary_type="cloud", internal_secondaries=[dict(host=dns)]))])
    for name, n in zip(("router", "printer", "files"), (1, 2, 3) if net.prefixlen > 24 else (1, 10, 20)):
        items.append(("%s.%s -> %s" % (name, zone, net[n]), "dns/record",
                      dict(name_in_zone=name, type="A", rdata=dict(address=str(net[n])))))
    return acct, api.digest(host, items, ENV("NIOSX_OFFICE_JOB")), items, space, zone


def plan(api, c):
    guard = lock()
    if not guard:
        raise Stop("Another build, copy or clear is running. Try again when it finishes.")
    with guard:
        acct, state, items, _, _ = survey(api, c)
    if not c.before_host:
        api.listed([("office", "ok", text) for text, _, _ in items])
        check = api.keep_plan("office", acct, state)
        if not api.JSON_OUT:
            print("Within 5 minutes, repeat with apply instead of plan and add --check " + check)
    return True, ""


def apply(api, c):
    request = ENV("NIOSX_OFFICE_JOB") or ""
    # Inside the write lock, including when an old worker outlives a restart.
    if request and os.path.isdir(RUNS) and any(r.get("office_job") == request and r["status"] != "cleared" for r in site_end.records()):
        raise Stop("This office is already on record. Look in Undo.")
    acct, state, items, space, zone = survey(api, c)
    api.use_plan("office", c, acct, state)
    run = api.new_run("office", c.name, "", acct, c.ticket or "", office_job=request, server=c.server,
                      block=c.network, space=space, zone=zone,
                      dhcp_host=next(body["dhcp_host"] for _, kind, body in items if kind == "ipam/subnet"))
    try:
        ids = {}
        for text, kind, body in items:
            if "space" in body and not body["space"]:
                body["space"] = ids["ipam/ip_space"]
            if kind == "dns/record":
                body["zone"] = ids["dns/auth_zone"]
            oid = ids[kind] = api.make(run, "office", kind, text, body, c.ticket)
            if not re.fullmatch(kind + "/[A-Za-z0-9_-]+", oid):
                raise Stop("Could not confirm %s. Look in Undo." % text)
            obj = run["made"][-1]
            found = held(obj, oid, api.TAG)
            if found and "fqdn" in found:
                found["fqdn"] = found["fqdn"].rstrip(".")         # the Portal adds a dot to a zone's name
            if not found or found.get("id") != oid or found.get("disabled") or any(found.get(k) != v for k, v in body.items()):
                raise Stop("The Portal did not confirm %s as planned. Look in Undo before trying again." % text)
            obj["verified"] = True
            save(run)
            say("office", "ok", text, oid)
        run["status"] = "built"
    except (Exception, KeyboardInterrupt) as error:
        run["status"] = "partial"
        say("office", "fail", str(error) if isinstance(error, Stop) else "The office stopped part way. Look in Undo.")
    save(run)
    if not api.JSON_OUT:
        print("Undo with ./niosx office clear --run " + run["run"])
    return run["status"] == "built", run["run"]
