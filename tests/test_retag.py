#!/usr/bin/env python3
"""Change one address block tag against the pretend Portal only."""
import json
import sys
from pathlib import Path

from harness import report
from portal_helpers import calls, json_lines, niosx, no_key, portal, record, same, seed, sent, states, test

SPACE = "ipam/ip_space/1"
BLOCK = "ipam/address_block/"
A, B, C = [BLOCK + n for n in "123"]
BASE = ("--space", "Lab", "--tag", "team", "--value", "east")
WHERE = ("--where-tag", "site", "--where-value", "lab")
UNDER = ("--under", "192.0.2.0/24")
ARGS = BASE + WHERE + UNDER
PATCH = " PATCH /api/ddi/v1/" + A


def block(address="192.0.2.0", **tags):
    return dict(space=SPACE, address=address, cidr=26, tags={"site": "lab", **tags})


def setup(ws):
    seed(ws, {SPACE: dict(name="Lab"), A: block(team="west", niosx_change="mine", change_ref="old"),
              B: block("192.0.2.64"), C: block("192.0.2.128", team="east"),
              BLOCK + "4": block("192.0.2.192", site="other"), BLOCK + "5": block("198.51.100.0"),
              BLOCK + "6": dict(block(), space="ipam/ip_space/2"), "ipam/subnet/1": block()})


def call(ws, cmd, *args, ok=True, **env):
    rc, out = niosx(ws, "retag", cmd, *args, "--json", **env)
    no_key(ws, out)
    same(rc == 0, ok, cmd + " success")
    return json_lines(out, ok)


def check(ws):
    return call(ws, "plan", *ARGS)[1]["check"]


def apply(ws, **kwargs):
    return call(ws, "apply", *ARGS, "--check", check(ws), **kwargs)[1]["run"]


@test("only matching blocks, old values saved before PATCH, newest undone first")
def lifecycle(ws):
    setup(ws)
    steps, last = call(ws, "plan", *ARGS, STUB_PAGE_CAP="1")
    same(sent(ws, "PATCH"), [], "preview")
    assert any("west" in s["text"] and "east" in s["text"] for s in steps)
    assert any("192.0.2.128" in s["text"] and s["state"] == "skip" for s in steps)
    live = portal(ws)
    live[A]["tags"]["new"] = "keep"
    portal(ws, add=live)
    run = call(ws, "apply", *ARGS, "--check", last["check"], "--ticket", "T1")[1]["run"]
    history = niosx(ws, "runs", "--json")[1].splitlines()
    same((json.loads(history[0])["run"], json.loads(history[0])["job"]), (run, "retag"), "history")
    same(record(ws)["ticket"], "T1", "ticket saved locally")
    same(states(ws, "retag")[0][0], "built", "status")
    for (oid, body, entry), wanted in zip(portal(ws, "patches"), [A, B]):
        same((oid, entry["id"], entry["old"]), (wanted, wanted, live[wanted]["tags"].get("team")), "saved")
        same(body, dict(tags=dict(live[wanted]["tags"], team="east")), "only one tag changed")
    call(ws, "clear", "--run", run, "--dry-run")
    call(ws, "clear", "--run", run, ok=False, STUB_ACCOUNT="other")
    same(sent(ws, "PATCH"), [A, B], "writes")
    live[B]["tags"]["other"] = "later"
    portal(ws, add={B: dict(live[B], tags=dict(live[B]["tags"], team="east"))})
    call(ws, "clear", "--run", run)
    same(sent(ws, "PATCH"), [A, B, B, A], "reverse order")
    log = [line for line in ws.read(ws.log).splitlines() if line.startswith(("GET ", "PATCH "))]
    for n, line in enumerate(log):
        if line.startswith("PATCH "):
            read = line.replace("PATCH ", "GET ")
            same((log[n - 1], log[n + 1]), (read, read), "read before and after each change")
    same(portal(ws), live, "original tags")
    same(states(ws, "retag"), [], "closed")
    same(sent(ws, "DELETE") + sent(ws, "POST"), [], "no creates or deletes")


@test("clear leaves a later change and a replacement alone")
def later(ws):
    setup(ws)
    run = apply(ws)
    live = portal(ws)
    live[A]["tags"]["team"] = "south"
    live[BLOCK + "7"] = live.pop(B)
    seed(ws, live)
    steps, _ = call(ws, "clear", "--run", run)
    same(sum("left alone" in s["text"].lower() for s in steps), 2, "explained")
    same(portal(ws), live, "later edits")


@test("unbounded, incomplete and protected requests fail before any call")
def guards(ws):
    for args in (BASE, BASE + WHERE[:2] + UNDER, BASE + WHERE[2:], BASE + ("--under", "192.0.2.1/24"),
                 ARGS + ("--tag", "niosx_demo"), ARGS + ("--tag", "change_ref"), ARGS + ("--value", " ")):
        call(ws, "plan", *args, ok=False)
    same(calls(ws), [], "no reads")


@test("ticket required before apply or clear contacts the Portal")
def tickets(ws):
    with open(ws.config, "a") as config:
        config.write("REQUIRE_TICKET=yes\n")
    call(ws, "apply", *ARGS, "--check", "0" * 16, ok=False)
    call(ws, "clear", "--run", "retag-test", ok=False)
    same(calls(ws), [], "no reads")


@test("500 matches allowed, including skips, even in a larger space")
def limit(ws):
    seed(ws, {SPACE: dict(name="Lab"), **{BLOCK + str(i): block("10.%d.%d.0" % divmod(i, 256))
                                        for i in range(500)}})
    portal(ws, add={BLOCK + "500": block(site="other")})
    call(ws, "plan", *BASE, *WHERE)
    call(ws, "plan", *BASE, "--under", "0.0.0.0/0", ok=False)
    portal(ws, add={BLOCK + "500": block(team="east")})
    call(ws, "plan", *BASE, *WHERE, ok=False)


@test("changed target, reused and expired plans fail without writes")
def stale(ws):
    setup(ws)
    token = check(ws)
    portal(ws, add={A: block(team="south")})
    call(ws, "apply", *ARGS, "--check", token, ok=False)
    setup(ws)
    call(ws, "apply", *ARGS, "--check", token, ok=False)
    token = check(ws)
    path = Path(ws.dir, "runs", "plans", token + ".json")
    path.write_text(json.dumps(dict(json.loads(path.read_text()), at=0)))
    call(ws, "apply", *ARGS, "--check", token, ok=False)
    same(sent(ws, "PATCH"), [], "no writes")


@test("a lost reply leaves an undoable record")
def lost(ws):
    setup(ws)
    live = portal(ws)
    run = apply(ws, ok=False, STUB_PORTAL_FAIL="lost" + PATCH)
    same(portal(ws)[A]["tags"]["team"], "east", "landed")
    call(ws, "clear", "--run", run)
    same(portal(ws), live, "restored")


@test("under alone includes the exact network, skips already correct values")
def unchanged(ws):
    setup(ws)
    args = BASE + ("--under", "192.0.2.128/26")
    steps, last = call(ws, "plan", *args)
    assert any("Matching blocks: 1, 0 to change" in step["text"] for step in steps)
    same(call(ws, "apply", *args, "--check", last["check"])[1]["run"], "", "no undo needed")
    same(sent(ws, "PATCH"), [], "no writes")


@test("read back catches a write that did not stick")
def vanish(ws):
    setup(ws)
    apply(ws, ok=False, STUB_PORTAL_FAIL="vanish" + PATCH)
    same(sent(ws, "PATCH"), [A], "stopped")
    same(record(ws)["status"], "partial", "not claimed successful")


@test("clear checks each restore and can resume")
def resume(ws):
    setup(ws)
    live = portal(ws)
    run = apply(ws)
    call(ws, "clear", "--run", run, ok=False, STUB_PORTAL_FAIL="vanish" + PATCH)
    same([item["id"] for item in record(ws)["made"]], [A], "still to undo")
    call(ws, "clear", "--run", run)
    same(portal(ws), live, "restored")


sys.exit(report())
