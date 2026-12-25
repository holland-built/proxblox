#!/usr/bin/env python3
"""./niosx zone against a pretend Portal. Run: python3 tests/test_zone.py

The source zone example.com sits in view default with the records below. Copies go to copy.example.com in
the same view, or to example.com in view lab.
"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import report
from portal_helpers import (calls, json_lines, made, niosx, no_key, portal, record, runs, same, seed, sent, states,
                            test)

SRC = "dns/auth_zone/500"
COPY = ("--zone", "example.com", "--to-zone", "copy.example.com")
LAB = ("--zone", "example.com", "--to-zone", "example.com", "--to-view", "lab")


def rec(name, rtype, rdata, **more):
    return dict({"zone": SRC, "name_in_zone": name, "type": rtype, "rdata": rdata, "ttl": 3600, "comment": "",
                 "disabled": False, "tags": {}}, **more)


RECORDS = {
    "dns/record/501": rec("", "SOA", {"mname": "ns.example.com."}, source=["SYSTEM"]),
    "dns/record/502": rec("", "NS", {"dname": "ns.example.com."}, source=["SYSTEM"]),
    "dns/record/503": rec("www", "A", {"address": "192.0.2.10"}, comment="web",
                          tags={"Owner": "web-team", "niosx_demo": "x-1", "made_by": "bloxsmith"}),
    "dns/record/504": rec("www", "A", {"address": "192.0.2.11"}),
    "dns/record/505": rec("www", "AAAA", {"address": "2001:db8::10"}),
    "dns/record/506": rec("ftp", "CNAME", {"cname": "www.example.com."}),
    "dns/record/507": rec("", "MX", {"preference": 10, "exchange": "mail.example.com."}),
    "dns/record/508": rec("", "TXT", {"text": "v=spf1 -all"}),
    "dns/record/509": rec("sub", "NS", {"dname": "ns.sub.example.com."}),
    "dns/record/510": rec("old", "A", {"address": "192.0.2.99"}, disabled=True, ttl=60),
    "dns/record/511": rec("", "DNSKEY", {"flags": 257}),
}
COPIED = 8                                  # all but the SOA, the zone's own NS and the DNSKEY


def setup(ws, extra=None, zone=None):
    seed(ws, dict({SRC: dict({"fqdn": "example.com", "view": "dns/view/1", "primary_type": "cloud"}, **(zone or {}))},
                  **RECORDS, **(extra or {})))


def plan(ws, *args, **env):
    rc, out = niosx(ws, "zone", "plan", *args, "--json", **env)
    steps, last = json_lines(out, rc == 0)
    return rc, steps, last.get("check")


def copy(ws, args, *extra, **env):
    """plan, then copy with its check."""
    check = plan(ws, *args)[2]
    return niosx(ws, "zone", "copy", *args, *extra, "--check", check, "--json", **env)


def texts(steps):
    return [s["text"] for s in steps]


@test("plan sends no write, lists each type, and ends with its check")
def _(ws):
    setup(ws)
    rc, steps, check = plan(ws, *COPY)
    same(rc, 0, "exit")
    for want in ("DNS zone copy.example.com in view default will be made", "A: 3 to copy", "AAAA: 1 to copy",
                 "NS: 1 to copy", "Not copied: DNSKEY example.com, a type that cannot be copied"):
        assert want in texts(steps), "missing from the plan: " + want
    assert not any("SOA" in t and "to copy" in t for t in texts(steps)), "the SOA is listed to copy"
    adds = sorted(s["text"] for s in steps if s["state"] == "ok")
    same(len(adds), 1 + COPIED, "every write listed")
    for want in ("DNS zone copy.example.com in view default will be made", "Adds A www.copy.example.com 192.0.2.10", "Adds MX copy.example.com 10 mail.example.com.",
                 "Adds A old.copy.example.com 192.0.2.99"):
        assert want in adds, "missing write: " + want
    same((sent(ws, "POST"), sent(ws, "DELETE"), runs(ws)), ([], [], []), "writes by plan")
    assert os.path.isfile(os.path.join(ws.dir, "runs", "plans", check + ".json")), "the plan was not kept"
    rc, out = niosx(ws, "zone", "plan", *COPY)
    assert rc == 0 and "  1. DNS zone copy.example.com" in out and "--check " in out, "text plan"
    no_key(ws, out)


@test("copy puts each object on record before its create, keeps data and the person's tags, and reads back")
def _(ws):
    setup(ws)
    rc, out = copy(ws, COPY, "--ticket", "CHG-1")
    steps, last = json_lines(out, True)
    same(rc, 0, "exit")
    rec_ = record(ws)
    same((rec_["job"], rec_["ticket"], rec_["status"], rec_["run"]), ("zone", "CHG-1", "built", last["run"]), "record")
    same(len(made(ws)), 1 + COPIED, "objects made")
    same(portal(ws, "on_record"), [True] * (1 + COPIED), "on record before each create")
    same((sent(ws, "POST").count("dns/auth_zone"), sent(ws, "POST").count("dns/record")), (1, COPIED), "creates")
    new = {o["name_in_zone"] + " " + o["type"]: o for i, o in portal(ws).items() if i not in RECORDS and "type" in o}
    www = [o for o in portal(ws).values() if o.get("rdata") == {"address": "192.0.2.10"} and o["zone"] != SRC][0]
    same((www["comment"], www["ttl"], www["tags"]), ("web", 3600, {"Owner": "web-team", "change_ref": "CHG-1",
         "niosx_change": www["tags"]["niosx_change"]}), "the copied record")
    same((new["old A"]["disabled"], new["old A"]["ttl"], new[" MX"]["rdata"]["exchange"]), (True, 60, "mail.example.com."),
         "on/off, TTL and data")
    assert all(o["tags"]["change_ref"] == "CHG-1" for i, o in portal(ws).items() if i not in RECORDS and i != SRC), \
        "an object without the ticket"
    same((steps[-1]["step"], steps[-1]["state"]), ("verify", "ok"), "read back")
    same({i: portal(ws)[i] for i in RECORDS}, RECORDS, "the source records")
    no_key(ws, out)
    same(states(ws, "zone"), [("built", "Built, %d to clear" % (1 + COPIED))], "zone status")
    assert "No demos to clear" in niosx(ws, "demo", "status")[1], "demo status lists a zone copy"
    rc, out = niosx(ws, "demo", "clear", "--run", last["run"])
    assert rc == 1 and "is not a demo" in out and sent(ws, "DELETE") == [], "demo clear took a zone copy"


@test("into a zone already there: matching records are left, different data is left alone and named, clear "
      "leaves the zone")
def _(ws):
    there = {"dns/auth_zone/600": {"fqdn": "example.com", "view": "dns/view/2", "primary_type": "cloud"},
             "dns/record/601": dict(RECORDS["dns/record/503"], zone="dns/auth_zone/600", tags={"Owner": "web-team"}),
             "dns/record/602": rec("ftp", "CNAME", {"cname": "other.example.net."}, zone="dns/auth_zone/600")}
    setup(ws, there)
    rc, steps, _ = plan(ws, *LAB)
    for want in ("DNS zone example.com in view lab is already there: records are added to it",
                 "A: 1 to copy, 1 already there, 1 left alone", "CNAME: 0 to copy, 1 left alone",
                 "Left alone: A www.example.com is already there with different data",
                 "Left alone: CNAME ftp.example.com is already there with different data"):
        assert want in texts(steps), "missing from the plan: " + want
    rc, out = copy(ws, LAB)
    same((rc, sent(ws, "POST")), (0, ["dns/record"] * (COPIED - 3)), "creates")
    rc, out = niosx(ws, "zone", "clear", "--run", record(ws)["run"], "--json")
    json_lines(out, True)
    same((rc, len(sent(ws, "DELETE")), record(ws)["status"]), (0, COPIED - 3, "cleared"), "clear")
    same(sorted(portal(ws)), sorted([SRC] + list(RECORDS) + list(there)), "what is left")


@test("more than 5,000 records, a read that stops part way, or a zone that is not cloud primary is refused")
def _(ws):
    many = {"dns/record/%d" % (1000 + n): rec("h%d" % n, "A", {"address": "192.0.2.1"}) for n in range(5001)}
    setup(ws, many)
    rc, steps, check = plan(ws, *COPY)
    assert rc == 1 and "more than 5,000 records" in steps[-1]["text"] and check is None, "over 5,000"
    setup(ws, dict(list(many.items())[:1500]))
    rc, steps, _ = plan(ws, *COPY, STUB_PAGE_FAIL="1000")
    assert rc == 1 and "Nothing is copied until every record can be read" in steps[-1]["text"], "a part read"
    check = plan(ws, *COPY)[2]
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", check, "--json", STUB_PAGE_FAIL="1000")
    same((rc, sent(ws, "POST"), runs(ws)), (1, [], []), "copy after a part read")
    setup(ws, zone={"primary_type": "external"})
    rc, steps, _ = plan(ws, *COPY)
    assert rc == 1 and "example.com is not a primary cloud zone" in steps[-1]["text"], "not cloud"


@test("the Portal raising a zone's own serial after the plan does not refuse the copy, a real SOA edit does")
def _(ws):
    def soa(oid, **data):
        path = os.path.join(ws.dir, "portal.json")
        state = json.load(open(path))
        held = next(state[k][oid] for k in ("live", "own") if oid in state[k])
        held.setdefault("rdata", {}).update(data)
        json.dump(state, open(path, "w"))
    setup(ws)
    soa("dns/record/501", serial=3)
    check = plan(ws, *COPY)[2]
    soa("dns/record/501", serial=4)
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", check)
    assert rc == 0 and "Copied to" in out, "a new serial: " + out[-300:]
    state = json.load(open(os.path.join(ws.dir, "portal.json")))
    there = [i for i, r in state["own"].items() if r.get("type") == "SOA"]
    assert there, "the copy has an SOA"
    check = plan(ws, *COPY)[2]
    for oid in there:
        soa(oid, serial=9)
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", check)
    assert rc == 0, "a new serial in the zone copied to: " + out[-300:]
    check = plan(ws, *COPY)[2]
    soa("dns/record/501", mname="other.example.com.")
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", check)
    assert rc == 1 and "Something changed since the plan" in out, "an SOA edit"


@test("copy refuses a plan that is stale, old, used or never made, and makes nothing")
def _(ws):
    setup(ws)
    check = plan(ws, *COPY)[2]
    portal(ws, add={"dns/record/520": rec("new", "A", {"address": "192.0.2.20"})})
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", check)
    assert rc == 1 and "Something changed since the plan" in out, "a changed zone"
    check = plan(ws, *COPY)[2]
    path = os.path.join(ws.dir, "runs", "plans", check + ".json")
    json.dump(dict(json.load(open(path)), at=0), open(path, "w"))
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", check)
    assert rc == 1 and "more than 5 minutes old" in out, "an old plan"
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", check)
    assert rc == 1 and "No plan has the check" in out, "a used plan"
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", "0123456789abcdef")
    assert rc == 1 and "No plan has the check" in out, "a made-up check"
    check = plan(ws, *COPY)[2]
    rc, out = niosx(ws, "zone", "copy", *LAB, "--check", check)
    assert rc == 1 and "Something changed since the plan" in out, "a plan for another copy"
    same((sent(ws, "POST"), runs(ws)), ([], []), "what was made")


@test("a ticket is needed when config.env says so, before anything is sent, and is saved for copy and clear")
def _(ws):
    setup(ws)
    open(ws.config, "a").write("REQUIRE_TICKET=yes\n")
    check = plan(ws, *COPY)[2]
    open(ws.log, "w").close()
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", check, "--json")
    assert rc == 1 and "needs a ticket number" in json_lines(out, False)[0][-1]["text"], "copy without one"
    same(ws.read(ws.log), "", "calls sent without a ticket")
    rc, out = copy(ws, COPY, "--ticket", "CHG-7")
    same(rc, 0, "copy with one")
    run_id = record(ws)["run"]
    open(ws.log, "w").close()
    rc, out = niosx(ws, "zone", "clear", "--run", run_id)
    same((rc, ws.read(ws.log), "needs a ticket number" in out), (1, "", True), "clear without one")
    same(niosx(ws, "zone", "clear", "--run", run_id, "--dry-run")[0], 0, "a dry run needs none")
    rc, out = niosx(ws, "zone", "clear", "--run", run_id, "--ticket", "CHG-8")
    same((rc, record(ws)["clear_ticket"], record(ws)["status"]), (0, "CHG-8", "cleared"), "clear with one")


@test("clear removes newest first, stops at a record someone else added, and never touches the source")
def _(ws):
    setup(ws)
    copy(ws, COPY)
    ids = made(ws)
    zone = ids[0]
    portal(ws, add={"dns/record/90": {"zone": zone, "type": "A", "name_in_zone": "guest",
                                      "absolute_name_spec": "guest.copy.example.com."}})
    rc, out = niosx(ws, "zone", "clear", "--run", record(ws)["run"], "--dry-run")
    same((rc, sent(ws, "DELETE")), (1, []), "dry run")
    rc, out = niosx(ws, "zone", "clear", "--run", record(ws)["run"])
    same((rc, sent(ws, "DELETE"), made(ws)), (1, ids[:0:-1], [zone]), "what was removed, newest first")
    assert "holds something this zone copy did not make: A guest.copy.example.com" in out, "the guest not named"
    assert zone in portal(ws) and "dns/record/90" in portal(ws), "removed what it did not make"
    same({i: portal(ws)[i] for i in [SRC] + list(RECORDS)}, dict({SRC: portal(ws)[SRC]}, **RECORDS), "the source")
    same(states(ws, "zone"), [("clearing", "Clear stopped part way, 1 left")], "status")


@test("another account cannot use the plan or clear the copy")
def _(ws):
    setup(ws)
    check = plan(ws, *COPY)[2]
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", check, STUB_ACCOUNT="acct-2")
    same((rc, sent(ws, "POST"), "different account" in out), (1, [], True), "copy")
    copy(ws, COPY)
    for extra in ((), ("--dry-run",)):
        rc, out = niosx(ws, "zone", "clear", "--run", record(ws)["run"], *extra, STUB_ACCOUNT="acct-2")
        same((rc, sent(ws, "DELETE"), "different account" in out), (1, [], True), "clear %s" % (extra,))


for how in ("lost", "noid"):
    @test("a record create with a %s reply stops the copy, and clear finds it by its tag" % how)
    def _(ws, how=how):
        setup(ws)
        rc, out = copy(ws, COPY, STUB_PORTAL_FAIL="%s POST /api/ddi/v1/dns/record" % how)
        steps, _ = json_lines(out, False)
        assert rc == 1 and "got no clear answer" in steps[-1]["text"], "no plain reason"
        same((len(made(ws)), made(ws)[1], record(ws)["status"]), (2, "", "partial"), "the record")
        same(states(ws, "zone"), [("partial", "Stopped part way, 2 left to clear")], "status")
        run_id = record(ws)["run"]
        rc, out = niosx(ws, "zone", "clear", "--run", run_id, "--dry-run")
        assert rc == 0 and out.count("Would remove") == 2, "dry run did not find it"
        rc, out = niosx(ws, "zone", "clear", "--run", run_id)
        same((rc, len(sent(ws, "DELETE")), sorted(portal(ws))), (0, 2, sorted([SRC] + list(RECORDS))), "clear")


@test("a copy that does not read back in full is not called done")
def _(ws):
    setup(ws)
    rc, out = copy(ws, COPY, STUB_PORTAL_FAIL="vanish POST /api/ddi/v1/dns/record")
    steps, _ = json_lines(out, False)
    same((rc, steps[-1]["step"], steps[-1]["state"], record(ws)["status"]), (1, "verify", "fail", "partial"), "verify")
    assert "Read back: %d of the records this copy made are missing" % COPIED in steps[-1]["text"], "no plain reason"


@test("a copied record that reads back different is not called done")
def _(ws):
    setup(ws)
    rc, out = copy(ws, COPY, STUB_PORTAL_FAIL="alter POST /api/ddi/v1/dns/record")
    steps, _ = json_lines(out, False)
    same((rc, steps[-1]["step"], record(ws)["status"]), (1, "verify", "partial"), "verify")
    assert "%d of the records this copy made are missing or differ" % COPIED in steps[-1]["text"], steps[-1]["text"]


@test("a copied record that lands under another name is not called done")
def _(ws):
    setup(ws)
    rc, out = copy(ws, COPY, STUB_PORTAL_FAIL="squat POST /api/ddi/v1/dns/record")
    steps, _ = json_lines(out, False)
    same((rc, steps[-1]["step"], record(ws)["status"]), (1, "verify", "partial"), "verify")
    assert "of the records this copy made are missing or differ" in steps[-1]["text"], steps[-1]["text"]


@test("a plan is bound to the view ids it found, so a view replaced under the same name is refused")
def _(ws):
    setup(ws)
    for views in ({"default": "dns/view/1", "lab": "dns/view/9"}, {"default": "dns/view/8", "lab": "dns/view/2"}):
        state = json.load(open(os.path.join(ws.dir, "portal.json")))
        state["views"] = {"default": "dns/view/1", "lab": "dns/view/2"}
        json.dump(state, open(os.path.join(ws.dir, "portal.json"), "w"))
        check = plan(ws, "--zone", "example.com", "--to-zone", "new.example.com", "--to-view", "lab")[2]
        state = json.load(open(os.path.join(ws.dir, "portal.json")))
        state["views"] = views
        state["live"][SRC]["view"] = views["default"]           # the source moves with its view
        json.dump(state, open(os.path.join(ws.dir, "portal.json"), "w"))
        rc, out = niosx(ws, "zone", "copy", "--zone", "example.com", "--to-zone", "new.example.com",
                        "--to-view", "lab", "--check", check)
        assert rc == 1 and "Something changed since the plan" in out, "views %s" % views
        state["live"][SRC]["view"] = "dns/view/1"
        json.dump(state, open(os.path.join(ws.dir, "portal.json"), "w"))
    same((sent(ws, "POST"), runs(ws)), ([], []), "what was made")


@test("a Portal that sends shorter pages than asked is still read to the end")
def _(ws):
    setup(ws)
    rc, steps, _ = plan(ws, *COPY, STUB_PAGE_CAP="3")
    assert rc == 0 and "A: 3 to copy" in texts(steps) and "TXT: 1 to copy" in texts(steps), texts(steps)
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", plan(ws, *COPY, STUB_PAGE_CAP="3")[2], "--json",
                    STUB_PAGE_CAP="3")
    same((rc, len(made(ws))), (0, 1 + COPIED), "copy")


@test("bad arguments, a missing view and the same zone still end with the final JSON line")
def _(ws):
    setup(ws)
    for args in (("plan", "--zone", "bad zone", "--to-zone", "x.example.com"), ("plan", "--zone", "example.com"),
                 ("copy", *COPY), ("copy", *COPY, "--check", "nothex"), ("clear",), ("clear", "--run", "../x"),
                 ("copy", *COPY, "--check", "0123456789abcdef", "--ticket", "has space"), ("move", *COPY)):
        rc, out = niosx(ws, "zone", *args, "--json")
        json_lines(out, False)
        same((rc, niosx(ws, "zone", *args)[0]), (2, 2), "exit for %s" % (args,))
    same(calls(ws), [], "calls sent")
    for args, why in (((*COPY, "--to-view", "nope"), "DNS view nope was not found"),
                      (("--zone", "example.com", "--to-zone", "example.com."), "That is the same zone"),
                      (("--zone", "nope.example.com", "--to-zone", "x.example.com"), "was not found in view")):
        rc, steps, _ = plan(ws, *args)
        assert rc == 1 and why in steps[-1]["text"], "for %s: %s" % (args, steps[-1]["text"])
    same(runs(ws), [], "run records")


sys.exit(report())
