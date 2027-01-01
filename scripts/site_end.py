"""End a call: undo every job that belongs to a demo, newest first, then the demo, and check that it is gone."""
import argparse
import hashlib
import json
import os

from portal import DDI, FINAL, RUNS, Stop, account, clear, held, load, rows, save, say, strangers


MAKES = ("one", "bulk", "office", "network", "zone")      # the others only change what is there


def describe(run):
    """What one run did, in a few words for a list."""
    job, texts = run.get("job"), [o["text"] for o in run["made"]]
    if job == "office":
        return "%s office on %s, %s and %s" % (run["name"], run["server"], run["block"], run["zone"])
    if job == "bulk" and len(texts) > 1:
        return "%d items, such as %s" % (len(texts), texts[0])
    if job == "zone":
        return "%s, a copy of %s%s" % (run["name"], run["source"].split(" in view ")[0],
                                       ", which was deleted" if run.get("deleted") else "")
    if job == "retag":
        return "Tag %s set to %s on %d address block%s in %s" % (
            run["tag"], run["value"], len(texts), "" if len(texts) == 1 else "s", run["name"])
    if job == "move":
        look = sum(o["state"] == "sending" for o in run["made"])     # sent, and the answer never came
        return "%s moved from %s to %s%s" % (", ".join(texts[:2]) + (" and %d more" % (len(texts) - 2) if len(texts) > 2
                                                                     else "") or "Nothing", run["old_name"], run["new_name"],
                                             ". %d needs a second look" % look if look == 1 else ". %d need a second look" % look if look else "")
    return ", ".join(texts[:2]) if job else run["name"]


def records():
    for name in os.listdir(RUNS):
        if name.endswith(".json"):
            try:
                yield load(name[:-5])
            except Stop:
                raise Stop("A run record cannot be read, so nothing was undone: " + name)


def recorded(owner):
    """The ids of everything made here in this account and not undone yet."""
    return set().union(*(ids(r) for r in records() if r["status"] != "cleared" and r["account"] == owner
                         and r.get("job", "one") in MAKES)) if os.path.isdir(RUNS) else set()


def ids(run):
    return {o["id"] for o in run["made"] if o["id"]}


def contents(run):
    """The ids of what lies directly inside the things this run made."""
    inside = set()
    for obj in run["made"]:
        if obj["id"] and run.get("job", "one") in MAKES:
            here = held(obj, obj["id"], "niosx_change" if run.get("job") else "niosx_demo")
            inside |= set(strangers(obj, obj["id"], (), here)) if here else set()
    return inside


def belongs(demo):
    """The demo's jobs that are not undone yet, newest first, and jobs without a demo that lie wholly inside it.
    A copy whose original was deleted, or whose original is still off, stays: so does the step that turned it off."""
    everything = list(records())
    # The Hub presents offices as independent demos. Keep explicit CLI --demo links for CLI callers.
    if os.getenv("NIOSX_HUB") == "1":
        everything = [r for r in everything if r.get("job") != "office"]
    waiting = {r["run"]: r for r in everything if r["status"] != "cleared" and r["account"] == demo["account"]
               and r["run"] != demo["run"]}
    found, stay, look = {}, {}, [demo]
    for run in waiting.values():
        if run.get("demo") == demo["run"] or not run.get("demo") and run.get("source_id") in ids(demo):
            found[run["run"]] = run
            look.append(run)
    inside = set()
    while look:
        inside |= contents(look.pop())
        for other in waiting.values():
            # A job with rows elsewhere too, or for another demo, is not this demo's to undo: its rows stop the clean-up.
            if (other["run"] not in found and not other.get("demo") and other.get("job") in MAKES
                    and ids(other) & inside and ids(other) <= inside | contents(other)):
                found[other["run"]] = other
                look.append(other)
    for retired in everything:
        off = retired.get("action") == "disable"
        if (retired.get("job") != "retire" or retired["account"] != demo["account"] or off and retired["status"] == "cleared"
                or ids(retired) <= ids(demo)):
            continue
        for copy in found.values():         # more than one copy can share the zone it went to
            if copy.get("job") == "zone" and copy.get("dest_id") == retired["dest_id"]:
                stay[copy["run"]] = "%s stays: %s" % (copy["name"], "the old zone is still off. Undo that first, then undo the copy."
                                                      if off else "the old zone was deleted, so its copy is kept.")
                if off and retired["run"] in found:
                    stay[retired["run"]] = "The old zone stays off: " + retired["name"]
    return sorted((r for r in found.values() if r["run"] not in stay), key=lambda r: r["created"], reverse=True), stay


def end(m, c):
    demo = load(c.run)
    if demo.get("job"):
        raise Stop("Pick a demo to end.")
    if account() != demo["account"]:
        raise Stop("This demo was built on a different account than this API key is on. Nothing was undone.")
    jobs, stay = belongs(demo)
    look = [[r["run"], sorted(o["id"] or o.get("mark", "") for o in r["made"])] for r in [*jobs, demo]]
    check = hashlib.sha256(json.dumps([look, sorted(stay)]).encode()).hexdigest()[:16]
    if c.check and c.check != check:
        raise Stop("Something changed since you looked, so nothing was undone. Check again what will be undone.")
    if c.dry_run:
        FINAL["check"] = check
    extra = set().union(*(ids(r) for r in jobs if r["job"] in MAKES))
    total = sum(len(r["made"]) for r in [*jobs, demo])
    for run in jobs:
        # A zone switched off after its copy is undone by the zone job.
        args = argparse.Namespace(job="zone" if run["job"] == "retire" else run["job"], run=run["run"], dry_run=c.dry_run, forget=None, ticket=c.ticket,
                                  extra=extra)
        own_zone = run["job"] == "zone" and run.get("source_id") in ids(demo)     # the original goes too
        if not (clear(args, "zone", m.TAG, m.NOUN["zone"], c.ticket or "") if own_zone else m.clear(args))[0]:
            return False, c.run
    if not clear(argparse.Namespace(run=c.run, dry_run=c.dry_run, extra=extra))[0]:
        return False, c.run
    if not c.dry_run:
        for run in records():       # a copy kept for another demo can still be undone, now that its original is gone
            if run.get("job") == "zone" and run["status"] != "cleared" and run.get("source_id") in ids(demo):
                run["source_undone"] = True
                save(run)
    for text in stay.values():
        say("left", "skip", text)
    if not c.dry_run:
        gone(demo)
        say("end", "ok", "Undid %d things made for %s." % (total, demo["name"]))
    return True, c.run


def gone(demo):
    """Look for the site and the zone by name, not by id: this is the promise that nothing is left."""
    space, zone = demo.get("space"), demo.get("zone")
    if (space and rows("IP spaces", DDI + "ipam/ip_space", _filter='name=="%s"' % space)
            or zone and rows("DNS zones", DDI + "dns/auth_zone", _filter='fqdn=="%s"' % zone)):
        raise Stop("Everything on record was removed, but the Portal still shows %s. Look there before you go on." % demo["name"])
