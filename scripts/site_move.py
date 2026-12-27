"""Move networks (subnets) and their DHCP ranges from one DHCP server or HA pair to another.

The planning and the writing are the original mover's, in move_ha_group.py. Added here: the plan check, a run
record that lists each object before it is written, a read back, and an undo of exactly what one run moved.
"""
import contextlib
import re
import time

import move_ha_group as mover

mover.tell = lambda *_: None        # every line here goes through say, so --json stays one object per line
MOVED = r"ipam/(subnet|range)/[A-Za-z0-9_-]+"
SERVER = r"dhcp/(ha_group|host)/[A-Za-z0-9_-]+"
LEASES = ("Leases do not move. A device keeps its address until it renews. Then it may keep it, get another one, or "
          "get none, so move before leases start to run out.")


def arguments(parser):
    parser.add_argument("--from", dest="source", required=True, help="DHCP server or HA pair to move away from")
    parser.add_argument("--to", dest="target", required=True, help="DHCP server or HA pair to move to")
    parser.add_argument("--subnet", action="append", metavar="CIDR",
                        help="only this network and its ranges, such as 192.0.2.0/24. Repeat for more")
    parser.add_argument("--space", help="only networks in this IP space")
    parser.add_argument("--max", type=int, metavar="N", help="about N objects. A network always takes all its ranges")


@contextlib.contextmanager
def plainly(m):
    """The mover's errors as this tool's, without the names of its own flags."""
    try:
        yield
    except mover.ApiError as error:
        raise m.Stop(reason(error).replace("Run --list-ha-groups and --list-hosts to see the names.",
                                           "See the names with: ./niosx move names")
                     .replace("Use --old-id/--new-id to say which.", "Give its id in place of the name."))


def reason(error):
    """What the Portal said, if it said why."""
    said = re.search(r'"message"\s*:\s*"([^"]+)"', str(error))
    if said:
        return "the Portal refused it (%s: %s)" % (error.status, said.group(1))
    if error.status and error.status not in (401, 403):
        return "the Portal answered %s" % error.status
    return str(error).splitlines()[0]


def server(value):
    if re.fullmatch(SERVER, value):
        return mover.find_by_id(value, None)
    return mover.find_target(value, None)


def label(kind, row):
    return "%s %s%s" % ("Network" if kind == "subnet" else "DHCP range", mover.describe(kind, row),
                        " (%s)" % row["name"] if row.get("name") else "")


def survey(m, c):
    """Everything plan and apply read. Writes nothing."""
    for cidr in c.subnet or []:
        if not mover._looks_like_cidr(cidr):
            raise m.Stop("Give --subnet an IPv4 address and size, such as 192.0.2.0/24.")
    if c.max is not None and c.max < 1:
        raise m.Stop("--max must be 1 or more.")
    acct = m.account()
    with plainly(m):
        old, new = server(c.source), server(c.target)
        if old["id"] == new["id"]:
            raise m.Stop("From and to are the same. Pick another one to move to.")
        if new.get("type") == "nios_ddi":
            raise m.Stop("%s is a NIOS server. The Portal refuses to put a network on one. Pick a NIOS-X server or an "
                         "HA pair." % new["name"])
        for pair in mover.get_all("/dhcp/ha_group", None, "id,name,hosts"):
            if new["id"] in [h.get("host") for h in pair.get("hosts") or []]:
                raise m.Stop("%s is part of the HA pair %s, and a server in a pair cannot hold networks of its own. "
                             "Move to the pair instead." % (new["name"], pair.get("name")))
        space = mover.find_space(c.space, None) if c.space else None
        subnets, ranges = mover.build_plan(old["id"], None, None, space, c.subnet)
        names = mover.space_names(None)
        for cidr in c.subnet or []:
            twins = [names.get(s["space"], s["space"]) for s in subnets if mover.describe("subnet", s) == cidr]
            if len(twins) > 1:
                raise m.Stop("%s is in more than one IP space: %s. Say which with --space." % (cidr, ", ".join(twins)))
        found = subnets + ranges
        subnets, ranges, kids, blocked = choose(m, c, old, new, subnets, ranges)
        bad = mover.check_spaces(subnets, new.get("ip_space"))[1], mover.check_spaces(ranges, new.get("ip_space"))[1]
    if any(bad):
        first = label("subnet", bad[0][0]) if bad[0] else label("range", bad[1][0])
        raise m.Stop("%d of these are in a different IP space than %s, which serves %s. The first is %s. Nothing can be "
                     "moved there." % (len(bad[0]) + len(bad[1]), new["name"],
                                       names.get(new["ip_space"], new["ip_space"]), first))
    plan = []       # each network right before its own ranges, so a stop part way splits as little as possible
    for parent in subnets:
        plan += [("subnet", parent)] + [("range", r) for r in ranges if r.get("parent") == parent["id"]]
    plan += [("range", r) for r in ranges if r.get("parent") not in {s["id"] for s in subnets}]
    entries = [{"object_type": kind, "id": o["id"], "label": mover.describe(kind, o), "name": o.get("name") or "",
                "space": names.get(o.get("space"), o.get("space") or "-"), "parent_id": o.get("parent") or "",
                "current_dhcp_host": old["id"], "new_dhcp_host": new["id"], "action": "PATCH dhcp_host",
                "result": ""} for kind, o in plan]
    state = m.digest(acct, old["id"], new["id"], c.subnet, c.space, c.max, entries, blocked,
                     [(k["id"], k.get("dhcp_host")) for k in kids])
    return dict(account=acct, old=old, new=new, space=space, rows=entries, kids=kids, blocked=blocked,
                left=sum(o["id"] not in blocked and o.get("parent") not in blocked for o in found) - len(entries),
                state=state)


def choose(m, c, old, new, subnets, ranges):
    """What can move without splitting a network from a range. Reads every range of each network, wherever it points."""
    at_source, ours = {r["id"] for r in ranges}, {s["id"] for s in subnets}
    kids, blocked = {}, {}          # network id -> its ranges, and id -> why it stays
    while True:
        nets = [s for s in subnets if s["id"] not in blocked]
        pools = [r for r in ranges if r["id"] not in blocked and r.get("parent") not in blocked]
        if c.max is not None:
            nets, pools = mover._cap(nets, pools, c.max)
        if len(nets) + len(pools) > m.MAX_ROWS:
            raise m.Stop("%d networks and ranges match, and one run moves at most %d. Choose fewer with --subnet, "
                         "--space or --max." % (len(nets) + len(pools), m.MAX_ROWS))
        fresh = [s for s in nets if s["id"] not in kids]
        alone = [r for r in pools if r.get("parent") not in ours and r["id"] not in kids]
        if not fresh and not alone:
            return nets, pools, [k for s in nets for k in kids[s["id"]] if k["id"] not in at_source], blocked
        for net in fresh:
            inside = kids[net["id"]] = mover.get_all("/ipam/range", None, "id,start,end,name,space,dhcp_host,parent",
                                                     {"_filter": "parent==%s" % mover.q(net["id"])})
            if any(k.get("dhcp_host") == old["id"] and k["id"] not in at_source for k in inside):
                raise m.Stop("The DHCP ranges changed while they were read. Try again.")
            for k in inside:
                if k.get("dhcp_host") and k["dhcp_host"] not in (old["id"], new["id"]):
                    blocked[net["id"]] = "%s stays on %s, because its %s is on %s. Move that range first." % (
                        label("subnet", net), old["name"], label("range", k), called(k["dhcp_host"]))
        for pool in alone:
            kids[pool["id"]] = []
            home = read(m, pool.get("parent"))
            if home != new["id"]:
                blocked[pool["id"]] = "%s stays on %s, because its network is on %s." % (
                    label("range", pool), old["name"], called(home))


def called(server_id):
    try:
        return mover.find_by_id(server_id, None)["name"] if server_id else "no server"
    except mover.ApiError:
        return server_id


def total(rows):
    counts = [sum(r["object_type"] == kind for r in rows) for kind in ("subnet", "range")]
    return "%d network%s and %d DHCP range%s" % (counts[0], "" if counts[0] == 1 else "s",
                                                 counts[1], "" if counts[1] == 1 else "s")


def report(m, rows):
    try:
        mover.write_report(mover.REPORT_DEFAULT, rows)
    except OSError as error:
        raise m.Stop("Could not write the report (%s)." % error.strerror)


def plan(m, c):
    s = survey(m, c)
    old, new = s["old"]["name"], s["new"]["name"]
    for oid, why in s["blocked"].items():
        m.say("blocked", "fail", why, oid)
    if not s["rows"] and s["blocked"]:
        return False, ""
    if not s["rows"]:
        m.say("note", "skip", "%s serves no networks or DHCP ranges%s. There is nothing to move." % (
            old, " in " + c.space if c.space else ""))
        return True, ""
    shown = s["rows"] if m.JSON_OUT else s["rows"][:40]
    for row in shown:
        m.say(row["object_type"], "ok", label(row["object_type"], dict(row, **parts(row))), row["id"])
    if len(shown) < len(s["rows"]):
        print("      and %d more" % (len(s["rows"]) - len(shown)))
    m.say("count", "skip", "Moves %s from %s to %s." % (total(s["rows"]), old, new))
    if s["left"]:
        m.say("note", "skip", "%d more stay on %s because of --max." % (s["left"], old))
    m.say("leases", "skip", LEASES)
    dark = [k for k in s["kids"] if not k.get("dhcp_host")]
    for row in s["kids"]:
        if row.get("dhcp_host"):
            m.say("there", "skip", "%s is already on %s." % (label("range", row), new), row["id"])
    for row in dark[:m.SHOWN]:
        m.say("unserved", "skip", "%s has no server set, so it hands out no addresses now. The move leaves it that way."
              % label("range", row), row["id"])
    if len(dark) > m.SHOWN:
        m.say("unserved", "skip", "and %d more ranges with no server set" % (len(dark) - m.SHOWN))
    if not s["new"].get("ip_space"):
        m.say("note", "skip", "%s does not say which IP space it serves. The Portal checks that at each step." % new)
    check = m.keep_plan(c.job, s["account"], s["state"])
    report(m, [dict(r, result="plan only (not sent)") for r in s["rows"]])
    if not m.JSON_OUT:
        print("Nothing was changed. Full list: " + mover.REPORT_DEFAULT)
        print("Within 5 minutes, repeat the command with apply instead of plan and add --check " + check)
    return True, ""


def parts(row):
    """The mover's label back in the fields it was made from."""
    first, _, last = row["label"].partition("/" if row["object_type"] == "subnet" else "-")
    return {"address": first, "cidr": last} if row["object_type"] == "subnet" else {"start": first, "end": last}


def read(m, oid):
    """The server an object is on now, or None when the object is gone. Any unclear answer stops."""
    if not isinstance(oid, str) or not re.fullmatch(MOVED, oid):
        raise m.Stop("Invalid ID in the run record.")
    code, data = m.portal("GET", m.DDI + oid, _fields="id,dhcp_host")
    row = data.get("result")
    if code == 404:
        return None
    if code != 200 or not isinstance(row, dict) or row.get("id") != oid:
        raise m.Stop("Could not read %s back (the Portal answered %s)." % (oid, code or "nothing"))
    return row.get("dhcp_host") or ""


def write(m, oid, server_id, text):
    """Put one object on a server and read it back. mover.ApiError: refused, it did not move. Stop: not clear."""
    error = None
    try:
        mover.patch_dhcp_host(oid.rsplit("/", 1)[0], oid, server_id, None)
    except mover.ApiError as e:
        if e.status and 400 <= e.status < 500 and e.status != 408:
            raise
        error = e
    if read(m, oid) != server_id:       # a lost answer to a change that did land is a change
        raise m.Stop("%s: %s. Stopped here." % (text, reason(error) if error else
                                                "the Portal accepted the change, but it did not stick"))


def halt(m, error):
    """A bad key, no permission or too many calls: the next object would be refused too."""
    if error.status in (401, 403, 429):
        raise m.Stop(reason(error))


def apply(m, c):
    s = survey(m, c)
    m.use_plan(c.job, c, s["account"], s["state"])
    old, new, rows = s["old"], s["new"], s["rows"]
    if not rows:
        m.say("note", "skip", "Nothing to move.")
        return True, ""
    text = {r["id"]: label(r["object_type"], dict(r, **parts(r))) for r in rows}
    row_of = {r["id"]: r for r in rows}
    run = m.new_run(c.job, "%s to %s" % (old["name"], new["name"]), rows[0]["space"], s["account"], c.ticket or "",
                    old=old["id"], new=new["id"], old_name=old["name"], new_name=new["name"])
    told = set()

    def forget():
        run["made"].pop()
        m.save(run)

    def look(collection, oid, key):
        """Where it is now, read right before the write. It goes on record first, as being sent."""
        parent = row_of[oid]["parent_id"]
        if parent and read(m, parent) != new["id"]:
            raise mover.ApiError("its network is not on %s now" % new["name"])
        # home: where its network has to be before undo may put this range back
        run["made"].append({"step": row_of[oid]["object_type"], "kind": collection, "id": oid, "text": text[oid],
                            "parent": parent, "home": old["id"] if parent in row_of else new["id"], "state": "sending"})
        m.save(run)
        live = None
        try:
            live = read(m, oid)
        finally:
            if live != old["id"]:
                forget()
        return live

    def patch(collection, oid, target, key):
        step, parent = row_of[oid]["object_type"], row_of[oid]["parent_id"]
        told.add(oid)
        try:
            write(m, oid, target, text[oid])
        except mover.ApiError as error:         # a plain refusal: this run did not move it
            forget()
            m.say(step, "fail", "%s was not moved: %s.%s" % (
                text[oid], reason(error).rstrip("."),
                " Its network did move, so this range may hand out no addresses. Undo this run to put it right."
                if any(e["id"] == parent for e in run["made"]) else ""), oid)
            halt(m, error)
            raise
        run["made"][-1]["state"] = "moved"
        m.save(run)
        m.say(step, "ok", "%s is now on %s" % (text[oid], new["name"]), oid)
        return "read back"

    ok = False
    try:
        _, fail, _, _ = mover.write_rows(rows, old, new, None, patch, look)
        for row in rows:
            if row["id"] not in told:
                m.say(row["object_type"], "skip" if "already" in row["result"] else "fail", "%s was not moved: %s." % (
                    text[row["id"]], "its network did not move" if "subnet failed" in row["result"] else
                    "it is already on " + new["name"] if "already" in row["result"] else
                    "someone else changed it during this run" if row["result"].startswith("SKIPPED") else
                    row["result"].removeprefix("FAILED: ")), row["id"])
        off = [r["id"] for r in rows if read(m, r["id"]) != new["id"]]      # each one again, now that all is written
        for entry in run["made"]:
            if entry["id"] in off:
                m.say("verify", "fail", "%s was moved, but it is not on %s now. Someone else changed it." % (
                    entry["text"], new["name"]), entry["id"])
        with plainly(m):                        # as the mover's --verify, on every run
            late = [o for part in mover.build_plan(old["id"], None, None, s["space"]) for o in part
                    if o["id"] not in text]
        chosen = c.subnet or c.max is not None or all(o["id"] in s["blocked"] or o.get("parent") in s["blocked"]
                                                      for o in late)
        if late:
            m.say("verify", "skip" if chosen else "fail", "%d more on %s %s." % (
                len(late), old["name"], "were not part of this move" if chosen else "appeared after the plan. Plan again"))
        ok = not (fail or off or late and not chosen)
        if ok:
            m.say("verify", "ok", "Read back: %s now on %s." % (total(rows), new["name"]))
        for oid, why in s["blocked"].items():       # held back by the plan: moved in part is not moved
            m.say("blocked", "fail", why, oid)
        ok = ok and not s["blocked"]
    except (Exception, KeyboardInterrupt) as error:
        m.say("move", "fail", m.words(error))
    run["status"] = "built" if ok else "partial" if run["made"] else "cleared"
    m.save(run)
    report(m, rows)
    if not m.JSON_OUT:
        print("Undo it with: ./niosx move clear --run " + run["run"] if run["made"] else "Nothing was moved.")
    return ok, run["run"]


def clear(m, c):
    """Put back what one run moved, where it is still where that run put it. A network goes before its ranges."""
    run = m.shared.load(c.run, "move")
    if run.get("job") != "move" or run["run"] != c.run or m.account() != run["account"]:
        raise m.Stop("This is not a move on this account. Nothing was changed.")
    old, new = run.get("old"), run.get("new")
    if not (re.fullmatch(SERVER, str(old)) and re.fullmatch(SERVER, str(new))):
        raise m.Stop("Cannot tell where this run moved from. Nothing was changed.")
    if not run["made"]:
        m.say("run", "skip", "Nothing left to undo.")
    if not c.dry_run:
        run.update(status="clearing", clear_ticket=c.ticket or "")
        m.save(run)
    failed, back = False, set()         # back: what a dry run would have put back by now
    for entry in list(run["made"]):
        oid, text, step = entry["id"], entry["text"], entry["step"]
        home = old if entry["parent"] in back else entry["parent"] and read(m, entry["parent"])
        live = read(m, oid)
        stays = ""
        if entry["state"] == "sending" and live is not None:
            seen = entry.get("seen")
            if live != old:
                entry.pop("seen", None)
                stays = ("The answer to moving %s was lost, so this run may not be what put it where it is now. Look at "
                         "it in the Portal. If it should be on %s, set that there, then run clear again." % (
                             text, run["old_name"]))
            elif not seen or time.time() - seen < 60:       # a change that is still on its way could land after this look
                entry["seen"] = seen or time.time()
                stays = "%s is on %s, as before this run. Run clear again in a minute to make sure it stays there." % (
                    text, run["old_name"])
        elif live == new and entry["parent"] and home != entry["home"]:
            stays = "%s stays on %s, because its network is not on %s." % (
                text, run["new_name"], run["old_name"] if entry["home"] == old else run["new_name"])
        elif live == new:
            if c.dry_run:
                back.add(oid)
                m.say(step, "skip", "Would put %s back on %s" % (text, run["old_name"]), oid)
                continue
            try:
                write(m, oid, old, text)
            except mover.ApiError as error:
                halt(m, error)
                stays = "%s was not put back: %s." % (text, reason(error).rstrip("."))
            else:
                m.say(step, "ok", "%s is back on %s" % (text, run["old_name"]), oid)
        if stays:
            failed = True
            m.say(step, "fail", stays, oid)
        elif live != new:
            m.say(step, "skip", "Left alone: %s %s" % (
                text, "is gone" if live is None else "is already on " + run["old_name"] if live == old else
                "was changed by someone else since"), oid)
        if not c.dry_run:
            if not stays:
                run["made"].remove(entry)
            m.save(run)
    if not c.dry_run and not failed:
        run["status"] = "cleared"
        m.save(run)
    return not failed, c.run


def names(m, c):
    """Every DHCP server and HA pair a move can use, for picking from."""
    m.account()
    with plainly(m):
        spaces = mover.space_names(None)
        pairs, hosts = mover.list_ha_groups(None), mover.list_hosts(None)
        hosts_in = {h.get("host"): p.get("name") for p in mover.get_all("/dhcp/ha_group", None, "id,name,hosts")
                    for h in p.get("hosts") or []}
    for kind, row in [("pair", r) for r in pairs] + [("server", r) for r in hosts]:
        nios, pair = row.get("type") == "nios_ddi", hosts_in.get(row["id"], "") if kind == "server" else ""
        line = dict(id=row["id"], name=row.get("name") or "", kind=kind, pair=pair,
                    space=spaces.get(row.get("ip_space"), row.get("ip_space") or ""), target=not nios and not pair)
        if m.JSON_OUT:
            print(m.json.dumps(line))
        else:
            print("%-40s %-8s %-24s %s" % (line["name"], "HA pair" if kind == "pair" else "server", line["space"] or "-",
                                            "NIOS, cannot be moved to" if nios else "in pair " + pair if pair else ""))
    return True, ""
