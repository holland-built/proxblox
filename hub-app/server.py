#!/usr/bin/env python3
"""One local Hub app. The CLI owns the Portal operations and run records."""
import hashlib, ipaddress, json, os, re, secrets, signal, stat, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

APP = Path(__file__).resolve().parent
ROOT = APP.parent
sys.path[:0] = [str(APP), str(ROOT / "scripts")]
import hosts, portal, site_retag

VERSION = "1.10.0"
FILES = {"/": ("web/index.html", "text/html; charset=utf-8"), "/app.js": ("web/app.js", "text/javascript"),
         "/style.css": ("web/style.css", "text/css"), "/icon.svg": ("icon.svg", "image/svg+xml"),
         "/inter.woff2": ("web/inter.woff2", "font/woff2")}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
CSV = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,60}\.csv"
ZONE = r"(?=.{1,253}$)[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*\.?"
VIEW = r"[A-Za-z0-9_.-]{1,64}"
RUN = r"[a-z0-9-]{1,80}"
VERB = {"demo": "build", "bulk": "apply", "zone": "copy", "one": "apply",
        "network": "apply", "lists": "apply", "retag": "apply", "move": "apply", "retire": "retire"}
SPACE = r'[^"\\\x00-\x1f]{1,253}'
DHCP = r"dhcp/(ha_group|host)/[A-Za-z0-9_-]{1,64}"
REGION = hosts.REGION
HELP = "Add your Infoblox Portal API key: save just the key in a plain text file named .proxblox-key in your home folder, then open Holland Hub again."
UNEXPECTED = "Proxblox stopped unexpectedly. Look at Undo before you try again."
SECRET = re.compile(r"[A-Za-z0-9._~+/-]+\.ibjt\b|\b(?:token|authorization|bearer|api[ _-]?key)\b[^,;]*", re.I)
FIELDS = dict.fromkeys("step state text id run name region server ip job when what call space zone block".split(), str)
FIELDS.update(lesson=bool, attempt=str, health=str, proof=str, setup=bool, span=str, kind=str, pair=str, target=bool, done=bool, ok=bool, ready=bool, dns=bool, demo=dict, unconfirmed=list, made=int, at=int)
MAX_CSV = 512 * 1024
HOST_JOBS = {"host-settings": "save_settings", "host-build": "build", "host-start": "turn_on", "host-remove": "remove",
             "host-old": "old", "host-keep": "keep", "host-clear": "clear_old",
             "host-office": "office", "office-options": "office_options",
             "host-again": "again", "host-dismiss": "dismiss"}


def clean(value, hide):
    if isinstance(value, str):
        for secret in hide:
            if secret:
                value = value.replace(secret, "[hidden]")
        return SECRET.sub("[hidden]", value)
    if isinstance(value, list):
        return [clean(v, hide) for v in value]
    if isinstance(value, dict):
        return {k: clean(v, hide) for k, v in value.items()}
    return value


def plain(line, hide=()):
    """Only the shapes shown on the page. The CLI's plan check stays here."""
    try:
        data = json.loads(line)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    item = {k: v for k, v in data.items() if k in FIELDS}
    if not item or any(type(v) is not FIELDS[k] for k, v in item.items()):
        return None
    if "demo" in item:
        demo = item["demo"]
        strings = "name region space block zone server ip".split()
        if (set(demo) != set(strings + ["made", "names", "links"])
                or not all(isinstance(demo[k], str) for k in strings) or type(demo["made"]) is not int
                or not isinstance(demo["names"], list) or not isinstance(demo["links"], dict)
                or any(not isinstance(pair, list) or len(pair) != 2 or not all(isinstance(s, str) for s in pair)
                       for pair in demo["names"])
                or any(not re.fullmatch(r"site|block|zone|record[0-9]+", k) or not isinstance(v, str)
                       for k, v in demo["links"].items())):
            return None
    if any(not isinstance(o, dict) or set(o) != {"text", "mark"} or not all(isinstance(s, str) for s in o.values())
           for o in item.get("unconfirmed", [])):
        return None
    if item.get("text", "").startswith("Stopped by an unexpected error"):
        item["text"] = UNEXPECTED
    return clean(item, hide)


class Wrong(ValueError):
    """A value the person can correct, and which field it is in."""
    def __init__(self, message, name):
        super().__init__(message)
        self.name = name


HINTS = dict(name="Use letters, digits, dots or hyphens, without spaces.", owner="Use 2 to 20 letters, digits or hyphens.",
             zone="Give a zone name such as example.com.", to_zone="Give a zone name such as copy.example.com.",
             where="Give the full name, such as example.com or the IP space.", space="Give the name of an IP space.",
             address="Give the first address and size, such as 192.0.2.0/24.", value="Check this value.",
             range="Give the first and last address, such as 192.0.2.10-192.0.2.40.",
             proxmox="Use a name or an IP address, without spaces.",
             user="Use the login name on Proxmox, such as root.", pool="Give the storage's name, such as local-zfs.",
             bridge="Give the bridge's name, such as vmbr0.", subnet="Give networks such as 192.0.2.0/24, one per line.",
             under="Use the first address and size, such as 192.0.2.0/24.",
             domains="Give domains like example.com, one per line.", ticket="Use letters, digits, hyphens or underscores.")


def field(body, key, pattern, optional=False):
    value = body.get(key, "" if optional else None)
    if isinstance(value, str) and (re.fullmatch(pattern, value) or optional and not value):
        return value
    raise Wrong(HINTS.get(key, "Check the %s and try again." % key.replace("_", " ")), key)


def networks(text):
    for value in re.split(r"[\s,]+", text.strip(" ,\r\n\t")) if text else []:
        try:
            if "/" not in value:
                raise ValueError
            ipaddress.IPv4Network(value)
        except ValueError:
            raise Wrong("%s is not a network and its size, such as 192.0.2.0/24." % value, "subnet") from None
        yield value


def command(action, body, files):
    """Return the CLI arguments and whether this previews or executes a change."""
    if action == "lesson" or body.get("job") == "lesson" and action in ("plan", "start"):
        cmd = {"lesson": "read", "plan": "plan", "start": "apply"}[action]
        args = ["network", "lesson-" + cmd, "--demo=" + field(body, "call", RUN),
                "--attempt=" + field(body, "attempt", r"[0-9a-f]{32}"), "--json"]
        if cmd != "read":
            direction = field(body, "direction", "prepare|forward|back")
            args.append("--direction=" + direction)
            if direction == "prepare":
                for key in ("first", "second"):
                    args.append("--" + key + "=" + field(body, key, r"[A-Za-z0-9-]{1,63}"))
        return args, action == "plan", action == "start"
    if action == "compare":
        args = ["compare", "--space=" + field(body, "space", SPACE)]
        template = field(body, "template", REGION, True)
        if template:
            args.append("--template=" + template)
        return args + ["--json"], False, False
    job = body.get("job", "demo")
    office = job == "office" and action in ("clear", "runs", "history")
    if not isinstance(job, str) or job not in VERB and not office and (job, action) != ("end", "clear"):
        raise ValueError("Choose a job from the menu.")
    cli = "zone" if job == "retire" else job
    ticket = field(body, "ticket", r"[A-Za-z0-9_-]{1,64}", True)
    if ticket and job == "demo":
        raise ValueError("A demo does not take a ticket number.")
    args, preview, write = [], False, False
    if action in ("plan", "start"):
        preview, write = action == "plan", action == "start"
        args = [cli, "plan" if preview else VERB[job]]
        if job == "demo":
            name = field(body, "name", hosts.DEMO_NAME)
            region = field(body, "region", REGION)
            vmid = field(body, "vmid", r"[1-9][0-9]{2,8}", True)
            server = field(body, "server", r"[A-Za-z0-9-]{1,63}", True)
            if vmid and server:
                raise ValueError("Pick one server.")
            args += ["--name", name, "--region", region, "--look" if preview else "--no-prove"]
            if server or vmid:
                args += ["--server=" + server if server else "--vmid=" + vmid]
        elif job == "zone":
            for k in ("zone", "view", "to_zone", "to_view"):
                value = field(body, k, VIEW if k.endswith("view") else ZONE, k.endswith("view"))
                if value:
                    args.append("--" + k.replace("_", "-") + "=" + value)
        elif job == "retire":
            choice = field(body, "action", "disable|delete")
            args += ["--run=" + field(body, "run", "zone-" + RUN), "--action=" + choice]
            if preview:
                args[1] = "retire-plan"
            else:
                if body.get("word") != choice:
                    raise ValueError("Type %s exactly to confirm." % choice)
                args.append("--word=" + choice)
        elif job == "retag":
            options = {k: body.get(k) for k in ("space", "tag", "value", "where_tag", "where_value", "under")}
            if not (options["under"] or options["where_tag"] or options["where_value"]):
                raise Wrong("Fill in “Only blocks inside”, or a tag and its value.", "under")
            if bool(options["where_tag"]) != bool(options["where_value"]):
                raise Wrong("Fill in both the tag and its value.", "where_value" if options["where_tag"] else "where_tag")
            site_retag.validate(**options)
            args.extend("--" + k.replace("_", "-") + "=" + v for k, v in options.items() if v)
        elif job == "network":
            args += ["--kind=" + field(body, "kind", "block|subnet"),
                     "--space=" + field(body, "space", SPACE),
                     "--address=" + field(body, "address", r"[0-9A-Fa-f.:]+/[0-9]{1,3}"),
                     "--name=" + field(body, "name", r"[^\x00-\x1f]{1,253}")]
            dhcp = field(body, "range", r"[0-9.]+-[0-9.]+", True)
            if dhcp:
                args.append("--range=" + dhcp)
        elif job == "move":
            ends = []
            for key, text in (("from", "Pick the server or pair to move away from."), ("to", "Pick the server or pair to move to.")):
                if not body.get(key):
                    raise Wrong(text, key)
                ends.append(field(body, key, DHCP))
            if ends[0] == ends[1]:
                raise Wrong("That is the one you move away from. Pick another.", "to")
            args += ["--from=" + ends[0], "--to=" + ends[1],
                     *("--subnet=" + n for n in networks(field(body, "subnet", r"[0-9a-zA-Z.:/,\s-]+", True)))]
        elif job == "lists":
            args += ["--name=" + field(body, "name", r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}"),
                     "--action=" + field(body, "action", "block|allow"),
                     "--domains=" + field(body, "domains", r"[a-zA-Z0-9.,\t\r\n -]+")]
        elif job == "one":
            kind = field(body, "kind", "record|block|reserve")
            if kind == "record":
                where = field(body, "where", r"(?!-)" + ZONE)
                name = field(body, "name", r"@|(\*\.)?[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*")
                rtype = field(body, "type", "A|AAAA|CNAME|PTR|TXT|MX")
                args.append("--type=" + rtype)
            else:
                where = field(body, "where", SPACE)
                name = field(body, "name", r"[^\x00-\x1f]{1,253}", True)
                field(body, "type", "", True)
            value = field(body, "value", r"[^\x00-\x1f]{1,512}" if kind == "record" else r"[0-9A-Fa-f.:/]{1,64}")
            args += ["--kind=" + kind, "--where=" + where, "--name=" + name, "--value=" + value]
        else:
            name = field(body, "file", CSV)
            if name not in files:
                raise ValueError("Choose an uploaded CSV file.")
            args.append("--file=" + name)
        call = field(body, "call", RUN, True)       # the open demo, so that ending the call undoes this too
        if call and write and job != "demo":
            args.append("--demo=" + call)
    elif action == "clear":
        dry = body.get("dry_run", True)
        if type(dry) is not bool:
            raise ValueError("Check what will be undone first.")
        preview, write = dry, not dry
        pattern = job + "-" + RUN if job in ("retire", "retag") else RUN
        args = [cli, *([] if job == "end" else ["clear"]), "--run=" + field(body, "run", pattern)]
        forget = field(body, "forget", r"[a-z0-9-]{1,100}", True)
        if forget and job in ("retire", "retag", "end"):
            raise ValueError("This job cannot forget an item.")
        if forget:
            args.append("--forget=" + forget)
        if dry:
            args.append("--dry-run")
    elif action == "runs":
        args = [cli, "status"]
        if job in ("retire", "retag") and "run" in body:
            args.append("--run=" + field(body, "run", job + "-" + RUN))
    elif action == "history":
        args = ["runs"]
    elif action == "servers":
        args = ["demo", "servers"]
    elif action == "names":
        args = ["move", "names"]
    elif action == "check":
        attempt = ["--attempt=" + field(body, "attempt", r"[0-9a-f]{32}")] if "attempt" in body else []
        if "host" in body:
            host = field(body, "host", r"[A-Za-z0-9-]{1,63}")
            required = field(body, "required", r"[a-z0-9_,]{1,256}", True)
            return ["demo", "check", "--host-check=" + host, "--required=" + required, *attempt, "--json"], False, False
        if type(body.get("ask", False)) is not bool:
            raise ValueError("Choose whether to ask the server.")
        args = ["demo", "check", "--run=" + field(body, "run", RUN), *attempt]
        if body.get("meeting") is True:
            args.append("--meeting")
        if body.get("ask"):
            args.append("--ask")
            name = field(body, "name", r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*", True)
            if name:
                args += ["--name=" + name, "--value=" + field(body, "value", r"[0-9]{1,3}(\.[0-9]{1,3}){3}")]
    if write and ticket:
        args.append("--ticket=" + ticket)
    return args + ["--json"], preview, write


def save(path, text):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(text)
    os.replace(tmp.name, path)


class Hub(ThreadingHTTPServer):
    def __init__(self, address, data, key):
        self.practice = os.getenv("HUB_DEMO") == "1"
        root = data / "practice" if self.practice else data
        self.changes = root / "changes"
        self.changes.mkdir(parents=True, exist_ok=True)
        self.config = root / "config.env"
        self.key = root / "portal-key" if self.practice else key
        self.busy, self.held, self.process = threading.Lock(), None, None
        self.env = dict(os.environ, NIOSX_HUB="1", NIOSX_CONFIG=str(self.config), NIOSX_KEY_FILE=str(self.key),
                        NIOSX_RUNS_DIR=str(root / "runs"), NIOSX_CHANGES_DIR=str(self.changes),
                        NIOSX_HOSTS_JSON=str(root / "hosts.json"))
        if self.practice:
            self.env["PYTHONPATH"] = str(APP)
        save(root / "version", VERSION + "\n")
        super().__init__(address, Handler)
        self.hosts = hosts.Hosts(self, root, self.key)

    def server_close(self):
        super().server_close()
        self.hosts.close()

    def settings(self):
        """config.env, as this app writes it: one NAME=value on a line, no quotes."""
        lines = self.config.read_text().splitlines() if self.config.is_file() else []
        return dict(line.split("=", 1) for line in lines if "=" in line)

    def save_settings(self, **change):
        """Every value was checked against a strict pattern, because the scripts read this file as shell."""
        save(self.config, "".join("%s=%s\n" % pair for pair in dict(self.settings(), **change).items()))

    def owner(self):
        return self.settings().get("OWNER", "")

    def ask(self, path):
        return portal.call("GET", path, credential=self.credential())[1]

    def credential(self):
        if self.practice:
            return ""
        try:
            return portal.read_key(self.key)
        except portal.Stop:
            return ""

    def account_name(self, account, value):
        """The name people know the account by, or nothing. Its id means nothing on the page."""
        try:
            rows = json.loads(portal.call("GET", "/v2/current_user/accounts", credential=value)[1])["results"]
            return next((r["name"] for r in rows if r["id"] == account and isinstance(r["name"], str)), "")
        except (ValueError, TypeError, KeyError):
            return ""

    def state(self):
        key, account, help_text = "missing", "", HELP
        value = self.credential()
        if self.practice:
            key, account, help_text = "ok", "Practice", ""
        elif value:
            code, response = portal.call("GET", "/v2/current_user", credential=value)
            try:
                account = json.loads(response)["result"]["account_id"]
                if not isinstance(account, str):
                    account = ""
            except (ValueError, TypeError, KeyError):
                account = ""
            if code == 200 and account:
                key, help_text, account = "ok", "", self.account_name(account, value)
            elif code in (401, 403):
                key, help_text, account = "rejected", "The Portal rejected this key. " + HELP, ""
            else:
                key, help_text, account = "unreachable", "Cannot reach the Portal. Check your connection.", ""
        return dict(practice=self.practice, version=VERSION, owner=self.owner(), key=key, key_help=help_text,
                    account=account.replace(value, "[hidden]") if value else account, busy=self.busy.locked())

    def forget_files(self):
        for name in self.files():
            (self.changes / name).unlink()

    def made(self):
        """Is anything still in the Portal? A record that cannot be read counts."""
        for path in (self.changes.parent / "runs").glob("*.json"):
            try:
                if json.loads(path.read_text())["status"] != "cleared":
                    return True
            except (ValueError, KeyError, TypeError):
                return True
        return False

    def files(self):
        return sorted(p.name for p in self.changes.iterdir()
                      if re.fullmatch(CSV, p.name) and stat.S_ISREG(p.lstat().st_mode))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def headers_for(self, status, kind):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")

    def reply(self, status, body, kind="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.headers_for(status, kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except ConnectionError:
                pass            # the page was closed while the answer was made

    def error(self, status, message, name=""):
        self.reply(status, dict({"error": message}, **({"field": name} if name else {})))

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/healthz":
            return self.reply(200, {"ok": True})
        if path == "/api/state":
            return self.reply(200, self.server.state())
        if path == "/api/hosts":
            return self.reply(200, self.server.hosts.state())
        if path == "/api/host-list":
            if not self.server.owner() or not self.server.hosts.setup()["ready"]:
                return self.reply(200, dict(hosts=[], next="", problem=""))
            return self.reply(200, self.server.hosts.list())
        if path in FILES:
            name, kind = FILES[path]
            try:
                return self.reply(200, (APP / name).read_bytes(), kind)
            except FileNotFoundError:
                pass
        self.error(404, "Not found.")

    do_HEAD = do_GET

    def same_origin(self):
        origins = self.headers.get_all("Origin", [])
        if not origins:
            return self.headers.get_all("Sec-Fetch-Site", []) == ["same-origin"]
        try:
            origin = urlsplit(origins[0])
            return (len(origins) == 1 and origin.scheme in ("http", "https") and origin.hostname
                    and not (origin.username or origin.path or origin.query or origin.fragment)
                    and self.headers.get_all("Host", []) == [origin.netloc])
        except ValueError:
            return False

    def do_POST(self):
        if not self.same_origin():
            return self.error(403, "Use this page in the Hub.")
        if self.headers.get_content_type() != "application/json":
            return self.error(415, "Send JSON.")
        action = self.path.removeprefix("/api/")
        if not self.path.startswith("/api/") or action not in (
                "owner", "files", "plan", "start", "runs", "history", "clear", "check", "servers", "names", "compare", "lesson", *HOST_JOBS):
            return self.error(404, "Not found.")
        try:
            size = int(self.headers.get("Content-Length", "0"))
            limit = 6 * MAX_CSV + 4096 if action == "files" else 4096
            if action in ("plan", "start"):
                limit = 128 * 1024  # up to 500 domains
            if size < 0 or size > limit:
                return self.error(413, "The request is too large.")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self.error(400, "The request was not understood.")
        hub = self.server
        if action in HOST_JOBS:         # these answer at once and work on in the background, next to a demo
            try:
                if not hub.owner():
                    raise ValueError("Give your initials first.")
                if action != "host-settings" and not hub.practice and not hub.credential():
                    raise ValueError(HELP)
                with hub.hosts.running:
                    return self.reply(200, getattr(hub.hosts, HOST_JOBS[action])(body, field))
            except ValueError as e:
                return self.error(400, str(e), getattr(e, "name", ""))
            except OSError:
                return self.error(500, "Could not use the app's data folder.")
        if not hub.busy.acquire(False):
            return self.error(409, "A job is still running. Wait for it to finish.")
        try:
            held, hub.held = hub.held, None
            if action == "owner":
                owner = field(body, "owner", r"[A-Za-z0-9-]{2,20}")
                if hub.owner() not in ("", owner) and hub.made():
                    return self.error(400, "Undo what you made first. Your name is part of every demo.")
                test = subprocess.run(["bash", "-c", '. scripts/lib.sh; niosx_check_owner "$1"', "_", owner],
                                      cwd=ROOT, capture_output=True)
                if test.returncode:
                    return self.error(400, "Use your own initials or login, starting and ending with a letter or digit.")
                if hub.owner() not in ("", owner) and not hub.hosts.rename():
                    return self.error(400, "Remove your hosts first. Your name is part of each one.")
                hub.save_settings(OWNER=owner, **({} if hub.settings().get("PVE") or not hub.practice else hosts.PRACTICE))
                return self.reply(200, dict(owner=owner))
            if action == "files":
                if body:
                    name = field(body, "name", CSV)
                    if not isinstance(body.get("text"), str):
                        return self.error(400, "Choose a CSV file.")
                    if len(body["text"].encode()) > MAX_CSV:
                        return self.error(413, "Choose a CSV file no larger than 512 KB.")
                    hub.forget_files()          # one upload at a time, so nothing is left behind
                    save(hub.changes / name, body["text"])
                return self.reply(200, dict(files=hub.files()))
            if action == "runs" and body.get("job") == "bulk" and body.get("files") is True:
                self.begin()
                for name in hub.files():
                    self.send_line({"file": name})
                return self.send_line(dict(done=True, ok=True))
            args, preview, write = command(action, body, hub.files())
            key = hub.credential()
            if (preview or write or action == "compare") and not key and not hub.practice:
                return self.error(400, HELP)
            digest = hashlib.sha256(key.encode()).hexdigest()
            fields = {k: v for k, v in body.items() if k != "confirm" and (action != "clear" or k != "dry_run")}
            if body.get("job") == "retire" and action in ("plan", "start"):
                fields.pop("word", None)
            binding = ("clear" if action == "clear" else "start", hub.owner(), digest,
                       json.dumps(fields, sort_keys=True))
            check = ""
            if write:
                token = body.get("confirm")
                if not (held and isinstance(token, str) and token.isascii() and secrets.compare_digest(token, held[0])
                        and binding == held[1] and time.monotonic() < held[2]):
                    return self.error(409, "Check again what will be undone." if action == "clear" else "The plan is no longer fresh. See the plan again.")
                check = held[3]
                if check:
                    args.append("--check=" + check)
            if self.stream(args, binding if preview else None, (key, check), digest) and write:
                hub.forget_files()
        except ValueError as e:
            self.error(400, str(e), getattr(e, "name", ""))
        except OSError:
            self.error(500, "Could not use the app's data folder.")
        finally:
            hub.busy.release()

    def begin(self):
        self.headers_for(200, "application/x-ndjson")
        self.end_headers()
        self.connected = True

    def send_line(self, item):
        if self.connected:
            try:
                self.wfile.write((json.dumps(item) + "\n").encode())
                self.wfile.flush()
            except OSError:
                self.connected = False    # keep draining the job even if the page closed

    def stream(self, args, preview, hide, digest):
        hub = self.server
        self.begin()
        last, dropped, check, held = None, False, "", args[:2] == ["move", "clear"] and bool(preview)
        try:
            with subprocess.Popen(["./niosx", *args], cwd=ROOT, env=dict(hub.env, NIOSX_KEY_HASH=digest),
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  start_new_session=True, text=True) as process:
                hub.process = process
                for line in process.stdout:
                    item = plain(line, hide)
                    if not item or last is not None:
                        dropped = True
                    elif item.get("done") is True:
                        last = item
                        if args[1] in ("plan", "retire-plan", "lesson-plan") and args[0] != "demo" or args[0] == "end" and preview:
                            data = json.loads(line)
                            if item.get("ok") and args[0] == "move" and "check" not in data:
                                preview = None          # nothing to move, so nothing to agree to
                            else:
                                check = field(data, "check", r"[0-9a-f]{16}") if item.get("ok") else ""
                    else:
                        if item.get("step") == "check" and item.get("state") == "fail":
                            held = False                # it stopped, so this is no preview
                        self.send_line(item)
            if not last or dropped:
                last = dict(done=True, ok=False, text=UNEXPECTED)
            elif held and process.returncode == 1:      # some of it has to wait. The rest can be undone now.
                process.returncode, last["ok"] = 0, True
            if process.returncode or last.get("ok") is not True:
                last["ok"] = False
            elif preview:
                token = secrets.token_urlsafe(18)
                hub.held = token, preview, time.monotonic() + 300, check
                last["confirm"] = token
        except (OSError, ValueError):
            last = dict(done=True, ok=False, text=UNEXPECTED)
        finally:
            hub.process = None
        self.send_line(last)
        return last["ok"]


def serve(address=("0.0.0.0", 8080), data=Path("/data"), key=Path("/run/secrets/portal-key")):
    return Hub(address, data, key)


if __name__ == "__main__":
    http = serve()

    def stop(*_):
        process = http.process
        if process and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        http.hosts.close()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    http.serve_forever()
