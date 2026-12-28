"""What test_zone.py and test_bulk.py share: one case per function, against the pretend Portal
(tests/fake_portal.py). Each case compares the run records, what the Portal holds and the calls sent."""
import json, os, re

from harness import RESULTS, Workspace, run

LAST = [""]


def niosx(ws, *args, **env):
    rc, out = run("../niosx", args, ws=ws, env_extra=dict(dict(STUB_PORTAL="1"), **env))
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


def seed(ws, live):
    """What the Portal holds before the case starts."""
    json.dump({"n": 0, "live": live, "own": {}, "on_record": []}, open(os.path.join(ws.dir, "portal.json"), "w"))


def portal(ws, part="live", add=None):
    """What the pretend Portal holds: id -> the body it was made with. add puts in someone else's."""
    path = os.path.join(ws.dir, "portal.json")
    state = json.load(open(path))
    if add:
        state["live"].update(add)
        json.dump(state, open(path, "w"))
    return state[part]


def runs(ws):
    folder = os.path.join(ws.dir, "runs")
    return [json.load(open(os.path.join(folder, f))) for f in sorted(os.listdir(folder))
            if f.endswith(".json")] if os.path.isdir(folder) else []


def record(ws):
    found = runs(ws)
    same(len(found), 1, "run records")
    return found[0]


def made(ws):
    return [o["id"] for o in record(ws)["made"]]


def sent(ws, verb):
    return [l.split("/api/ddi/v1/")[1] for l in ws.read(ws.log).splitlines() if l.startswith(verb + " /api/ddi")]


def calls(ws):
    return [l for l in ws.read(ws.log).splitlines() if l.startswith(("GET ", "POST ", "DELETE "))]


def json_lines(out, ok):
    """Every line is the contract's step shape, then one final done line. Returns the steps and that line."""
    text = [l for l in out.splitlines() if l.strip()]
    assert text and all(l.startswith("{") for l in text), "a line that is not JSON"
    *steps, last = [json.loads(l) for l in text]
    for s in steps:
        same(sorted(s), ["id", "state", "step", "text"], "step line keys")
        assert s["state"] in ("start", "ok", "fail", "skip") and s["step"] and s["text"], s
    same(sorted(k for k in last if k != "check" and (k != "unconfirmed" or last["ok"])), ["done", "ok", "run"], "final line keys")
    same((last["done"], last["ok"]), (True, ok), "final line")
    assert "check" not in last or re.fullmatch(r"[0-9a-f]{16}", last["check"]), "check: %r" % last
    return steps, last


def no_key(ws, out):
    assert "KEY-IN-ARGS" not in ws.read(ws.log) and "FAKE-API-KEY" not in out, "the key leaked"


def states(ws, job):
    """status --json for one job: one line per run in the Hub's shape, then the final line."""
    *found, last = [json.loads(l) for l in niosx(ws, job, "status", "--json")[1].splitlines() if l.strip()]
    same(last, {"done": True, "ok": True, "run": ""}, "status final line")
    for r in found:
        same(sorted(r), ["name", "region", "run", "state", "text"], "status line keys")
    return [(r["state"], r["text"]) for r in found]
