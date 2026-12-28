"""The office job against the pretend Portal."""
import json, os
import sys
from ipaddress import IPv4Network

from harness import report
from portal_helpers import json_lines, made, niosx, portal, record, same, seed, sent, test

HOST = dict(id="server", legacy_id="71", display_name="tester-255", composite_status="online")
DNS, DHCP, SPACE = "dns/host/71", "dhcp/host/71", "ipam/ip_space/77"
LIVE = {DNS: dict(name="tester-255"), DHCP: dict(name="tester-255", ip_space="")}
ARGS = ("--name", "West Side", "--server", "tester-255", "--network", "198.51.100.0/24", "--zone", "west.example.com")


def office(ws, cmd, *args, **env):
    return niosx(ws, "office", cmd, *ARGS, *args, "--json", STUB_NO_DNS="1",
                 STUB_HOSTS=json.dumps(env.pop("hosts", [HOST])), **env)


def build(ws, *args, **env):
    rc, out = office(ws, "plan", *args)
    same(rc, 0, out)
    lines, last = json_lines(out, True)
    same(len(lines), 6 if portal(ws)[DHCP]["ip_space"] else 7, "plan")
    rc, out = office(ws, "apply", *args, "--check", last["check"], **env)
    same(rc, int(bool(env)), out)
    return record(ws)["run"]


@test("one office, every create on record, host adopts the space, undo in reverse")
def _(ws):
    seed(ws, LIVE)
    run = build(ws)
    ids = made(ws)
    same(portal(ws, "on_record"), [True] * 7, "on record")
    rows = [portal(ws)[oid] for oid in ids]
    same(rows[0]["name"], "tester-west-side", "space")
    same([r["dhcp_host"] for r in rows[1:3]], [DHCP, DHCP], "server")
    same(rows[2]["end"], "198.51.100.199", "end")
    same(rows[3]["internal_secondaries"], [dict(host=DNS)], "secondary")
    same([r["rdata"]["address"] for r in rows[4:]], ["198.51.100." + n for n in ("1", "10", "20")], "names")
    portal(ws, add={DHCP: dict(LIVE[DHCP], ip_space=ids[0])})
    assert "West Side office" in niosx(ws, "runs", "--json")[1]
    same(niosx(ws, "office", "clear", "--run", run, "--dry-run")[0], 0, "preview")
    assert "West Side" in niosx(ws, "office", "status", "--json")[1]
    same(niosx(ws, "office", "clear", "--run", run)[0], 0, "clear")
    same(sent(ws, "DELETE"), ids[::-1], "order")


@test("a host's existing space stays and a small office keeps names outside DHCP")
def _(ws):
    live = {**LIVE, SPACE: dict(name="shared"), DHCP: dict(LIVE[DHCP], ip_space=SPACE)}
    seed(ws, live)
    run = build(ws, "--network", "203.0.113.32/27")
    rows = [portal(ws)[oid] for oid in made(ws)]
    same(rows[0]["space"], SPACE, "space")
    same(rows[1]["start"], "203.0.113.44", "start")
    same(rows[-1]["rdata"]["address"], "203.0.113.35", "files")
    same(niosx(ws, "office", "clear", "--run", run)[0], 0, "undo")
    same(portal(ws), live, "left alone")


@test("a /16 scales DHCP and a guest prevents removing the space")
def _(ws):
    seed(ws, LIVE)
    large = IPv4Network("198.51.100.0/24").supernet(new_prefix=16)
    run = build(ws, "--network", str(large))
    ids = made(ws)
    same(portal(ws)[ids[2]]["end"], str(large[199 * 256]), "end")
    portal(ws, add={"ipam/subnet/99": dict(space=ids[0], address="203.0.113.0", cidr=24)})
    assert niosx(ws, "office", "clear", "--run", run)[0] != 0
    assert ids[0] in portal(ws)


@test("taken names, overlap, HA, duplicate services, wrong or missing hosts stop before writing")
def _(ws):
    for change in [{SPACE: dict(name="tester-west-side")},
                   {"dns/auth_zone/99": dict(view="dns/view/1", fqdn="west.example.com")},
                   {SPACE: dict(name="shared"), DHCP: dict(LIVE[DHCP], ip_space=SPACE),
                    "ipam/subnet/99": dict(space=SPACE, address="198.51.100.0", cidr=27)},
                   {"dhcp/ha_group/99": dict(hosts=[dict(host=DHCP)])},
                   {"dns/host/99": LIVE[DNS]}, {DNS: dict(name="other")}]:
        seed(ws, {**LIVE, **change})
        assert office(ws, "plan")[0] != 0, change
    seed(ws, LIVE)
    for hosts in [[dict(HOST, composite_status="offline")], [dict(HOST, legacy_id="72")], [HOST, dict(HOST, id="two")], []]:
        assert office(ws, "plan", hosts=hosts)[0] != 0
    for option, value in [("--server", "tester-west-255"), ("--network", "192.0.2.1/24"), ("--network", "192.0.2.0/28")]:
        assert office(ws, "plan", option, value)[0] != 0
    same(sent(ws, "POST"), [], "writes")


@test("Undo finds a range whose create reply was lost")
def _(ws):
    seed(ws, LIVE)
    run = build(ws, STUB_PORTAL_FAIL="lost POST /api/ddi/v1/ipam/range")
    same(record(ws)["status"], "partial", "status")
    same(niosx(ws, "office", "clear", "--run", run)[0], 0, "undo")
    same(portal(ws), LIVE, "left alone")


@test("a create that never landed: Undo names it, and once it is forgotten the rest goes")
def _(ws):
    seed(ws, LIVE)
    run = build(ws, STUB_PORTAL_FAIL="vanish POST /api/ddi/v1/ipam/range")
    entry = next(o for o in record(ws)["made"] if o["kind"] == "ipam/range")
    if entry["id"]:         # the pretend Portal answered with an id nothing has: the same as no answer, for the record
        data = record(ws)
        next(o for o in data["made"] if o["mark"] == entry["mark"])["id"] = ""
        with open(os.path.join(ws.dir, "runs", run + ".json"), "w") as f:
            json.dump(data, f)
    rc, out = niosx(ws, "office", "clear", "--run", run, "--dry-run", "--json")
    last = json.loads(out.splitlines()[-1])
    assert rc and not last["ok"], out
    same(last["unconfirmed"], [dict(text=entry["text"], mark=entry["mark"])], "named")
    same(niosx(ws, "office", "clear", "--run", run, "--forget", entry["mark"])[0], 0, "forget")
    same(niosx(ws, "office", "clear", "--run", run)[0], 0, "undo")
    same(portal(ws), LIVE, "left alone")


@test("wrong readback stops the job and Undo protects another person's record")
def _(ws):
    seed(ws, LIVE)
    run = build(ws, STUB_PORTAL_FAIL="squat POST /api/ddi/v1/dns/record")
    same(record(ws)["status"], "partial", "status")
    assert niosx(ws, "office", "clear", "--run", run)[0] != 0
    assert any("squat" in oid for oid in portal(ws))


@test("another host using the new space prevents its removal")
def _(ws):
    seed(ws, LIVE)
    run = build(ws)
    space = made(ws)[0]
    portal(ws, add={"dhcp/host/88": dict(name="other", ip_space=space)})
    rc, out = niosx(ws, "office", "clear", "--run", run)
    assert rc and "Another host" in out and space in portal(ws)


@test("compare recognises the office subnet and end undoes the linked office")
def _(ws):
    seed(ws, LIVE)
    rc, out = niosx(ws, "demo", "build", "--name", "test", "--region", "Americas", "--no-prove", "--json")
    same(rc, 0, out)
    demo = record(ws)
    space = demo["made"][0]["id"]
    portal(ws, add={DHCP: dict(LIVE[DHCP], ip_space=space)})
    rc, out = office(ws, "plan")
    same(rc, 0, out)
    rc, out = office(ws, "apply", "--demo", demo["run"], "--check", json_lines(out, True)[1]["check"])
    same(rc, 0, out)
    rc, out = niosx(ws, "compare", "--space", demo["space"])
    assert not rc and "Added here: subnet 198.51.100.0/24" in out, out
    rc, out = niosx(ws, "end", "--run", demo["run"])
    same(rc, 0, out)
    same(set(portal(ws)), set(LIVE), "only the original services remain")


@test("a different host or a failed second page stops apply, and a ticket travels with each create")
def _(ws):
    seed(ws, LIVE)
    rc, out = office(ws, "plan")
    same(rc, 0, out)
    check = json_lines(out, True)[1]["check"]
    assert office(ws, "apply", "--check", check, STUB_PAGE_FAIL="1")[0] != 0
    assert office(ws, "apply", "--check", check, hosts=[dict(HOST, id="replacement")])[0] != 0
    same(sent(ws, "POST"), [], "writes")
    rc, out = office(ws, "plan")
    same(rc, 0, out)
    rc, out = office(ws, "apply", "--check", json_lines(out, True)[1]["check"], "--ticket", "TEST")
    same(rc, 0, out)
    assert all(portal(ws)[oid]["tags"]["change_ref"] == "TEST" for oid in made(ws))


sys.exit(report())
