"""Read-only checks for one call. Never persist a successful result."""
import ipaddress
import re
import time
from types import SimpleNamespace

from portal import every, held, owner, Stop

INFRA = "/api/infra/v1/"


def exact_host(matches, name):
    """The same identity check for ./niosx ready and the Hub."""
    if len(matches) == 1 and matches[0]["display_name"] == name and matches[0].get("id"):
        return matches[0]
    raise Stop("Expected one named host.")


def host(name, required):
    if not re.fullmatch(re.escape(owner()) + "-[A-Za-z0-9]+", name):
        return "unknown", {}
    matches = every("host", INFRA + "detail_hosts", _filter='display_name=="%s"' % name)
    row = exact_host(matches, name)
    if row.get("composite_status") != "online":
        return "offline", row
    pool = row["pool"]["pool_id"].split("/")[-1]
    if not re.fullmatch("[A-Za-z0-9_-]+", pool):
        return "unknown", row
    services = every("services", INFRA + "detail_services", _filter='pool_id=="%s"' % pool)
    states = []
    for kind in required:
        found = [s for s in services if s.get("service_type") == kind and s.get("id")
                 and any(h["id"].split("/")[-1] == row["id"].split("/")[-1] for h in s["hosts"])]
        if len(found) != 1:
            return "missing", row
        states.append(found[0].get("composite_state"))
    if not states or any(s not in ("started", "starting") for s in states):
        return "stopped", row
    return ("starting" if "starting" in states else "passed"), row


def office(run):
    net = ipaddress.IPv4Network(run["block"])
    offsets = (1, 2, 3) if net.prefixlen > 24 else (1, 10, 20)
    names = [[key, str(net[n])] for key, n in zip(("router", "printer", "files"), offsets)]
    info = dict(name=run["name"], block=str(net), server=run["server"], zone=run["zone"],
                space=run["space"], ip="", region="", links={}, names=names, made=len(run["made"]))
    low, high = (str(net[net.num_addresses * n // 256]) for n in (100, 199))
    return info, low, high


def configured(run, row, info, low, high):
    objects = run["made"]
    kinds = ["ipam/subnet", "ipam/range", "dns/auth_zone"] + ["dns/record"] * 3
    if len(objects) == 7:
        kinds.insert(0, "ipam/ip_space")
    if [o["kind"] for o in objects] != kinds or run["dhcp_host"] != "dhcp/host/" + str(row["legacy_id"]):
        return False
    records = []
    for i, obj in enumerate(objects):
        if (not re.fullmatch(obj["kind"] + "/[A-Za-z0-9_-]+", obj["id"])
                or obj["mark"] != "%s-%d" % (run["run"], i)):
            return False
        found = held(obj, obj["id"], "niosx_change")
        if not found or found.get("id") != obj["id"] or found.get("disabled"):
            return False
        records.append(found)
    subnet, span, zone, *names = records[-6:]
    if len(records) == 7 and (records[0]["name"] != info["space"] or records[0]["id"] != subnet["space"]):
        return False
    return (subnet["address"] + "/" + str(subnet["cidr"]) == info["block"]
            and subnet["space"] == span["space"] and subnet["dhcp_host"] == span["dhcp_host"] == run["dhcp_host"]
            and (span["start"], span["end"]) == (low, high) and zone["fqdn"].rstrip(".") == info["zone"]
            and {"host": "dns/host/" + str(row["legacy_id"])} in zone["internal_secondaries"]
            and all(r["zone"] == zone["id"] and r["type"] == "A" and r["name_in_zone"] == key
                    and r["rdata"]["address"] == ip for r, (key, ip) in zip(names, info["names"])))


def meeting(run, info, complete, answers):
    branch = run.get("job") == "office"
    result = dict(health="unknown", proof="unchecked", ready=False, setup=False)
    if branch:
        info, low, high = office(run)
        result.update(demo=info, span=low + " to " + high)
    try:
        status, row = host(info["server"], ["dns", "dhcp"] if branch else ["dns"])
        young = 0 <= time.time() - run.get("created", 0) < 120
        result["health"] = "starting" if young and status == "missing" else status
        if status != "passed":
            return result
        ip = str(ipaddress.ip_address(row["ip_address"]))
        if branch:
            info["ip"] = ip
            complete = configured(run, row, info, low, high)
        if not complete or run["status"] != "built" or info["ip"] != ip:
            return result
        result["setup"] = True
        name, want = info["names"][1 if branch else 0]
        answer = answers(SimpleNamespace(ip=ip, zone=info["zone"], names=[(name, ipaddress.IPv4Address(want))]))
        if not isinstance(answer, str):
            return result
        result["proof"] = ("passed" if answer == "answered" else "wrong" if answer == "wrong answer"
                           else "starting" if young else "unreachable")
        result["ready"] = answer == "answered"
    except (Stop, ValueError, TypeError, KeyError, IndexError, AttributeError):
        pass
    return result
