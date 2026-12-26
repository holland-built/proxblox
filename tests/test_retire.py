"""Retirement uses only the identities saved by a finished zone copy."""
import json, sys
from pathlib import Path

from harness import report
from portal_helpers import json_lines, niosx, portal, record, same, seed, sent, test

OLD = "dns/auth_zone/old"
ZONE = dict(fqdn="old.example", view="dns/view/1", primary_type="cloud", version=9)
A = dict(zone=OLD, name_in_zone="www", type="A", rdata=dict(address="192.0.2.1"), tags={"niosx_demo": "keep"})
COPY = ("--zone", "old.example", "--to-zone", "new.example", "--to-view", "lab")


def copied(ws, extra=None):
    seed(ws, {OLD: ZONE, "dns/record/a": A,
              "dns/record/soa": dict(zone=OLD, type="SOA", name_in_zone="", rdata=dict(serial=17)),
              "dns/record/ns": dict(zone=OLD, type="NS", name_in_zone=""), **(extra or {})})
    check = json_lines(niosx(ws, "zone", "plan", *COPY, "--json")[1], True)[1]["check"]
    rc, out = niosx(ws, "zone", "copy", *COPY, "--check", check)
    assert rc == 0 and "retire-plan" in out and "disable" in out and "delete" in out, out
    return record(ws)["run"]


def plan(ws, run, action="disable", why=None, count=3):
    rc, out = niosx(ws, "zone", "retire-plan", "--run", run, "--action", action, "--json")
    steps, last = json_lines(out, not why)
    if why:
        assert rc and why in out and "check" not in last, out
    else:
        if action == "delete":
            assert "%d records" % count in out and "cannot be undone" in out.lower(), steps
        return last["check"]


def retire(ws, run, action, check, *extra, ok=True, **env):
    rc, out = niosx(ws, "zone", "retire", "--run", run, "--action", action, "--check", check,
                    "--json", *extra, **env)
    same(rc == 0, ok, out)
    return json_lines(out, ok)[1]["run"]


@test("help describes both jobs")
def _(ws):
    rc, out = niosx(ws, "help")
    assert rc == 0 and "retire-plan" in out and "--word" in out and "retag plan" in out, out[:80]


@test("copy offers both choices, exact word and ticket before any call, disable and undo only change disabled")
def _(ws):
    run = copied(ws)
    check = plan(ws, run)
    open(ws.config, "a").write("REQUIRE_TICKET=yes\n")
    open(ws.log, "w").close()
    for word in ((), ("--word", "Disable"), ("--word", "delete")):
        retire(ws, run, "disable", check, "--ticket", "T1", *word, ok=False)
    retire(ws, run, "disable", check, "--word", "disable", ok=False)
    same(ws.read(ws.log), "", "calls")
    undo = retire(ws, run, "disable", check, "--word", "disable", "--ticket", "T1")
    same(portal(ws)[OLD], dict(ZONE, disabled=True), "old zone")
    same(portal(ws, "patches")[0][:2], [OLD, {"disabled": True}], "only disabled")
    same(portal(ws, "patches")[0][2]["id"], OLD, "on record first")
    assert undo in niosx(ws, "runs")[1] and undo in niosx(ws, "zone", "status")[1]
    plan(ws, run, why="already disabled")
    for target in (run, undo):
        same(niosx(ws, "zone", "clear", "--run", target, "--dry-run")[0], int(target == run), "preview")
    same(niosx(ws, "zone", "clear", "--run", run, "--ticket", "T2")[0], 1, "disabled")
    same(sent(ws, "DELETE"), [], "protected copy")
    same(niosx(ws, "zone", "clear", "--run", undo, "--ticket", "T2")[0], 0, "undo")
    same(portal(ws)[OLD], dict(ZONE, disabled=False), "on")
    same(niosx(ws, "zone", "clear", "--run", run, "--ticket", "T3")[0], 0, "clear copy")


@test("delete saves all raw records privately before one versioned delete, refuses both clears")
def _(ws):
    run = copied(ws)
    check = plan(ws, run, "delete")
    deletion = retire(ws, run, "delete", check, "--word", "delete")
    assert OLD not in portal(ws)
    same(sent(ws, "GET")[-1], OLD, "read back after delete")
    same(ws.read(ws.log).splitlines()[-1], "GET /api/ddi/v1/" + OLD, "last call")
    backup = Path(ws.dir, "runs", deletion + ".records")
    same(backup.stat().st_mode & 0o777, 0o600, "private")
    data = {r["id"]: r for r in json.loads(backup.read_text())}
    same(len(data), 3, "count")
    same(data["dns/record/a"], dict(A, id="dns/record/a"), "unfiltered tags")
    same(data["dns/record/soa"]["rdata"], {"serial": 17}, "serial")
    same(portal(ws, "delete_checks"), [["9", True]], "version and backup before sending")
    portal(ws, add={OLD: ZONE})  # even a later appearance must not release the copy
    for target in (run, deletion):
        same(niosx(ws, "zone", "clear", "--run", target)[0], 1, "protected")
    same(sent(ws, "DELETE"), [OLD], "only old zone")


@test("no retry after a lost delete, check the Portal, protect the copy")
def _(ws):
    run = copied(ws)
    check = plan(ws, run, "delete")
    rc, out = niosx(ws, "zone", "retire", "--run", run, "--action", "delete", "--check", check,
                    "--word", "delete", STUB_PORTAL_FAIL="lost DELETE /api/ddi/v1/" + OLD)
    assert rc and "check" in out.lower() and "old.example" in out, out
    same(niosx(ws, "zone", "clear", "--run", run)[0], 1, "protected")
    same(sent(ws, "DELETE"), [OLD], "no retry")


@test("refuse partial or unverifiable copy, child zones, signed zones and replacements")
def _(ws):
    run = copied(ws)
    path = Path(ws.dir, "runs", run + ".json")
    copy = record(ws)
    for change in (dict(status="partial"), dict(job="bulk"), dict(source_id=None)):
        path.write_text(json.dumps(dict(copy, **change)))
        plan(ws, run, "delete", "copy")
    path.write_text(json.dumps(copy))
    for fields in (dict(dnssec_enabled=True), dict(dnssec_signed=True), dict(dnssec_status="SIGNED")):
        portal(ws, add={OLD: dict(ZONE, **fields)})
        plan(ws, run, "delete", "signed")
    portal(ws, add={OLD: ZONE, "dns/auth_zone/child": dict(ZONE, fqdn="sub.old.example")})
    plan(ws, run, "delete", "sub.old.example")
    seed(ws, {"dns/auth_zone/other": ZONE})
    plan(ws, run, "delete", "same")
    same(sent(ws, "DELETE"), [], "no delete")


@test("skipped or conflicting record at copy time rules out delete even if later removed")
def _(ws):
    run = copied(ws, {"dns/record/key": dict(A, type="DNSKEY")})
    plan(ws, run, "delete", "DNSKEY")
    live = portal(ws)
    del live["dns/record/key"]
    seed(ws, live)
    plan(ws, run, "delete", "DNSKEY")


@test("record left alone at copy time prevents delete")
def _(ws):
    dest = "dns/auth_zone/dest"
    run = copied(ws, {dest: dict(ZONE, fqdn="new.example", view="dns/view/2"),
                      "dns/record/d": dict(A, zone=dest, ttl=23)})
    portal(ws, add={"dns/record/d": dict(A, zone=dest)})
    plan(ws, run, "delete", "www.old.example")


@test("read both zones again at write time, refuse missing and changed records")
def _(ws):
    run = copied(ws)
    oid = record(ws)["made"][-1]["id"]
    before = portal(ws)[oid]
    portal(ws, add={oid: dict(before, rdata=dict(before["rdata"], extra="changed"))})
    plan(ws, run, "delete", "www.old.example")
    portal(ws, add={oid: before})
    for action in ("disable", "delete"):
        check = plan(ws, run, action)
        oid = record(ws)["made"][-1]["id"]
        old = portal(ws)[oid]
        portal(ws, add={oid: dict(old, ttl=99)})
        plan(ws, run, action, "www.old.example")
        retire(ws, run, action, check, "--word", action, ok=False)
        portal(ws, add={oid: old})
        check = plan(ws, run, action)
        portal(ws, add={"dns/record/new": dict(A, name_in_zone="extra")})
        retire(ws, run, action, check, "--word", action, ok=False)
        live = portal(ws)
        del live["dns/record/new"]
        seed(ws, live)
    check = plan(ws, run, "delete")
    portal(ws, add={OLD: dict(ZONE, version=10)})
    retire(ws, run, "delete", check, "--word", "delete", ok=False)
    same(sent(ws, "PATCH") + sent(ws, "DELETE"), [], "no write")


@test("expired, spent and switched checks cannot write, silent PATCH failure caught on read back")
def _(ws):
    run = copied(ws)
    check = plan(ws, run)
    path = Path(ws.dir, "runs", "plans", check + ".json")
    path.write_text(json.dumps(dict(json.loads(path.read_text()), at=0)))
    for _ in range(2):
        retire(ws, run, "disable", check, "--word", "disable", ok=False)
    retire(ws, run, "delete", plan(ws, run), "--word", "delete", ok=False)
    retire(ws, run, "disable", plan(ws, run), "--word", "disable", ok=False,
           STUB_PORTAL_FAIL="vanish PATCH /api/ddi/v1/" + OLD)
    same(sent(ws, "PATCH") + sent(ws, "DELETE"), [OLD], "only one patch")


@test("clear never enables a replacement or an already enabled zone")
def _(ws):
    run = copied(ws)
    undo = retire(ws, run, "disable", plan(ws, run), "--word", "disable")
    for oid, disabled in (("dns/auth_zone/new", True), (OLD, False)):
        seed(ws, {oid: dict(ZONE, disabled=disabled)})
        niosx(ws, "zone", "clear", "--run", undo)
        same(sent(ws, "PATCH"), [OLD], "only initial disable")


@test("clearing an earlier copy cannot erase the only copy of another zone")
def _(ws):
    first = copied(ws)
    other = "dns/auth_zone/other"
    portal(ws, add={other: dict(ZONE, fqdn="other.example"), "dns/record/b": dict(A, zone=other)})
    args = ("--zone", "other.example", *COPY[2:])
    check = json_lines(niosx(ws, "zone", "plan", *args, "--json")[1], True)[1]["check"]
    second = json_lines(niosx(ws, "zone", "copy", *args, "--check", check, "--json")[1], True)[1]["run"]
    retire(ws, second, "delete", plan(ws, second, "delete", count=1), "--word", "delete")
    for target in (first, second):
        same(niosx(ws, "zone", "clear", "--run", target)[0], 1, "protected")
    same(sent(ws, "DELETE"), [other], "shared destination")


@test("the plan says what the copy lacks and what still points to the old zone")
def _(ws):
    run = copied(ws, {"dns/record/key": dict(A, type="DNSKEY"),
                      "dns/record/c": dict(A, name_in_zone="shop", type="CNAME", rdata=dict(cname="www.old.example."))})
    out = niosx(ws, "zone", "retire-plan", "--run", run, "--action", "disable", "--json")[1]
    assert "Not in the copy: 1 records, the first is DNSKEY" in out, out
    assert "shop.new.example in the copy still points to www.old.example" in out, out


@test("name servers a person gave the old zone rule out delete")
def _(ws):
    run = copied(ws)
    portal(ws, add={"dns/record/ns": dict(zone=OLD, type="NS", name_in_zone="", source=["STATIC"])})
    plan(ws, run, "delete", "name server")


@test("undo can be repeated after a lost reply, and a demo named retire is in nobody's way")
def _(ws):
    run = copied(ws)
    undo = retire(ws, run, "disable", plan(ws, run), "--word", "disable")
    same(niosx(ws, "zone", "clear", "--run", undo, STUB_PORTAL_FAIL="lost PATCH /api/ddi/v1/" + OLD)[0], 1, "lost")
    niosx(ws, "zone", "clear", "--run", undo)
    same(portal(ws)[OLD]["disabled"], False, "on")
    rc, out = niosx(ws, "demo", "build", "--name", "retire", "--region", "Europe", "--no-prove")
    same(rc, 0, out)
    rc, out = niosx(ws, "zone", "clear", "--run", run)
    same(rc, 0, out)


sys.exit(report())
