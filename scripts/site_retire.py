"""Retire the original of a verified zone copy. Undo turns a disabled zone on again.
A deleted one can be restored from the Portal's recycle bin."""
import json
import os
import re

from portal import DDI, JSON_OUT, RUNS, Stop, account, every, load, portal, save, say, words


def read(oid, name, view):
    if not re.fullmatch(r"dns/auth_zone/[A-Za-z0-9_-]+", oid):
        raise Stop("The copy has no usable zone ID.")
    code, data = portal("GET", DDI + oid)
    zone = data.get("result") or {}
    if (code != 200 or zone.get("id") != oid or zone.get("view") != view
            or zone.get("fqdn", "").lower().rstrip(".") != name or zone.get("primary_type") != "cloud"):
        raise Stop("Could not confirm that %s is still the same zone in the same view." % name)
    return zone


def original(copy):
    return read(copy["source_id"], copy["source"].split(" in view ")[0], copy["source_view"])


def protect(copy):
    if account() != copy["account"]:
        raise Stop("This copy belongs to a different account.")
    # Several runs can add to the same destination, including a copy that added nothing.
    check_original(copy)
    for filename in os.listdir(RUNS):
        if filename.startswith("retire-") and filename.endswith(".json"):
            other = load(filename[:-5], "zone")
            if (other.get("job") == "retire" and other["account"] == copy["account"] and other["copy"] != copy["run"]
                    and other["dest_id"] == copy.get("dest_id")
                    and (other["action"] == "delete" or other["status"] != "cleared")):
                check_original(load(other["copy"], "zone"))


def check_original(copy):
    if copy.get("deleted"):
        raise Stop("The old zone was deleted, so Proxblox keeps this copy. If you restored the old zone, remove the copy in the Portal.")
    if copy.get("source_undone"):       # it was part of a demo that has been undone
        return
    if original(copy).get("disabled"):
        raise Stop("Turn the old zone back on before you undo this copy.")


def survey(m, c):
    copy = load(c.run, "zone")
    if (copy.get("job") != "zone" or copy["run"] != c.run or copy["status"] != "built"
            or not copy.get("source_id") or not copy.get("dest_id") or copy["source_id"] == copy["dest_id"]):
        raise Stop("Use a finished zone copy that recorded both zone IDs.")
    if account() != copy["account"]:
        raise Stop("This copy belongs to a different account.")
    src = original(copy)
    dst = read(copy["dest_id"], copy["name"], copy["dest_view"])
    if dst.get("disabled"):
        raise Stop("The new zone is disabled. Turn it on first.")
    if c.action == "disable" and src.get("disabled"):
        raise Stop("The old zone is already disabled.")
    name = src["fqdn"].rstrip(".").lower()
    raw = m.raw_records(src["id"], name, backup=c.action == "delete")
    a = m.records(src["id"], name, raw)
    b = m.records(dst["id"], copy["name"])
    _, missing, left, skipped = m.compare(a, b)
    if missing or left:
        r = (missing or left)[0]
        raise Stop("%s %s is missing or different in the copy." % (r["type"], m.full(r["name"], name)))
    if c.action == "delete":
        if copy.get("omitted"):
            raise Stop("The copy skipped or left alone " + copy["omitted"] + ".")
        if skipped:
            raise Stop("Cannot copy %s %s." % (skipped[0]["type"], m.full(skipped[0]["name"], name)))
        own = [r for r in raw if r.get("type") == "NS" and not r.get("name_in_zone") and r.get("source") not in (None, ["SYSTEM"])]
        if own:
            raise Stop("The old zone has %d name server records of its own that the copy does not have." % len(own))
        if (any(src.get(k) for k in ("dnssec_enabled", "dnssec_signed", "signed", "is_signed"))
                or str(src.get("dnssec_status")).lower() == "signed"):
            raise Stop("The old zone is signed.")
        for zone in every("child zones", DDI + "dns/auth_zone", _filter='view=="%s"' % src["view"]):
            if zone["fqdn"].lower().rstrip(".").endswith("." + name):
                raise Stop("The old zone has a child zone: " + zone["fqdn"])
    notes = []
    if skipped:
        notes.append("Not in the copy: %d records, the first is %s %s." % (
            len(skipped), skipped[0]["type"], m.full(skipped[0]["name"], name)))
    for r in b:
        for key in ("cname", "dname", "exchange", "target"):
            host = m.norm(key, r["rdata"].get(key) or "")
            if ("." + host).endswith("." + name) and not ("." + host).endswith("." + copy["name"]):
                notes.append("%s in the copy still points to %s, in the old zone." % (m.full(r["name"], copy["name"]), host))
    return copy, src, raw, notes, m.digest(c.run, c.action, src, dst, a, b)


def switch(zone, disabled):
    oid = zone["id"]
    code, _ = portal("PATCH", DDI + oid, {"disabled": disabled})
    if code not in (200, 204) or read(oid, zone["fqdn"].lower().rstrip("."), zone["view"]).get("disabled") is not disabled:
        raise Stop("Could not confirm the change. Check %s in the Portal." % zone["fqdn"])


def retire(m, c):
    if c.cmd == "retire":
        if c.word != c.action:
            raise Stop("Type %s exactly after --word. Nothing was sent." % c.action)
        m.needs_ticket(c)
    copy, src, raw, notes, state = survey(m, c)
    delete = c.action == "delete"
    label = c.action.capitalize() + " " + copy["source"]
    if c.cmd == "retire-plan":
        say("retire", "ok", label + (" and its %d records. Undo cannot bring it back, but you can restore it in the Portal, under System > Recycle Bin, for up to 30 days." % len(raw)
                                      if delete else ". Undo turns it back on."))
        for note in notes[:5] + (["%d more records point to the old zone." % (len(notes) - 5)] if len(notes) > 5 else []):
            say("note", "skip", note)
        check = m.keep_plan("retire", copy["account"], state)
        say("confirm", "skip", "Type %s exactly to confirm within 5 minutes." % c.action)
        if not JSON_OUT:
            print("./niosx zone retire --run %s --action %s --check %s --word" % (c.run, c.action, check))
        return True, ""
    m.use_plan("retire", c, copy["account"], state)
    oid = src["id"]
    run = m.new_run("retire", label, "", copy["account"], c.ticket or "", action=c.action, copy=c.run, dest_id=copy["dest_id"],
                    made=[dict(id=oid, text=label)])
    try:
        if delete:
            backup = os.path.join(RUNS, run["run"] + ".records")
            with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                json.dump(raw, f, indent=2)
            say("backup", "ok", "Saved %d records in %s." % (len(raw), os.path.basename(backup)))
            query = {"version": src["version"]} if src.get("version") is not None else {}
            code, _ = portal("DELETE", DDI + oid, **query)
            if code not in (200, 204) or portal("GET", DDI + oid)[0] != 404:
                raise Stop("Deletion was not confirmed. Check %s in the Portal before doing anything else."
                           % copy["source"])
            copy["deleted"] = run["run"]
            save(copy)
            run["status"] = "cleared"  # no undo to offer
            say("retire", "ok", "Deleted " + copy["source"] + ". To get it back, open System > Recycle Bin in the Portal within 30 days.")
        else:
            switch(src, True)
            say("retire", "ok", "Old zone disabled. Turn it on with ./niosx zone clear --run " + run["run"])
            run["status"] = "built"
    except (Exception, KeyboardInterrupt) as error:
        run["status"] = "partial"
        say("retire", "fail", words(error))
    save(run)
    return run["status"] != "partial", run["run"]


def clear(c, run):
    if run["run"] != c.run or run["action"] != "disable" or c.forget:
        raise Stop("Undo cannot bring back a deleted zone. Restore it in the Portal, under System > Recycle Bin.")
    if not run["made"]:
        return True, c.run
    copy = load(run["copy"], "zone")
    if run["account"] != account() or copy["account"] != run["account"] or copy["source_id"] != run["made"][0]["id"]:
        raise Stop("Could not verify this zone and account.")
    zone = original(copy)
    off = zone.get("disabled") is True      # on again already: a lost reply, or somebody turned it on in the Portal
    if c.dry_run:
        say("retire", "skip", ("Would turn on " if off else "Already on: ") + copy["source"])
    else:
        run.update(status="clearing", clear_ticket=c.ticket or "")
        save(run)
        if off:
            switch(zone, False)
        run.update(status="cleared", made=[])
        save(run)
        say("retire", "ok", ("Turned on " if off else "Already on: ") + copy["source"])
    return True, c.run
