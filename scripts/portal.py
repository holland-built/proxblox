"""What ./niosx demo, zone and bulk share: the Portal call, the account check, the run record and its lock,
clear by recorded id, status, and the final JSON line.

Each object goes into the run record before its create is sent, under a tag only that object carries, and
its id is filled in when the Portal answers. Clear deletes by recorded id, newest first.
"""
import argparse, fcntl, functools, json, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV = os.environ.get
RUNS = ENV("NIOSX_RUNS_DIR") or os.path.expanduser("~/.config/niosx/runs")
CSP = ENV("CSP_URL") or "https://csp.infoblox.com"
DDI = "/api/ddi/v1/"
NEW_KEY = "Get a key under your name > API Keys and save it in terraform/secrets.auto.tfvars."
# What to read before a delete: the kinds that can sit inside, and the field that points back.
INSIDE = {"dns/auth_zone": [("dns/record", "zone")],
          "ipam/address_block": [("ipam/subnet", "parent"), ("ipam/address_block", "parent")],
          "ipam/ip_space": [("ipam/address_block", "space"), ("ipam/subnet", "space")]}
JSON_OUT = "--json" in sys.argv
FINAL = {}      # more fields for the final JSON line, such as a plan's check


class Stop(Exception):
    """A step failed. The text is what the person reads."""


class Usage(Stop):
    """A bad argument: exit 2, as argparse does."""


def words(error):
    return str(error) if isinstance(error, Stop) else "Stopped by an unexpected error: %r" % error


def say(step, state, text, oid=""):
    if JSON_OUT:
        print(json.dumps({"step": step, "state": state, "text": text, "id": oid}), flush=True)
    elif state != "start":
        print("%-6s%s" % ({"ok": "OK", "fail": "FAIL", "skip": "--"}[state], text), flush=True)


# ---- the run record ----
def lock():
    """One build or clear at a time. Returns the held lock, or None when another has it."""
    try:
        os.makedirs(RUNS, mode=0o700, exist_ok=True)
        held = open(os.path.join(RUNS, ".lock"), "w")
    except OSError as e:
        raise Stop("Could not use the run record folder (%s), so nothing was changed." % e.strerror)
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        held.close()
        return None
    return held


def save(run):
    try:
        fd, tmp = tempfile.mkstemp(dir=RUNS)             # its own temp file, private to this user
        with os.fdopen(fd, "w") as f:
            json.dump(run, f, indent=2)
        os.replace(tmp, os.path.join(RUNS, run["run"] + ".json"))
    except OSError as e:
        raise Stop("Could not write the run record (%s), so nothing more was made." % e.strerror)


def load(run_id, cmd="demo"):
    try:
        with open(os.path.join(RUNS, run_id + ".json")) as f:
            run = json.load(f)
        run["made"], run["account"], run["status"]      # a record without these is not one
        return run
    except (OSError, ValueError, KeyError, TypeError):
        raise Stop("No readable run record for %s. List them with: ./niosx %s status" % (run_id, cmd))


# ---- the Portal ----
@functools.lru_cache(None)      # read once: the account check and every later call use this same key
def key():
    try:
        with open(ENV("NIOSX_SECRETS") or os.path.join(HERE, "terraform", "secrets.auto.tfvars")) as f:
            found = re.findall(r'^\s*infoblox_api_key\s*=\s*"(.*)"\s*$', f.read(), re.M)
    except OSError:
        found = []
    k = found[-1] if found else ""
    if not k or k == "REPLACE_WITH_CSP_API_KEY" or k.endswith(".ibjt") or re.search(r'["\\\x00-\x1f]', k):
        raise Stop("No usable Portal API key. " + NEW_KEY)
    return k


def portal(method, path, body=None, **query):
    """One Portal call. The key goes in on stdin, never on the command line."""
    cmd = ["curl", "-q", "-s", "-K", "-", "--connect-timeout", "5", "--max-time", "30", "-w", "\n%{http_code}"]
    if method != "GET":
        cmd += ["-X", method]
    for name, value in query.items():
        cmd += ["-G", "--data-urlencode", "%s=%s" % (name, value)]
    if body is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
    out = subprocess.run(cmd + [CSP + path], input='header = "Authorization: Token %s"\n' % key(),
                         capture_output=True, text=True).stdout
    text, _, code = out.rpartition("\n")
    try:
        data = json.loads(text)
    except ValueError:
        data = {}
    return int(code) if code.isdigit() else 0, data if isinstance(data, dict) else {}


def rows(what, path, **query):
    code, data = portal("GET", path, **query)
    if code != 200:
        raise Stop("Could not read %s (the Portal answered %s)." % (what, code or "nothing"))
    return data.get("results") or []        # nothing matched comes back as a bare {}


def account():
    code, data = portal("GET", "/v2/current_user")
    acct = (data.get("result") or {}).get("account_id")
    if code == 401:
        raise Stop("The Portal rejected the API key. " + NEW_KEY)
    if code != 200 or not acct:
        raise Stop("Could not tell which account this API key is on (the Portal answered %s), "
                   "so nothing was changed." % (code or "nothing"))
    return acct


# ---- clear and status, by run record ----
def strangers(obj, oid, ours):
    """What sits inside this object that the run did not make. A zone's own records are the apex SOA and
    NS the Portal made itself (source SYSTEM only): nothing else, whenever it was added."""
    inside = [r for child, field in INSIDE.get(obj["kind"], [])
              for r in rows("what is inside it", DDI + child, _filter='%s=="%s"' % (field, oid))]
    if obj["kind"] == "dns/auth_zone":      # every zone: read it, then look for zones under it in its view
        code, data = portal("GET", DDI + oid)
        zone = data.get("result") or {}
        if code == 200 and zone.get("fqdn") and zone.get("view"):
            name = zone["fqdn"].rstrip(".")
            inside += [z for z in rows("the zones under it", DDI + "dns/auth_zone",
                                       _filter='fqdn~"%s" and view=="%s"' % (name, zone["view"]))
                       if z.get("fqdn", "").rstrip(".").endswith("." + name)]
        elif code != 404:                   # already gone needs no check; unreadable is not a reason to skip it
            raise Stop("Could not read %s (the Portal answered %s), so it was left alone."
                       % (obj["text"], code or "nothing"))

    def own(r):     # the Portal marks the records a zone makes itself SYSTEM; nobody else can add one
        return not r.get("name_in_zone") and r.get("type") in ("SOA", "NS") and r.get("source") == ["SYSTEM"]
    return [" ".join(filter(None, [r.get("type"), r.get("absolute_name_spec") or r.get("fqdn")
                                   or "%s/%s" % (r.get("address"), r.get("cidr"))])).rstrip(".")
            for r in inside if r.get("id") not in ours and not own(r)]


def clear(c, job=None, tag="niosx_demo", noun="demo", ticket=""):
    """Remove what one run made, newest first. job None is a demo; ticket is saved with the clear."""
    run = load(c.run, job or "demo")
    if run.get("job") != job:
        raise Stop("Run %s is not a %s. Clear it with: ./niosx %s clear --run %s"
                   % (c.run, noun, run.get("job") or "demo", c.run))
    if account() != run["account"]:
        raise Stop("This %s was built on a different account than this API key is on. Nothing was removed." % noun)
    ours = {o["id"] for o in run["made"]}
    left = []
    if not run["made"]:
        say("run", "skip", "Nothing left to remove.")
    elif not c.dry_run:
        run["status"] = "clearing"      # stays so if this stops part way
        if ticket:
            run["clear_ticket"] = ticket
        save(run)
    for obj in reversed(list(run["made"])):         # newest first
        step, text, oid, why = obj["step"], obj["text"], obj["id"], ""
        if not oid:     # its create got no clear answer: look for the tag only it carries
            code, data = portal("GET", DDI + obj["kind"], _tfilter='%s=="%s"' % (tag, obj["mark"]))
            found = data.get("results") or []
            if code != 200 or len(found) > 1:
                why = "%s may be left in the Portal: it could not be looked up (the Portal answered %s)." % (
                    text, code or "nothing")
            elif not found:     # not there now, but a create that timed out can still land: keep it on record
                left.append(text)
                say(step, "fail", "%s may be left in the Portal: its create got no clear answer and there is "
                    "no sign of it yet. Run clear again later." % text)
                continue
            else:
                oid = found[0]["id"]
                ours.add(oid)
        if not why:
            inside = strangers(obj, oid, ours)
            if inside:
                why = "%s holds something this %s did not make: %s. It was left alone." % (
                    text, noun, ", ".join(inside))
        if c.dry_run and not why:
            say(step, "skip", "Would remove " + text, oid)
            continue
        if not why:
            say(step, "start", "Removing " + text, oid)
            code = portal("DELETE", DDI + oid)[0]
            if code not in (200, 204, 404):
                why = "%s was not removed (the Portal answered %s)." % (text, code or "nothing")
        if why:
            say(step, "fail", why + " Nothing older was touched.", oid)
            return False, c.run
        run["made"].remove(obj)
        save(run)
        say(step, "ok", "Removed " + text, oid)
    if not c.dry_run:
        run["status"] = "partial" if left else "cleared"
        save(run)
    return not left, c.run


def status(c, job=None, empty="No demos to clear."):
    """The runs of this job not cleared yet. job None is a demo."""
    ids = [c.run] if c.run else sorted((f[:-5] for f in os.listdir(RUNS) if f.endswith(".json")),
                                       key=lambda i: i[-20:]) if os.path.isdir(RUNS) else []
    idle = lock() if ids else None      # nobody is building or clearing right now
    if idle:
        idle.close()
    shown = 0
    for run_id in ids:
        try:
            r = load(run_id)
        except Stop:
            r = {"run": run_id, "name": "", "region": "", "status": "", "made": []}
        left, state = len(r["made"]), r["status"]
        if state == "cleared" or r.get("job") != job:
            continue
        if state == "built":
            text = "Built, %d to clear" % left
        elif state == "clearing":
            text = "Clear stopped part way, %d left" % left if idle else "Clearing now"
        else:
            state = "partial"
            text = ("Building now" if r["status"] == "building" and not idle else
                    "Stopped part way, %d left to clear" % left if r["status"] else "Run record cannot be read")
        shown += 1
        if JSON_OUT:
            print(json.dumps({"run": r["run"], "name": r["name"], "region": r["region"], "state": state, "text": text}))
            continue
        print("%s  %s, %s: %s" % (r["run"], r["name"], r["region"], text))
        for obj in r["made"] if c.run else []:
            print("      " + obj["text"] + ("" if obj["id"] else " (not confirmed)"))
    if not shown and not JSON_OUT:
        print(empty)
    return True, ""


# ---- arguments and the final line ----
class Parser(argparse.ArgumentParser):
    def error(self, message):       # with --json, a bad argument still ends with the final line
        if JSON_OUT:
            raise Usage(message)
        super().error(message)


def matching(pattern, hint):
    def check(value):
        if not re.fullmatch(pattern, value):
            raise argparse.ArgumentTypeError(hint)
        return value
    return check


def finish(parse, commands, writes, busy):
    """Run one command. Those in writes hold the lock. With --json, always end with the final line."""
    ok, run, code, held = False, "", 1, None
    try:
        c = parse()
        run = c.run if c.cmd == "clear" else ""
        if c.cmd in writes:
            held = lock()
            if not held:
                raise Stop(busy)
        ok, run = commands[c.cmd](c)
    except (Exception, KeyboardInterrupt) as e:
        say("check", "fail", words(e))
        code = 2 if isinstance(e, Usage) else 1
        FINAL.clear()
    if JSON_OUT:
        print(json.dumps(dict({"done": True, "ok": ok, "run": run}, **(FINAL if ok else {}))))
    sys.exit(0 if ok else code)
