#!/usr/bin/env python3
"""Move networks and DHCP ranges between servers and pairs, against the pretend Portal only.

The first cases follow the lab runs of the original mover (infoblox-ha-move): pair to server and back, one network
out of several, a cap that never splits a network from its ranges, and a move that stops part way."""
import json
import subprocess
import sys
from pathlib import Path

from harness import report
from portal_helpers import calls, json_lines, niosx, no_key, portal, record, runs, same, seed, sent, states, test

SPACE, OTHER = "ipam/ip_space/1", "ipam/ip_space/2"
OLD, NEW, PAIR, NIOS = "dhcp/host/1", "dhcp/host/2", "dhcp/ha_group/a-1", "dhcp/host/9"
SUB, RNG = "ipam/subnet/", "ipam/range/"
FAIL = " PATCH /api/ddi/v1/"
LANDED = ("--from", "old-server", "--to", "new-server")


def subnet(n, host=OLD, space=SPACE, **more):
    return dict(address="192.0.2.%d" % (n * 32), cidr=27, space=space, dhcp_host=host, name="", **more)


def pool(n, parent, host=OLD, space=SPACE, at=4):
    return dict(start="192.0.2.%d" % (n * 32 + at), end="192.0.2.%d" % (n * 32 + at + 3), space=space, dhcp_host=host,
                parent=SUB + str(parent), name="")


def setup(ws):
    seed(ws, {SPACE: dict(name="Lab"), OTHER: dict(name="Branch"),
              OLD: dict(name="old-server", type="uddi", ip_space=SPACE),
              NEW: dict(name="new-server", type="uddi", ip_space=SPACE),
              NIOS: dict(name="nios-member", type="nios_ddi"),
              "dhcp/host/3": dict(name="member-1", type="uddi", ip_space=SPACE),
              PAIR: dict(name="site-pair", mode="active-active", ip_space=SPACE, hosts=[{"host": "dhcp/host/3"}]),
              SUB + "1": subnet(1), RNG + "1": pool(1, 1), RNG + "2": pool(1, 1, at=12),
              SUB + "2": subnet(2), RNG + "3": pool(2, 2),
              SUB + "3": subnet(3, NEW), RNG + "4": pool(3, 3, NEW),      # already on the target before any move
              SUB + "4": subnet(4, None), RNG + "5": pool(4, 4)})          # a range whose network is served by nothing


def call(ws, cmd, *args, ok=True, **env):
    rc, out = niosx(ws, "move", cmd, *args, "--json", **env)
    no_key(ws, out)
    same(rc == 0, ok, cmd + " success")
    return json_lines(out, ok)


def apply(ws, *args, ok=True, **env):
    args = args or LANDED
    check = call(ws, "plan", *args)[1]["check"]
    steps, last = call(ws, "apply", *args, "--check", check, ok=ok, **env)
    return steps, last["run"]


def on(ws):
    return {i: o["dhcp_host"] for i, o in portal(ws).items() if i.startswith((SUB, RNG))}


def said(steps, *words):
    return [s for s in steps if all(w in s["text"] for w in words)]


@test("plan lists it all, warns about leases, writes nothing. Apply moves it, undo puts back only that")
def lifecycle(ws):
    setup(ws)
    before = portal(ws)
    steps, last = call(ws, "plan", *LANDED, STUB_PAGE_CAP="1")
    same(sent(ws, "PATCH"), [], "a plan writes nothing")
    same([s["id"] for s in steps if s["step"] in ("subnet", "range")],
         [SUB + "1", RNG + "1", RNG + "2", SUB + "2", RNG + "3", RNG + "5"], "each network before its own ranges")
    same(len(said(steps, "Leases do not move")), 1, "leases")
    same(len(said(steps, "2 networks and 4 DHCP ranges")), 1, "count")
    steps, last = call(ws, "apply", *LANDED, "--check", last["check"], "--ticket", "T1")
    after = on(ws)
    same(set(after.values()), {NEW, None}, "all moved")
    run = record(ws)
    same([(p[0], p[1], p[2]["id"]) for p in portal(ws, "patches")],
         [(e["id"], {"dhcp_host": NEW}, e["id"]) for e in run["made"]], "one field, on record before each write")
    same((run["status"], run["ticket"], run["old"], run["new"]), ("built", "T1", OLD, NEW), "record")
    listed = [json.loads(l) for l in niosx(ws, "runs", "--json")[1].splitlines()][0]
    same((listed["job"], listed["run"], listed["made"], listed["what"]), ("move", last["run"], 6, "old-server to new-server"),
         "in runs")
    assert "moved from old-server to new-server" in listed["text"], listed
    same(states(ws, "move"), [("built", "Built, 6 to clear")], "status")
    steps, _ = call(ws, "clear", "--run", last["run"], "--dry-run")
    same((len(said(steps, "Would put")), on(ws)), (6, after), "dry run")
    call(ws, "clear", "--run", last["run"], ok=False, STUB_ACCOUNT="other")
    same(on(ws), after, "another account")
    call(ws, "clear", "--run", last["run"])
    same(portal(ws), before, "undone, and what was on the target before stays there")
    same((states(ws, "move"), sent(ws, "POST"), sent(ws, "DELETE")), ([], [], []), "closed, nothing made or removed")


@test("server to pair and back, and one network out of several")
def pair(ws):
    setup(ws)
    before = on(ws)
    steps, run = apply(ws, "--from", "old-server", "--to", "site-pair", "--subnet", "192.0.2.32/27")
    same({i for i, h in on(ws).items() if h == PAIR}, {SUB + "1", RNG + "1", RNG + "2"}, "the network and all its ranges")
    same(len(said(steps, "3 more on old-server were not part of this move")), 1, "the rest is named")
    apply(ws, "--from", "site-pair", "--to", OLD)
    same(on(ws), before, "back, and an id works as a name")


@test("--max takes whole networks, never a network without its ranges")
def cap(ws):
    setup(ws)
    args = LANDED + ("--max", "2")
    steps, _ = call(ws, "plan", *args)
    same([s["id"] for s in steps if s["step"] in ("subnet", "range")], [SUB + "1", RNG + "1", RNG + "2"], "one unit")
    same(len(said(steps, "3 more stay on old-server because of --max")), 1, "said")
    apply(ws, *args)
    same(on(ws)[SUB + "2"], OLD, "the rest stays")
    call(ws, "plan", *LANDED, "--max", "0", ok=False)


@test("a refused network keeps its ranges, the others move, and undo covers just those")
def partial(ws):
    setup(ws)
    before = on(ws)
    steps, run = apply(ws, ok=False, STUB_PORTAL_FAIL="400" + FAIL + SUB + "1")
    now = on(ws)
    same([now[i] for i in (SUB + "1", RNG + "1", RNG + "2")], [OLD] * 3, "held together")
    same([now[i] for i in (SUB + "2", RNG + "3")], [NEW] * 2, "the other moved")
    same(len([s for s in said(steps, "its network did not move") if s["state"] == "fail"]), 2, "both ranges named")
    same((record(ws)["status"], [e["id"] for e in record(ws)["made"]]), ("partial", [SUB + "2", RNG + "3", RNG + "5"]),
         "only what moved is on record")
    call(ws, "clear", "--run", run)
    same(on(ws), before, "undone")


@test("a refused range says its network did move")
def split(ws):
    setup(ws)
    steps, run = apply(ws, ok=False, STUB_PORTAL_FAIL="400" + FAIL + RNG + "3")
    same(len(said(steps, "192.0.2.68-192.0.2.71", "may hand out no addresses", "Undo this run")), 1, "said")


@test("nothing accepted leaves nothing to undo")
def refused(ws):
    setup(ws)
    apply(ws, ok=False, STUB_PORTAL_FAIL="400" + FAIL + "ipam")
    same((record(ws)["status"], record(ws)["made"], states(ws, "move")), ("cleared", [], []), "no empty run listed")


@test("undo leaves alone what someone else changed, with its ranges, and what is gone")
def later(ws):
    setup(ws)
    _, run = apply(ws)
    live = portal(ws)
    live[SUB + "1"]["dhcp_host"] = PAIR         # its ranges still point where this run put them
    del live[RNG + "3"]
    seed(ws, live)
    dry, _ = call(ws, "clear", "--run", run, "--dry-run")
    steps, _ = call(ws, "clear", "--run", run)
    now = on(ws)
    same([now[i] for i in (SUB + "1", RNG + "1", RNG + "2", SUB + "2", RNG + "5")], [PAIR, NEW, NEW, OLD, OLD], "after")
    for lines in (dry, steps):
        same((len(said(lines, "Left alone", "by someone else since")), len(said(lines, "someone else changed its network")),
              len(said(lines, "is gone"))), (1, 2, 1), "explained")
    same(states(ws, "move"), [], "closed")


@test("undo that is refused or stops can be run again")
def resume(ws):
    setup(ws)
    before = on(ws)
    _, run = apply(ws)
    steps, _ = call(ws, "clear", "--run", run, ok=False, STUB_PORTAL_FAIL="400" + FAIL + SUB + "1")
    same([e["id"] for e in record(ws)["made"]], [SUB + "1", RNG + "1", RNG + "2"], "the network and its ranges are left")
    same([on(ws)[i] for i in (SUB + "1", RNG + "1", SUB + "2")], [NEW, NEW, OLD], "held together")
    call(ws, "clear", "--run", run, ok=False, STUB_PORTAL_FAIL="vanish" + FAIL + SUB + "1")
    call(ws, "clear", "--run", run, STUB_PORTAL_FAIL="lost" + FAIL + RNG + "1")
    same(on(ws), before, "restored, a lost answer included")


@test("a lost answer that landed counts, one that did not land stops the run")
def unclear(ws):
    setup(ws)
    before = on(ws)
    _, run = apply(ws, STUB_PORTAL_FAIL="lost" + FAIL + SUB + "1")
    call(ws, "clear", "--run", run)
    for how in ("vanish", "500"):
        setup(ws)
        steps, run = apply(ws, ok=False, STUB_PORTAL_FAIL=how + FAIL + SUB + "2")
        same(on(ws)[RNG + "5"], OLD, "stopped")
        same(runs(ws)[-1]["status"] if len(runs(ws)) == 1 else
             next(r["status"] for r in runs(ws) if r["run"] == run), "partial", "undoable")
        call(ws, "clear", "--run", run)
        same(on(ws), before, "restored")


@test("wrong targets are refused before any write")
def guards(ws):
    setup(ws)
    for args, words in ((("--from", "old-server", "--to", "old-server"), "the same"),
                        (("--from", "old-server", "--to", "nios-member"), "NIOS"),
                        (("--from", "old-server", "--to", "member-1"), "HA pair site-pair"),
                        (("--from", "old-server", "--to", "nobody"), "./niosx move names"),
                        (LANDED + ("--space", "Nowhere"), "Nowhere"),
                        (LANDED + ("--subnet", "192.0.2.96/27"), "192.0.2.96/27"),
                        (LANDED + ("--subnet", "999.0.0.0/99"), "192.0.2.0/24")):
        steps, last = call(ws, "plan", *args, ok=False)
        assert said(steps, words) and "check" not in last, (args, steps)
    portal(ws, add={SUB + "8": subnet(6, space=OTHER)})
    assert said(call(ws, "plan", *LANDED, ok=False)[0], "different IP space", "192.0.2.192/27"), "space"
    call(ws, "plan", *LANDED, "--space", "Lab")
    portal(ws, add={"dhcp/ha_group/a-2": dict(name="new-server", ip_space=SPACE)})
    assert said(call(ws, "plan", *LANDED, "--space", "Lab", ok=False)[0], "Give its id"), "two with one name"
    call(ws, "plan", "--from", "old-server", "--to", NEW, "--space", "Lab")
    same(sent(ws, "PATCH"), [], "no writes")


@test("a range with no server is named and left, and an empty source is no error")
def dark(ws):
    setup(ws)
    portal(ws, add={RNG + "7": pool(1, 1, None, at=20)})
    steps, run = call(ws, "plan", *LANDED)
    same([s["id"] for s in steps if s["step"] == "unserved"], [RNG + "7"], "named")
    apply(ws)
    same(on(ws)[RNG + "7"], None, "left")
    steps, last = call(ws, "plan", *LANDED)
    assert said(steps, "nothing to move") and "check" not in last, steps


@test("a changed, reused or expired plan and a missing ticket write nothing")
def stale(ws):
    setup(ws)
    token = call(ws, "plan", *LANDED)[1]["check"]
    portal(ws, add={SUB + "7": subnet(6)})
    call(ws, "apply", *LANDED, "--check", token, ok=False)
    setup(ws)
    call(ws, "apply", *LANDED, "--check", token, ok=False)
    token = call(ws, "plan", *LANDED)[1]["check"]
    path = Path(ws.dir, "runs", "plans", token + ".json")
    path.write_text(json.dumps(dict(json.loads(path.read_text()), at=0)))
    call(ws, "apply", *LANDED, "--check", token, ok=False)
    with open(ws.config, "a") as config:
        config.write("REQUIRE_TICKET=yes\n")
    before = calls(ws)
    call(ws, "apply", *LANDED, "--check", token, ok=False)
    call(ws, "clear", "--run", "move-test", ok=False)
    same((calls(ws), sent(ws, "PATCH")), (before, []), "no writes")


@test("names lists what can be moved to")
def names(ws):
    setup(ws)
    *found, last = [json.loads(l) for l in niosx(ws, "move", "names", "--json")[1].splitlines()]
    same(last, {"done": True, "ok": True, "run": ""}, "final line")
    same([(f["name"], f["kind"], f["pair"], f["space"], f["target"]) for f in found],
         [("site-pair", "pair", "", "Lab", True), ("member-1", "server", "site-pair", "Lab", False),
          ("new-server", "server", "", "Lab", True), ("nios-member", "server", "", "", False),
          ("old-server", "server", "", "Lab", True)], "names")
    assert "in pair site-pair" in niosx(ws, "move", "names")[1], "text"


@test("the original command still works: dry run, move, set ranges that serve nothing")
def original(ws):
    setup(ws)
    portal(ws, add={RNG + "7": pool(1, 1, None, at=20)})
    script = str(Path(__file__).resolve().parent.parent / "scripts" / "move_ha_group.py")

    def go(*args):
        done = subprocess.run([sys.executable, script, *args], capture_output=True, text=True,
                              env=ws.env(dict(STUB_PORTAL="1")))
        no_key(ws, done.stdout + done.stderr)
        same(done.returncode, 0, "exit, " + done.stdout + done.stderr)
        return done.stdout
    assert "DRY RUN complete" in go("--old", "old-server", "--new", "new-server"), "dry run"
    same(sent(ws, "PATCH"), [], "no writes")
    go("--fix-ranges", "--old", "old-server", "--apply", "--verify")
    assert "Clean: nothing" in go("--old", "old-server", "--new", "new-server", "--apply", "--verify"), "verify"
    same(set(on(ws).values()), {NEW, None}, "moved")
    assert Path(ws.dir, "runs", "move-report.csv").exists(), "the report is in the state folder"


sys.exit(report())
