"""Owner-scoped custom lists. A policy decides whether its list blocks or allows."""
import re
import secrets

URL = "/api/atcfw/v1/named_lists"
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DOMAIN = re.compile(rf"{LABEL}(?:\.{LABEL})*\.[a-z][a-z0-9-]*[a-z0-9]")


def arguments(parser):
    parser.add_argument("--name", required=True, help="list name after the OWNER- prefix")
    parser.add_argument("--action", required=True, choices=("block", "allow"))
    parser.add_argument("--domains", required=True, help="domains separated by commas or spaces")


def domains(m, value):
    names = sorted({word.lower().removesuffix(".") for word in re.split(r"[,\s]+", value) if word})
    if not 1 <= len(names) <= m.MAX_ROWS:
        raise m.Stop("Give 1 to %d domains." % m.MAX_ROWS)
    for name in names:
        if len(name) > 253 or not DOMAIN.fullmatch(name) or len(name.split(".")[-1]) > 63:
            raise m.Stop("Give domain names like example.com, without https:// or paths.")
    return names


def find(m, name):
    # The Portal does not support filtering named lists by name.
    rows = m.shared.every("website lists", URL, _fields="id,name,type,policies")
    found = [r for r in rows if r["name"].lower() == name.lower()]
    if len(found) > 1:
        raise m.Stop("Cannot identify one list safely. Nothing was changed.")
    return str(found[0]["id"]) if found else ""


def read(m, oid, name):
    if not re.fullmatch("[1-9][0-9]*", oid):
        raise m.Stop("Invalid list ID.")
    code, data = m.portal("GET", URL + "/" + oid)
    if code == 404:
        return None
    row = data.get("results")
    if (code != 200 or not isinstance(row, dict) or str(row.get("id")) != oid
            or row.get("type") != "custom_list" or row.get("name") != name):
        raise m.Stop("Could not verify the custom list. It was left alone.")
    return row


def contents(m, row):
    # The description distinguishes a later re-add of the same domain from ours.
    items = row.get("items_described") or []
    have = {i["item"].lower().rstrip("."): i.get("description") for i in items}
    if (len(have) != len(items) or row.get("item_count", len(have)) != len(have)
            or ("items" in row and {d.lower().rstrip(".") for d in row["items"]} != set(have))
            or not any(k in row for k in ("items_described", "items", "item_count"))):
        raise m.Stop("Cannot verify all the list entries. Nothing was removed.")
    return have


def marker(run):
    return "Proxblox %s %s niosx_change=%s" % (run["action"], run["nonce"], run["run"])


def verify(m, row, name, acct, action):
    # A name or even a copied description alone is never proof of ownership.
    creator = (row.get("description") or "").split("niosx_change=")[-1]
    if not re.fullmatch(r"lists-\d{8}-\d{6}-[a-f0-9]{4}", creator):
        raise m.Stop("This list was not made by Proxblox. Pick another name.")
    record = m.shared.load(creator, "lists")
    if (record["account"] != acct or record.get("job") != "lists" or record["name"] != name
            or not record.get("created_list") or record["action"] != action or record["run"] != creator
            or not record["made"] or record["made"][0]["id"] != str(row["id"])
            or row["description"] != marker(record)):
        raise m.Stop("Cannot verify who made this list or its action. Pick another name.")


def survey(m, c):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", c.name):
        raise m.Stop("Use a short list name starting with a letter or digit.")
    name = m.shared.owner() + "-" + c.name
    wanted = domains(m, c.domains)
    acct = m.account()
    oid = find(m, name)
    row = read(m, oid, name) if oid else {}
    if oid:
        if not row:
            raise m.Stop("The list disappeared. Plan again.")
        verify(m, row, name, acct, c.action)
    have = contents(m, row) if oid else {}
    add = [d for d in wanted if d not in have]
    return acct, name, oid, row.get("description"), add, m.digest(name, c.action, wanted, row)


def plan(m, c):
    acct, name, oid, _, add, state = survey(m, c)
    if not add:
        raise m.Stop("All these domains are already on the list.")
    m.listed([("list", "ok", ("Use" if oid else "Create") + " the %s list %s" % (c.action, name))]
             + [("add", "ok", "Add " + d) for d in add])
    m.say("policy", "skip", "Only a linked policy can %s sites. Policies stay unchanged." % c.action)
    check = m.keep_plan(c.job, acct, state)
    if not m.JSON_OUT:
        print("Within 5 minutes, repeat the command with apply instead of plan and add --check " + check)
    return True, ""


def apply(m, c):
    acct, name, oid, description, add, state = survey(m, c)
    m.use_plan(c.job, c, acct, state)
    run = m.new_run(c.job, name, "", acct, c.ticket or "", created_list=not oid, action=c.action,
                    nonce=secrets.token_hex(12))
    mark = marker(run)
    entry = dict(id=oid, text="%s (%d domain%s)" % (name, len(add), "" if len(add) == 1 else "s"), added=add,
                 description=description or mark, confirmed=False)
    run["made"].append(entry)
    m.save(run)
    items = [dict(item=d, description=mark) for d in add]
    try:
        if oid:
            code, data = m.portal("PATCH", URL + "/" + oid + "/items", {"inserted_items_described": items})
        else:
            code, data = m.portal("POST", URL, dict(name=name, type="custom_list", description=mark,
                                                    items_described=items))
            oid = str(((data or {}).get("results") or {}).get("id", ""))
        if 400 <= code < 500:
            run["made"].clear()
            errors = (data or {}).get("error") if isinstance(data, dict) else None
            why = next((e.get("message") for e in errors or [] if isinstance(e, dict)), "") or ""
            raise m.Stop("The Portal refused the list change (%d%s)." % (code, ": " + str(why)[:200] if why else ""))
        if code not in (200, 201, 204) or not re.fullmatch("[1-9][0-9]*", oid):
            raise m.Stop("No clear answer from the Portal. Clear will check the list.")
        entry["id"] = oid
        m.save(run)
        row = read(m, oid, name)
        if not row or row.get("description") != entry["description"]:
            raise m.Stop("Could not confirm the list after saving.")
        have = contents(m, row)
        if any(have.get(d) != mark for d in add):
            raise m.Stop("Could not confirm every domain after saving.")
        entry["confirmed"] = True
        run["status"] = "built"
        m.say("list", "ok", "Added %d domains to %s. Policies unchanged." % (len(add), name), oid)
    except (Exception, KeyboardInterrupt) as error:
        run["status"] = "partial"
        m.say("list", "fail", m.words(error))
    m.save(run)
    if not m.JSON_OUT and run["made"]:
        print("Undo with: ./niosx lists clear --run " + run["run"])
    return run["status"] == "built", run["run"]


def clear(m, c):
    run = m.shared.load(c.run, "lists")
    if run.get("job") != "lists" or run["run"] != c.run or m.account() != run["account"]:
        raise m.Stop("This is not a lists run on this account.")
    name = run["name"]
    if not name.startswith(m.shared.owner() + "-"):
        raise m.Stop("This list belongs to another owner.")
    if c.forget and (c.forget != run["run"] or not run["made"] or run["made"][0]["confirmed"]):
        raise m.Stop("No unconfirmed list change has that mark.")
    if run["made"]:
        entry, = run["made"]
        oid = entry["id"] or find(m, name)
        row = read(m, oid, name) if oid else None
        if c.forget:
            if row and (run["created_list"] or row.get("description") != entry["description"]
                        or marker(run) in contents(m, row).values()):
                raise m.Stop("Cannot rule out this change. The run was kept.")
            if not c.dry_run:
                run.update(made=[], status="cleared", clear_ticket=c.ticket or "")
                m.save(run)
            m.say("list", "skip" if c.dry_run else "ok",
                  ("Would forget" if c.dry_run else "Forgot") + " the unconfirmed change. No list was changed.")
            return True, c.run
        lost = [dict(text="list " + name, mark=run["run"])]
        missing = ("The change was not confirmed. Check again later. Only if you know it never landed, "
                   "repeat clear with --forget " + run["run"])
        if not row and not entry["confirmed"]:
            m.FINAL["unconfirmed"] = lost
            raise m.Stop(missing)
        if row:
            if row.get("description") != entry["description"]:
                raise m.Stop("The list's ownership changed. It was left alone.")
            if not run["created_list"]:
                verify(m, row, name, run["account"], run["action"])
            have = contents(m, row)
            remove = [d for d in entry["added"] if have.get(d) == marker(run)]
            if run["created_list"]:
                if set(have) != set(remove) or row.get("policies") != []:
                    raise m.Stop("The list has other entries or linked policies. It was left alone.")
                text = "list " + name
            else:
                if not remove and not entry["confirmed"]:
                    m.FINAL["unconfirmed"] = lost
                    raise m.Stop(missing)
                text = "%d domains from %s" % (len(remove), name)
            if c.dry_run:
                m.say("list", "skip", "Would remove " + text)
                return True, c.run
            run["status"] = "clearing"
            run["clear_ticket"] = c.ticket or ""
            m.save(run)
            path = URL + "/" + oid
            if run["created_list"]:
                code, _ = m.portal("DELETE", path)
            elif remove:
                code, _ = m.portal("PATCH", path + "/items",
                                   {"deleted_items_described": [{"item": d} for d in remove]})
            else:
                code = 200
            if code not in (200, 204, 404):
                raise m.Stop("The Portal did not confirm removal. Try clear again.")
            after = read(m, oid, name)
            if after and (run["created_list"] or set(remove).intersection(contents(m, after))):
                raise m.Stop("The Portal still shows the change. Try clear again.")
            m.say("list", "ok", "Removed " + text)
    if not c.dry_run:
        run["made"].clear()
        run["status"] = "cleared"
        m.save(run)
    return True, c.run
