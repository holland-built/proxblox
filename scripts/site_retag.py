"""Change one user tag on selected address blocks. Undo by id and current value."""
import ipaddress
import re

KIND = "ipam/address_block"


def arguments(parser):
    parser.add_argument("--space", required=True, help="IP space name")
    parser.add_argument("--tag", required=True, help="tag to set")
    parser.add_argument("--value", required=True, help="new tag value")
    parser.add_argument("--where-tag", help="only blocks with this tag and --where-value")
    parser.add_argument("--where-value", help="exact value of --where-tag")
    parser.add_argument("--under", help="only blocks inside this network, such as 192.0.2.0/24")


def validate_tag(tag, value):
    for field in (tag, value):
        if not isinstance(field, str) or not field.strip() or len(field) > 255 or not field.isprintable():
            raise ValueError("Give each tag and value 1 to 255 printable characters.")


def writable(tag, value):
    validate_tag(tag, value)
    if tag.strip().lower().startswith("niosx_") or tag.strip().lower() == "change_ref":
        raise ValueError("Tags starting with niosx_ and change_ref cannot be changed.")


def validate(space, tag, value, where_tag=None, where_value=None, under=None):
    if not isinstance(space, str) or not space.strip() or not re.fullmatch(r'[^"\\\x00-\x1f]{1,253}', space):
        raise ValueError("Give an IP space name without quotes, backslashes or control characters.")
    if (where_tag is None) != (where_value is None):
        raise ValueError("Give --where-tag and --where-value together.")
    if where_tag is None and under is None:
        raise ValueError("Choose blocks with --where-tag and --where-value, --under, or both.")
    writable(tag, value)
    if where_tag is not None:
        validate_tag(where_tag, where_value)
    if under is not None:
        try:
            if not isinstance(under, str) or not re.fullmatch(r"[0-9a-fA-F:.]+/[0-9]{1,3}", under):
                raise ValueError
            return ipaddress.ip_network(under)
        except ValueError:
            raise ValueError("Use the first address and size for --under, such as 192.0.2.0/24.")


def match(m, c, row, space, under):
    try:
        net = ipaddress.ip_network("%s/%s" % (row["address"], row["cidr"]))
    except (KeyError, ValueError):
        raise m.Stop("Could not read an address block in " + c.space)
    tags = row.get("tags") or {}
    if (row.get("space") != space or c.where_tag and tags.get(c.where_tag) != c.where_value
            or under and (net.version != under.version or not net.subnet_of(under))):
        return None
    old = tags.get(c.tag)
    if c.tag in tags and not isinstance(old, str):
        raise m.Stop("Could not read the old value of " + c.tag)
    return dict(id=row["id"], old=old, text="%s  %s: %s -> %s" % (
        net, c.tag, "(absent)" if old is None else repr(old), repr(c.value)))


def survey(m, c):
    args = (c.space, c.tag, c.value, c.where_tag, c.where_value, c.under)
    try:
        under = validate(*args)
    except ValueError as error:
        raise m.Stop(str(error))
    acct = m.account()
    space = m.site_network.space_named(c.space)["id"]
    entries = []
    for row in m.shared.every("address blocks", m.DDI + KIND, _filter='space=="%s"' % space,
                              _fields="id,space,address,cidr,tags"):
        entry = match(m, c, row, space, under)
        if entry:
            entries.append(entry)
            if len(entries) > m.MAX_ROWS:
                raise m.Stop("More than %d blocks match. Choose a smaller set." % m.MAX_ROWS)
    return acct, space, under, entries, m.digest(args, space, entries)


def plan(m, c):
    acct, _, _, entries, state = survey(m, c)
    skipped = 0
    for entry in entries:
        same = entry["old"] == c.value
        skipped += same
        m.say("retag", "skip" if same else "ok", entry["text"] + (" (already set)" if same else ""), entry["id"])
    m.say("count", "skip", "Matching blocks: %d, %d to change, %d already set." % (
        len(entries), len(entries) - skipped, skipped))
    check = m.keep_plan(c.job, acct, state)
    if not m.JSON_OUT and len(entries) != skipped:
        print("Within 5 minutes, repeat the command with apply instead of plan and add --check " + check)
    return True, ""


def read(m, oid):
    if not isinstance(oid, str) or not re.fullmatch(KIND + "/[a-zA-Z0-9_-]+", oid):
        raise m.Stop("Invalid address block ID.")
    code, data = m.portal("GET", m.DDI + oid, _fields="id,space,address,cidr,tags")
    if code == 404:
        return None
    row = data.get("result")
    if code != 200 or not isinstance(row, dict) or row.get("id") != oid:
        raise m.Stop("Could not verify address block " + oid)
    return row


def patch(m, row, tag, value):
    # PATCH replaces the tag map. Always start with the individual block just read.
    tags = dict(row.get("tags") or {})
    if value is None:
        tags.pop(tag)
    else:
        tags[tag] = value
    oid = row["id"]
    code, _ = m.portal("PATCH", m.DDI + oid, {"tags": tags})
    if code not in (200, 204):
        raise m.Stop("The Portal did not confirm the change to %s (%s)." % (oid, code or "no reply"))
    after = read(m, oid)
    if not after or (after.get("tags") or {}) != tags:
        raise m.Stop("The tags on %s differ from what was sent." % oid)


def apply(m, c):
    acct, space, under, entries, state = survey(m, c)
    m.use_plan(c.job, c, acct, state)
    if all(entry["old"] == c.value for entry in entries):
        m.say("retag", "skip", "No blocks need changing.")
        return True, ""
    run = m.new_run(c.job, c.space, c.tag, acct, c.ticket or "", tag=c.tag, value=c.value)
    try:
        for entry in entries:
            if entry["old"] == c.value:
                continue
            row = read(m, entry["id"])
            if not row or match(m, c, row, space, under) != entry:
                raise m.Stop("A block changed during this run. Stopped before changing " + entry["text"])
            run["made"].append(entry)
            m.save(run)
            patch(m, row, c.tag, c.value)
            m.say("retag", "ok", entry["text"], entry["id"])
        run["status"] = "built"
    except (Exception, KeyboardInterrupt) as error:
        run["status"] = "partial"
        m.say("retag", "fail", m.words(error))
    m.save(run)
    if not m.JSON_OUT:
        print("Undo with: ./niosx retag clear --run " + run["run"])
    return run["status"] == "built", run["run"]


def clear(m, c):
    run = m.shared.load(c.run, "retag")
    if run.get("job") != "retag" or run["run"] != c.run or m.account() != run["account"]:
        raise m.Stop("This is not a retag run on this account.")
    tag = run["tag"]
    try:
        writable(tag, run["value"])
    except ValueError:
        raise m.Stop("Cannot verify this run's tag. Nothing was changed.")
    if not c.dry_run:
        run.update(status="clearing", clear_ticket=c.ticket or "")
        m.save(run)
    for entry in reversed(run["made"]):
        oid = entry["id"]
        row = read(m, oid)
        if not row or (row.get("tags") or {}).get(tag) != run["value"]:
            why = "Block gone" if not row else "Tag changed"
            m.say("retag", "skip", why + ", left alone: " + entry["text"], oid)
        else:
            if not c.dry_run:
                patch(m, row, tag, entry["old"])
            m.say("retag", "skip" if c.dry_run else "ok",
                  ("Would undo " if c.dry_run else "Undid ") + entry["text"], oid)
        if not c.dry_run:
            run["made"].pop()
            m.save(run)
    if not c.dry_run:
        run["status"] = "cleared"
        m.save(run)
    return True, c.run
