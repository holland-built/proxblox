#!/usr/bin/env python3
"""Network changes and read-only site comparisons against the fake Portal."""
import json
import os
from pathlib import Path
import shutil
import sys

from harness import REPO, report, run
from portal_helpers import calls, json_lines, made, niosx, portal, record, same, seed, sent, states, test

SPACE = "ipam/ip_space/100"
BLOCK = "ipam/address_block/100"
THERE = {SPACE: dict(name="lab"), BLOCK: dict(space=SPACE, address="192.0.2.0", cidr=24)}
SUBNET = ("--space", "lab", "--address", "192.0.2.0/26", "--name", "west")
RANGE = ("--range", "192.0.2.10-192.0.2.40")


def plan(ws, args):
    rc, out = niosx(ws, "network", "plan", *args, "--json")
    same(rc, 0, out)
    return json_lines(out, True)[1]["check"]


@test("a network records and tags both additions, then removes the range before the subnet")
def _(ws):
    seed(ws, THERE)
    args = SUBNET + RANGE
    check = plan(ws, args)
    same(sent(ws, "POST"), [], "plan")
    apply = ("network", "apply", *args, "--check", check, "--ticket", "ABC", "--json")
    rc, out = niosx(ws, *apply)
    same(rc, 0, out)
    run_id = json_lines(out, True)[1]["run"]
    same(portal(ws, "on_record"), [True, True], "recorded before create")
    ids = made(ws)
    same(ids, ["ipam/subnet/1", "ipam/range/2"], "ids")
    for i, oid in enumerate(ids):
        same(portal(ws)[oid]["tags"], {"niosx_change": "%s-%d" % (run_id, i), "change_ref": "ABC"}, "tags")
    same(states(ws, "network")[0][0], "built", "status")
    assert run_id in niosx(ws, "runs")[1]
    clear = ("network", "clear", "--run", run_id)
    same(niosx(ws, *clear, "--dry-run")[0], 0, "preview")
    same(sent(ws, "DELETE"), [], "preview deletes")
    same(niosx(ws, *clear)[0], 0, "clear")
    same(sent(ws, "DELETE"), ids[::-1], "order")
    same(portal(ws), THERE, "preserved")
    assert niosx(ws, *apply)[0] != 0
    same(len(sent(ws, "POST")), 2, "used check")


@test("network refuses overlapping subnets, invalid sizes and invalid ranges")
def _(ws):
    seed(ws, dict(THERE, **{"ipam/subnet/200": dict(space=SPACE, address="192.0.2.128", cidr=26)}))
    for extra in [("--address", "192.0.2.128/27"), ("--address", "192.0.2.1/26"),
                  ("--address", "192.0.2.0"), ("--range", "192.0.2.10-192.0.2.63"),
                  ("--range", "192.0.2.20-192.0.2.10"), ("--kind", "block", *RANGE)]:
        assert niosx(ws, "network", "plan", *SUBNET, *extra)[0] != 0, extra
    same(sent(ws, "POST"), [], "writes")


@test("a block plan is bound to its inputs and clear refuses a new child")
def _(ws):
    seed(ws, THERE)
    args = SUBNET + ("--kind", "block")
    check = plan(ws, args)
    assert niosx(ws, "network", "apply", *args, "--name", "east", "--check", check)[0] != 0
    same(sent(ws, "POST"), [], "changed name")
    same(niosx(ws, "network", "apply", *args, "--check", plan(ws, args))[0], 0, "block")
    portal(ws, add={"ipam/subnet/300": dict(space=SPACE, parent=made(ws)[0], address="192.0.2.0", cidr=27)})
    assert niosx(ws, "network", "clear", "--run", record(ws)["run"])[0] != 0
    same(sent(ws, "DELETE"), [], "protected block")


@test("a new reservation in a planned DHCP range stops apply before the subnet is made")
def _(ws):
    seed(ws, THERE)
    args = SUBNET + RANGE
    check = plan(ws, args)
    portal(ws, add={"ipam/address/300": dict(space=SPACE, address="192.0.2.20")})
    rc, out = niosx(ws, "network", "apply", *args, "--check", check)
    assert rc != 0 and "overlaps an existing address" in out
    same(sent(ws, "POST"), [], "writes")


@test("a subnet holding another run's DHCP range cannot be removed")
def _(ws):
    seed(ws, THERE)
    same(niosx(ws, "network", "apply", *SUBNET, "--check", plan(ws, SUBNET))[0], 0, "subnet")
    portal(ws, add={"ipam/range/300": dict(space=SPACE, parent=made(ws)[0],
                                          start="192.0.2.15", end="192.0.2.20")})
    rc, out = niosx(ws, "network", "clear", "--run", record(ws)["run"])
    assert rc != 0 and "192.0.2.15-192.0.2.20" in out
    same(sent(ws, "DELETE"), [], "protected subnet")


@test("a separate DHCP reservation also protects a subnet")
def _(ws):
    seed(ws, THERE)
    same(niosx(ws, "network", "apply", *SUBNET, "--check", plan(ws, SUBNET))[0], 0, "subnet")
    portal(ws, add={"dhcp/fixed_address/1": dict(ip_space=SPACE, address="192.0.2.22")})
    rc, out = niosx(ws, "network", "clear", "--run", record(ws)["run"])
    assert rc != 0 and "192.0.2.22" in out
    same(sent(ws, "DELETE"), [], "protected subnet")


@test("a failed range leaves a partial network run that can be cleared")
def _(ws):
    seed(ws, THERE)
    args = SUBNET + RANGE
    rc, out = niosx(ws, "network", "apply", *args, "--check", plan(ws, args),
                    STUB_PORTAL_FAIL="409 POST /api/ddi/v1/ipam/range")
    same(rc, 1, out)
    same(record(ws)["status"], "partial", "status")
    same(niosx(ws, "network", "clear", "--run", record(ws)["run"])[0], 0, "clear")
    same(portal(ws), THERE, "preserved")


@test("compare reads a whole site, reports differences, and writes no plan or run")
def _(ws):
    # A private copy of the CLI lets the fixture use a documentation network in the template.
    folder = Path(ws.dir, "scripts")
    folder.mkdir()
    for script in Path(REPO, "scripts").glob("*.py"):
        shutil.copy(script, folder)
    template = dict(blocks={"West": "192.0.2.0/24"}, names=["www", "mail"], dns_parent="example.com",
                    dns_view="default")
    (folder / "demo-template.json").write_text(json.dumps(template))
    tags = dict(Site="lab", Region="West", Owner="tester")
    zone = "dns/auth_zone/100"
    live = {SPACE: dict(name="tester-lab", tags=tags),
            BLOCK: dict(THERE[BLOCK], name="lab", tags=tags),
            zone: dict(view="dns/view/1", fqdn="lab.example.com", primary_type="cloud", tags=tags)}
    for i, name in enumerate(template["names"], 10):
        live["dns/record/%d" % i] = dict(zone=zone, tags=tags, type="A", name_in_zone=name,
                                         rdata=dict(address="192.0.2.%d" % i))
    seed(ws, live)

    def compare(*extra, **env):
        return run(sys.executable, (str(folder / "change-niosx.py"), "compare", "--space", "tester-lab",
                                    "--json", *extra), ws=ws, env_extra=dict(STUB_PORTAL="1", STUB_PAGE_CAP="1", **env))

    rc, out = compare()
    same(rc, 0, out)
    assert "matches the West template" in json_lines(out, True)[0][0]["text"]
    live[zone]["disabled"] = True
    seed(ws, live)
    assert "Disabled DNS zone lab.example.com" in compare()[1]
    live["dns/record/11"]["rdata"]["address"] = "192.0.2.90"
    live.pop("dns/record/10")
    live["ipam/subnet/300"] = dict(space=SPACE, address="192.0.2.128", cidr=25)
    seed(ws, live)
    rc, out = compare("--template", "West")
    same(rc, 0, out)
    for message in ("Changed A record mail", "Missing A record www", "Extra subnet", "Missing tag Region"):
        assert message in out, message
    assert compare("--template", "Unknown")[0] != 0
    assert compare(STUB_PORTAL_FAIL="500 GET /api/ddi/v1/dns/record")[0] != 0
    same(portal(ws), live, "site")
    assert all(call.startswith("GET ") for call in calls(ws))
    assert not os.path.exists(os.path.join(ws.dir, "runs"))


sys.exit(report())
