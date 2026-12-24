#!/usr/bin/env python3
"""A pretend Portal for the curl stub (STUB_PORTAL=1). Prints the HTTP code,
then the JSON body. What it holds lives in portal.json beside the stub log.

  STUB_ACCOUNT       the account the key is on (default acct-1)
  STUB_HTTP          answer every call with this code
  STUB_PORTAL_FAIL   "POST /api/ddi/v1/dns/record": answer 500 to calls that start so
  STUB_NO_DNS=1      the server has no DNS service
"""
import json, os, sys

args, env = sys.argv[1:], os.environ.get
method = args[args.index("-X") + 1] if "-X" in args else "GET"
path = "/" + next(a for a in args if a.startswith("https://")).split("/", 3)[3]
flt = next((a for a in args if a.startswith("_filter=")), "")
DDI = "/api/ddi/v1/"
store = os.path.join(os.path.dirname(os.environ["STUB_LOG"]), "portal.json")
try:
    with open(store) as f:
        st = json.load(f)
except OSError:
    st = {"n": 0, "live": {}, "on_record": [], "registered": env("STUB_HOST_REGISTERED") == "1"}
with open(os.environ["STUB_LOG"], "a") as f:
    f.write("%s %s\n" % (method, path))

code, body = 200, {}
fail = env("STUB_PORTAL_FAIL")
if env("STUB_HTTP"):
    code = int(env("STUB_HTTP"))
elif fail and ("%s %s" % (method, path)).startswith(fail):
    code = 500
elif path == "/v2/current_user":
    body = {"result": {"account_id": env("STUB_ACCOUNT", "acct-1")}}
elif path.endswith("/applications"):
    body = {"results": {"applications": ["dns", "dhcp", "ntp"]}}
elif "detail_hosts" in path:
    # a new VM is unknown until deploy finds it by MAC, as on the real Portal
    st["registered"] = st["registered"] or "mac_address" in flt
    if st["registered"]:
        name = flt.split('"')[1] if "display_name" in flt else "tester-214"
        body = {"results": [{"id": "h1", "display_name": name, "ip_address": "10.0.0.9",
                             "composite_status": "online", "pool": {"pool_id": "p1"}}]}
elif path == DDI + "dns/host":
    body = {} if env("STUB_NO_DNS") else {"results": [{"id": "dns/host/1", "address": "10.0.0.9"}]}
elif path == DDI + "dns/view":
    body = {"results": [{"id": "dns/view/1"}]}
elif method == "POST":
    # how many ids the run record already held when this create arrived
    runs = env("NIOSX_RUNS_DIR")
    st["on_record"].append(sum(len(json.load(open(os.path.join(runs, f)))["made"]) for f in os.listdir(runs)))
    st["n"] += 1
    oid = "%s/%d" % (path[len(DDI):], st["n"])
    st["live"][oid] = json.loads(args[args.index("-d") + 1])
    code, body = 201, {"result": {"id": oid}}
elif method == "DELETE":
    code = 204 if st["live"].pop(path[len(DDI):], None) is not None else 404
with open(store, "w") as f:
    json.dump(st, f)
print(code)
print(json.dumps(body))
