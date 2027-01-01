#!/usr/bin/env python3
"""./niosx bulk, one and runs against a pretend Portal. Run: python3 tests/test_bulk.py

The Portal holds zone example.com with www A 192.0.2.10, and IP space lab-space with the block
198.51.100.0/25, the subnet 198.51.100.0/26 inside it and the reserved address 198.51.100.5. Files go in a temp changes/ folder.
"""
import json, os, re, subprocess, sys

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


def told(steps, n, why):
    """Is this row named for this reason? Rows with the same fault share a line, such as Rows 2 to 4, 7: why."""
    for t in texts(steps):
        rows = re.match(r"Rows? ([\d, to]+): ", t)
        if rows and why in t:
            spans = [[int(x) for x in part.split(" to ")] for part in rows[1].split(", ")]
            if any(span[0] <= n <= span[-1] for span in spans):
                return True
    return False


@test("the same fault on many rows is one line")
def _(ws):
    setup(ws, HEAD + "".join("dns,example.com,h%d,A,192.0.2.%d\n" % (i, i) for i in range(1, 31)) + "record,example.com,x,A,bad\n")
    steps = plan(ws)[1]
    same([t.split(":")[0] for t in texts(steps)[:2]], ["Rows 2 to 31", "Row 32"], "lines")
    same(len(steps), 3, "two faults and the total")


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
        assert told(steps, n, why), "row %d: %s" % (n, why)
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
        assert told(steps, n, why), "row %d: %s" % (n, why)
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
        assert told(steps, n, why), "row %d: %s" % (n, why)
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


@test("the Portal raising the zone's serial after the plan does not refuse a record at the zone's own name")
def _(ws):
    for change, code in (({"rdata": {"mname": "ns.example.com.", "serial": 4}, "updated_at": "later"}, 0),
                         ({"rdata": {"mname": "other.example.com.", "serial": 4}}, 1)):
        soa = {"zone": "dns/auth_zone/500", "name_in_zone": "", "type": "SOA", "updated_at": "now",
               "rdata": {"mname": "ns.example.com.", "serial": 3}}
        seed(ws, dict(THERE, **{"dns/record/502": soa}))
        setup(ws, HEAD + "record,example.com,@,MX,10 mail.example.com.\n")
        check = plan(ws)[2]
        portal(ws, add={"dns/record/502": dict(soa, **change)})
        rc, out = bulk(ws, "apply", "--file", "new.csv", "--check", check)
        assert rc == code and ("Something changed since the plan" in out) == bool(code), out[-300:]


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


def dns(name, kind, value):
    return ("--kind", "record", "--where", "example.com", "--name", name, "--type", kind, "--value", value)


WEB = dns("web", "A", "192.0.2.21")
IP = ("--kind", "reserve", "--where", "lab-space", "--name", "printer", "--value", "198.51.100.10")
BLOCK = ("--kind", "block", "--where", "lab-space", "--name", "branch", "--value", "198.51.100.128/25")


def checked_add(ws, args, job="one", action="apply"):
    rc, out = niosx(ws, job, "plan", *args, "--json")
    same(rc, 0, "plan")
    steps, last = json_lines(out, True)
    if job == "one":
        same(len([s for s in steps if s["state"] == "ok"]), 1, "one planned addition")
    rc, out = niosx(ws, job, action, *args, "--check", last["check"], "--ticket", "CHG-4", "--json")
    same(rc, 0, action)
    return json_lines(out, True)[1]["run"]


def undo_list(ws):
    before = calls(ws)
    rc, out = niosx(ws, "runs", "--json")
    same(rc, 0, "runs")
    same(calls(ws), before, "no Portal calls to list runs")
    *items, last = [json.loads(line) for line in out.splitlines()]
    same(last, {"done": True, "ok": True, "run": ""}, "runs final line")
    for row in items:
        same(sorted(row), ["at", "block", "call", "job", "made", "run", "server", "space", "state", "text", "what", "when", "zone"], "runs fields")
        assert row["when"] and row["what"], "missing date or description"
    return items


def add_then_clear(ws, args, kind, fields):
    seed(ws, dict(THERE))
    run = checked_add(ws, args)
    same(sent(ws, "POST"), [kind], "one create")
    obj = portal(ws)[made(ws)[0]]
    same({k: obj[k] for k in fields}, fields, "added values")
    same((obj["tags"]["change_ref"], obj["tags"]["niosx_change"]), ("CHG-4", record(ws)["made"][0]["mark"]), "tags")
    same(states(ws, "one"), [("built", "Built, 1 to clear")], "one status")
    same(states(ws, "bulk"), [], "bulk status")
    same([r["run"] for r in undo_list(ws)], [run], "available to undo")
    rc, out = niosx(ws, "one", "clear", "--run", run, "--dry-run")
    same((rc, out.count("Would remove"), sent(ws, "DELETE")), (0, 1, []), "preview")
    same(niosx(ws, "one", "clear", "--run", run)[0], 0, "clear")
    same((portal(ws), states(ws, "one"), undo_list(ws)), (THERE, [], []), "only the original items remain")


@test("one DNS record can be planned, added and undone without a file")
def _(ws):
    add_then_clear(ws, WEB, "dns/record", {"name_in_zone": "web", "type": "A", "rdata": {"address": "192.0.2.21"}})


@test("Undo finds a single addition by its tag when the create reply was lost")
def _(ws):
    seed(ws, dict(THERE))
    check = json_lines(niosx(ws, "one", "plan", *WEB, "--json")[1], True)[1]["check"]
    rc, out = niosx(ws, "one", "apply", *WEB, "--check", check, "--json",
                    STUB_PORTAL_FAIL="lost POST /api/ddi/v1/dns/record")
    run = json_lines(out, False)[1]["run"]
    same((rc, made(ws), undo_list(ws)[0]["run"]), (1, [""], run), "unconfirmed addition")
    rc, out = niosx(ws, "one", "clear", "--run", run, "--dry-run")
    same((rc, out.count("Would remove"), sent(ws, "DELETE")), (0, 1, []), "preview by tag")
    same(niosx(ws, "one", "clear", "--run", run)[0], 0, "undo")
    same((portal(ws), undo_list(ws)), (THERE, []), "only original items remain")


@test("one address inside a subnet can be reserved and undone")
def _(ws):
    add_then_clear(ws, IP, "ipam/address", {"address": "198.51.100.10", "comment": "printer"})


@test("one address block can be added and undone")
def _(ws):
    add_then_clear(ws, BLOCK, "ipam/address_block", {"address": "198.51.100.128", "cidr": 25, "name": "branch"})


@test("one refuses a reservation outside any subnet, duplicate records, CNAME conflicts and invalid MX preferences")
def _(ws):
    seed(ws, dict(THERE))
    for args, why in ((IP[:-1] + ("198.51.100.100",), "in no network (subnet)"),
                      (dns("www", "A", "192.0.2.10"), "already there"),
                      (dns("www", "CNAME", "web.example.com."), "already has A"),
                      (dns("@", "MX", "65536 mail.example.com."), "not a valid MX value")):
        rc, out = niosx(ws, "one", "plan", *args, "--json")
        steps, last = json_lines(out, False)
        same((rc, "check" in last, any(why in t for t in texts(steps))), (1, False, True), why)
    same((sent(ws, "POST"), runs(ws)), ([], []), "nothing added")


@test("one needs a check for the same addition")
def _(ws):
    seed(ws, dict(THERE))
    same(niosx(ws, "one", "apply", *WEB)[0], 2, "missing check")
    check = json_lines(niosx(ws, "one", "plan", *WEB, "--json")[1], True)[1]["check"]
    rc, out = niosx(ws, "one", "apply", *dns("web", "A", "192.0.2.22"), "--check", check)
    same((rc, sent(ws, "POST")), (1, []), "changed value")


@test("runs lists all four jobs newest first, with descriptions and remaining counts")
def _(ws):
    setup(ws)
    rc, out = niosx(ws, "demo", "build", "--name", "example", "--region", "Americas", "--json", NIOSX_DEMO_WAIT="0")
    same(rc, 0, "demo")
    demo = json_lines(out, True)[1]["run"]
    zone = checked_add(ws, ("--zone", "example.com", "--to-zone", "copy.example.com"), "zone", "copy")
    rc, out = apply(ws)
    same(rc, 0, "bulk")
    many = json_lines(out, True)[1]["run"]
    one = checked_add(ws, WEB)
    rows = undo_list(ws)
    same([r["when"] for r in rows], sorted((r["when"] for r in rows), reverse=True), "newest first")
    same({r["job"]: (r["run"], r["made"]) for r in rows},
         {"demo": (demo, 8), "zone": (zone, 2), "bulk": (many, 5), "one": (one, 1)}, "run ids and counts")
    what = {r["job"]: r["what"] for r in rows}
    same((what["demo"], what["bulk"], what["one"]), ("example", "new.csv", "A record web.example.com"), "descriptions")
    assert what["zone"].lower().startswith("copy of example.com"), what["zone"]


@test("runs keeps older demos visible when another record cannot be read")
def _(ws):
    folder = os.path.join(ws.dir, "runs")
    os.makedirs(folder, exist_ok=True)
    run = "example-20251201-123456-abcd"
    with open(os.path.join(folder, run + ".json"), "w") as f:
        json.dump(dict(run=run, account="example", name="example", made=[], status="partial"), f)
    with open(os.path.join(folder, "broken.json"), "w") as f:
        f.write("{")
    rc, out = niosx(ws, "runs", "--json")
    row, last = map(json.loads, out.splitlines())
    same((rc, row["run"], row["when"]), (0, run, "2025-12-01 12:34:56"), "older demo")
    assert "incomplete" in last["text"]


@test("large imports read a zone once per survey, including later pages and edits after plan")
def _(ws):
    setup(ws, HEAD + "".join("record,example.com,h%d,A,192.0.2.20\n" % i for i in range(30)))
    check = plan(ws, STUB_PAGE_CAP="1")[2]
    assert check and sent(ws, "GET").count("dns/record") == 2, "expected one record page and its end"
    portal(ws, add={"dns/record/800": dict(THERE["dns/record/501"], name_in_zone="h29")})
    rc, out = bulk(ws, "apply", "--file", "new.csv", "--check", check, STUB_PAGE_CAP="1")
    assert rc == 1 and "Something changed" in out and not sent(ws, "POST"), out


@test("a lost reply mid-import leaves one unknown id, no replay and an exact Undo")
def _(ws):
    setup(ws)
    rc, out = apply(ws, STUB_PORTAL_FAIL="lost POST /api/ddi/v1/ipam/address_block")
    same((rc, len(sent(ws, "POST")), len(made(ws)), made(ws)[-1]), (1, 4, 4, ""), "stopped")
    assert all(portal(ws, "on_record")) and "no clear answer" in out
    same(bulk(ws, "clear", "--run", record(ws)["run"])[0], 0, "Undo")
    same(portal(ws), THERE, "original objects")


@test("Hub stop during the second write saves its answer before Undo")
def _(ws):
    import hashlib, time
    setup(ws)
    check = plan(ws)[2]
    env = ws.env(dict(STUB_PORTAL="1", STUB_SLOW_POST="1", NIOSX_CHANGES_DIR=os.path.join(ws.dir, "changes"),
                      NIOSX_KEY_HASH=hashlib.sha256(b"FAKE-API-KEY-for-tests").hexdigest()))
    with subprocess.Popen([sys.executable, os.path.join(REPO, "scripts/change-niosx.py"), "bulk", "apply",
                           "--file", "new.csv", "--check", check, "--json"], env=env, stdout=subprocess.PIPE) as p:
        try:
            for _ in range(500):
                if runs(ws) and len(made(ws)) == 2:
                    break
                time.sleep(.01)
            else:
                raise AssertionError("second create never started")
            p.terminate()
            out = p.communicate(timeout=3)[0].decode()
        finally:
            if p.poll() is None:
                p.kill()
    assert len(made(ws)) == 2 and all(made(ws)) and "Added: 5" not in out
    same(bulk(ws, "clear", "--run", record(ws)["run"])[0], 0, "Undo")
    same(portal(ws), THERE, "original objects")


@test("one encrypted connection waits for each reply, honours Retry-After on reads and never retries writes")
def _(ws):
    from unittest.mock import Mock, patch
    sys.path.insert(0, os.path.join(REPO, "scripts"))
    import portal as transport
    assert hasattr(transport, "Session"), "no reusable connection"
    with patch("time.time", return_value=10):
        same(transport.retry_delay("Thu, 01 Jan 1970 00:00:15 GMT", 0), 5, "HTTP date")

    def reply(code, delay=None):
        r = Mock(status=code)
        r.getheader.return_value = delay
        r.read.return_value = b'{}' if code < 400 else b'FAKE-API-KEY'
        return r

    secret = "FAKE-API-KEY"
    with patch("http.client.HTTPSConnection") as connect, patch("time.sleep") as wait, \
            patch("subprocess.run") as process:
        conn = connect.return_value
        conn.getresponse.side_effect = [reply(429, "3"), reply(503), reply(200), reply(429, "8"),
                                        reply(503), OSError(secret)]
        session = transport.Session("https://example.invalid")
        for method, expected in (("GET", 200), ("POST", 429), ("DELETE", 503), ("POST", 0)):
            code, text = session.request(method, "/records", None, secret, {})
            same(code, expected, method)
            no_key(ws, text)
        same(connect.call_count, 1, "connections")
        same((wait.call_count, wait.call_args_list[0].args), (2, (3,)), "read delays")
        same([c[0] for c in conn.method_calls if c[0] in ("request", "getresponse")],
             ["request", "getresponse"] * 6, "no overlapping replies")
        process.assert_not_called()


@test("an import into a large zone still checks names beyond the bounded survey")
def _(ws):
    setup(ws, HEAD + "".join("record,example.com,h%d,A,192.0.2.10\n" % i for i in range(10)))
    portal(ws, add={"dns/record/%05d" % i: dict(THERE["dns/record/501"], name_in_zone="other%d" % i)
                    for i in range(5001)})
    portal(ws, add={"dns/record/z": dict(THERE["dns/record/501"], name_in_zone="h9")})
    rc, steps, check = plan(ws)
    assert rc == 1 and not check and any("already there" in t for t in texts(steps)), steps


@test("progress counts only saved additions and stays in order")
def _(ws):
    setup(ws, HEAD + "".join("record,example.com,h%d,A,192.0.2.20\n" % i for i in range(26)))
    rc, out = apply(ws)
    steps, _ = json_lines(out, True)
    same([t for t in texts(steps) if t.startswith("Added:")], ["Added: 25 of 26", "Added: 26 of 26"], "progress")
    same([portal(ws)[oid]["name_in_zone"] for oid in made(ws)], ["h%d" % i for i in range(26)], "order")
    no_key(ws, out)


@test("bulk and zone refusals keep the reason and remove the echoed key")
def _(ws):
    import runpy
    from unittest.mock import patch
    import portal as transport
    with patch.object(transport, "finish"), patch.object(transport, "save"), \
            patch.object(transport, "key", return_value="FAKE-API-KEY"), patch("http.client.HTTPSConnection") as conn:
        change = runpy.run_path(os.path.join(REPO, "scripts", "change-niosx.py"))
        reply = conn.return_value.getresponse.return_value
        reply.status = 400
        reply.read.return_value = b'{"error":[{"message":"Invalid name FAKE-API-KEY"}]}'
        with patch.object(transport, "session", transport.Session("https://example.invalid")):
            for job, step in (("bulk", "add"), ("zone", "record")):
                run = dict(job=job, run="sample", made=[])
                try:
                    change["make"](run, step, "dns/record", "sample", {}, "")
                except transport.Stop as e:
                    no_key(ws, str(e))
                    assert "Invalid name" in str(e) and not run["made"], str(e)
                else:
                    raise AssertionError("refusal ignored")
            reply.status = 201
            reply.read.return_value = b'{"result":{"id":"bad\xff"}}'
            same(transport.call("POST", "/records", {}), (0, ""), "malformed create stays unconfirmed")


@test("long read retries announce the wait and stop above one minute")
def _(ws):
    from unittest.mock import patch
    import portal as transport
    with patch("http.client.HTTPSConnection") as conn, patch("time.sleep") as wait, patch.object(transport, "say") as say:
        reply = conn.return_value.getresponse.return_value
        reply.status = 429
        reply.read.return_value = b'{}'
        reply.getheader.side_effect = ["60", "61", "61"]
        session = transport.Session("https://example.invalid")
        try:
            session.request("GET", "/records", None, "sample", {})
        except transport.Stop as e:
            assert "try again later" in str(e).lower()
        else:
            raise AssertionError("excessive delay accepted")
        wait.assert_called_once_with(60)
        assert say.call_count == 1 and say.call_args.args[1] == "start" and "60" in say.call_args.args[2]


@test("a known close reconnects and an idle close never repeats a create")
def _(ws):
    import socket
    from unittest.mock import patch
    import portal as transport
    for known in (True, False):
        session = transport.Session("https://example.invalid")
        client, server = socket.socketpair()
        second, peer = socket.socketpair()
        with client, server, second, peer, patch.object(session.conn, "connect") as connect:
            connect.side_effect = lambda: setattr(session.conn, "sock", second)
            session.conn.sock = client
            server.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n" +
                           (b"Connection: close\r\n" if known else b"") + b"\r\n")
            assert session.request("GET", "/records", None, "sample", {})[0] == 200
            server.close()
            peer.sendall(b"HTTP/1.1 201 Created\r\nContent-Length: 0\r\n\r\n")
            code, _ = session.request("POST", "/records", {}, "sample", {})
            same((code, connect.call_count), (201, 1) if known else (0, 0), "create attempts")


sys.exit(report())
