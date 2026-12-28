#!/usr/bin/env python3
"""./niosx demo against a pretend Portal. Run: python3 tests/test_demo.py

tests/fake_portal.py stands in for the Portal and remembers what was made, so
each case can compare three things: the run record, what the Portal holds, and
the calls that were sent. The name server is a local UDP socket.
"""
import fcntl, json, os, re, socket, sys, threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import RESULTS, Workspace, report, run

ARGS = ("--name", "acme-bank", "--region", "Americas")
SITE = ["ipam/ip_space/1", "ipam/address_block/2", "dns/auth_zone/3"]
ALL = SITE + ["dns/record/%d" % n for n in range(4, 9)]
ZONE = "POST /api/ddi/v1/dns/auth_zone"
LAST = [""]


def demo(ws, *args, **env):
    rc, out = run("../niosx", ("demo",) + args, ws=ws,
                  env_extra=dict(dict(STUB_PORTAL="1", NIOSX_DEMO_WAIT="0"), **env))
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


def record(ws, write=None, status="built"):
    """The one run record. Pass a list of made objects to write one by hand."""
    folder = os.path.join(ws.dir, "runs")
    if write is not None:
        os.makedirs(folder)
        json.dump({"run": "acme-bank-1", "name": "acme-bank", "region": "Americas", "account": "acct-1",
                   "status": status, "made": write}, open(os.path.join(folder, "acme-bank-1.json"), "w"))
    files = [f for f in os.listdir(folder) if f.endswith(".json")] if os.path.isdir(folder) else []
    same(len(files), 1, "run records")
    return json.load(open(os.path.join(folder, files[0])))


def made(ws):
    return [o["id"] for o in record(ws)["made"]]


def portal(ws, part="live", add=None):
    """What the pretend Portal holds: id -> the body it was made with. add puts in someone else's."""
    path = os.path.join(ws.dir, "portal.json")
    state = json.load(open(path))
    if add:
        state["live"].update(add)
        json.dump(state, open(path, "w"))
    return state[part]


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
    same(sorted(k for k in last if k != "unconfirmed" or last["ok"]), ["done", "ok", "run"], "final line keys")
    same((last["done"], last["ok"]), (True, ok), "final line")
    return steps, last["run"]


def states(ws, **env):
    """status --json: one line per run in the Hub's shape, then the final line."""
    *runs, last = [json.loads(l) for l in demo(ws, "status", "--json", **env)[1].splitlines() if l.strip()]
    same(last, {"done": True, "ok": True, "run": ""}, "status final line")
    for r in runs:
        same(sorted(r), ["name", "region", "run", "state", "text"], "status line keys")
    return [(r["state"], r["text"]) for r in runs]


def saved(ws, *names):
    json.dump({n: {"pool_id": "infra/pool/p1", "services": ["dns"]} for n in names}, open(ws.hosts_json, "w"))


def name_server(answer, flags=b"\x84\0"):
    """A local UDP name server, authoritative unless told otherwise. Silent when asked for recursion."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    asked = []

    def serve():
        while True:
            q, who = sock.recvfrom(512)
            asked.append(q)
            if not q[2] & 1:
                sock.sendto(q[:2] + flags + b"\0\1\0\1\0\0\0\0" + q[12:] + b"\xc0\x0c\0\1\0\1\0\0\0\x3c\0\4"
                            + socket.inet_aton(answer), who)
    threading.Thread(target=serve, daemon=True).start()
    return dict(STUB_HOST_REGISTERED="1", STUB_HOST_IP="127.0.0.1", NIOSX_DNS_PORT=str(sock.getsockname()[1])), asked


@test("one host job cannot build two demos, even with another name")
def once(ws):
    job = dict(NIOSX_DEMO_JOB="abc123")
    same(demo(ws, "build", *ARGS, **job)[0], 0, "first build")
    same(record(ws).get("demo_job"), "abc123", "job")
    before = sent(ws, "POST")
    rc, out = demo(ws, "build", "--name", "second", "--region", "Europe", **job)
    assert rc and "already on record" in out, out
    same(sent(ws, "POST"), before, "no second write")
    same(record(ws)["status"], "built", "original record")


@test("plan lists every object with its address, writes nothing, and starts with the first step")
def _(ws):
    for region, net in (("Americas", "10.0"), ("Europe", "10.16"), ("Asia Pacific", "10.32")):
        rc, out = demo(ws, "plan", "--name", "acme-bank", "--region", region)
        same((rc, out.lstrip()[:11]), (0, "1. IP space"), "exit and first line")
        for want in ("IP space tester-acme-bank, the %s site" % region, "Address block %s.0.0/16" % net,
                     "DNS zone acme-bank.lab.example.com", "www.acme-bank.lab.example.com -> %s.0.10" % net,
                     "files.acme-bank.lab.example.com -> %s.0.14" % net, "Not proved: no server named"):
            assert want in out, "missing from the %s plan: %s" % (region, want)
    same(ws.read(ws.log), "", "calls made by plan")
    assert not os.path.exists(os.path.join(ws.dir, "runs")), "plan wrote a run record"
    saved(ws, "tester-250")
    steps, run_id = json_lines(demo(ws, "plan", *ARGS, "--vmid", "250", "--json")[1], True)
    same(([s["step"] for s in steps], run_id), (["site", "block"] + ["dns"] * 6 + ["prove"], ""), "plan steps")
    assert steps[-1]["state"] == "ok" and "tester-250 answers www." in steps[-1]["text"], "no DNS query in the plan"


@test("build puts each object on record before it is made, then its id")
def _(ws):
    rc, out = demo(ws, "build", *ARGS, "--json")
    same(rc, 0, "exit")
    steps, run_id = json_lines(out, True)
    rec = record(ws)
    assert re.fullmatch(r"acme-bank-\d{8}-\d{6}-[0-9a-f]{4}", run_id), "run id: " + run_id
    same((rec["run"], rec["account"], rec["status"]), (run_id, "acct-1", "built"), "record")
    same(made(ws), ALL, "recorded ids")
    same(sorted(portal(ws)), sorted(ALL), "what the Portal holds")
    same(portal(ws, "on_record"), [True] * 8, "on record before each create")
    same([s["id"] for s in steps if s["state"] == "ok"], ALL, "ok lines")
    same((steps[-1]["step"], steps[-1]["state"]), ("prove", "skip"), "no server named")
    assert "Not proved: no server named" in steps[-1]["text"], "not said plainly"
    same(portal(ws)["ipam/address_block/2"]["space"], SITE[0], "the block's IP space")
    same(portal(ws)["dns/record/4"]["rdata"], {"address": "10.0.0.10"}, "first name's address")
    log = ws.read(ws.log)
    assert "KEY-IN-ARGS" not in log and "FAKE-API-KEY" not in out, "the key leaked"
    assert "SSH" not in log and "TOFU" not in log and "RSYNC" not in log, "used more than curl"
    same(states(ws), [("built", "Built, 8 to clear")], "status")
    assert run_id + "  acme-bank, Americas: Built, 8 to clear" in demo(ws, "status")[1], "status text"


@test("a named server serves the names and answers with recursion off")
def _(ws):
    saved(ws, "tester-250")
    env, asked = name_server("10.0.0.10")
    rc, out = demo(ws, "build", *ARGS, "--vmid", "250", **env)
    same(rc, 0, "exit")
    assert "OK    DNS query: tester-250 answers www.acme-bank.lab.example.com with 10.0.0.10" in out, "not proved"
    same(portal(ws)["dns/auth_zone/3"]["internal_secondaries"], [{"host": "dns/host/1"}], "zone's server")
    assert asked and not asked[0][2] & 1 and b"\3www\x09acme-bank\3lab\7example\3com\0" in asked[0], "wrong query"
    same(([o["step"] for o in record(ws)["made"]], sent(ws, "POST")[:1]), (["site", "block"] + ["dns"] * 6,
         ["ipam/ip_space"]), "the server is never recorded")
    same((demo(ws, "clear", "--run", record(ws)["run"])[0], portal(ws)), (0, {}), "its own NS does not stop clear")


@test("a wrong answer, a cached answer, or no answer fails the build and keeps the record")
def _(ws):
    saved(ws, "tester-250")
    env = name_server("10.9.9.9")[0]
    for n, env in enumerate((env, name_server("10.0.0.10", flags=b"\x80\x80")[0], dict(env, NIOSX_DNS_PORT="1"))):
        rc, out = demo(ws, "build", "--name", "acme-%d" % n, "--region", "Americas", "--vmid", "250", "--json", **env)
        steps, _ = json_lines(out, False)
        same((rc, steps[-1]["step"], steps[-1]["state"]), (1, "prove", "fail"), "after a failed query")
        assert "tester-250 at 127.0.0.1 did not answer for www.acme-%d.lab.example.com" % n in out, "no plain reason"
        assert "./niosx ready 250" in out, "does not point at the server that failed"
    same(states(ws), [("partial", "Stopped part way, 8 left to clear")] * 3, "status")


@test("a server that is unknown, ambiguous or without DNS stops before the zone")
def _(ws):
    for names in ((), ("tester-250", "old-250")):
        saved(ws, *names)
        rc, out = demo(ws, "build", *ARGS, "--vmid", "250")
        same((rc, ws.read(ws.log)), (1, ""), "with %d saved servers" % len(names))
        assert "%d saved servers match VM 250" % len(names) in out, "no plain reason"
    saved(ws, "tester-250")
    rc, out = demo(ws, "build", *ARGS, "--vmid", "250", STUB_HOST_REGISTERED="1", STUB_NO_DNS="1")
    same((rc, made(ws)), (1, SITE[:2]), "after no DNS")
    assert "tester-250 is not running DNS" in out, "no plain reason"
    assert "./niosx ready 250" in out, "does not point at the server that failed"


@test("a failed step stops, and clear undoes what the record holds")
def _(ws):
    rc, out = demo(ws, "build", *ARGS, "--json", STUB_PORTAL_FAIL="400 POST /api/ddi/v1/dns/record")
    steps, run_id = json_lines(out, False)
    same((rc, steps[-1]["step"], steps[-1]["state"]), (1, "dns", "fail"), "the failed step")
    assert "was refused by the Portal (400)" in steps[-1]["text"], "no plain reason"
    same((record(ws)["status"], made(ws), sorted(portal(ws))), ("partial", SITE, sorted(SITE)), "what was left")
    same(len(sent(ws, "POST")), 4, "creates")
    rc, out = demo(ws, "clear", "--run", run_id, "--json")
    json_lines(out, True)
    same((rc, sent(ws, "DELETE"), portal(ws), record(ws)["status"]), (0, SITE[::-1], {}, "cleared"), "after clear")


@test("a create with no clear answer and no sign of it stays on record as may be left")
def _(ws):
    demo(ws, "build", *ARGS, STUB_PORTAL_FAIL="500 POST /api/ddi/v1/dns/record")
    run_id, mark = record(ws)["run"], record(ws)["made"][3]["mark"]
    same(made(ws), SITE + [""], "after the build")
    for extra in (("--dry-run",), ()):
        rc, out = demo(ws, "clear", "--run", run_id, "--json", *extra)
        steps, _ = json_lines(out, False)
        same((rc, steps[0]["state"]), (1, "fail"), "exit and first line")
        assert "DNS name www.acme-bank.lab.example.com -> 10.0.0.10 may be left" in steps[0]["text"], "not named"
        same([o["mark"] for o in json.loads(out.splitlines()[-1])["unconfirmed"]], [mark], "offered to forget")
    same((sent(ws, "DELETE"), made(ws), record(ws)["status"]), ([], SITE + [""], "clearing"), "nothing older removed")
    same(states(ws), [("clearing", "Clear stopped part way, 4 left")], "status")
    portal(ws, add={"dns/record/50": {"tags": {"niosx_demo": mark}}})        # the create lands after all
    rc, out = demo(ws, "clear", "--run", run_id)
    same((rc, sent(ws, "DELETE"), portal(ws), record(ws)["status"]), (0, ["dns/record/50"] + SITE[::-1], {},
         "cleared"), "later")


@test("a create with no sign of it waits however old it is, until --forget names it")
def _(ws):
    demo(ws, "build", *ARGS, STUB_PORTAL_FAIL="500 POST /api/ddi/v1/dns/record")
    path = os.path.join(ws.dir, "runs", record(ws)["run"] + ".json")
    rec = json.load(open(path))
    rec["made"][3]["at"] = 0                            # an old entry, and one with no time at all
    json.dump(rec, open(path, "w"))
    for drop in (False, True):
        if drop:
            del rec["made"][3]["at"]
            json.dump(rec, open(path, "w"))
        rc, out = demo(ws, "clear", "--run", rec["run"])
        same((rc, sent(ws, "DELETE"), len(made(ws))), (1, [], 4), "an unresolved create, old=%s" % drop)
        assert "--forget " + rec["made"][3]["mark"] in out, "the way out is not named"
    rc, out = demo(ws, "clear", "--run", rec["run"], "--forget", "some-other-mark")
    same((rc, sent(ws, "DELETE")), (1, []), "another mark")
    rc, out = demo(ws, "clear", "--run", rec["run"], "--forget", rec["made"][3]["mark"])
    same((rc, sent(ws, "DELETE"), made(ws)), (0, [], SITE), "--forget removes nothing")
    assert "Dropped DNS name www.acme-bank" in out and "run clear again" in out, "not said"
    rc, out = demo(ws, "clear", "--run", rec["run"], "--forget", rec["made"][3]["mark"])
    assert rc == 1 and "no unconfirmed object" in out, "forgot twice"
    rc, out = demo(ws, "clear", "--run", rec["run"])
    same((rc, sent(ws, "DELETE"), portal(ws), made(ws)), (0, SITE[::-1], {}, []), "the clear after")


@test("clear reads every page of what is inside, takes no unreadable answer as empty, and checks the tag")
def _(ws):
    demo(ws, "build", *ARGS)
    run_id = record(ws)["run"]
    portal(ws, add={"dns/record/9%d" % n: {"zone": SITE[2], "type": "A", "absolute_name_spec": "x%d.acme-bank." % n}
                    for n in range(3)})
    rc, out = demo(ws, "clear", "--run", run_id, "--dry-run", STUB_PAGE_CAP="2")
    assert rc == 1 and "did not make: A x0.acme-bank" in out and "x2.acme-bank" in out, "a later page was missed"
    state = json.load(open(os.path.join(ws.dir, "portal.json")))     # leave the zone with only its own names
    for k in ("dns/record/90", "dns/record/91", "dns/record/92"):
        del state["live"][k]
    json.dump(state, open(os.path.join(ws.dir, "portal.json"), "w"))
    rc, out = demo(ws, "clear", "--run", run_id, STUB_PORTAL_FAIL="garbled GET /api/ddi/v1/dns/record")
    same((rc, sent(ws, "DELETE"), made(ws)), (1, ALL[::-1][:5], SITE), "with an answer that is not a list")
    assert "something that is not a list" in out, "not said"
    portal(ws, add={SITE[0]: {"name": "tester-acme-bank", "tags": {"niosx_demo": "someone-else"}}})
    rc, out = demo(ws, "clear", "--run", run_id)
    same((rc, sent(ws, "DELETE"), made(ws)), (1, ALL[::-1][:7], [SITE[0]]), "an object that is not ours")
    assert "does not carry this run's tag" in out, "not said"


for how in ("lost", "noid"):
    @test("a create with a %s reply is found by its tag and cleared" % how)
    def _(ws, how=how):
        rc, out = demo(ws, "build", *ARGS, STUB_PORTAL_FAIL="%s %s" % (how, ZONE))
        same((rc, made(ws), sorted(portal(ws))), (1, SITE[:2] + [""], sorted(SITE)), "after the build")
        assert "DNS zone acme-bank.lab.example.com got no clear answer" in out, "no plain reason"
        run_id = record(ws)["run"]
        rc, out = demo(ws, "clear", "--run", run_id, "--dry-run")
        same((rc, sent(ws, "DELETE"), made(ws)), (0, [], SITE[:2] + [""]), "dry run")
        assert "Would remove DNS zone" in out, "dry run did not find it"
        rc, out = demo(ws, "clear", "--run", run_id, STUB_PORTAL_FAIL="500 GET /api/ddi/v1/dns/auth_zone")
        same((rc, sent(ws, "DELETE"), made(ws)), (1, [], SITE[:2] + [""]), "when it cannot be looked up")
        assert "DNS zone acme-bank.lab.example.com may be left in the Portal" in out, "not named"
        rc, out = demo(ws, "clear", "--run", run_id)
        same((rc, sent(ws, "DELETE"), portal(ws), made(ws)), (0, SITE[::-1], {}, []), "after clear")


@test("a name someone else already has is left alone")
def _(ws):
    rc, out = demo(ws, "build", *ARGS, STUB_PORTAL_FAIL="409 " + ZONE)
    assert rc == 1 and "DNS zone acme-bank.lab.example.com is already there" in out, "no plain reason"
    same(made(ws), SITE[:2], "the record")
    rc, out = demo(ws, "clear", "--run", record(ws)["run"])
    same((rc, sent(ws, "DELETE")), (0, SITE[1::-1]), "only what this run made")


@test("clear removes only recorded ids, newest first, after a dry run that removes nothing")
def _(ws):
    demo(ws, "build", *ARGS)
    run_id = record(ws)["run"]
    portal(ws, add={"ipam/ip_space/99": {}, "dns/record/98": {"zone": "dns/auth_zone/77"}})    # someone else's
    rc, out = demo(ws, "clear", "--run", run_id, "--dry-run")
    same((rc, out.count("Would remove"), sent(ws, "DELETE"), made(ws), record(ws)["status"]),
         (0, 8, [], ALL, "built"), "dry run")
    rc, out = demo(ws, "clear", "--run", run_id, "--json")
    same((rc, sent(ws, "DELETE"), json_lines(out, True)[1]), (0, ALL[::-1], run_id), "delete order")
    same((sorted(portal(ws)), made(ws), record(ws)["status"]),
         (["dns/record/98", "ipam/ip_space/99"], [], "cleared"), "what is left")
    same(states(ws), [], "status after clear")
    assert "No demos to clear" in demo(ws, "status")[1], "status still lists it"
    assert "Nothing left to remove" in demo(ws, "clear", "--run", run_id)[1], "a second clear is not quiet"


STRANGERS = [   # someone else's object, where it sits, what clear names, and how much it may still remove
    ("dns/record/90", {"zone": SITE[2], "type": "A", "absolute_name_spec": "extra.acme-bank.lab.example.com."},
     "DNS zone acme-bank.lab.example.com holds something this demo did not make: A extra.acme-bank", 5),
    ("dns/record/94", {"zone": SITE[2], "type": "NS", "name_in_zone": "", "absolute_name_spec": "acme-bank.lab."},
     "DNS zone acme-bank.lab.example.com holds something this demo did not make: NS acme-bank", 5),
    ("dns/record/95", {"zone": SITE[2], "type": "NS", "name_in_zone": "", "source": ["STATIC", "SYSTEM"],
                       "absolute_name_spec": "acme-bank.lab."},
     "DNS zone acme-bank.lab.example.com holds something this demo did not make: NS acme-bank", 5),
    ("dns/auth_zone/93", {"fqdn": "east.acme-bank.lab.example.com.", "view": "dns/view/1"},
     "DNS zone acme-bank.lab.example.com holds something this demo did not make: east.acme-bank", 5),
    ("ipam/subnet/91", {"parent": SITE[1], "address": "10.0.5.0", "cidr": 24},
     "Address block 10.0.0.0/16 from the Americas template holds something this demo did not make: 10.0.5.0/24", 6),
    ("ipam/address_block/92", {"space": SITE[0], "address": "10.9.0.0", "cidr": 16},
     "IP space tester-acme-bank, the Americas site holds something this demo did not make: 10.9.0.0/16", 7),
]
for oid, body, names, gone in STRANGERS:
    @test("clear stops at a parent that holds someone else's %s" % oid)
    def _(ws, oid=oid, body=body, names=names, gone=gone):
        demo(ws, "build", *ARGS)
        run_id = record(ws)["run"]
        portal(ws, add={oid: body, "dns/auth_zone/95": {"fqdn": "xacme-bank.lab.example.com", "view": "dns/view/1"},
                        "dns/auth_zone/96": {"fqdn": "east.acme-bank.lab.example.com", "view": "dns/view/2"}})
        rc, out = demo(ws, "clear", "--run", run_id, "--dry-run")
        same((rc, sent(ws, "DELETE"), names in out), (1, [], True), "dry run")
        rc, out = demo(ws, "clear", "--run", run_id)
        same((rc, sent(ws, "DELETE"), made(ws)), (1, ALL[::-1][:gone], ALL[:8 - gone]), "what was removed")
        assert names in out and "Nothing older was touched" in out and oid in portal(ws), "not named, or removed"
        same(states(ws), [("clearing", "Clear stopped part way, %d left" % (8 - gone))], "status")


@test("a record added the moment the zone is made is not the run's own, and an unread zone is not removed")
def _(ws):
    saved(ws, "tester-250")
    demo(ws, "build", *ARGS, "--vmid", "250", STUB_ZONE_GUEST="1", **name_server("10.0.0.10")[0])
    same(made(ws), ALL, "the build")
    run_id = record(ws)["run"]
    rc, out = demo(ws, "clear", "--run", run_id, STUB_PORTAL_FAIL="500 GET /api/ddi/v1/" + SITE[2])
    same((rc, sent(ws, "DELETE")), (1, ALL[::-1][:5]), "when the zone cannot be read")
    assert "Could not read DNS zone acme-bank.lab.example.com" in out, "not said"
    rc, out = demo(ws, "clear", "--run", run_id)
    same((rc, sent(ws, "DELETE"), made(ws)), (1, ALL[::-1][:5], SITE), "with the guest in the zone")
    assert "holds something this demo did not make: NS acme-bank.lab.example.com." in out, "guest not named"


@test("clear refuses on a different account")
def _(ws):
    demo(ws, "build", *ARGS)
    for extra in ((), ("--dry-run",)):
        rc, out = demo(ws, "clear", "--run", record(ws)["run"], *extra, STUB_ACCOUNT="acct-2")
        same((rc, sent(ws, "DELETE"), made(ws), sorted(portal(ws))), (1, [], ALL, sorted(ALL)), "after refusal")
        assert "different account" in out, "no plain reason"


@test("the key that passed the account check is the key every delete uses")
def _(ws):
    demo(ws, "build", *ARGS)
    rc, out = demo(ws, "clear", "--run", record(ws)["run"], STUB_SWAP_KEY="1")
    assert "SOMEONE-ELSES-KEY" in ws.read(ws.secrets), "the key was not swapped"
    same((rc, len(sent(ws, "DELETE")), "OTHER-KEY" in ws.read(ws.log)), (0, 8, False), "after the swap")
    demo(ws, "status", "--run", record(ws)["run"])
    demo(ws, "build", *ARGS)
    assert "OTHER-KEY" in ws.read(ws.log), "the stub cannot tell keys apart"


@test("a failed delete stops, and the next clear finishes even if the object has gone")
def _(ws):
    demo(ws, "build", *ARGS)
    run_id = record(ws)["run"]
    rc, out = demo(ws, "clear", "--run", run_id, STUB_PORTAL_FAIL="500 DELETE /api/ddi/v1/dns/auth_zone")
    same((rc, made(ws), record(ws)["status"]), (1, SITE, "clearing"), "after a failed delete")
    assert "DNS zone acme-bank.lab.example.com was not removed" in out, "no plain reason"
    path = os.path.join(ws.dir, "portal.json")
    state = json.load(open(path))
    del state["live"][SITE[2]]
    json.dump(state, open(path, "w"))
    same((demo(ws, "clear", "--run", run_id)[0], made(ws), portal(ws)), (0, [], {}), "after the retry")


@test("one build or clear at a time, and status tells a running build from an interrupted one")
def _(ws):
    record(ws, [{"step": "site", "kind": "ipam/ip_space", "mark": "acme-bank-1-0", "text": "IP space x",
                 "id": "ipam/ip_space/1"}], status="building")
    same(states(ws), [("partial", "Stopped part way, 1 left to clear")], "interrupted, as JSON")
    assert "acme-bank-1  acme-bank, Americas: Stopped part way, 1 left to clear" in demo(ws, "status")[1], "as text"
    with open(os.path.join(ws.dir, "runs", ".lock"), "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        same(states(ws), [("partial", "Building now")], "while it runs")
        for args in (("build", *ARGS), ("clear", "--run", "acme-bank-1"),
                     ("clear", "--run", "acme-bank-1", "--dry-run")):
            rc, out = demo(ws, *args)
            assert rc == 1 and "Another demo build or clear is running" in out, "not refused: %s" % (args,)
    same((ws.read(ws.log), made(ws)), ("", ["ipam/ip_space/1"]), "calls made while locked")


@test("a rejected key, or a record that cannot be written, makes nothing")
def _(ws):
    rc, out = demo(ws, "build", *ARGS, "--json", STUB_HTTP="401")
    json_lines(out, False)
    same((rc, sent(ws, "POST"), os.listdir(os.path.join(ws.dir, "runs"))), (1, [], [".lock"]), "after 401")
    assert "rejected the API key" in out, "no plain reason"
    rc, out = demo(ws, "build", *ARGS, "--json", NIOSX_RUNS_DIR=ws.img)
    json_lines(out, False)
    same((rc, sent(ws, "POST")), (1, []), "with no place for the record")
    assert "Could not use the run record folder" in out, "no plain reason"


@test("bad arguments, bad records and surprises still end with the final JSON line")
def _(ws):
    for args in (("build", "--name", "Acme Bank", "--region", "Americas"), ("clear", "--run", "../x"), ("clear",),
                 ("build", "--name", "acme", "--region", "Mars"), ("plan", *ARGS, "--vmid", "7")):
        rc, out = demo(ws, *args, "--json")
        json_lines(out, False)
        same((rc, demo(ws, *args)[0]), (2, 2), "exit for %s" % (args,))
    for setting in ("NIOSX_DNS_PORT", "NIOSX_DEMO_WAIT"):
        rc, out = demo(ws, "build", *ARGS, "--json", **{setting: "soon"})
        same((rc, "A setting cannot be used" in json_lines(out, False)[0][-1]["text"]), (1, True), setting)
    same(ws.read(ws.log), "", "calls made")
    record(ws, [{"step": "dns"}])
    rc, out = demo(ws, "clear", "--run", "acme-bank-1", "--json")
    same((rc, "unexpected error" in json_lines(out, False)[0][-1]["text"]), (1, True), "a surprise")
    open(os.path.join(ws.dir, "runs", "acme-bank-1.json"), "w").write("{")
    same(states(ws), [("partial", "Run record cannot be read")], "a broken record in status")
    rc, out = demo(ws, "clear", "--run", "acme-bank-1", "--json")
    same((rc, "No readable run record" in json_lines(out, False)[0][-1]["text"]), (1, True), "a broken record in clear")



@test("a mounted key wins, and an invalid one never falls back to the saved key")
def _(ws):
    path = os.path.join(ws.dir, "mounted")
    for value in ("", "join.ibjt", "one\ntwo", 'bad"word', "REPLACE_WITH_CSP_API_KEY"):
        open(path, "w").write(value)
        assert demo(ws, "build", *ARGS, NIOSX_KEY_FILE=path)[0] == 1
    open(path, "w").write("changed")
    assert demo(ws, "build", *ARGS, NIOSX_KEY_FILE=path, NIOSX_KEY_HASH="old")[0] == 1
    assert not ws.read(ws.log)
    open(path, "w").write("FAKE-API-KEY-for-tests\n")
    assert demo(ws, "build", *ARGS, NIOSX_KEY_FILE=path, NIOSX_SECRETS="missing")[0] == 0


@test("only exact owner-number names on every page, no duplicates or offline builds")
def _(ws):
    hosts = [dict(id=str(i), display_name=name, ip_address="192.0.2.%d" % i,
                  composite_status="offline" if i == 2 else "online")
             for i, name in enumerate(("other-250", "tester-west-250", "tester-251", "tester-252"))]
    for name in ("other-250", "tester-west-250", "tester-1a"):
        assert demo(ws, "plan", *ARGS, "--server", name)[0] != 0
    assert demo(ws, "plan", *ARGS, "--server", "tester-250", "--vmid", "250")[0] == 2
    assert not ws.read(ws.log)
    env = dict(STUB_HOSTS=json.dumps(hosts), STUB_NO_DNS="1")
    *got, last = map(json.loads, demo(ws, "servers", "--json", **env)[1].splitlines())
    assert last["ok"] and [h["server"] for h in got] == ["tester-251", "tester-252"]
    assert got[0]["state"] == "offline" and not got[1]["dns"]
    assert demo(ws, "plan", *ARGS, "--server", "tester-251", "--look", STUB_HOSTS=env["STUB_HOSTS"])[0] == 1
    dup = json.dumps(hosts + [dict(hosts[-1], id="duplicate")])
    for args in (("servers",), ("build", *ARGS, "--server", "tester-252")):
        assert demo(ws, *args, STUB_HOSTS=dup)[0] == 1
    assert not sent(ws, "POST")


@test("look and build catch another owner's zone or our space before writing")
def _(ws):
    for kind, obj in (("dns/auth_zone", {"fqdn": "acme-bank.lab.example.com"}),
                      ("ipam/ip_space", {"name": "tester-acme-bank"})):
        json.dump(dict(live={kind + "/9": obj}, own={}, n=9, on_record=[]),
                  open(os.path.join(ws.dir, "portal.json"), "w"))
        for args in (("plan", "--look"), ("build",)):
            rc, out = demo(ws, *args, *ARGS)
            assert rc == 1 and "is already in this account. Pick another name." in out
    assert not sent(ws, "POST")


@test("check reads old and new records, keeps DNS separate and catches changed values and tags")
def _(ws):
    env, asked = name_server("10.0.0.10")
    assert demo(ws, "build", *ARGS, "--server", "tester-250", "--no-prove", **env)[0] == 0
    assert not asked
    rec = record(ws)
    args = ("check", "--run", rec["run"], "--json")
    for dns, result in ((env, "answered"), (name_server("10.0.0.11")[0], "wrong answer"),
                        (dict(env, NIOSX_DNS_PORT="1"), "no answer")):
        *steps, last = map(json.loads, demo(ws, *args, "--ask", **dns)[1].splitlines())
        assert last["ready"] and last["demo"]["ip"] == "127.0.0.1"
        assert steps[-1]["step"] == "prove" and result in steps[-1]["text"].lower()
    assert len(asked) == 1
    old = {k: rec[k] for k in ("run", "status", "account", "name", "region", "made")}
    path = os.path.join(ws.dir, "runs", rec["run"] + ".json")
    json.dump(old, open(path, "w"))
    *steps, last = map(json.loads, demo(ws, *args)[1].splitlines())
    assert len(steps) == 8 and last["ready"] and last["demo"]["names"][0] == ["www", "10.0.0.10"]
    assert last["demo"]["links"]["site"] == SITE[0]
    for status in ("partial", "clearing"):
        json.dump(dict(old, status=status), open(path, "w"))
        assert not json.loads(demo(ws, *args)[1].splitlines()[-1])["ready"]
    json.dump(old, open(path, "w"))
    data = portal(ws)
    for key, change in zip(ALL, (dict(name="changed"), dict(cidr=17), dict(fqdn="other"),
                                  dict(rdata={"address": "192.0.2.1"}), dict(tags={}))):
        data[key].update(change)
    portal(ws, add=data)
    *steps, last = map(json.loads, demo(ws, *args)[1].splitlines())
    assert not last["ready"] and [s["state"] for s in steps] == ["fail"] * 5 + ["ok"] * 3
    assert not sent(ws, "DELETE") and len(sent(ws, "POST")) == 8


@test("check identifies the mark of an unconfirmed create")
def _(ws):
    demo(ws, "build", *ARGS, STUB_PORTAL_FAIL="lost " + ZONE)
    rec = record(ws)
    last = json.loads(demo(ws, "check", "--run", rec["run"], "--json")[1].splitlines()[-1])
    assert not last["ready"] and last["unconfirmed"] == [
        {k: rec["made"][-1][k] for k in ("mark", "text")}]


sys.exit(report())
