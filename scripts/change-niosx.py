#!/usr/bin/env python3
"""Plan, apply and undo changes in one Portal account, or compare a site read-only.

zone copies a DNS zone's records to a new name or view in the same account. bulk adds DNS records, address
blocks and reserved addresses from a file in changes/. one supplies a single row directly.
Network uses the same add steps. Lists mark their own entries in descriptions.
All changes plan first. copy and apply only add, and refuse a changed or expired plan (5 minutes). Each object goes into the run record before its create is sent, under a
niosx_change tag only it carries, so clear can find and remove it, newest first.
"""
import argparse, csv, hashlib, io, ipaddress, itertools, json, os, re, secrets, stat, subprocess, sys, time

import portal as shared
import site_end, site_lists, site_move, site_network, site_office, site_retag, site_retire
from portal import DDI, ENV, FINAL, HERE, JSON_OUT, RUNS, Parser, Stop, account, matching, portal, rows, save, say, words

API = sys.modules[__name__]
TAG = "niosx_change"
LIMIT, PLAN_LIFE, SHOWN, MAX_ROWS = 5000, 300, 20, 500
COPIED = ("A", "AAAA", "CNAME", "PTR", "NS", "DNAME", "TXT", "MX", "SRV", "CAA")
ADDED = ("A", "AAAA", "CNAME", "PTR", "TXT", "MX")
KINDS = {"record": "dns/record", "block": "ipam/address_block", "reserve": "ipam/address"}
WORDS = {"ipam/subnet": "Subnets", "ipam/range": "DHCP ranges",
         "dns/record": "DNS records", "ipam/address_block": "Address blocks", "ipam/address": "Reserved addresses"}
DEMO = ""        # the open demo a job belongs to, so that ending the call can undo it
CHANGES = ENV("NIOSX_CHANGES_DIR") or os.path.join(HERE, "changes")
NAME = r"(?=.{1,253}$)[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*\.?"
NOUN = {"office": "branch office", "move": "DHCP move", "retag": "tag change", "retire": "zone retirement", "network": "network", "lists": "list change",
        "zone": "zone copy", "bulk": "bulk run", "one": "single addition"}
EMPTY = {"office": "No branch offices to clear.", "move": "No DHCP moves to clear.", "retag": "No tag changes to clear.", "network": "No networks to clear.", "lists": "No list changes to clear.",
         "zone": "No zone copies to clear.", "bulk": "No bulk runs to clear.", "one": "No single additions to clear."}


# ---- shared by every job ----
def needs_ticket(c):
    """REQUIRE_TICKET=yes in config.env: copy, apply and a real clear need --ticket. Asked before any call."""
    config = ENV("NIOSX_CONFIG") or os.path.join(HERE, "config.env")
    p = subprocess.run(["bash", "-c", '. "$1" >/dev/null 2>&1 || exit 3; printf %s "${REQUIRE_TICKET:-}"',
                        "_", config], capture_output=True, text=True)
    if p.returncode or not os.path.isfile(config):
        raise Stop("Could not read config.env, so nothing was sent. Copy config.env.example and fill it in.")
    if p.stdout.strip().lower() == "yes" and not c.ticket:
        raise Stop("This account needs a ticket number: add --ticket REF. Nothing was sent.")


def user_tags(tags):
    """The tags a person put on, without the ones that say which tool or ticket made it."""
    return {k: v for k, v in (tags or {}).items() if k not in ("change_ref", "made_by")
            and not k.startswith(("niosx_", "bloxsmith_")) and not (k == "managed_by" and v == "bloxsmith")}


def digest(*what):
    return hashlib.sha256(json.dumps(what, sort_keys=True).encode()).hexdigest()[:16]


def keep_plan(job, acct, state):
    """Saved for 5 minutes, used once. The check is new for every plan; state is the sum of what it read."""
    check = secrets.token_hex(8)
    try:
        os.makedirs(os.path.join(RUNS, "plans"), mode=0o700, exist_ok=True)
        with open(os.path.join(RUNS, "plans", check + ".json"), "w") as f:
            json.dump({"job": job, "account": acct, "at": time.time(), "state": state}, f)
    except OSError as e:
        raise Stop("Could not save the plan (%s)." % e.strerror)
    FINAL["check"] = check
    return check


def use_plan(job, c, acct, state):
    path = os.path.join(RUNS, "plans", c.check + ".json")
    try:
        with open(path) as f:
            p = json.load(f)
        os.remove(path)                     # once only, whatever happens next
        fresh = time.time() - float(p["at"]) <= PLAN_LIFE
        if p["job"] != job or not p["state"]:
            raise KeyError
    except (OSError, ValueError, KeyError, TypeError):
        raise Stop("No plan has the check %s. Run plan again and use the check it prints." % c.check)
    if not fresh:
        raise Stop("That plan is more than 5 minutes old. Run plan again.")
    if p["account"] != acct:
        raise Stop("That plan was made on a different account than this API key is on. Nothing was changed.")
    if state != p["state"]:
        raise Stop("Something changed since the plan, so nothing was changed. Run plan again.")


def new_run(job, name, region, acct, ticket, **more):
    run = dict({"run": "%s-%s-%s" % (job, time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(2)), "job": job,
                "name": name, "region": region, "account": acct, "ticket": ticket, "status": "building", "created": time.time(),
                "made": []}, **more)
    if DEMO:
        run["demo"] = DEMO
    save(run)
    return run


def make(run, step, kind, text, body, ticket):
    """One create: on record first, under its own tag, then its id. Stops on a refusal or an unclear answer."""
    entry = {"step": step, "kind": kind, "mark": "%s-%d" % (run["run"], len(run["made"])), "text": text, "id": ""}
    tags = dict(body.get("tags") or {}, **{TAG: entry["mark"]})
    if ticket:
        tags["change_ref"] = ticket
    run["made"].append(entry)
    save(run)                               # on record before the create is sent
    code, data = portal("POST", DDI + kind, dict(body, tags=tags))
    oid = (data.get("result") or {}).get("id")
    if 400 <= code < 500:                   # a plain refusal: it was not made
        run["made"].remove(entry)
        save(run)
        why = next((e.get("message") for e in data.get("error") or [] if isinstance(e, dict)), "") or ""
        raise Stop(text + (" is already there, so it was left alone." if code == 409 else
                           " was refused by the Portal (%d%s)." % (code, ": " + str(why)[:200] if why else "")))
    if code not in (200, 201) or not oid:
        raise Stop("%s got no clear answer from the Portal (%s). Undo will look for it." % (text, code or "none"))
    entry["id"] = oid
    save(run)
    return oid


def progress(step, label, done, total):
    if done % 25 == 0 or done == total:
        say(step, "start", "%s: %d of %d" % (label, done, total))


def listed(lines):
    """Plan lines, numbered when they will happen. The first 20 left-alone lines, then a count."""
    alone = [l for l in lines if l[1] == "skip"]
    lines = [l for l in lines if l[1] != "skip"] + alone[:SHOWN]
    if len(alone) > SHOWN:
        lines.append((alone[0][0], "skip", "and %d more" % (len(alone) - SHOWN)))
    n = 0
    for step, state, text in lines:
        if JSON_OUT:
            say(step, state, text)
        else:
            n += state == "ok"
            print(("  %d. " % n if state == "ok" else "  -  ") + text)


def clear(c):
    if not c.dry_run:
        needs_ticket(c)
    if c.job == "lists":
        return site_lists.clear(API, c)
    if c.job == "retag":
        return site_retag.clear(API, c)
    if c.job == "move":
        return site_move.clear(API, c)
    if c.job == "zone":
        run = shared.load(c.run, "zone")
        if run.get("job") == "retire":
            return site_retire.clear(c, run)
        if run.get("job") == "zone" and run.get("source_id") and run["status"] != "cleared":
            site_retire.protect(run)
    return shared.clear(c, c.job, TAG, NOUN[c.job], c.ticket or "")


def status(c):
    return shared.status(c, c.job, EMPTY[c.job])


# ---- zone ----
def view_id(name):
    found = rows("the DNS views", DDI + "dns/view", _filter='name=="%s"' % name)
    if len(found) != 1:
        raise Stop("DNS view %s was not found." % name if not found else "%d DNS views are named %s." % (
            len(found), name))
    return found[0]["id"]


def zone_in(fqdn, view, what):
    found = rows("the DNS zones", DDI + "dns/auth_zone", _filter='fqdn=="%s" and view=="%s"' % (fqdn, view))
    if len(found) > 1:
        raise Stop("%d DNS zones match %s in that view, so none was picked." % (len(found), fqdn))
    if found and found[0].get("primary_type") != "cloud":
        raise Stop("%s is not a primary cloud zone, so it cannot be %s." % (fqdn, what))
    return found[0] if found else None


def data_of(r):
    """A record's data. The Portal raises a zone's SOA serial by itself seconds after a change, so that is left out."""
    data = r.get("rdata") or {}
    return {k: v for k, v in data.items() if k != "serial"} if (r.get("type") or "").upper() == "SOA" else data


def raw_records(zone, fqdn, backup=False):
    """Every record of a zone, page by page until an empty page. A read that is not complete stops it."""
    try:
        fields = {} if backup else dict(_fields="id,name_in_zone,type,rdata,ttl,comment,tags,disabled")
        found = shared.every("the records of " + fqdn, DDI + "dns/record", most=LIMIT,
                             _filter='zone=="%s"' % zone, **fields)
    except Stop as e:
        raise Stop("%s Nothing is copied until every record can be read." % e)
    if len(found) > LIMIT:
        raise Stop("%s has more than 5,000 records. Copy up to 5,000 at a time." % fqdn)
    return found


def records(zone, fqdn, found=None):
    if found is None:
        found = raw_records(zone, fqdn)
    return sorted(({"id": r.get("id"), "name": (r.get("name_in_zone") or "@").lower(),
                    "type": (r.get("type") or "").upper(), "rdata": data_of(r), "ttl": r.get("ttl"),
                    "comment": r.get("comment") or "", "disabled": bool(r.get("disabled")),
                    "tags": user_tags(r.get("tags"))} for r in found), key=lambda r: r["id"] or "")


def norm(k, v):
    """One field of record data, as the Portal compares it: host names without case or a final dot."""
    if k == "address":
        try:
            return str(ipaddress.ip_address(str(v).strip()))
        except ValueError:
            return v
    if k in ("cname", "dname", "exchange", "target"):
        return str(v).strip().rstrip(".").lower()
    return v


def same(a, b):
    """Same data, TTL, on or off, comment and the person's tags."""
    if a["rdata"].keys() != b["rdata"].keys():
        return False
    return all(a[k] == b[k] for k in ("ttl", "disabled", "comment", "tags")) and all(
        norm(k, v) == norm(k, b["rdata"].get(k)) for k, v in a["rdata"].items())


def compare(src, dst):
    """Per type: to copy, already there, left alone. Then what to copy, what is left, what cannot be copied."""
    kinds, todo, left, skipped, used = {}, [], [], [], set()
    for r in src:
        if r["type"] == "SOA" or r["type"] == "NS" and r["name"] == "@":
            continue                        # the zone it goes to has its own
        if r["type"] not in COPIED or not r["rdata"]:
            skipped.append(r)
            continue
        count = kinds.setdefault(r["type"], [0, 0, 0])
        twins = [i for i, d in enumerate(dst) if (d["name"], d["type"]) == (r["name"], r["type"])]
        match = next((i for i in twins if i not in used and same(r, dst[i])), None)
        if match is not None:
            used.add(match)
            count[1] += 1
        elif twins:
            count[2] += 1
            left.append(r)
        else:
            count[0] += 1
            todo.append(r)
    return kinds, sorted(todo, key=lambda r: r["type"]), left, skipped


def where(c):
    return "%s in view %s" % (c.to_zone, c.to_view or c.view)


def full(name, zone):
    return zone if name == "@" else "%s.%s" % (name, zone)


def survey(c):
    """Everything plan and copy read. Writes nothing."""
    s = {"account": account()}
    s["from_view"], s["to_view"] = view_id(c.view), view_id(c.to_view or c.view)
    if (c.zone, s["from_view"]) == (c.to_zone, s["to_view"]):
        raise Stop("That is the same zone. Give the copy another name, or another view.")
    s["src"] = zone_in(c.zone, s["from_view"], "copied")
    if not s["src"]:
        raise Stop("DNS zone %s was not found in view %s." % (c.zone, c.view))
    s["dst"] = zone_in(c.to_zone, s["to_view"], "copied into")
    s["a"] = records(s["src"]["id"], c.zone)
    s["b"] = records(s["dst"]["id"], c.to_zone) if s["dst"] else []
    s["kinds"], s["todo"], s["left"], s["skipped"] = compare(s["a"], s["b"])
    s["state"] = digest(s["account"], c.zone, c.view, c.to_zone, c.to_view or c.view, s["from_view"],
                        s["to_view"], s["src"]["id"], s["a"],
                        s["dst"] and s["dst"]["id"], s["b"])
    return s


def zone_plan(c):
    s = survey(c)
    lines = [("zone", "skip" if s["dst"] and JSON_OUT else "ok", ("DNS zone %s is already there: records are added "
                                                                 "to it" if s["dst"] else "DNS zone %s will be made")
              % where(c))]
    if JSON_OUT:                            # every write the copy makes; text shows a line per type instead
        lines += [("record", "ok", "Adds %s %s %s" % (r["type"], full(r["name"], c.to_zone), " ".join(
            str(v) for v in r["rdata"].values()))) for r in s["todo"]]
    for t, (n, there, alone) in sorted(s["kinds"].items()):
        lines.append(("record", "ok" if n and not JSON_OUT else "skip", "%s: %d to copy%s%s" % (
            t, n, ", %d already there" % there if there else "", ", %d left alone" % alone if alone else "")))
    lines += [("record", "skip", "Left alone: %s %s is already there with different data"
               % (r["type"], full(r["name"], c.to_zone))) for r in s["left"]]
    lines += [("record", "skip", "Not copied: %s %s, a type that cannot be copied"
               % (r["type"], full(r["name"], c.zone))) for r in s["skipped"]]
    lines.append(("zone", "skip", "Not copied: the zone's SOA, its own name servers, DNSSEC, primaries, access "
                  "rules and name server groups. The zone it goes to keeps its own."))
    listed(lines)
    check = keep_plan("zone", s["account"], s["state"])
    if not JSON_OUT:
        print("Copy it within 5 minutes with: ./niosx zone copy --zone %s --view %s --to-zone %s --to-view %s "
              "--check %s" % (c.zone, c.view, c.to_zone, c.to_view or c.view, check))
    return True, ""


def zone_copy(c):
    needs_ticket(c)
    s = survey(c)
    use_plan("zone", c, s["account"], s["state"])
    run = new_run("zone", c.to_zone, c.to_view or c.view, s["account"], c.ticket or "",
                  source="%s in view %s" % (c.zone, c.view), source_id=s["src"]["id"],
                  source_view=s["from_view"], dest_view=s["to_view"],
                  omitted=next(("%s %s" % (r["type"], full(r["name"], c.zone))
                                for r in s["left"] + s["skipped"]), ""))
    step = "zone"
    try:
        if s["dst"]:
            zone = s["dst"]["id"]
        else:
            say(step, "start", "DNS zone " + where(c))
            zone = make(run, step, "dns/auth_zone", "DNS zone " + where(c),
                        {"fqdn": c.to_zone, "view": s["to_view"], "primary_type": "cloud"}, c.ticket)
            say(step, "ok", "DNS zone " + where(c), zone)
        run["dest_id"] = zone
        step, copied = "record", []
        for t, group in itertools.groupby(s["todo"], key=lambda r: r["type"]):
            group = list(group)
            for n, r in enumerate(group, 1):
                body = {"zone": zone, "name_in_zone": "" if r["name"] == "@" else r["name"], "type": t,
                        "rdata": r["rdata"], "disabled": r["disabled"], "comment": r["comment"], "tags": r["tags"]}
                if r["ttl"] is not None:
                    body["ttl"] = r["ttl"]
                copied.append((make(run, step, "dns/record", "%s %s" % (t, full(r["name"], c.to_zone)), body,
                                    c.ticket), r))
                progress(step, t, n, len(group))
            say(step, "ok", "%s: %d copied" % (t, len(group)))
        for r in s["left"][:SHOWN]:
            say(step, "skip", "Left alone: %s %s is already there with different data"
                % (r["type"], full(r["name"], c.to_zone)))
        step = "verify"
        say(step, "start", "Reading both zones back")
        if digest(records(s["src"]["id"], c.zone)) != digest(s["a"]):
            raise Stop("%s changed during the copy, so the copy cannot be checked." % c.zone)
        back = records(zone, c.to_zone)
        held = {r["id"]: r for r in back}
        wrong = [r for oid, r in copied if oid not in held or not same(r, held[oid])     # held is this zone only
                 or (held[oid]["name"], held[oid]["type"]) != (r["name"], r["type"])]
        if wrong:
            raise Stop("Read back: %d of the records this copy made are missing or differ from the original, "
                       "first %s %s." % (len(wrong), wrong[0]["type"], full(wrong[0]["name"], c.to_zone)))
        missing = compare(s["a"], back)[1]
        if missing:
            raise Stop("Read back: %d records are not in %s." % (len(missing), c.to_zone))
        say(step, "ok", "Read back: every record that could be copied is in " + where(c)
            + ". To disable or delete the old zone, first run ./niosx zone retire-plan --run "
            + run["run"] + " --action disable (or use delete).")
        run["status"] = "built"
    except (Exception, KeyboardInterrupt) as e:
        say(step, "fail", words(e))
        run["status"] = "partial"
    save(run)
    ok = run["status"] == "built"
    if not JSON_OUT:
        print(("Copied to %s. Undo it with" if ok else "Stopped. Undo what this copy to %s made with")
              % where(c) + ": ./niosx zone clear --run " + run["run"])
    return ok, run["run"]


# ---- bulk ----
def value_of(rtype, value):
    """The record's data from the file's value, or ValueError."""
    if rtype in ("A", "AAAA"):
        ip = ipaddress.ip_address(value.replace("%", " "))         # no scope, as in fe80::1%eth0
        if ip.version != (4 if rtype == "A" else 6):
            raise ValueError
        return {"address": str(ip)}
    if rtype in ("CNAME", "PTR") and re.fullmatch(NAME, value):
        return {"cname" if rtype == "CNAME" else "dname": value}
    pref, host = (value.split(None, 1) + ["", ""])[:2]
    if rtype == "MX" and pref.isdigit() and int(pref) <= 65535 and re.fullmatch(NAME, host.strip()):
        return {"preference": int(pref), "exchange": host.strip()}
    if rtype == "TXT" and 0 < len(value) <= 255:
        return {"text": value}
    raise ValueError


def one(what, path, name, field="name"):
    found = rows("the %ss" % what, DDI + path, _filter='%s=="%s"' % (field, name))
    if len(found) != 1:
        raise ValueError("%s %s was not found" % (what, name) if not found else
                         "%d %ss are named %s" % (len(found), what, name))
    return found[0]


def at_name(zone, place, name, seen):
    """For many names in one zone, index one bounded survey. Never use a partial index."""
    key = ("records", place)
    if key not in seen and place in seen["many"]:
        index = None
        page = shared.every("the records", DDI + "dns/record", most=LIMIT, _filter='zone=="%s"' % zone)
        if len(page) <= LIMIT:
            index = {}
            for r in page:
                owner = (r.get("name_in_zone") or "").lower()
                if owner in seen["many"][place]:
                    index.setdefault(owner, []).append(r)
        seen[key] = index
    if seen.get(key) is None:
        return shared.every("the records", DDI + "dns/record", _filter='zone=="%s" and name_in_zone=="%s"'
                            % (zone, name))
    return seen[key].get(name, [])


def item(row, seen, reads):
    """One row of the file: plain words, the kind to create, its body, what makes it the same as another, and
    the name it takes in a zone. What it read goes in reads, for the plan's state."""
    if len(row) != 5:
        raise ValueError("it needs 5 fields: kind,where,name,type,value")
    kind, place, name, rtype, value = (x.strip() for x in row)
    kind, rtype = kind.lower(), rtype.upper()
    if not re.fullmatch(r'[^"\\\x00-\x1f]{1,253}', place) or re.search(r"[\x00-\x1f]", name + (
            value.replace("\t", " ", 1) if kind == "record" and rtype == "MX" else value)):
        raise ValueError("where is empty, or a field has a quote in where, a backslash in where, or a control "
                         "character (a tab only between an MX preference and host)")
    if kind == "record":
        if rtype not in ADDED:
            raise ValueError("type must be one of " + ", ".join(ADDED))
        if not re.fullmatch(r"@?|(\*\.)?[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*", name):
            raise ValueError("name %s is not a name in a zone" % name)
        try:
            data = value_of(rtype, value)
        except ValueError:
            raise ValueError("value %s is not a valid %s value" % (value, rtype))
        if ("zone", place) not in seen:
            seen["zone", place] = one("DNS zone", "dns/auth_zone", place.lower().rstrip("."), "fqdn")
        zone, name = seen["zone", place], name.lower().lstrip("@")
        if zone.get("primary_type") != "cloud":
            raise ValueError("%s is not a primary cloud zone" % place)
        there = at_name(zone["id"], place, name, seen)
        reads.append([[data_of(r)] + [r.get(k) for k in ("id", "type", "ttl", "comment", "disabled", "tags")]
                      if r.get("type") == "SOA" else r for r in there])
        if any(r.get("type") == rtype and all(norm(k, v) == norm(k, (r.get("rdata") or {}).get(k))
                                              for k, v in data.items()) for r in there):
            raise ValueError("it is already there")
        old = [", ".join(str(v) for v in (r.get("rdata") or {}).values()) for r in there if r.get("type") == rtype]
        if old and rtype in ("A", "AAAA"):
            seen.setdefault("notes", []).append("%s already points to %s. This adds one more address, so both will answer." % (
                full(name or "@", place.rstrip(".")), " and ".join(old)))
        if there and (rtype == "CNAME" or any(r.get("type") == "CNAME" for r in there)):
            raise ValueError("a CNAME must be the only record at its name, and %s already has %s" % (
                full(name or "@", place.rstrip(".")), " and ".join(sorted({r.get("type") or "?" for r in there}))))
        body = {"zone": zone["id"], "name_in_zone": name, "type": rtype, "rdata": data}
        return ("%s %s -> %s" % (rtype, full(name or "@", place.rstrip(".")), value), "dns/record", body,
                (zone["id"], name, rtype, json.dumps({k: norm(k, v) for k, v in data.items()}, sort_keys=True)),
                (zone["id"], name))
    if kind not in ("block", "reserve"):
        raise ValueError("kind must be record, block or reserve")
    if rtype:
        raise ValueError("leave type empty for a " + kind)
    if ("space", place) not in seen:
        seen["space", place] = one("IP space", "ipam/ip_space", place)
    space = seen["space", place]["id"]
    try:
        net = ipaddress.ip_network(value) if kind == "block" else ipaddress.ip_address(value)
    except ValueError:
        raise ValueError("value %s is not %s" % (value, "a network such as 198.51.100.0/24" if kind == "block"
                                                 else "an address such as 198.51.100.10"))
    if kind == "block":
        address = str(net.network_address)
        there = [r for r in rows("the address blocks", DDI + "ipam/address_block",
                                 _filter='space=="%s" and address=="%s"' % (space, address))
                 if r.get("cidr") == net.prefixlen]
        body, text = {"address": address, "cidr": net.prefixlen, "space": space}, "Address block %s in %s" % (net, place)
        if name:
            body["name"] = name
    else:
        if ("subnets", space) not in seen:       # the Portal keeps a reserved address only inside a subnet
            seen["subnets", space] = shared.every("the networks in " + place, DDI + "ipam/subnet",
                                                  _filter='space=="%s"' % space, _fields="id,address,cidr")
            reads.append(seen["subnets", space])
        if not any(net in ipaddress.ip_network("%s/%s" % (s.get("address"), s.get("cidr")), strict=False)
                   for s in seen["subnets", space] if s.get("address") and s.get("cidr") is not None):
            raise ValueError("%s is in no network (subnet) in %s; the Portal reserves an address only inside one"
                             % (net, place))
        there = rows("the addresses", DDI + "ipam/address", _filter='space=="%s" and address=="%s"' % (space, net))
        body, text = {"address": str(net), "space": space}, "Reserved address %s in %s" % (net, place)
        if name:
            body["comment"] = name
    reads.append(there)
    if there:
        raise ValueError("it is already there")
    return text, KINDS[kind], body, (space, kind, str(net)), None


def file_rows(c):
    try:
        fd = os.open(os.path.join(CHANGES, c.file), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        if not stat.S_ISREG(os.fstat(fd).st_mode):     # a link or anything but a plain file is refused
            os.close(fd)
            raise OSError(0, "not a plain file")
        with os.fdopen(fd, newline="") as f:
            text = f.read()
        table = list(csv.reader(io.StringIO(text)))
    except (OSError, csv.Error, UnicodeDecodeError) as e:
        raise Stop("Could not read changes/%s (%s)." % (c.file, getattr(e, "strerror", None) or e))
    if not table or [h.strip().lower() for h in table[0]] != ["kind", "where", "name", "type", "value"]:
        raise Stop("changes/%s must start with the line: kind,where,name,type,value" % c.file)
    table = [(n, r) for n, r in enumerate(table[1:], 2) if any(x.strip() for x in r)]
    if not table or len(table) > MAX_ROWS:
        raise Stop("changes/%s has %d rows. Add 1 to %d at a time." % (c.file, len(table), MAX_ROWS))
    return text, table


def bulk_survey(c):
    """Check every row against the Portal. One bad row fails the plan."""
    if c.job == "one":
        text = [c.kind, c.where, c.name, c.type, c.value]
        table = [(1, text)]
    else:
        text, table = file_rows(c)
    s = {"account": account(), "items": []}
    bad, seen, keys, names, reads = [], {}, {}, {}, []
    by_zone = {}
    for _, row in table:
        if len(row) == 5 and row[0].strip().lower() == "record":
            by_zone.setdefault(row[1].strip(), set()).add(row[2].strip().lower().lstrip("@"))
    seen["many"] = {place: names for place, names in by_zone.items() if len(names) >= 10}
    for n, row in table:
        try:
            text_, kind, body, same_as, at = item(row, seen, reads)
        except ValueError as e:
            bad.append((n, "%s." % e))
            continue
        if same_as in keys:
            bad.append((n, "the same as row %d." % keys[same_as]))
            continue
        if at in names and "CNAME" in (body["type"], names[at][1]):
            bad.append((n, "the same name as row %d, and a CNAME must be the only record at its name." % names[at][0]))
            continue
        keys[same_as] = n
        if at:
            names.setdefault(at, (n, body["type"]))
        s["items"].append((text_, kind, body))
    same_fault = {}
    for n, why in bad:                      # one line per fault, not one per row
        same_fault.setdefault(why, []).append(n)
    for why, at in list(same_fault.items())[:SHOWN]:
        say("row", "fail", "%s: %s" % (spans(at), why))
    if bad:
        raise Stop("%d of %d rows cannot be added, so nothing will be. Fix %s and plan again."
                   % (len(bad), len(table), "them" if len(bad) > 1 else "it"))
    s["state"], s["notes"] = digest(s["account"], c.file, text, s["items"], reads), seen.get("notes", [])
    return s


def spans(numbers):
    """[2, 3, 4, 7] is Rows 2 to 4, 7."""
    parts = []
    for n in numbers:
        if parts and parts[-1][1] == n - 1:
            parts[-1][1] = n
        else:
            parts.append([n, n])
    return "Row%s %s" % ("s" if len(numbers) > 1 else "", ", ".join(
        str(a) if a == b else "%d to %d" % (a, b) for a, b in parts))


def survey_additions(c):
    if c.job == "network":
        return site_network.network_survey(API, c)
    return bulk_survey(c)


def counts(items):
    return [(WORDS[kind], sum(1 for i in items if i[1] == kind)) for kind in (*KINDS.values(), "ipam/subnet", "ipam/range")
            if any(i[1] == kind for i in items)]


def bulk_plan(c):
    s = survey_additions(c)
    listed([("add", "ok", "Adds " + i[0]) for i in s["items"]] + [("note", "skip", n) for n in s.get("notes", [])])
    check = keep_plan(c.job, s["account"], s["state"])
    if not JSON_OUT and c.job in ("one", "network"):
        print("Within 5 minutes, repeat the command with apply instead of plan and add --check " + check)
    elif not JSON_OUT:
        print("Add it within 5 minutes with: ./niosx bulk apply --file %s --check %s" % (c.file, check))
    return True, ""


def bulk_apply(c):
    needs_ticket(c)
    s = survey_additions(c)
    use_plan(c.job, c, s["account"], s["state"])
    name = c.name if c.job == "network" else c.file
    if c.job == "one":
        label, kind, body = s["items"][0]
        name = label
        if kind == "dns/record":
            name = body["type"] + " record " + full(body["name_in_zone"] or "@", c.where.strip().rstrip("."))
    run = new_run(c.job, name, "", s["account"], c.ticket or "")
    try:
        for n, (text, kind, body) in enumerate(s["items"], 1):
            make(run, "add", kind, text, body, c.ticket)
            progress("add", "Added", n, len(s["items"]))
        for w in counts(s["items"]):
            say("add", "ok", "%s: %d added" % w)
        run["status"] = "built"
    except (Exception, KeyboardInterrupt) as e:
        say("add", "fail", words(e))
        run["status"] = "partial"
    save(run)
    ok = run["status"] == "built"
    if not JSON_OUT:
        print(("Added. Undo it with" if ok else "Stopped. Undo what this run added with")
              + ": ./niosx " + c.job + " clear --run " + run["run"])
    return ok, run["run"]


def recorded(owner):
    return site_end.recorded(owner)


def runs(c):
    """Run ids end in a local timestamp and random suffix, including older demos."""
    entries = []
    for filename in os.listdir(RUNS) if os.path.isdir(RUNS) else []:
        if not filename.endswith(".json"):
            continue
        try:
            run = shared.load(filename[:-5])
            if run["status"] == "cleared":
                continue
            job = run.get("job", "demo")
            if run["run"] != filename[:-5] or job not in (*NOUN, "demo"):
                raise ValueError
            stamp = time.strptime(run["run"][-20:-5], "%Y%m%d-%H%M%S")
            what = "copy of " + run["source"].split(" in view ")[0] if job == "zone" else run["name"]
            created = float(run.get("created", time.mktime(stamp)))
            entry = dict(job=job, run=run["run"], made=len(run["made"]), when=time.strftime("%Y-%m-%d %H:%M:%S", stamp),
                         what=what, at=int(created), call=run.get("demo", ""), state=run["status"],
                         text=site_end.describe(run), space=run.get("space", ""), zone=run.get("zone", ""),
                         block=run.get("block", ""), server=run.get("server", ""))
            if run.get("lesson"):
                entry["lesson"] = True
            entries.append((created, entry))
        except (Stop, KeyError, ValueError, TypeError, AttributeError, OverflowError):
            FINAL["text"] = "Some run records could not be read. The list may be incomplete."
    if not JSON_OUT and "text" in FINAL:
        print(FINAL["text"])
    for _, entry in sorted(entries, key=lambda pair: pair[0], reverse=True):
        print(json.dumps(entry) if JSON_OUT else "{when}  {job}  {what}  ({made})  {run}".format(**entry))
    return True, ""


# ---- arguments ----
def zone_name(value):
    if not re.fullmatch(NAME, value):
        raise argparse.ArgumentTypeError("use a zone name such as example.com")
    return value.lower().rstrip(".")


def parse():
    p = Parser(prog="./niosx", description="Change many things in one Portal account, and clear exactly what "
               "a run added. Start with plan.")
    jobs = p.add_subparsers(dest="job", required=True)
    run_id = matching(r"[a-z0-9-]+", "use the run id that copy or apply printed")
    view = matching(r"[A-Za-z0-9_.-]{1,64}", "use a DNS view name such as default")
    ticket = matching(r"[A-Za-z0-9_-]{1,64}", "use 1 to 64 letters, digits, - or _")
    zone = jobs.add_parser("zone", help="copy a DNS zone inside this account").add_subparsers(dest="cmd",
                                                                                               required=True)
    for cmd, about in (("plan", "list what copy would add, and add nothing"),
                       ("copy", "add the records the plan listed")):
        s = zone.add_parser(cmd, help=about)
        s.add_argument("--zone", required=True, type=zone_name, help="the zone to copy, such as example.com")
        s.add_argument("--view", default="default", type=view, help="its DNS view (default: default)")
        s.add_argument("--to-zone", required=True, type=zone_name, help="the name of the copy")
        s.add_argument("--to-view", type=view, help="the DNS view of the copy (default: the same view)")
        if cmd == "copy":
            s.add_argument("--check", required=True, type=matching(r"[0-9a-f]{16}", "use the check plan printed"))
            s.add_argument("--ticket", type=ticket, help="ticket number, saved as the change_ref tag")
    for cmd in ("retire-plan", "retire"):
        s = zone.add_parser(cmd, help="check or retire the original zone after a copy", allow_abbrev=False)
        s.add_argument("--run", required=True, type=run_id)
        s.add_argument("--action", required=True, choices=("disable", "delete"))
        if cmd == "retire":
            s.add_argument("--word", required=True)
            s.add_argument("--check", required=True, type=matching(r"[0-9a-f]{16}", "use the check plan printed"))
            s.add_argument("--ticket", type=ticket)
    bulk = jobs.add_parser("bulk", help="add many from a file in changes/").add_subparsers(dest="cmd",
                                                                                            required=True)
    single = jobs.add_parser("one", help="add one record, reservation or block").add_subparsers(
        dest="cmd", required=True)
    for cmd, about in (("plan", "check every row and list what apply would add, and add nothing"),
                       ("apply", "add the rows the plan listed")):
        s = bulk.add_parser(cmd, help=about)
        s.add_argument("--file", required=True, help="a file in changes/, columns kind,where,name,type,value",
                       type=matching(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,60}[.]csv", "use a file name in changes/, "
                                     "such as new-names.csv"))
        row = single.add_parser(cmd)
        row.set_defaults(file=None)
        row.add_argument("--kind", required=True, choices=tuple(KINDS))
        row.add_argument("--where", required=True, help="zone or IP space")
        row.add_argument("--name", required=True, help="record name, block name or reservation comment")
        row.add_argument("--type", default="", help="DNS record type")
        row.add_argument("--value", required=True)
        if cmd == "apply":
            for parser in (s, row):
                parser.add_argument("--check", required=True, type=matching(r"[0-9a-f]{16}", "use the check plan printed"))
                parser.add_argument("--ticket", type=ticket, help="ticket number, saved as the change_ref tag")
    additions = {}
    for name, module in (("office", site_office), ("network", site_network), ("lists", site_lists), ("retag", site_retag), ("move", site_move)):
        actions = jobs.add_parser(name).add_subparsers(dest="cmd", required=True)
        additions[name] = actions
        module.arguments(actions.add_parser("plan"))
        apply = actions.add_parser("apply")
        module.arguments(apply)
        apply.add_argument("--check", required=True, type=matching(r"[0-9a-f]{16}", "use the check plan printed"))
        apply.add_argument("--ticket", type=ticket)
    for cmd in ("read", "plan", "apply"):
        lesson = additions["network"].add_parser("lesson-" + cmd)
        lesson.set_defaults(cmd=cmd, lesson=True)
        lesson.add_argument("--demo", type=run_id, required=True)
        lesson.add_argument("--attempt")
        if cmd != "read":
            lesson.add_argument("--direction", choices=("prepare", "forward", "back"), required=True)
            lesson.add_argument("--first")
            lesson.add_argument("--second")
        if cmd == "apply":
            lesson.add_argument("--ticket", type=ticket)
            lesson.add_argument("--check", required=True, type=matching(r"[0-9a-f]{16}", "use the plan check"))
    additions["office"].choices["plan"].add_argument("--before-host", action="store_true", help=argparse.SUPPRESS)
    additions["move"].add_parser("names", help="the DHCP servers and HA pairs you can name in --from and --to")
    diff = jobs.add_parser("compare", help="compare a site with its template without changing it")
    diff.set_defaults(cmd="compare")
    diff.add_argument("--space", required=True)
    diff.add_argument("--template")
    diff.add_argument("--json", action="store_true")
    history = jobs.add_parser("runs", help="list all runs not cleared yet")
    history.set_defaults(cmd="runs")
    history.add_argument("--json", action="store_true", help="one JSON object per line")
    last = jobs.add_parser("end", help="undo every job of one demo, then the demo itself")
    last.set_defaults(cmd="end")
    last.add_argument("--run", required=True, type=run_id, help="the demo's run id")
    last.add_argument("--dry-run", action="store_true", help="show what would go, undo nothing")
    last.add_argument("--check", help="the check the dry run gave: stop if anything changed since")
    last.add_argument("--ticket", type=ticket, help="ticket number, saved in the run records")
    last.add_argument("--json", action="store_true", help="one JSON object per line")
    for job in (zone, bulk, single, *additions.values()):
        for cmd in {"copy", "retire", "apply"} & set(job.choices):
            job.choices[cmd].add_argument("--demo", type=run_id, help="run id of the demo it belongs to")
        s = job.add_parser("clear", help="remove what one run added, newest first")
        s.add_argument("--run", required=True, type=run_id)
        s.add_argument("--dry-run", action="store_true", help="show what would go, remove nothing")
        if job not in (additions["retag"], additions["move"]):
            s.add_argument("--forget", metavar="MARK", help="drop the one object with this mark from the record, if it "
                           "cannot be found: only when you know its create never landed")
        s.add_argument("--ticket", type=ticket, help="ticket number, saved in the run record")
        job.add_parser("status", help="runs not cleared yet").add_argument("--run", type=run_id)
        for s in job.choices.values():
            s.add_argument("--json", action="store_true", help="one JSON object per line")
    return p.parse_args()


def command(c):
    global DEMO
    DEMO = getattr(c, "demo", None) or ""
    if DEMO and shared.load(DEMO).get("job"):
        raise Stop("--demo takes the run id of a demo.")
    if getattr(c, "lesson", False):
        if c.cmd == "apply":
            needs_ticket(c)
        return site_network.lesson(API, c)
    if (c.job in ("bulk", "zone") and c.cmd in ("plan", "apply", "copy", "clear")
            and ENV("STUB_PORTAL") != "1" and ENV("HUB_DEMO") != "1"):
        shared.session = shared.Session(shared.CSP)
    if c.job == "end":
        if not c.dry_run:
            needs_ticket(c)
        return site_end.end(API, c)
    if c.job == "compare":
        return site_network.compare(API, c)
    if c.cmd in ("retire-plan", "retire"):
        return site_retire.retire(API, c)
    if c.job in ("office", "lists", "retag", "move"):
        module = sys.modules["site_" + c.job]
        if c.cmd == "names":
            return module.names(API, c)
        if c.cmd == "plan":
            return module.plan(API, c)
        if c.cmd == "apply":
            needs_ticket(c)
            return module.apply(API, c)
    return {"runs": runs, "plan": zone_plan if c.job == "zone" else bulk_plan, "copy": zone_copy, "apply": bulk_apply,
            "clear": clear, "status": status}[c.cmd](c)


shared.finish(parse, {cmd: command for cmd in ("read", "plan", "copy", "apply", "clear", "status", "runs", "names", "compare", "retire-plan", "retire", "end")},
              ("copy", "apply", "clear", "retire", "end"),
              "Another build, copy or clear is running. Try again when it finishes.")
