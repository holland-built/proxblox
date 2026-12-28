#!/usr/bin/env python3
"""A pretend Portal for the curl stub (STUB_PORTAL=1). Prints the HTTP code,
then the JSON body. What it holds lives in portal.json beside the stub log.

  STUB_ACCOUNT          the account the key is on (default acct-1)
  STUB_HTTP             answer every call with this code
  STUB_HOST_REGISTERED  the saved server is in the Portal, at STUB_HOST_IP
  STUB_NO_DNS=1         that server has no DNS service
  STUB_SWAP_KEY=1       the saved API key is replaced right after the account check
  STUB_ZONE_GUEST=1     someone else adds an NS to a new zone the moment it is made
  STUB_PORTAL_FAIL      "<how> <METHOD> <path>", for calls that start so. <how> is
                        a code to answer with, "lost" (made, but no reply comes
                        back), "noid" (made, but the reply names no id) or
                        "vanish" (the reply names an id, but nothing is kept),
                        "alter" (kept with its TTL one more than was sent),
                        "squat" (kept under the name moved-<name>, while someone
                        else's record with another TTL takes the name it asked for) or
                        "garbled" (a list answers 200 with a body that is not JSON)
  STUB_PAGE_FAIL        a list read from this _offset on answers 500
  STUB_PORTAL_EDIT      {"after": "<METHOD> <path>", "set": {id: object, or null}}: someone else's edit, made
                        once, right after the first call that starts so
  STUB_PAGE_CAP         a list page holds at most this many, whatever _limit asks

DNS views are found by name: default (dns/view/1) and lab (dns/view/2), unless
portal.json holds its own "views" (name -> id). Lists
come in id order and honour _limit and _offset, as the real ones do.
"""
import json, os, re, sys

args, env = sys.argv[1:], os.environ.get
method = args[args.index("-X") + 1] if "-X" in args else "GET"
path = "/" + next(a for a in args if a.startswith("https://")).split("/", 3)[3]
query = dict(args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "--data-urlencode")
flt = next((a for a in args if a.startswith(("_filter=", "_tfilter="))), "=")
terms = re.findall(r'(\w+)(==|~)"([^"]*)"', flt)          # field=="value", or field~"part of it"
DDI = "/api/ddi/v1/"
kind = path[len(DDI):]
store = os.path.join(os.path.dirname(os.environ["STUB_LOG"]), "portal.json")
try:
    with open(store) as f:
        st = json.load(f)
except OSError:
    st = {"n": 0, "live": {}, "own": {}, "on_record": []}
with open(os.environ["STUB_LOG"], "a") as f:
    f.write("%s %s\n" % (method, path))

pending = None
if method in ("PATCH", "DELETE") and kind.startswith(("dns/auth_zone/", "ipam/address_block/", "ipam/subnet/", "ipam/range/")):
    runs = env("NIOSX_RUNS_DIR")
    for filename in os.listdir(runs):
        if filename.endswith(".json"):
            run = json.load(open(os.path.join(runs, filename)))
            if run["status"] in ("building", "clearing") and run["made"] and run["made"][-1]["id"] == kind:
                pending = run["made"][-1]
                if method == "DELETE" and run.get("job") == "retire":
                    backup = os.path.join(runs, run["run"] + ".records")
                    st.setdefault("delete_checks", []).append([query.get("version"), bool(json.load(open(backup)))])
code, body = 200, {}
how, _, what = env("STUB_PORTAL_FAIL", "").partition(" ")
hit = bool(what) and ("%s %s" % (method, path)).startswith(what)
if env("STUB_HTTP"):
    code = int(env("STUB_HTTP"))
elif hit and how.isdigit():
    code = int(how)
elif path == "/v2/current_user":
    body = {"result": {"account_id": env("STUB_ACCOUNT", "acct-1")}}
    if env("STUB_SWAP_KEY"):
        open(env("NIOSX_SECRETS"), "w").write('infoblox_api_key = "SOMEONE-ELSES-KEY"\n')
elif path == "/v2/current_user/accounts":
    body = {"results": [{"id": "acct-0", "name": "Other"}, {"id": "acct-1", "name": "Token Labs"}]}
elif path.startswith("/api/atcfw/v1/named_lists"):
    lists = st.setdefault("lists", {})
    oid = path.removeprefix("/api/atcfw/v1/named_lists").strip("/").split("/")[0]
    payload = json.loads(args[args.index("-d") + 1]) if "-d" in args else {}
    if method == "GET" and not oid:
        start = int(query.get("_offset", 0))
        limit = min(int(query.get("_limit", 1000)), int(env("STUB_PAGE_CAP", 1000)))
        body = {"results": list(lists.values())[start:start + limit]}
    elif method == "POST" and not oid:
        if any(row["name"] == payload["name"] for row in lists.values()):
            code = 409
        else:
            st["n"] += 1
            oid = str(st["n"])
            lists[oid] = dict(payload, id=st["n"], policies=[])
            code, body = 201, {"results": {"id": st["n"]}}
    elif oid not in lists:
        code = 404
    elif method == "GET":
        body = {"results": lists[oid]}
    elif method == "PATCH" and path.endswith("/items"):
        items = lists[oid]["items_described"]
        remove = {i["item"] for i in payload.get("deleted_items_described", [])}
        items[:] = [i for i in items if i["item"] not in remove]
        items.extend(payload.get("inserted_items_described", []))
    elif method == "DELETE":
        del lists[oid]
        code = 204
    else:
        code = 400
    if hit and how in ("lost", "noid"):
        code, body = (0 if how == "lost" else 201), {}
elif "detail_hosts" in path and env("STUB_HOSTS"):
    hosts = [h for h in json.loads(env("STUB_HOSTS")) if not terms or h["display_name"] == terms[0][2]]
    start = int(query.get("_offset", 0))
    body = {"results": hosts[start:start + 1]}
elif "detail_hosts" in path and env("STUB_HOST_REGISTERED") and not int(query.get("_offset", 0)):
    body = {"results": [{"id": "h1", "display_name": terms[0][2], "ip_address": env("STUB_HOST_IP", "10.0.0.9")}]}
elif kind == "dns/host" and not env("STUB_NO_DNS") and not int(query.get("_offset", 0)):
    body = {"results": [{"id": "dns/host/1", "address": terms[0][2], "absolute_name": "ns1.lab.example.com."}]}
elif kind == "dns/view":
    views = st.get("views") or {"default": "dns/view/1", "lab": "dns/view/2"}
    wanted = [v for k, op, v in terms if k == "name"] or list(views)
    body = {"results": [{"id": views[v], "name": v} for v in wanted if v in views]}
elif method == "GET" and path.startswith(DDI) and int(query.get("_offset", 0)) >= int(env("STUB_PAGE_FAIL", 10**9)):
    code = 500
elif method == "GET" and kind.count("/") == 2:           # one object, by its id
    code, body = (200, {"result": dict(st["live"][kind], id=kind)}) if kind in st["live"] else (404, {})
    if kind.startswith("dns/auth_zone/") and "fqdn" in body.get("result", {}):       # the real one adds the dot
        body["result"]["fqdn"] = body["result"]["fqdn"].rstrip(".") + "."
elif method == "GET" and path.startswith(DDI) and (terms or query.get("_limit") in ("1", "5000") or kind in ("dhcp/ha_group", "dhcp/host", "ipam/ip_space")):
    # the objects of this kind that match every term, by field or by tag, as the real lists do
    found = [dict(o, id=i) for i, o in dict(st["live"], **st["own"]).items() if i.rsplit("/", 1)[0] == kind
             and all(v == f.get(k) if op == "==" else v in f.get(k, "")
                     for f in [o.get("tags", {}) if flt.startswith("_t") else o] for k, op, v in terms)]
    found.sort(key=lambda o: o["id"])
    start, matched = int(query.get("_offset", 0)), len(found)
    found = found[start:start + min(int(query.get("_limit", 10**9)), int(env("STUB_PAGE_CAP", 10**9)))]
    body = {"results": found} if found else {}
    if "_is_total_size_needed" in query and kind in ("ipam/subnet", "dhcp/ha_group"):   # the real one: not for ranges
        body = {"results": found, "page": {"total_size": str(matched)}}
elif method == "POST":
    if env("STUB_SLOW_POST"):
        import time
        time.sleep(.5)
    made = json.loads(args[args.index("-d") + 1])
    # was this object already in the run record when its create arrived?
    runs = env("NIOSX_RUNS_DIR")
    marks = [o.get("mark") for f in os.listdir(runs) if f.endswith(".json")
             for o in json.load(open(os.path.join(runs, f)))["made"]]
    tags = made.get("tags") or {}
    st["on_record"].append((tags.get("niosx_demo") or tags.get("niosx_change")) in marks)
    st["n"] += 1
    oid = "%s/%d" % (kind, st["n"])
    if hit and how == "alter":
        made["ttl"] = made.get("ttl", 0) + 1
    if hit and how == "squat":
        st["live"]["%s/squat-%d" % (kind, st["n"])] = dict(made, ttl=made.get("ttl", 0) + 1, tags={})
        made = dict(made, name_in_zone="moved-" + made["name_in_zone"])
    if not (hit and how == "vanish"):
        st["live"][oid] = made
    if kind == "dns/auth_zone":      # a zone makes its own SOA and NS
        for t in ("SOA", "NS"):      # as the real Portal does, with or without a server named
            st["own"]["dns/record/%s-%d" % (t.lower(), st["n"])] = {"zone": oid, "type": t, "name_in_zone": "",
                                                                  "source": ["SYSTEM"]}
        if env("STUB_ZONE_GUEST"):
            st["live"]["dns/record/guest"] = {"zone": oid, "type": "NS", "name_in_zone": "",
                                              "absolute_name_spec": made["fqdn"] + ".",
                                              "rdata": {"dname": "ns.elsewhere.example.net."}}
    if kind == "ipam/subnet" and not (hit and how == "vanish"):
        import ipaddress     # the real Portal adds its own first and last address to a new subnet
        net = ipaddress.ip_network("%s/%s" % (made["address"], made["cidr"]), strict=False)
        for at, use in ((net.network_address, "IPAM NETWORK"), (net.broadcast_address, "IPAM BROADCAST")):
            st["own"]["ipam/address/edge-%d-%s" % (st["n"], use.split()[1].lower())] = {
                "parent": oid, "address": str(at), "space": made.get("space"), "usage": [use], "names": [],
                "comment": ""}
    code, body = 201, {"result": {"id": oid}}
    if hit and how not in ("vanish", "alter", "squat"):
        code, body = (0, {}) if how == "lost" else (201, {})
elif method == "PATCH":
    payload = json.loads(args[args.index("-d") + 1])
    st.setdefault("patches", []).append([kind, payload, pending])
    if kind not in st["live"]:
        code = 404
    elif not (hit and how == "vanish"):
        st["live"][kind].update(payload)
        if hit and how == "lost":
            code = 0
elif method == "DELETE":
    code = 204 if st["live"].pop(kind, None) is not None else 404
    st["own"] = {i: o for i, o in st["own"].items() if o.get("zone", o.get("parent")) != kind}
    if hit and how == "lost":
        code = 0
other = json.loads(env("STUB_PORTAL_EDIT", "{}"))
if other and not st.get("edited") and ("%s %s" % (method, path)).startswith(other["after"]):
    st["edited"] = True
    st["live"].update(other["set"])
    st["live"] = {i: o for i, o in st["live"].items() if o is not None}
with open(store, "w") as f:
    json.dump(st, f)
print(code)
print("<html>not json" if hit and how == "garbled" and query else json.dumps(body))
