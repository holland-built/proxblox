#!/usr/bin/env python3
"""./niosx zone: add many things to one Portal account, and clear exactly what a run added.

zone copies a DNS zone's records to a new name or view in the same account. It plans first and writes
nothing then. copy takes the plan's check, refuses when anything changed since or the plan is more than
5 minutes old, and only adds. Each object goes into the run record before its create is sent, under a
niosx_change tag only it carries, so clear can find and remove it, newest first.
"""
import argparse, hashlib, ipaddress, itertools, json, os, re, secrets, subprocess, time

import portal as shared
from portal import DDI, ENV, FINAL, HERE, JSON_OUT, RUNS, Parser, Stop, account, matching, portal, rows, save, say, words

TAG = "niosx_change"
LIMIT, PAGE, PLAN_LIFE, SHOWN = 5000, 1000, 300, 20
COPIED = ("A", "AAAA", "CNAME", "PTR", "NS", "DNAME", "TXT", "MX", "SRV", "CAA")
NAME = r"(?=.{1,253}$)[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*\.?"
NOUN = {"zone": "zone copy"}
EMPTY = {"zone": "No zone copies to clear."}


# ---- shared by every job ----
def needs_ticket(c):
    """REQUIRE_TICKET=yes in config.env: copy and a real clear need --ticket. Asked before any call is sent."""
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


def keep_plan(job, acct, check):
    """Saved for 5 minutes, used once. The check is the sum of what the plan read."""
    try:
        os.makedirs(os.path.join(RUNS, "plans"), mode=0o700, exist_ok=True)
        with open(os.path.join(RUNS, "plans", check + ".json"), "w") as f:
            json.dump({"job": job, "account": acct, "at": time.time()}, f)
    except OSError as e:
        raise Stop("Could not save the plan (%s)." % e.strerror)
    FINAL["check"] = check


def use_plan(job, c, acct, check):
    path = os.path.join(RUNS, "plans", c.check + ".json")
    try:
        with open(path) as f:
            p = json.load(f)
        os.remove(path)                     # once only, whatever happens next
        fresh = time.time() - float(p["at"]) <= PLAN_LIFE
        if p["job"] != job:
            raise KeyError
    except (OSError, ValueError, KeyError, TypeError):
        raise Stop("No plan has the check %s. Run plan again and use the check it prints." % c.check)
    if not fresh:
        raise Stop("That plan is more than 5 minutes old. Run plan again.")
    if p["account"] != acct:
        raise Stop("That plan was made on a different account than this API key is on. Nothing was changed.")
    if check != c.check:
        raise Stop("Something changed since the plan, so nothing was changed. Run plan again.")


def new_run(job, name, region, acct, ticket, **more):
    run = dict({"run": "%s-%s-%s" % (job, time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(2)), "job": job,
                "name": name, "region": region, "account": acct, "ticket": ticket, "status": "building",
                "made": []}, **more)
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
        raise Stop(text + (" is already there, so it was left alone." if code == 409 else
                           " was refused by the Portal (%d)." % code))
    if code not in (200, 201) or not oid:
        raise Stop("%s got no clear answer from the Portal (%s). Clear will look for it." % (text, code or "none"))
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


def records(zone, fqdn):
    """Every record of a zone, page by page. A read that is not complete stops it."""
    out, seen, offset = [], set(), 0
    while True:
        try:
            page = rows("the records of " + fqdn, DDI + "dns/record", _filter='zone=="%s"' % zone,
                        _order_by="id", _limit=PAGE, _offset=offset, _fields="id,name_in_zone,type,rdata,ttl,"
                        "comment,tags,disabled")
        except Stop as e:
            raise Stop("%s Nothing is copied until every record can be read." % e)
        for r in page:
            if r.get("id") in seen:
                raise Stop("%s changed while it was read. Run plan again." % fqdn)
            seen.add(r.get("id"))
            out.append({"id": r.get("id"), "name": (r.get("name_in_zone") or "@").lower(),
                        "type": (r.get("type") or "").upper(), "rdata": r.get("rdata") or {}, "ttl": r.get("ttl"),
                        "comment": r.get("comment") or "", "disabled": bool(r.get("disabled")),
                        "tags": user_tags(r.get("tags"))})
        if len(out) > LIMIT:
            raise Stop("%s has more than 5,000 records. Copy up to 5,000 at a time." % fqdn)
        if len(page) < PAGE:
            return sorted(out, key=lambda r: r["id"] or "")
        offset += PAGE


def same(a, b):
    """Same data, TTL, on or off, comment and the person's tags. Host names ignore case and a final dot."""
    def norm(k, v):
        if k == "address":
            try:
                return str(ipaddress.ip_address(str(v).strip()))
            except ValueError:
                return v
        if k in ("cname", "dname", "exchange", "target"):
            return str(v).strip().rstrip(".").lower()
        return int(v) if isinstance(v, float) and v == int(v) else v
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
        raise Stop("That is the same zone. Give a different --to-zone or --to-view.")
    s["src"] = zone_in(c.zone, s["from_view"], "copied")
    if not s["src"]:
        raise Stop("DNS zone %s was not found in view %s." % (c.zone, c.view))
    s["dst"] = zone_in(c.to_zone, s["to_view"], "copied into")
    s["a"] = records(s["src"]["id"], c.zone)
    s["b"] = records(s["dst"]["id"], c.to_zone) if s["dst"] else []
    s["kinds"], s["todo"], s["left"], s["skipped"] = compare(s["a"], s["b"])
    s["check"] = digest(s["account"], c.zone, c.view, c.to_zone, c.to_view or c.view, s["src"]["id"], s["a"],
                        s["dst"] and s["dst"]["id"], s["b"])
    return s


def zone_plan(c):
    s = survey(c)
    lines = [("zone", "ok", ("DNS zone %s is already there: records are added to it" if s["dst"] else
                             "DNS zone %s will be made") % where(c))]
    for t, (n, there, alone) in sorted(s["kinds"].items()):
        lines.append(("record", "ok" if n else "skip", "%s: %d to copy%s%s" % (
            t, n, ", %d already there" % there if there else "", ", %d left alone" % alone if alone else "")))
    lines += [("record", "skip", "Left alone: %s %s is already there with different data"
               % (r["type"], full(r["name"], c.to_zone))) for r in s["left"]]
    lines += [("record", "skip", "Not copied: %s %s, a type that cannot be copied"
               % (r["type"], full(r["name"], c.zone))) for r in s["skipped"]]
    lines.append(("zone", "skip", "Not copied: the zone's SOA, its own name servers, DNSSEC, primaries, access "
                  "rules and name server groups. The zone it goes to keeps its own."))
    listed(lines)
    keep_plan("zone", s["account"], s["check"])
    if not JSON_OUT:
        print("Copy it within 5 minutes with: ./niosx zone copy --zone %s --view %s --to-zone %s --to-view %s "
              "--check %s" % (c.zone, c.view, c.to_zone, c.to_view or c.view, s["check"]))
    return True, ""


def zone_copy(c):
    needs_ticket(c)
    s = survey(c)
    use_plan("zone", c, s["account"], s["check"])
    run = new_run("zone", c.to_zone, c.to_view or c.view, s["account"], c.ticket or "",
                  source="%s in view %s" % (c.zone, c.view))
    step = "zone"
    try:
        if s["dst"]:
            zone = s["dst"]["id"]
        else:
            say(step, "start", "DNS zone " + where(c))
            zone = make(run, step, "dns/auth_zone", "DNS zone " + where(c),
                        {"fqdn": c.to_zone, "view": s["to_view"], "primary_type": "cloud"}, c.ticket)
            say(step, "ok", "DNS zone " + where(c), zone)
        step = "record"
        for t, group in itertools.groupby(s["todo"], key=lambda r: r["type"]):
            group = list(group)
            for n, r in enumerate(group, 1):
                body = {"zone": zone, "name_in_zone": "" if r["name"] == "@" else r["name"], "type": t,
                        "rdata": r["rdata"], "disabled": r["disabled"], "comment": r["comment"], "tags": r["tags"]}
                if r["ttl"] is not None:
                    body["ttl"] = r["ttl"]
                make(run, step, "dns/record", "%s %s" % (t, full(r["name"], c.to_zone)), body, c.ticket)
                progress(step, t, n, len(group))
            say(step, "ok", "%s: %d copied" % (t, len(group)))
        for r in s["left"][:SHOWN]:
            say(step, "skip", "Left alone: %s %s is already there with different data"
                % (r["type"], full(r["name"], c.to_zone)))
        step = "verify"
        say(step, "start", "Reading both zones back")
        if digest(records(s["src"]["id"], c.zone)) != digest(s["a"]):
            raise Stop("%s changed during the copy, so the copy cannot be checked." % c.zone)
        missing = compare(s["a"], records(zone, c.to_zone))[1]
        if missing:
            raise Stop("Read back: %d records are not in %s." % (len(missing), c.to_zone))
        say(step, "ok", "Read back: every record that could be copied is in " + where(c))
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


# ---- arguments ----
def zone_name(value):
    if not re.fullmatch(NAME, value):
        raise argparse.ArgumentTypeError("use a zone name such as example.com")
    return value.lower().rstrip(".")


def parse():
    p = Parser(prog="./niosx", description="Change many things in one Portal account, and clear exactly what "
               "a run added. Start with plan.")
    jobs = p.add_subparsers(dest="job", required=True)
    run_id = matching(r"[a-z0-9-]+", "use the run id that copy printed")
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
    for job in (zone,):
        s = job.add_parser("clear", help="remove what one run added, newest first")
        s.add_argument("--run", required=True, type=run_id)
        s.add_argument("--dry-run", action="store_true", help="show what would go, remove nothing")
        s.add_argument("--ticket", type=ticket, help="ticket number, saved in the run record")
        job.add_parser("status", help="runs not cleared yet").add_argument("--run", type=run_id)
        for s in job.choices.values():
            s.add_argument("--json", action="store_true", help="one JSON object per line")
    return p.parse_args()


def command(c):
    return {"plan": zone_plan, "copy": zone_copy, "clear": clear, "status": status}[c.cmd](c)


shared.finish(parse, {cmd: command for cmd in ("plan", "copy", "clear", "status")}, ("copy", "clear"),
              "Another build, copy or clear is running. Try again when it finishes.")
