#!/usr/bin/env python3
"""./niosx end: undo a demo and every job that belongs to it. Pretend Portal only. Run: python3 tests/test_end.py"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import report
from portal_helpers import json_lines, niosx, portal, runs, same, seed, sent, test

OTHER = {"dns/auth_zone/900": {"fqdn": "example.org", "view": "dns/view/1", "primary_type": "cloud", "version": 1},
         "dns/record/901": {"zone": "dns/auth_zone/900", "name_in_zone": "www", "type": "A",
                            "rdata": {"address": "192.0.2.10"}}}


def go(ws, *args, ok=True, **env):
    rc, out = niosx(ws, *args, "--json", NIOSX_CHANGES_DIR=os.path.join(ws.dir, "changes"), **env)
    assert (rc == 0) == ok, "%s: %s" % (args[:2], out[-400:])
    return json_lines(out, ok)


def build(ws):
    seed(ws, dict(OTHER))
    run = go(ws, "demo", "build", "--name", "acme", "--region", "Americas", "--no-prove")[1]["run"]
    demo = next(r for r in runs(ws) if r["run"] == run)
    return run, demo


def do(ws, job, *args, verb="apply", call=None):
    check = go(ws, job, "plan", *args)[1]["check"]
    return go(ws, job, verb, *args, "--check", check, *(["--demo", call] if call else []))[1]["run"]


def name(demo, host="loans"):
    return ("--kind", "record", "--where", demo["zone"], "--name", host, "--type", "A", "--value", "192.0.2.77")


def net(demo):
    return ("--space", demo["space"], "--address", "10.9.0.0/24", "--name", "office", "--range", "10.9.0.10-10.9.0.40")


def left(ws):
    return sorted(set(portal(ws)) - set(OTHER))


@test("ending a call undoes linked jobs newest first, then the demo, and leaves everything else")
def _(ws):
    run, demo = build(ws)
    jobs = [do(ws, "network", *net(demo), call=run), do(ws, "one", *name(demo), call=run),
            do(ws, "zone", "--zone", "example.org", "--to-zone", "copy.example.net", verb="copy", call=run)]
    before = left(ws)
    steps, _ = go(ws, "end", "--run", run, "--dry-run")
    same((left(ws), sent(ws, "DELETE")), (before, []), "a preview removes nothing")
    assert any("copy.example.net" in s["text"] for s in steps) and any("loans" in s["text"] for s in steps), steps
    steps, _ = go(ws, "end", "--run", run)
    same(left(ws), [], "nothing left")
    same({r["status"] for r in runs(ws)}, {"cleared"}, "records")
    same(set(portal(ws)), set(OTHER), "the original zone is untouched")
    assert "Undid" in steps[-1]["text"] and len(jobs) == 3, steps[-1]


@test("a job made inside the demo is found without the link, also a network with an address in it")
def _(ws):
    run, demo = build(ws)
    do(ws, "network", *net(demo))
    do(ws, "one", "--kind", "reserve", "--where", demo["space"], "--name", "printer", "--value", "10.9.0.200")
    do(ws, "one", *name(demo))
    subnet = next(i for i in left(ws) if i.startswith("ipam/subnet"))      # the real Portal fills in the parent
    portal(ws, add={i: dict(portal(ws)[i], parent=subnet) for i in left(ws) if i.startswith(("ipam/address/", "ipam/range/"))})
    go(ws, "end", "--run", run)
    same(left(ws), [], "nothing left")


@test("something nobody here made stops it before anything is removed, by name")
def _(ws):
    run, demo = build(ws)
    zone = next(o["id"] for o in demo["made"] if o["kind"] == "dns/auth_zone")
    portal(ws, add={"dns/record/999": {"zone": zone, "name_in_zone": "theirs", "type": "A"}})
    before = left(ws)
    steps, _ = go(ws, "end", "--run", run, "--dry-run", ok=False)
    text = " ".join(s["text"] for s in steps)
    assert "theirs." + demo["zone"] in text and "None" not in text, text
    same(left(ws), before, "nothing removed")


@test("another demo and its jobs stay")
def _(ws):
    run, demo = build(ws)
    other = go(ws, "demo", "build", "--name", "other", "--region", "Europe", "--no-prove")[1]["run"]
    zone = next(r["zone"] for r in runs(ws) if r["run"] == other)
    do(ws, "one", *name({"zone": zone}), call=other)
    go(ws, "end", "--run", run)
    same(sorted(r["name"] for r in runs(ws) if r["status"] != "cleared"), ["A record loans." + zone, "other"], "still there")


def retire(ws, copy, action, call=None):
    args = ("--run", copy, "--action", action)
    check = go(ws, "zone", "retire-plan", *args)[1]["check"]
    go(ws, "zone", "retire", *args, "--check", check, "--word", action, *(["--demo", call] if call else []))


def kept_copy(action, why):
    @test("a copy whose old zone was %sd stays, and it says so" % action)
    def _(ws):
        run, demo = build(ws)
        copy = do(ws, "zone", "--zone", "example.org", "--to-zone", "copy.example.net", verb="copy", call=run)
        retire(ws, copy, action)
        steps, _ = go(ws, "end", "--run", run)
        assert why in " ".join(s["text"] for s in steps if s["step"] == "left"), steps
        same([v["fqdn"] for k, v in portal(ws).items() if k.startswith("dns/auth_zone") and k not in OTHER],
             ["copy.example.net"], "the copy is kept")


kept_copy("disable", "still off")
kept_copy("delete", "its copy is kept")


@test("a copy of the demo's own zone goes with it, even when that zone was turned off")
def _(ws):
    run, demo = build(ws)
    copy = do(ws, "zone", "--zone", demo["zone"], "--to-zone", "copy.example.net", verb="copy", call=run)
    retire(ws, copy, "disable", call=run)
    go(ws, "end", "--run", run, "--dry-run")
    go(ws, "end", "--run", run)
    same(left(ws), [], "nothing left")
    same({r["status"] for r in runs(ws)}, {"cleared"}, "records")


@test("a tag changed for a demo gets its old value back")
def _(ws):
    run, demo = build(ws)
    block = {"space": "ipam/ip_space/900", "address": "192.0.2.0", "cidr": 24, "name": "other", "tags": {"Site": "Boston"}}
    portal(ws, add={"ipam/ip_space/900": {"name": "practice"}, "ipam/address_block/900": block})
    do(ws, "retag", "--space", "practice", "--tag", "Site", "--value", "Austin", "--under", "192.0.2.0/24", call=run)
    same(portal(ws)["ipam/address_block/900"]["tags"]["Site"], "Austin", "changed")
    go(ws, "end", "--run", run)
    same(portal(ws)["ipam/address_block/900"]["tags"]["Site"], "Boston", "put back")


@test("nothing is undone when a job was added after the preview")
def _(ws):
    run, demo = build(ws)
    look = go(ws, "end", "--run", run, "--dry-run")[1]["check"]
    do(ws, "one", *name(demo), call=run)
    before = left(ws)
    steps, _ = go(ws, "end", "--run", run, "--check", look, ok=False)
    assert "Something changed" in steps[0]["text"], steps
    same(left(ws), before, "nothing removed")
    go(ws, "end", "--run", run, "--check", go(ws, "end", "--run", run, "--dry-run")[1]["check"])
    same(left(ws), [], "nothing left")


@test("a job with a row elsewhere, or for another demo, is not taken along: it stops the clean-up by name")
def _(ws):
    run, demo = build(ws)
    os.makedirs(os.path.join(ws.dir, "changes"))
    open(os.path.join(ws.dir, "changes", "mix.csv"), "w").write("kind,where,name,type,value\nrecord,%s,desk,A,192.0.2.7\n"
             "record,example.org,desk,A,192.0.2.7\n" % demo["zone"])
    do(ws, "bulk", "--file", "mix.csv")
    before = left(ws)
    steps, _ = go(ws, "end", "--run", run, "--dry-run", ok=False)
    assert "desk." + demo["zone"] in steps[-1]["text"], steps
    same(left(ws), before, "nothing removed")
    go(ws, "bulk", "clear", "--run", next(r["run"] for r in runs(ws) if r.get("job") == "bulk"))
    other = go(ws, "demo", "build", "--name", "other", "--region", "Europe", "--no-prove")[1]["run"]
    do(ws, "one", *name(demo), call=other)
    go(ws, "end", "--run", run, "--dry-run", ok=False)


@test("one file with rows in the demo's zone and its addresses is found without the link")
def _(ws):
    run, demo = build(ws)
    os.makedirs(os.path.join(ws.dir, "changes"))
    open(os.path.join(ws.dir, "changes", "in.csv"), "w").write(
        "kind,where,name,type,value\nrecord,%s,desk,A,192.0.2.7\nblock,%s,west,,198.51.100.0/24\n" % (demo["zone"], demo["space"]))
    do(ws, "bulk", "--file", "in.csv")
    go(ws, "end", "--run", run)
    same(left(ws), [], "nothing left")


@test("a copy of this demo's zone made for another demo stays with that one")
def _(ws):
    run, demo = build(ws)
    other = go(ws, "demo", "build", "--name", "other", "--region", "Europe", "--no-prove")[1]["run"]
    do(ws, "zone", "--zone", demo["zone"], "--to-zone", "copy.example.net", verb="copy", call=other)
    go(ws, "end", "--run", run)
    assert any(v.get("fqdn") == "copy.example.net" for v in portal(ws).values()), "the other demo's copy is gone"
    go(ws, "end", "--run", other)
    same(left(ws), [], "nothing left")


@test("a block list whose create got no reply does not break the clean-up")
def _(ws):
    run, demo = build(ws)
    args = ("--name", "web", "--action", "block", "--domains", "www.example.com")
    check = go(ws, "lists", "plan", *args)[1]["check"]
    go(ws, "lists", "apply", *args, "--check", check, "--demo", run, ok=False, STUB_PORTAL_FAIL="lost POST /api/atcfw/v1/named_lists")
    assert "KeyError" not in json.dumps(go(ws, "end", "--run", run)[0])
    same(left(ws), [], "nothing left")


@test("changing the tag of someone else's block does not make it ours to remove")
def _(ws):
    run, demo = build(ws)
    space = next(i for i in left(ws) if i.startswith("ipam/ip_space"))
    theirs = {"space": space, "address": "198.51.100.0", "cidr": 24, "name": "theirs", "tags": {}}
    portal(ws, add={"ipam/address_block/77": theirs})
    do(ws, "retag", "--space", demo["space"], "--tag", "Site", "--value", "Austin", "--under", "198.51.100.0/24", call=run)
    steps, _ = go(ws, "end", "--run", run, ok=False)
    assert "198.51.100.0/24" in steps[-1]["text"], steps
    assert "ipam/address_block/77" in portal(ws), "their block is gone"


@test("a copy stays when another zone was copied there too and then deleted")
def _(ws):
    run, demo = build(ws)
    do(ws, "zone", "--zone", demo["zone"], "--to-zone", "copy.example.net", verb="copy", call=run)
    portal(ws, add={"dns/record/901": dict(OTHER["dns/record/901"], name_in_zone="intranet")})
    second = do(ws, "zone", "--zone", "example.org", "--to-zone", "copy.example.net", verb="copy")
    retire(ws, second, "delete")
    steps, _ = go(ws, "end", "--run", run)
    assert "its copy is kept" in " ".join(s["text"] for s in steps if s["step"] == "left"), steps
    assert any(v.get("name_in_zone") == "intranet" for v in portal(ws).values()), "the only copy is gone"


@test("a stop part way can be finished by running it again")
def _(ws):
    run, demo = build(ws)
    do(ws, "one", *name(demo), call=run)
    go(ws, "end", "--run", run, ok=False, STUB_PORTAL_FAIL="500 DELETE /api/ddi/v1/ipam/address_block")
    go(ws, "end", "--run", run)
    same(left(ws), [], "nothing left")


@test("a second address for a name is planned with a warning")
def _(ws):
    seed(ws, dict(OTHER))
    steps, _ = go(ws, "one", "plan", *name({"zone": "example.org"}, "www"))
    assert any("already points to 192.0.2.10" in s["text"] for s in steps if s["state"] == "skip"), steps


sys.exit(report())
