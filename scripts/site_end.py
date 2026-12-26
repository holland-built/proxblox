"""End a call: undo every job that belongs to a demo, newest first, then the demo, and check that it is gone."""
import argparse
import os

from portal import DDI, RUNS, Stop, account, clear, held, load, rows, say, strangers


def describe(run):
    """What one run did, in a few words for a list."""
    job, texts = run.get("job"), [o["text"] for o in run["made"]]
    if job == "bulk" and len(texts) > 1:
        return "%d items from %s" % (len(texts), run["name"])
    if job == "zone":
        return "%s, a copy of %s" % (run["name"], run["source"].split(" in view ")[0])
    if job == "retag":
        return "Tag %s set to %s on %d address block%s" % (run["tag"], run["value"], len(texts), "" if len(texts) == 1 else "s")
    return ", ".join(texts[:2]) if job else run["name"]


def records():
    for name in os.listdir(RUNS):
        if name.endswith(".json"):
            try:
                yield load(name[:-5])
            except Stop:
                raise Stop("A run record cannot be read, so nothing was undone: " + name)


def recorded():
    """The ids of everything made here and not undone yet."""
    return set().union(*(ids(r) for r in records() if r["status"] != "cleared")) if os.path.isdir(RUNS) else set()


def ids(run):
    return {o["id"] for o in run["made"] if o["id"]}


def belongs(demo):
    """The demo's jobs that are not undone yet, newest first, whatever was made inside it included.
    A copy that is now the only one, or whose original is still off, stays: so does the step that turned it off."""
    everything = list(records())
    waiting = {r["run"]: r for r in everything if r["status"] != "cleared" and r["account"] == demo["account"]
               and r["run"] != demo["run"]}
    found, stay, look = {}, {}, [demo]
    for run in waiting.values():
        if run.get("demo") == demo["run"] or run.get("source_id") in ids(demo):
            found[run["run"]] = run
            look.append(run)
    while look:
        run = look.pop()
        tag = "niosx_change" if run.get("job") else "niosx_demo"
        for obj in run["made"]:
            if run.get("job") in ("lists", "retag", "retire") or not obj["id"]:
                continue
            here = held(obj, obj["id"], tag)
            inside = strangers(obj, obj["id"], ids(run), here) if here else {}
            for other in waiting.values():
                if other["run"] not in found and other.get("job") not in ("lists", "retag", "retire") and ids(other) & set(inside):
                    found[other["run"]] = other
                    look.append(other)
    for retired in everything:
        copy = found.get(retired.get("copy"))
        if (retired.get("job") != "retire" or not copy or copy["source_id"] in ids(demo)
                or retired["action"] == "disable" and retired["status"] == "cleared"):
            continue
        off = retired["action"] == "disable"
        stay[copy["run"]] = "%s stays: %s" % (copy["name"], "the old zone is still off. Undo that first, then undo the copy."
                                              if off else "the old zone was deleted, so this is the only copy.")
        if off:
            stay[retired["run"]] = "The old zone stays off: " + retired["name"]
    return sorted((r for r in found.values() if r["run"] not in stay), key=lambda r: r["created"], reverse=True), stay


def end(m, c):
    demo = load(c.run)
    if demo.get("job"):
        raise Stop("Pick a demo to end.")
    if account() != demo["account"]:
        raise Stop("This demo was built on a different account than this API key is on. Nothing was undone.")
    jobs, stay = belongs(demo)
    extra = set().union(*(ids(r) for r in jobs))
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
