"""Run inside a network-disabled container while the host script replaces it."""
import json, os, sys, time, urllib.request
from pathlib import Path

URL = "http://127.0.0.1:8080"


def call(path, body=None):
    req = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Origin": URL})
    with urllib.request.urlopen(req, timeout=30) as reply:
        lines = [json.loads(line) for line in reply]
    assert lines and lines[-1].get("ok", True), lines[-2:]
    return lines


def start(fields):
    plan = call("/api/plan", fields)[-1]
    return call("/api/start", dict(fields, confirm=plan["confirm"]))[-1]["run"]


def clear(job, run):
    fields = dict(job=job, run=run)
    plan = call("/api/clear", fields)[-1]
    call("/api/clear", dict(fields, confirm=plan["confirm"], dry_run=False))
    assert len(call("/api/runs", dict(job=job))) == 1


for attempt in range(60):
    try:
        assert call("/healthz") == [{"ok": True}]
        break
    except OSError:
        time.sleep(.25)
else:
    raise RuntimeError("The app did not start")
assert os.getuid() != 0
assert os.statvfs("/").f_flag & os.ST_RDONLY
state = call("/api/state")[0]
assert state["practice"] and state["key"] == "ok"
assert list(Path("/data").iterdir()) == [Path("/data/practice")]
if sys.argv[1] == "save":
    call("/api/owner", dict(owner="alex"))
    servers = call("/api/servers", {})[:-1]
    assert len(servers) == 6, servers
    server = next(h["server"] for h in servers if h["dns"] and h["state"] == "online")
    run = start(dict(name="sample", region="Europe", server=server))
    lines = call("/api/check", dict(run=run, ask=True))
    assert lines[-1]["ready"] and lines[-1]["demo"]["made"] == 8
    assert lines[-2]["state"] == "ok" and "answered" in lines[-2]["text"]
    copy = start(dict(job="zone", zone="sample.lab.example.com", to_zone="copy.example.com"))
    clear("zone", copy)
    clear("move", start({"job": "move", "from": "dhcp/ha_group/old", "to": "dhcp/host/903"}))
    call("/api/host-build", dict(services=["dns", "ntp"]))
    old = call("/api/host-old", {})[0]          # both new pages have their script in the image
    assert old["hosts"] and old["used"], old
    assert call("/api/office-options", {})[0]["network"]
    print("3 passed. Offline demo, local DNS, zone copy and DHCP move")
    print("4 passed. Normal user, read-only system")
elif sys.argv[1] == "replace":
    assert state["owner"] == "alex"
    run = call("/api/runs", {})[0]["run"]
    assert call("/api/check", dict(run=run))[-1]["ready"]
    clear("demo", run)
    print("5 passed. Saved demo survived replacement and cleared")
    rows = ["record,example.com,node%d,A,192.0.2.20" % i for i in range(500)]
    call("/api/files", dict(name="many.csv", text="kind,where,name,type,value\n" + "\n".join(rows)))
    start(dict(job="bulk", file="many.csv"))
else:
    run = call("/api/runs", dict(job="bulk"))[0]
    assert run["state"] in ("partial", "built")
    print("Run after stop:", run["state"])
    clear("bulk", run["run"])
    print("Interrupted job visible and cleared")
    for _ in range(240):                    # it was being built when the container was replaced, twice
        job = call("/api/hosts")[0]["jobs"][-1]
        if job["state"] in ("done", "failed"):
            break
        time.sleep(.5)
    assert (job["state"], job["name"]) == ("done", "alex-255"), job
    host = next(h for h in call("/api/host-list")[0]["hosts"] if h["name"] == "alex-255")
    assert host["on"] and host["services"] == ["dns", "ntp"], host
    print("A host that was being built was finished after both replacements")
