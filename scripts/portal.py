"""What ./niosx demo, zone and bulk share: the Portal call, the account check, the run record and its lock,
clear by recorded id, status, and the final JSON line.

Each object goes into the run record before its create is sent, under a tag only that object carries, and
its id is filled in when the Portal answers. Clear deletes by recorded id, newest first.
"""
import email.utils, http.client, time, urllib.parse
import argparse, fcntl, functools, hashlib, ipaddress, json, os, re, signal, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV = os.environ.get
RUNS = ENV("NIOSX_RUNS_DIR") or os.path.expanduser("~/.config/niosx/runs")
CSP = ENV("CSP_URL") or "https://csp.infoblox.com"
DDI = "/api/ddi/v1/"
NEW_KEY = "Get a key under your name > API Keys and save it in terraform/secrets.auto.tfvars."
# What to read before a delete: the kinds that can sit inside, and the field that points back.
INSIDE = {"dns/auth_zone": [("dns/record", "zone")],
          "ipam/address_block": [("ipam/subnet", "parent"), ("ipam/address_block", "parent"), ("ipam/address", "parent")],
          "ipam/subnet": [("ipam/address", "parent"), ("ipam/range", "parent")],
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
    # A Hub stop can wait for this one create. Keep its answer before exiting so clear has the id.
    building = ENV("NIOSX_KEY_HASH") and run["status"] == "building"
    pending = building and run["made"] and not run["made"][-1]["id"]
    if pending:
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    try:
        fd, tmp = tempfile.mkstemp(dir=RUNS)             # its own temp file, private to this user
        with os.fdopen(fd, "w") as f:
            json.dump(run, f, indent=2)
        os.replace(tmp, os.path.join(RUNS, run["run"] + ".json"))
        if building and not pending:
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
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
    k = read_key(ENV("NIOSX_KEY_FILE"))
    expected = ENV("NIOSX_KEY_HASH")
    if expected and hashlib.sha256(k.encode()).hexdigest() != expected:
        raise Stop("The Portal key changed. Plan again.")
    return k


def read_key(mounted):
    try:
        if mounted:
            with open(mounted) as f:
                k = f.read().rstrip("\n")
        else:
            with open(ENV("NIOSX_SECRETS") or os.path.join(HERE, "terraform", "secrets.auto.tfvars")) as f:
                found = re.findall(r'^\s*infoblox_api_key\s*=\s*"(.*)"\s*$', f.read(), re.M)
            k = found[-1] if found else ""
    except (OSError, UnicodeError):
        k = ""
    if not k or k == "REPLACE_WITH_CSP_API_KEY" or k.endswith(".ibjt") or re.search(r'["\\\x00-\x1f]', k):
        raise Stop("No usable Portal API key. " + NEW_KEY)
    return k


class Session:
    """One CLI job, one outstanding request. Never resend a write, even on a stale socket."""

    def __init__(self, url):
        target = urllib.parse.urlsplit(url)
        if target.scheme != "https" or not target.hostname or target.username is not None:
            raise Stop("Use an HTTPS Portal address.")
        self.prefix = target.path.rstrip("/")
        self.conn = http.client.HTTPSConnection(target.hostname, target.port, timeout=5)

    def request(self, method, path, body, token, query):
        url = self.prefix + path + ("?" + urllib.parse.urlencode(query) if query else "")
        headers = {"Authorization": "Token " + token}
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body)
        for attempt in range(3):
            delay = None
            try:
                if self.conn.sock is None:
                    self.conn.connect()
                    self.conn.sock.settimeout(30)
                self.conn.request(method, url, body, headers)
                response = self.conn.getresponse()
                code = response.status
                delay = response.getheader("Retry-After")
                raw = response.read()
                text = raw.decode(errors="replace" if code >= 400 else "strict").replace(token, "[redacted]")
            except (OSError, ValueError, http.client.HTTPException):
                self.conn.close()
                code, text = 0, ""
            if method != "GET" or attempt == 2 or not (code in (0, 429) or 500 <= code < 600):
                return code, text
            seconds = retry_delay(delay, attempt)
            if seconds > 60:
                raise Stop("The Portal asked for a wait longer than a minute. Try again later.")
            if seconds > 5:
                say("retry", "start", "Waiting %.0f seconds before trying the Portal again." % seconds)
            time.sleep(seconds)


def retry_delay(value, attempt):
    if value:
        if value.isdecimal():
            return int(value.lstrip("0")[:3] or "0")  # three significant digits already exceed one minute
        try:
            return max(0, email.utils.parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            pass
    return 2 ** attempt


session = None


def call(method, path, body=None, *, credential=None, **query):
    """One Portal call: the code and the text of the answer. The key stays off the command line."""
    if ENV("HUB_DEMO") == "1":
        import practice
        code, data = practice.request(method, path, body, query)
        return code, json.dumps(data)
    if session is not None:
        return session.request(method, path, body, credential or key(), query)
    cmd = ["curl", "-q", "-s", "-K", "-", "--connect-timeout", "5", "--max-time", "30", "-w", "\n%{http_code}"]
    if method != "GET":
        cmd += ["-X", method]
    for name, value in query.items():
        cmd += ["-G", "--data-urlencode", "%s=%s" % (name, value)]
    if body is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
    out = subprocess.run(cmd + [CSP + path], input='header = "Authorization: Token %s"\n' % (credential or key()),
                         capture_output=True, text=True).stdout
    text, _, code = out.rpartition("\n")
    return int(code) if code.isdigit() else 0, text


def portal(method, path, body=None, **query):
    code, text = call(method, path, body, **query)
    try:
        data = json.loads(text)
    except ValueError:
        data = {}
    return code, data if isinstance(data, dict) else {}


def rows(what, path, **query):
    """One page of a list. An answer that is not a list is not taken as an empty one."""
    code, text = call("GET", path, **query)
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    found = data.get("results") if isinstance(data, dict) else None
    if code != 200 or not (isinstance(found, list) or data == {}):     # nothing matched comes back as a bare {}
        raise Stop("Could not read %s (the Portal answered %s)." % (
            what, code if code != 200 else "with something that is not a list") if code else "nothing")
    return found or []


def every(what, path, most=None, **query):
    """A whole list, page by page in id order. Only an empty page ends it: a short one may be the Portal's cap."""
    out, seen = [], set()
    while True:
        page = rows(what, path, _order_by="id", _limit=1000, _offset=len(out), **query)
        if not page or most is not None and len(out) > most:
            return out
        for r in page:
            if r.get("id") in seen:
                raise Stop("%s changed while it was read. Try again." % what[0].upper() + what[1:])
            seen.add(r.get("id"))
            out.append(r)


def owner():
    config = ENV("NIOSX_CONFIG") or os.path.join(HERE, "config.env")
    if not os.path.isfile(config):
        raise Stop("Missing config.env. Copy config.env.example and fill it in.")
    p = subprocess.run(["bash", "-c", '. "$1"; . "$2"; niosx_check_no_cr OWNER; '
                        'niosx_check_owner "${OWNER:-}"; printf %s "$OWNER"',
                        "_", config, os.path.join(HERE, "scripts", "lib.sh")], capture_output=True, text=True)
    if p.returncode:
        raise Stop(" ".join(p.stderr.replace("!!", "").split()))
    return p.stdout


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
def held(obj, oid, tag):
    """Read it by id: None when it is gone. It must still carry the tag only this object was made with."""
    code, data = portal("GET", DDI + oid)
    if code == 404:
        return None
    found = data.get("result") if code == 200 else None
    if not isinstance(found, dict):
        raise Stop("Could not read %s (the Portal answered %s), so it was left alone."
                   % (obj["text"], code or "nothing"))
    if (found.get("tags") or {}).get(tag) != obj["mark"]:
        raise Stop("%s does not carry this run's tag, so it was left alone." % obj["text"])
    return found


def strangers(obj, oid, ours, found):
    """What sits inside this object that the run did not make, read in full: its id and a name for each.
    A zone's own records are the apex SOA and NS the Portal made itself (source SYSTEM only): nothing else,
    whenever it was added."""
    inside = [r for child, field in INSIDE.get(obj["kind"], [])
              for r in every("what is inside " + obj["text"], DDI + child, _filter='%s=="%s"' % (field, oid))]
    if obj["kind"] == "ipam/ip_space" and obj.get("mark", "").startswith("office-"):
        # The office host itself can acquire this space automatically. Never detach a host.
        for child, field in (("ipam/range", "space"), ("ipam/address", "space"), ("dhcp/fixed_address", "ip_space")):
            for row in every("what uses " + obj["text"], DDI + child, _filter='%s=="%s"' % (field, oid)):
                if (child == "ipam/address" and row.get("parent") in ours and not row.get("names") and not row.get("comment")
                        and row.get("usage") in (["IPAM NETWORK"], ["IPAM BROADCAST"])):
                    continue
                inside.append(row)
    if obj["kind"] == "ipam/subnet":
        # Fixed DHCP reservations can exist independently of IPAM address entries.
        network = ipaddress.ip_network((found["address"], int(found["cidr"])))
        fixed = every("DHCP reservations", DDI + "dhcp/fixed_address",
                      _filter='ip_space=="%s"' % found["space"], _fields="id,address,ip_space")
        inside.extend(r for r in fixed if ipaddress.ip_address(r["address"]) in network)
    if obj["kind"] == "dns/auth_zone":      # and zones under it in its view
        name = (found.get("fqdn") or "").rstrip(".")
        if not name or not found.get("view"):
            raise Stop("Could not read the name of %s, so it was left alone." % obj["text"])
        inside += [z for z in every("the zones under " + obj["text"], DDI + "dns/auth_zone",
                                    _filter='fqdn~"%s" and view=="%s"' % (name, found["view"]))
                   if z.get("fqdn", "").rstrip(".").endswith("." + name)]

    edges = {}
    if obj["kind"] == "ipam/subnet":   # the Portal adds a placeholder for a subnet's first and last address
        net = ipaddress.ip_network((found["address"], int(found["cidr"])))
        edges = {str(net.network_address): ["IPAM NETWORK"], str(net.broadcast_address): ["IPAM BROADCAST"]}

    def own(r):     # the Portal marks the records a zone makes itself SYSTEM; nobody else can add one
        if edges and r.get("usage") and edges.get(r.get("address")) == r["usage"]:
            return not r.get("names") and not r.get("comment")
        return not r.get("name_in_zone") and r.get("type") in ("SOA", "NS") and r.get("source") == ["SYSTEM"]

    def label(r):
        if obj["kind"] == "ipam/subnet":
            if r.get("start") and r.get("end"):
                return "DHCP range %s-%s" % (r["start"], r["end"])
            return r.get("address") or r["id"]
        name = r.get("absolute_name_spec") or r.get("fqdn")
        if not name and r.get("type"):
            name = ".".join(filter(None, [r.get("name_in_zone"), found.get("fqdn")]))
        return " ".join(filter(None, [r.get("type"), name or "%s/%s" % (r.get("address"), r.get("cidr"))])).rstrip(".")
    return {r["id"]: label(r) for r in inside if r.get("id") not in ours and not own(r)}


def forget(c, run, tag):
    """--forget MARK: drop one unresolved create from the record, while it still cannot be found. Removes nothing."""
    obj = next((o for o in run["made"] if o["mark"] == c.forget and not o["id"]), None)
    if not obj:
        raise Stop("Run %s has no unconfirmed object with the mark %s. Nothing was changed." % (c.run, c.forget))
    try:
        found = every("its tag", DDI + obj["kind"], _tfilter='%s=="%s"' % (tag, obj["mark"]))
    except Stop as e:
        raise Stop("%s could not be looked up, so it was kept. %s" % (obj["text"], e))
    if found:
        raise Stop("%s is in the Portal after all, so it was kept. Run clear without --forget." % obj["text"])
    if not c.dry_run:
        run["made"].remove(obj)
        save(run)
    say(obj["step"], "skip" if c.dry_run else "ok", "%s %s from the record. Nothing was removed from the Portal; "
        "run clear again." % ("Would drop" if c.dry_run else "Dropped", obj["text"]))
    return True, c.run


def clear(c, job=None, tag="niosx_demo", noun="demo", ticket=""):
    """Remove what one run made, newest first. job None is a demo; ticket is saved with the clear."""
    run = load(c.run, job or "demo")
    if run.get("job") != job:
        raise Stop("Run %s is not a %s. Clear it with: ./niosx %s clear --run %s"
                   % (c.run, noun, run.get("job") or "demo", c.run))
    if account() != run["account"]:
        raise Stop("This %s was built on a different account than this API key is on. Nothing was removed." % noun)
    if getattr(c, "forget", None):
        return forget(c, run, tag)
    strict = job == "office" or job == "network" and run.get("lesson")
    ours = {o["id"] for o in run["made"]} | getattr(c, "extra", set())     # extra: what goes in the same clean-up
    if not run["made"]:
        say("run", "skip", "Nothing left to remove.")
    elif not c.dry_run:
        run["status"] = "clearing"      # stays so if this stops part way
        if ticket:
            run["clear_ticket"] = ticket
        save(run)
    for obj in reversed(list(run["made"])):         # newest first
        step, text, oid, why, found = obj["step"], obj["text"], obj["id"], "", None
        try:
            if not oid:     # its create got no clear answer: look for the tag only it carries
                try:
                    found = every("its tag", DDI + obj["kind"], _tfilter='%s=="%s"' % (tag, obj["mark"]))
                except Stop as e:
                    raise Stop("%s may be left in the Portal: it could not be looked up. %s" % (text, e))
                if len(found) > 1:
                    raise Stop("%s may be left in the Portal: %d objects carry its tag." % (text, len(found)))
                if not found:       # a create that timed out can still land: wait for it
                    FINAL["unconfirmed"] = [dict(text=text, mark=obj["mark"])]
                    raise Stop("%s may be left in the Portal: its create got no clear answer and there is no sign "
                               "of it yet. Run clear again later. Only if you know it was never made: ./niosx %s "
                               "clear --run %s --forget %s" % (text, job or "demo", c.run, obj["mark"]))
                oid = found[0]["id"]
                ours.add(oid)
            if strict and not re.fullmatch(re.escape(obj["kind"]) + "/[A-Za-z0-9_-]+", oid):
                raise Stop("Could not confirm the identity of %s. Check it in the Portal." % text)
            found = held(obj, oid, tag) if oid else None
            if strict and found is not None:
                if found.get("id") != oid:
                    raise Stop("The Portal returned a different item for %s. Check it there." % text)
                if obj["kind"] == "ipam/ip_space":
                    users = every("hosts using " + text, DDI + "dhcp/host", _filter='ip_space=="%s"' % oid)
                    if any(not h.get("id") or h["id"] != run["dhcp_host"] or h.get("name") != run["server"] for h in users):
                        raise Stop("Another host uses %s. It was left alone." % text)
            inside = strangers(obj, oid, ours, found) if found else []
            if inside:
                names = list(inside.values())
                raise Stop("%s holds something this %s did not make: %s%s. It was left alone." % (
                    text, noun, ", ".join(names[:5]), " and %d more" % (len(names) - 5) if len(names) > 5 else ""))
        except Stop as e:
            why = str(e)
        if c.dry_run and not why:
            # The parent block preview must also know a practice subnet found by tag after a lost POST.
            if run.get("lesson") and found and hasattr(c, "extra"):
                c.extra.add(oid)
            say(step, "skip", ("Would remove " if found else "Already gone: ") + text, oid)
            continue
        if not why and found:
            say(step, "start", "Removing " + text, oid)
            code = portal("DELETE", DDI + oid)[0]
            if code not in (200, 204, 404):
                why = "%s was not removed (the Portal answered %s)." % (text, code or "nothing")
            elif strict and portal("GET", DDI + oid)[0] != 404:
                why = "Could not confirm that %s is gone. Check Undo again." % text
        if why:
            say(step, "fail", why + " Nothing older was touched.", oid)
            return False, c.run
        run["made"].remove(obj)
        save(run)
        say(step, "ok", ("Removed " if found else "Already gone: ") + text, oid)
    if not c.dry_run:
        run["status"] = "cleared"
        save(run)
    return True, c.run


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
        if state == "cleared" or r.get("job") != job and not (job == "zone" and r.get("job") == "retire"):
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
        lost = FINAL.get("unconfirmed")
        FINAL.clear()
        if lost:
            FINAL["unconfirmed"] = lost
    if JSON_OUT:
        more = FINAL if ok or "ready" in FINAL else {k: v for k, v in FINAL.items() if k == "unconfirmed"}
        print(json.dumps(dict({"done": True, "ok": ok, "run": run}, **more)))
    sys.exit(0 if ok else code)
