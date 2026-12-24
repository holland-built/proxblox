#!/usr/bin/env python3
"""A pretend Portal for the curl stub (STUB_PORTAL=1). Prints the HTTP code,
then the JSON body. What it holds lives in portal.json beside the stub log.

  STUB_ACCOUNT          the account the key is on (default acct-1)
  STUB_HTTP             answer every call with this code
  STUB_HOST_REGISTERED  the saved server is in the Portal, at STUB_HOST_IP
  STUB_NO_DNS=1         that server has no DNS service
  STUB_PORTAL_FAIL      "<how> <METHOD> <path>", for calls that start so. <how> is
                        a code to answer with, "lost" (made, but no reply comes
                        back) or "noid" (made, but the reply names no id)
"""
import json, os, re, sys

args, env = sys.argv[1:], os.environ.get
method = args[args.index("-X") + 1] if "-X" in args else "GET"
path = "/" + next(a for a in args if a.startswith("https://")).split("/", 3)[3]
ask = re.match(r'(_t?filter)=(\w+)=="(.*)"$', next((a for a in args if a.startswith(("_filter=", "_tfilter="))), ""))
DDI = "/api/ddi/v1/"
kind = path[len(DDI):]
store = os.path.join(os.path.dirname(os.environ["STUB_LOG"]), "portal.json")
try:
    with open(store) as f:
        st = json.load(f)
except OSError:
    st = {"n": 0, "live": {}, "soa": [], "on_record": []}
with open(os.environ["STUB_LOG"], "a") as f:
    f.write("%s %s\n" % (method, path))

code, body = 200, {}
how, _, what = env("STUB_PORTAL_FAIL", "").partition(" ")
hit = bool(what) and ("%s %s" % (method, path)).startswith(what)
if env("STUB_HTTP"):
    code = int(env("STUB_HTTP"))
elif hit and how.isdigit():
    code = int(how)
elif path == "/v2/current_user":
    body = {"result": {"account_id": env("STUB_ACCOUNT", "acct-1")}}
elif "detail_hosts" in path and env("STUB_HOST_REGISTERED"):
    body = {"results": [{"id": "h1", "display_name": ask.group(3), "ip_address": env("STUB_HOST_IP", "10.0.0.9")}]}
elif kind == "dns/host" and not env("STUB_NO_DNS"):
    body = {"results": [{"id": "dns/host/1", "address": ask.group(3)}]}
elif kind == "dns/view":
    body = {"results": [{"id": "dns/view/1"}]}
elif method == "GET" and path.startswith(DDI) and ask:
    # the objects of this kind that match one field or one tag, as the real lists do
    flt, field, value = ask.groups()
    found = [dict(o, id=i) for i, o in st["live"].items() if i.rsplit("/", 1)[0] == kind
             and (o.get("tags", {}) if flt == "_tfilter" else o).get(field) == value]
    if kind == "dns/record" and value in st["soa"]:      # every zone comes with its own SOA
        found.append({"id": "dns/record/soa", "zone": value, "type": "SOA", "name_in_zone": ""})
    body = {"results": found} if found else {}
elif method == "POST":
    made = json.loads(args[args.index("-d") + 1])
    # was this object already in the run record when its create arrived?
    runs = env("NIOSX_RUNS_DIR")
    marks = [o["mark"] for f in os.listdir(runs) if f.endswith(".json")
             for o in json.load(open(os.path.join(runs, f)))["made"]]
    st["on_record"].append(made["tags"]["niosx_demo"] in marks)
    st["n"] += 1
    oid = "%s/%d" % (kind, st["n"])
    st["live"][oid] = made
    if kind == "dns/auth_zone":
        st["soa"].append(oid)
    code, body = 201, {"result": {"id": oid}}
    if hit:
        code, body = (0, {}) if how == "lost" else (201, {})
elif method == "DELETE":
    code = 204 if st["live"].pop(kind, None) is not None else 404
with open(store, "w") as f:
    json.dump(st, f)
print(code)
print(json.dumps(body))
