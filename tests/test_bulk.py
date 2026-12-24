#!/usr/bin/env python3
"""./niosx bulk against a pretend Portal. Run: python3 tests/test_bulk.py

The Portal holds zone example.com with www A 192.0.2.10, and IP space lab-space with the block
198.51.100.0/25, the subnet 198.51.100.0/26 inside it and the reserved address 198.51.100.5. Files go in a temp changes/ folder.
"""
import os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import REPO, report
from portal_helpers import (calls, json_lines, made, niosx, no_key, portal, record, runs, same, seed, sent, states,
                            test)

HEAD = "kind,where,name,type,value\n"
GOOD = HEAD + """record,example.com,app,A,192.0.2.20
record,example.com,@,MX,10 mail.example.com.
record,example.com,docs,CNAME,www.example.com.
block,lab-space,branch,,198.51.100.128/25
reserve,lab-space,printer,,198.51.100.10
"""
THERE = {"dns/auth_zone/500": {"fqdn": "example.com", "view": "dns/view/1", "primary_type": "cloud"},
         "dns/record/501": {"zone": "dns/auth_zone/500", "name_in_zone": "www", "type": "A",
                            "rdata": {"address": "192.0.2.10"}},
         "ipam/ip_space/700": {"name": "lab-space"},
         "ipam/address_block/701": {"space": "ipam/ip_space/700", "address": "198.51.100.0", "cidr": 25},
         "ipam/address/702": {"space": "ipam/ip_space/700", "address": "198.51.100.5"},
         "ipam/subnet/703": {"space": "ipam/ip_space/700", "address": "198.51.100.0", "cidr": 26}}


def bulk(ws, *args, **env):
    return niosx(ws, "bulk", *args, NIOSX_CHANGES_DIR=os.path.join(ws.dir, "changes"), **env)


def setup(ws, text=GOOD, name="new.csv"):
    os.makedirs(os.path.join(ws.dir, "changes"), exist_ok=True)
    open(os.path.join(ws.dir, "changes", name), "w").write(text)
    if not os.path.exists(os.path.join(ws.dir, "portal.json")):
        seed(ws, dict(THERE))


def plan(ws, name="new.csv", **env):
    rc, out = bulk(ws, "plan", "--file", name, "--json", **env)
    steps, last = json_lines(out, rc == 0)
    return rc, steps, last.get("check")


def apply(ws, *extra, **env):
    check = plan(ws)[2]
    return bulk(ws, "apply", "--file", "new.csv", "--check", check, *extra, "--json", **env)


def texts(steps):
    return [s["text"] for s in steps]


@test("changes/ is ignored by git, so a file there is never committed")
def _(ws):
    same(subprocess.run(["git", "check-ignore", "-q", "changes/new.csv"], cwd=REPO).returncode, 0, "ignored")


@test("a reserved address outside every subnet fails the plan: the Portal keeps one only inside a subnet")
def _(ws):
    setup(ws, HEAD + "reserve,lab-space,printer,,198.51.100.100\n")
    rc, out = bulk(ws, "plan", "--file", "new.csv")
    same(rc != 0, True, "plan fails")
    same("in no network (subnet)" in out, True, "says why")
    same(sent(ws, "POST"), [], "no write")


@test("a file in changes/ that is a link is refused, even one pointing at a good file")
def _(ws):
    setup(ws, GOOD, name="real.csv")
    os.symlink(os.path.join(ws.dir, "changes", "real.csv"), os.path.join(ws.dir, "changes", "new.csv"))
    rc, out = bulk(ws, "plan", "--file", "new.csv")
    same(rc != 0, True, "plan fails")
    same(sent(ws, "POST"), [], "no write")


@test("plan checks every row, sends no write, and ends with its check")
def _(ws):
    setup(ws)
    rc, steps, check = plan(ws)
    same(rc, 0, "exit")
    for want in ("Adds A app.example.com -> 192.0.2.20", "Adds CNAME docs.example.com -> www.example.com.",
                 "Adds Reserved address 198.51.100.10 in lab-space", "Adds MX example.com -> 10 mail.example.com.",
                 "Adds Address block 198.51.100.128/25 in lab-space"):
        assert want in texts(steps), "missing from the plan: " + want
    same((sent(ws, "POST"), sent(ws, "DELETE"), runs(ws)), ([], [], []), "writes by plan")
    rc, out = bulk(ws, "plan", "--file", "new.csv")
    assert rc == 0 and "  1. Adds A app.example.com" in out and "  5. Adds Reserved" in out and "--check " in out, \
        "text plan"
    no_key(ws, out)


@test("one bad row fails the whole plan, and every bad row is named")
def _(ws):
    setup(ws, GOOD + """host,example.com,x,A,192.0.2.30
record,example.com,x,SRV,10 0 443 x.example.com.
record,example.com,x,A,192.0.2.300
record,example.com,x,AAAA,192.0.2.31
record,nope.example.com,x,A,192.0.2.32
block,lab-space,x,,198.51.100.129/25
reserve,lab-space,x,,198.51.100.5
record,example.com,www,A,192.0.2.10
record,example.com,app,A,192.0.2.20
block,lab-space,x,A,198.51.100.0/26
block,nowhere,x,,198.51.100.0/26
record,example.com,x,A
""")
    rc, steps, check = plan(ws)
    same((rc, check), (1, None), "exit and check")
    for n, why in ((7, "kind must be record, block or reserve"), (8, "type must be one of"),
                   (9, "value 192.0.2.300 is not a valid A value"), (10, "is not a valid AAAA value"),
                   (11, "DNS zone nope.example.com was not found"), (12, "is not a network such as"),
                   (13, "it is already there"), (14, "it is already there"), (15, "the same as row 2"),
                   (16, "leave type empty for a block"), (17, "IP space nowhere was not found"),
                   (18, "it needs 5 fields")):
        assert any(t.startswith("Row %d: " % n) and why in t for t in texts(steps)), "row %d: %s" % (n, why)
    assert "12 of 17 rows cannot be added, so nothing will be" in steps[-1]["text"], steps[-1]["text"]
    for text, why in ((GOOD.replace("kind,", "sort,"), "must start with the line"), (HEAD, "has 0 rows"),
                      (HEAD + "reserve,lab-space,,,198.51.100.10\n" * 501, "has 501 rows")):
        setup(ws, text)
        rc, steps, _ = plan(ws)
        assert rc == 1 and why in steps[-1]["text"], "%s: %s" % (why, steps[-1]["text"])
    rc, steps, _ = plan(ws, "missing.csv")
    assert rc == 1 and "Could not read changes/missing.csv" in steps[-1]["text"], "a missing file"
    same((sent(ws, "POST"), os.path.isdir(os.path.join(ws.dir, "runs", "plans"))), ([], False), "what was saved")


@test("a plan lists every row it will add, even past 20")
def _(ws):
    setup(ws, HEAD + "".join("record,example.com,h%d,A,192.0.2.%d\n" % (n, 100 + n) for n in range(21)))
    rc, steps, _ = plan(ws)
    same(rc, 0, "exit")
    same(sorted(s["text"] for s in steps if s["state"] == "ok"),
         sorted("Adds A h%d.example.com -> 192.0.2.%d" % (n, 100 + n) for n in range(21)), "every write")


@test("a zone and an IP space with the same name, an MX out of range, and a CNAME that is not alone")
def _(ws):
    setup(ws, HEAD + "record,lab-space,x,A,192.0.2.50\nreserve,lab-space,,,198.51.100.11\n")
    portal(ws, add={"dns/auth_zone/800": {"fqdn": "lab-space", "view": "dns/view/1", "primary_type": "cloud"}})
    rc, out = apply(ws)
    same((rc, [portal(ws)[i].get("space") for i in made(ws)]), (0, [None, "ipam/ip_space/700"]), "the space used")
    setup(ws, HEAD + "record,example.com,mx,MX,10\tmail.example.com.\n")
    rc, steps, _ = plan(ws)
    assert rc == 0 and "Adds MX mx.example.com -> 10\tmail.example.com." in texts(steps), "a tab in an MX value"
    setup(ws, HEAD + "record,example.com,t,TXT,a\tb\nrecord,example.com,mx,MX,10\tmail\t.example.com.\n"
          "reserve,lab-space,a\tb,,198.51.100.12\nrecord,example.com,v6,AAAA,fe80::1%eth0\n")
    rc, steps, _ = plan(ws)
    for n, why in ((2, "control character"), (3, "control character"), (4, "control character"),
                   (5, "is not a valid AAAA value")):
        assert any(t.startswith("Row %d: " % n) and why in t for t in texts(steps)), "row %d: %s" % (n, why)
    setup(ws, HEAD + """record,example.com,mx,MX,65536 mail.example.com.
record,example.com,www,CNAME,web.example.com.
record,example.com,ftp,CNAME,www.example.com.
record,example.com,ftp,A,192.0.2.60
record,example.com,alias,A,192.0.2.61
""")
    portal(ws, add={"dns/record/550": {"zone": "dns/auth_zone/500", "name_in_zone": "alias", "type": "CNAME",
                                       "rdata": {"cname": "www.example.com."}}})
    rc, steps, _ = plan(ws)
    for n, why in ((2, "is not a valid MX value"), (3, "www.example.com already has A"),
                   (5, "the same name as row 4, and a CNAME must be the only record"),
                   (6, "alias.example.com already has CNAME")):
        assert any(t.startswith("Row %d: " % n) and why in t for t in texts(steps)), "row %d: %s" % (n, why)
    same(rc, 1, "exit")


@test("every plan gets its own check, bound to what is already at each name")
def _(ws):
    setup(ws)
    one, two = plan(ws)[2], plan(ws)[2]
    assert one != two, "two plans share a check"
    same(bulk(ws, "apply", "--file", "new.csv", "--check", one)[0], 0, "the first")
    same((bulk(ws, "apply", "--file", "new.csv", "--check", one)[0], len(sent(ws, "POST"))), (1, 5), "used twice")
    seed(ws, dict(THERE))
    check = plan(ws)[2]
    portal(ws, add={"dns/record/560": {"zone": "dns/auth_zone/500", "name_in_zone": "app", "type": "A",
                                       "rdata": {"address": "192.0.2.21"}}})
    rc, out = bulk(ws, "apply", "--file", "new.csv", "--check", check)
    assert rc == 1 and "Something changed since the plan" in out, "a new value at a planned name"


@test("apply puts each row on record before its create, in file order, with the ticket; clear removes newest first")
def _(ws):
    setup(ws)
    rc, out = apply(ws, "--ticket", "CHG-3")
    steps, last = json_lines(out, True)
    same(rc, 0, "exit")
    same(sent(ws, "POST"), ["dns/record"] * 3 + ["ipam/address_block", "ipam/address"], "creates in file order")
    same(portal(ws, "on_record"), [True] * 5, "on record before each create")
    new = [portal(ws)[i] for i in made(ws)]
    same([{k: v for k, v in o.items() if k != "tags"} for o in new], [
        {"zone": "dns/auth_zone/500", "name_in_zone": "app", "type": "A", "rdata": {"address": "192.0.2.20"}},
        {"zone": "dns/auth_zone/500", "name_in_zone": "", "type": "MX",
         "rdata": {"preference": 10, "exchange": "mail.example.com."}},
        {"zone": "dns/auth_zone/500", "name_in_zone": "docs", "type": "CNAME", "rdata": {"cname": "www.example.com."}},
        {"address": "198.51.100.128", "cidr": 25, "space": "ipam/ip_space/700", "name": "branch"},
        {"address": "198.51.100.10", "space": "ipam/ip_space/700", "comment": "printer"}], "what was made")
    same([(o["tags"]["change_ref"], o["tags"]["niosx_change"]) for o in new],
         [("CHG-3", m["mark"]) for m in record(ws)["made"]], "tags")
    same((record(ws)["job"], record(ws)["name"], last["run"]), ("bulk", "new.csv", record(ws)["run"]), "record")
    same(states(ws, "bulk"), [("built", "Built, 5 to clear")], "bulk status")
    same(states(ws, "zone"), [], "zone status")
    ids = made(ws)
    rc, out = bulk(ws, "clear", "--run", last["run"], "--dry-run")
    same((rc, out.count("Would remove"), sent(ws, "DELETE")), (0, 5, []), "dry run")
    rc, out = bulk(ws, "clear", "--run", last["run"])
    same((rc, sent(ws, "DELETE"), portal(ws), record(ws)["status"]), (0, ids[::-1], THERE, "cleared"), "clear")
    no_key(ws, out)


@test("apply refuses a file changed since the plan, a plan from another account, or no ticket when one is needed")
def _(ws):
    setup(ws)
    check = plan(ws)[2]
    setup(ws, GOOD + "record,example.com,more,A,192.0.2.40\n")
    rc, out = bulk(ws, "apply", "--file", "new.csv", "--check", check)
    assert rc == 1 and "Something changed since the plan" in out, "a changed file"
    check = plan(ws)[2]
    rc, out = bulk(ws, "apply", "--file", "new.csv", "--check", check, STUB_ACCOUNT="acct-2")
    assert rc == 1 and "different account" in out, "another account"
    open(ws.config, "a").write("REQUIRE_TICKET=yes\n")
    check = plan(ws)[2]
    open(ws.log, "w").close()
    rc, out = bulk(ws, "apply", "--file", "new.csv", "--check", check)
    same((rc, ws.read(ws.log), "needs a ticket number" in out), (1, "", True), "no ticket")
    same((sent(ws, "POST"), runs(ws)), ([], []), "what was made")


@test("clear stops at a network someone else put in a block the run added")
def _(ws):
    setup(ws)
    apply(ws)
    block = made(ws)[3]
    portal(ws, add={"ipam/subnet/90": {"parent": block, "address": "198.51.100.128", "cidr": 26}})
    rc, out = bulk(ws, "clear", "--run", record(ws)["run"])
    same((rc, len(sent(ws, "DELETE")), made(ws)[-1]), (1, 1, block), "what was removed")
    assert "holds something this bulk run did not make: 198.51.100.128/26" in out, "not named"
    assert block in portal(ws) and "ipam/subnet/90" in portal(ws), "removed what it did not make"


@test("a refused row stops the apply, and clear removes the rows before it")
def _(ws):
    setup(ws)
    rc, out = apply(ws, STUB_PORTAL_FAIL="400 POST /api/ddi/v1/ipam/address_block")
    steps, _ = json_lines(out, False)
    assert rc == 1 and "was refused by the Portal (400)" in steps[-1]["text"], "no plain reason"
    same((len(made(ws)), record(ws)["status"]), (3, "partial"), "the record")
    rc, out = bulk(ws, "clear", "--run", record(ws)["run"])
    same((rc, len(sent(ws, "DELETE")), portal(ws)), (0, 3, THERE), "clear")


@test("bad arguments still end with the final JSON line, and send nothing")
def _(ws):
    setup(ws)
    for args in (("plan", "--file", "../new.csv"), ("plan", "--file", "new.txt"), ("plan",),
                 ("apply", "--file", "new.csv"), ("apply", "--file", "new.csv", "--check", "abc"), ("retag",)):
        rc, out = bulk(ws, *args, "--json")
        json_lines(out, False)
        same((rc, bulk(ws, *args)[0]), (2, 2), "exit for %s" % (args,))
    same((calls(ws), runs(ws)), ([], []), "calls and records")


sys.exit(report())
