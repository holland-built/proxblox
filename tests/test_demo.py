#!/usr/bin/env python3
"""./niosx demo against a pretend Portal. Run: python3 tests/test_demo.py

tests/fake_portal.py stands in for the Portal and remembers what was made, so
each case can compare three things: the run record, what the Portal holds, and
the calls that were sent.
"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import RESULTS, Workspace, report, run

ARGS = ("--name", "acme-bank", "--region", "Americas")
SITE = ["ipam/ip_space/1", "ipam/address_block/2", "dns/auth_zone/3"]
ALL = SITE + ["dns/record/%d" % n for n in range(4, 9)]
VM = "name: tester-214\nnet0: virtio=aa:bb:cc:dd:ee:ff,bridge=vmbr0\n"
LAST = [""]


def demo(ws, *args, **env):
    rc, out = run("../niosx", ("demo",) + args, ws=ws,
                  env_extra=dict(STUB_PORTAL="1", NIOSX_DEMO_WAIT="0", **env))
    LAST[0] = out
    return rc, out


def test(title):
    def go(fn):
        ws = Workspace()
        try:
            fn(ws)
            RESULTS["passed"] += 1
            print("ok    " + title)
        except AssertionError as e:
            RESULTS["failed"].append((title, [str(e)], LAST[0]))
            print("FAIL  %s\n        %s" % (title, e))
        finally:
            ws.cleanup()
    return go


def same(got, want, what):
    assert got == want, "%s: got %r, wanted %r" % (what, got, want)


def record(ws, write=None):
    """The one run record. Pass a list of made objects to write one by hand."""
    folder = os.path.join(ws.dir, "runs")
    if write is not None:
        os.makedirs(folder)
        json.dump({"run": "acme-bank-1", "name": "acme-bank", "region": "Americas", "account": "acct-1",
                   "status": "ready", "made": write}, open(os.path.join(folder, "acme-bank-1.json"), "w"))
    files = os.listdir(folder) if os.path.isdir(folder) else []
    same(len(files), 1, "run records")
    return json.load(open(os.path.join(folder, files[0])))


def made(ws):
    return [o["id"] for o in record(ws)["made"]]


def portal(ws, part="live"):
    """What the pretend Portal holds now: id -> the body it was made with."""
    return json.load(open(os.path.join(ws.dir, "portal.json")))[part]


def sent(ws, verb):
    return [l.split("/api/ddi/v1/")[1] for l in ws.read(ws.log).splitlines() if l.startswith(verb + " /api/ddi")]


def json_lines(out, ok):
    """Every line is the contract's step shape, then one final done line."""
    text = [l for l in out.splitlines() if l.strip()]
    assert all(l.startswith("{") for l in text), "a line that is not JSON"
    *steps, last = [json.loads(l) for l in text]
    for s in steps:
        same(sorted(s), ["id", "state", "step", "text"], "step line keys")
        assert s["state"] in ("start", "ok", "fail", "skip") and s["step"] and s["text"], s
    same(sorted(last), ["done", "ok", "run"], "final line keys")
    same((last["done"], last["ok"]), (True, ok), "final line")
    return steps, last["run"]


def saved_server(ws):
    json.dump({"tester-250": {"pool_id": "infra/pool/p1", "services": ["dns"]}}, open(ws.hosts_json, "w"))


@test("plan lists every step and writes nothing")
def _(ws):
    rc, out = demo(ws, "plan", *ARGS, "--vmid", "214")
    same(rc, 0, "exit")
    for want in ("NIOS-X server tester-214", "IP space tester-acme-bank", "Address block 10.0.0.0/16",
                 "www, mail, app, vpn, files in acme-bank.lab.example.com", "DNS query"):
        assert want in out, "missing from the plan: " + want
    same(ws.read(ws.log), "", "calls made by plan")
    assert not os.path.exists(os.path.join(ws.dir, "runs")), "plan wrote a run record"
    steps, run_id = json_lines(demo(ws, "plan", *ARGS, "--json")[1], True)
    same(([s["step"] for s in steps], run_id), (["vm", "site", "block", "dns", "prove"], ""), "plan steps")
    same([s["state"] for s in steps], ["skip", "ok", "ok", "ok", "skip"], "plan states")


@test("build records every id it made, in order, with the account")
def _(ws):
    rc, out = demo(ws, "build", *ARGS, "--json")
    same(rc, 0, "exit")
    steps, run_id = json_lines(out, True)
    rec = record(ws)
    same((rec["run"], rec["account"], rec["status"]), (run_id, "acct-1", "ready"), "record")
    same(made(ws), ALL, "recorded ids")
    same(sorted(portal(ws)), sorted(ALL), "what the Portal holds")
    same(portal(ws, "on_record"), list(range(8)), "ids already on disk at each create")
    same([(s["step"], s["id"]) for s in steps if s["state"] == "ok"],
         [("site", SITE[0]), ("block", SITE[1]), ("dns", SITE[2])], "ok lines")
    same(portal(ws)["ipam/address_block/2"]["space"], SITE[0], "the block's IP space")
    same(portal(ws)["dns/record/4"]["rdata"], {"address": "10.0.0.10"}, "first name's address")
    assert "KEY-IN-ARGS" not in ws.read(ws.log) and "FAKE-API-KEY" not in out, "the key leaked"
    assert run_id in demo(ws, "status")[1], "status does not list the run"


@test("a saved server serves the names and answers the query")
def _(ws):
    saved_server(ws)
    rc, out = demo(ws, "build", *ARGS, "--vmid", "250", STUB_HOST_REGISTERED="1")
    same(rc, 0, "exit")
    assert "tester-250 is already built" in out and "OK    DNS query" in out, "wrong steps"
    same(portal(ws)["dns/auth_zone/3"]["internal_secondaries"], [{"host": "dns/host/1"}], "zone's server")
    log = ws.read(ws.log)
    assert "DIG +short +time=3 +tries=1 @10.0.0.9 www.acme-bank.lab.example.com A" in log, "no DNS query"
    assert "RSYNC" not in log and "vm" not in [o["step"] for o in record(ws)["made"]], "built a server"


@test("a query with no answer fails the build and keeps the record")
def _(ws):
    saved_server(ws)
    rc, out = demo(ws, "build", *ARGS, "--vmid", "250", STUB_HOST_REGISTERED="1", STUB_DIG="")
    same((rc, record(ws)["status"], made(ws)), (1, "failed", ALL), "after a failed query")
    assert "10.0.0.9 did not answer" in out and "demo clear --run" in out, "no plain reason"


@test("a server without DNS stops before the zone")
def _(ws):
    saved_server(ws)
    rc, out = demo(ws, "build", *ARGS, "--vmid", "250", STUB_HOST_REGISTERED="1", STUB_NO_DNS="1")
    same((rc, made(ws)), (1, SITE[:2]), "after no DNS")
    assert "tester-250 is not running DNS" in out, "no plain reason"


@test("a new server is built by deploy, recorded first, and cleared last")
def _(ws):
    rc, out = demo(ws, "build", *ARGS, "--vmid", "214", STUB_QM_CONFIG_AFTER_CREATE=VM)
    same(rc, 0, "exit")
    log = ws.read(ws.log)
    for want in ("RSYNC", "REMOTE-SCRIPT", "QM-START", "TOFU: apply", "DIG "):
        assert want in log, "deploy never ran: " + want
    same(record(ws)["made"][0], {"step": "vm", "id": "214", "name": "tester-214",
                                 "text": "NIOS-X server tester-214"}, "first thing recorded")
    run_id = record(ws)["run"]
    assert "NIOS-X server tester-214" in demo(ws, "clear", "--run", run_id, "--dry-run")[1], "dry run hides the VM"
    rc, out = demo(ws, "clear", "--run", run_id, STUB_SSH_FAIL="1")
    same((rc, made(ws), record(ws)["status"]), (1, ["214"], "clear-failed"), "after teardown failed")
    same(len(sent(ws, "DELETE")), 8, "Portal objects removed before the VM")
    assert "NIOS-X server tester-214 was not removed" in out, "no plain reason"


@test("a VM number that is taken is never recorded as this run's")
def _(ws):
    rc, out = demo(ws, "build", *ARGS, "--vmid", "214", STUB_QM_CONFIG="name: someone-elses-vm\n")
    same((rc, made(ws), sent(ws, "POST")), (1, [], []), "after deploy refused")
    assert "VMID 214 is already in use" in out, "deploy's reason is not shown"


@test("clear hands a recorded VM to teardown by its exact name")
def _(ws):
    record(ws, [{"step": "vm", "id": "300", "name": "tester-300", "text": "NIOS-X server tester-300"}])
    rc, out = demo(ws, "clear", "--run", "acme-bank-1")
    same((rc, made(ws), record(ws)["status"]), (0, [], "cleared"), "after clear")
    assert "Nothing to tear down for VMID 300 / 'tester-300'" in out, "teardown did not run"


@test("a failed step stops, and clear undoes what the record holds")
def _(ws):
    rc, out = demo(ws, "build", *ARGS, "--json", STUB_PORTAL_FAIL="POST /api/ddi/v1/dns/record")
    steps, run_id = json_lines(out, False)
    same((rc, steps[-1]["step"], steps[-1]["state"]), (1, "dns", "fail"), "the failed step")
    same((record(ws)["status"], made(ws), sorted(portal(ws))), ("failed", SITE, sorted(SITE)), "what was left")
    same(len(sent(ws, "POST")), 4, "calls after the failure")
    rc, out = demo(ws, "clear", "--run", run_id, "--json")
    json_lines(out, True)
    same((rc, sent(ws, "DELETE"), portal(ws), record(ws)["status"]), (0, SITE[::-1], {}, "cleared"), "after clear")


@test("clear removes only recorded ids, newest first, after a dry run that removes nothing")
def _(ws):
    demo(ws, "build", *ARGS)
    run_id = record(ws)["run"]
    path = os.path.join(ws.dir, "portal.json")
    state = json.load(open(path))
    state["live"].update({"ipam/ip_space/99": {}, "dns/record/98": {}})     # someone else's
    json.dump(state, open(path, "w"))
    rc, out = demo(ws, "clear", "--run", run_id, "--dry-run")
    same((rc, out.count("Would remove"), sent(ws, "DELETE"), made(ws)), (0, 8, [], ALL), "dry run")
    rc, out = demo(ws, "clear", "--run", run_id)
    same((rc, sent(ws, "DELETE")), (0, ALL[::-1]), "delete order")
    same((sorted(portal(ws)), made(ws), record(ws)["status"]),
         (["dns/record/98", "ipam/ip_space/99"], [], "cleared"), "what is left")
    assert "No demos to clear" in demo(ws, "status")[1], "status still lists it"
    assert "Nothing left to remove" in demo(ws, "clear", "--run", run_id)[1], "a second clear is not quiet"


@test("clear refuses on a different account")
def _(ws):
    demo(ws, "build", *ARGS)
    for extra in ((), ("--dry-run",)):
        rc, out = demo(ws, "clear", "--run", record(ws)["run"], *extra, STUB_ACCOUNT="acct-2")
        same((rc, sent(ws, "DELETE"), made(ws), sorted(portal(ws))), (1, [], ALL, sorted(ALL)), "after refusal")
        assert "different account" in out, "no plain reason"


@test("a failed delete stops and keeps the rest for the next clear")
def _(ws):
    demo(ws, "build", *ARGS)
    rc, out = demo(ws, "clear", "--run", record(ws)["run"], STUB_PORTAL_FAIL="DELETE /api/ddi/v1/dns/auth_zone")
    same((rc, made(ws), record(ws)["status"]), (1, SITE, "clear-failed"), "after a failed delete")
    assert "DNS zone acme-bank.lab.example.com was not removed" in out, "no plain reason"


@test("a rejected key builds nothing")
def _(ws):
    rc, out = demo(ws, "build", *ARGS, "--json", STUB_HTTP="401")
    json_lines(out, False)
    same((rc, sent(ws, "POST"), os.path.exists(os.path.join(ws.dir, "runs"))), (1, [], False), "after 401")
    assert "rejected the API key" in out, "no plain reason"


@test("bad arguments are refused before anything runs")
def _(ws):
    for args in (("build", "--name", "Acme Bank", "--region", "Americas"), ("build", "--name", "acme", "--region", "Mars"),
                 ("plan", *ARGS, "--vmid", "7"), ("clear", "--run", "../x"), ("clear",)):
        same(demo(ws, *args)[0], 2, "exit for %s" % (args,))
    same(ws.read(ws.log), "", "calls made")


sys.exit(report())
