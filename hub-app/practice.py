"""A private practice account. One CLI job at a time, each change saved before its reply."""
import ipaddress, json, os, re, socket, threading, uuid
from pathlib import Path
import practice_host

CONFIG = Path(os.environ["NIOSX_CONFIG"])
STORE = CONFIG.with_name("portal.json")
VIEW = "dns/view/default"
SPACE = "ipam/ip_space/practice"
ZONE = "dns/auth_zone/example"
SITE_ZONE = "dns/auth_zone/practice"
LISTS = "/api/atcfw/v1/named_lists"
objects = json.loads(STORE.read_text()) if STORE.exists() else {
    VIEW: dict(name="default"),
    "dns/view/lab": dict(name="lab"),
    SPACE: dict(name="practice", tags=dict(Site="practice", Region="Americas")),
    "ipam/address_block/practice": dict(space=SPACE, address="192.0.2.0", cidr=24, name="practice"),
    "ipam/subnet/example": dict(space=SPACE, address="192.0.2.0", cidr=24, parent="ipam/address_block/practice"),
    SITE_ZONE: dict(fqdn="practice.lab.example.com", view=VIEW, primary_type="cloud", version=1),
    "dns/record/practice": dict(zone=SITE_ZONE, name_in_zone="www", type="A", rdata=dict(address="192.0.2.10")),
    ZONE: dict(fqdn="example.com", view=VIEW, primary_type="cloud", version=1),
    "dns/record/web": dict(zone=ZONE, name_in_zone="www", type="A", rdata=dict(address="192.0.2.10")),
    "dns/record/mail": dict(zone=ZONE, name_in_zone="mail", type="A", rdata=dict(address="192.0.2.11")),
}
# DHCP to move: an old pair with three networks. One range has no server, and one is on another server already.
OFFICES, PAIR, BRANCH = "ipam/ip_space/offices", "dhcp/ha_group/old", "dhcp/host/903"
for key, value in {
    OFFICES: dict(name="offices"),
    "ipam/subnet/in-use": dict(space=OFFICES, address="203.0.113.0", cidr=26, name="in-use", dhcp_host="dhcp/host/1208"),
    "dhcp/host/901": dict(name="old-dhcp-1", type="bloxone_ddi", ip_space=OFFICES),
    "dhcp/host/902": dict(name="old-dhcp-2", type="bloxone_ddi", ip_space=OFFICES),
    BRANCH: dict(name="branch-dhcp", type="bloxone_ddi", ip_space=OFFICES),
    "dhcp/host/904": dict(name="grid-member", type="nios_ddi"),
    PAIR: dict(name="old-pair", mode="active-active", ip_space=OFFICES, hosts=[dict(host="dhcp/host/901"), dict(host="dhcp/host/902")]),
    **{"ipam/subnet/" + name: dict(space=OFFICES, address="198.51.100.%d" % n, cidr=26, name=name, dhcp_host=PAIR)
       for name, n in (("boston", 0), ("denver", 64), ("austin", 128))},
    **{"ipam/range/" + name: dict(space=OFFICES, start="198.51.100.%d" % n, end="198.51.100.%d" % (n + 20), name="", dhcp_host=server,
                                  parent="ipam/subnet/" + name.partition("-")[0])
       for name, n, server in (("boston-1", 10, PAIR), ("denver-1", 70, PAIR), ("denver-2", 100, None), ("austin-1", 140, BRANCH))},
}.items():
    objects.setdefault(key, value)      # practice data from an older version gets them too


def inventory(kind):
    if kind in ("detail_hosts", "dns/host"):
        owner = practice_host.owner()
        others = [dict(id="0", display_name="%s-250" % ("another" if owner != "another" else "someone"), ip_address="192.0.2.30"),
                  dict(id="2", display_name=owner + "-west-252", ip_address="192.0.2.32")]
        rows = [dict(host, composite_status="online", services=["dns"]) for host in others] + list(practice_host.hosts())
        for host in sorted(rows, key=lambda host: int(host["id"])):
            if kind == "detail_hosts":
                yield host
            elif "dns" in host["services"]:
                yield dict(id="dns/host/" + host["id"], name=host["display_name"], address=host["ip_address"])
    if kind == "dhcp/host":
        for host in practice_host.hosts():
            if "dhcp" in host["services"]:
                oid = "dhcp/host/" + host["legacy_id"]
                space = next((o["space"] for o in objects.values() if o.get("dhcp_host") == oid),
                             OFFICES if host["id"] in ("3", "4") else "")
                yield dict(id=oid, name=host["display_name"], type="bloxone_ddi", ip_space=space)
    for oid, obj in sorted(objects.items()):
        if oid.rpartition("/")[0] == kind:
            yield dict(obj, id=oid)


def saved(code, data):
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(objects))
    tmp.replace(STORE)
    return code, data


def named_lists(method, path, body, query):
    if path == LISTS:
        if method == "GET":
            rows = [v for k, v in objects.items() if k.startswith(LISTS + "/")]
            start = int(query.get("_offset", 0))
            return 200, {"results": rows[start:start + int(query.get("_limit", 1000))]}
        if method == "POST":
            ident = uuid.uuid4().int % 2**48 + 1
            obj = dict(body, id=ident, policies=[])
            objects[LISTS + "/" + str(ident)] = obj
            return saved(201, {"results": obj})
    key = path.removesuffix("/items")
    obj = objects.get(key)
    if not obj:
        return 404, {}
    if method == "GET":
        return 200, {"results": obj}
    if method == "PATCH" and path.endswith("/items"):
        items = obj.setdefault("items_described", [])
        deleted = {entry["item"] for entry in body.get("deleted_items_described", [])}
        items[:] = [entry for entry in items if entry["item"] not in deleted]
        items.extend(body.get("inserted_items_described", []))
        return saved(200, {"results": obj})
    if method == "DELETE":
        del objects[key]
        return saved(204, {})
    return 405, {}


def parent_network(body):
    address = ipaddress.ip_address(body.get("address") or body["start"])
    parents = []
    for kind in ("ipam/subnet", "ipam/address_block"):
        for obj in inventory(kind):
            if obj["space"] != body["space"]:
                continue
            network = ipaddress.ip_network((obj["address"], obj["cidr"]))
            if address in network and network.prefixlen < body.get("cidr", address.max_prefixlen + 1):
                parents.append((network.prefixlen, obj["id"]))
    return max(parents, default=(0, None))[1]


def request(method, path, body, query):
    if method == "GET" and path == "/api/infra/v1/detail_services":
        pool = query["_filter"].split('"')[1]
        rows = [dict(id=h["id"] + s, service_type=s, hosts=[dict(id=h["id"])], composite_state="started")
                for h in practice_host.hosts() if h["pool"]["pool_id"] == pool for s in h["services"]]
        return 200, dict(results=rows[int(query.get("_offset", 0)):])
    if path == "/v2/current_user":
        return 200, {"result": {"account_id": "Practice"}}
    if path.startswith(LISTS):
        return named_lists(method, path, body, query)
    kind = "detail_hosts" if path == "/api/infra/v1/detail_hosts" else path.removeprefix("/api/ddi/v1/")
    if method == "GET":
        if kind.count("/") == 2:
            found = next((obj for obj in inventory(kind.rpartition("/")[0]) if obj["id"] == kind), None)
            return (200, {"result": found}) if found else (404, {})
        tag = "_tfilter" in query
        expression = query.get("_tfilter") or query.get("_filter", "")
        terms = re.findall(r'(\w+)(==|~)"([^"]*)"', expression)
        if expression and not terms:
            return 400, {}
        rows = []
        for obj in inventory(kind):
            fields = obj.get("tags", {}) if tag else obj
            if all(fields.get(k) == v if op == "==" else v in fields.get(k, "") for k, op, v in terms):
                rows.append(obj)
        start = int(query.get("_offset", 0))
        limit = int(query.get("_limit", 1000))
        limit = limit if limit > 1000 else min(2, limit) if "_limit" in query else limit     # short pages, so paging is practised too
        return 200, {"results": rows[start:start + limit]}
    if method == "POST":
        oid = kind + "/" + str(uuid.uuid4())
        if kind in ("ipam/address", "ipam/range", "ipam/subnet", "ipam/address_block"):
            parent = parent_network(body)
            if parent:
                body = dict(body, parent=parent)
        objects[oid] = body
        if kind == "dns/auth_zone":
            objects[oid] = dict(body, version=1)
            for t in ("NS", "SOA"):
                objects["dns/record/" + str(uuid.uuid4())] = dict(zone=oid, name_in_zone="", type=t, source=["SYSTEM"])
        result = 201, {"result": {"id": oid}}
    elif method in ("PATCH", "DELETE") and kind not in objects:
        return 404, {}
    elif method == "PATCH":
        if not ((kind.startswith("dns/auth_zone/") and set(body) == {"disabled"})
                or (kind.startswith("ipam/address_block/") and set(body) == {"tags"})
                or (kind.startswith(("ipam/subnet/", "ipam/range/")) and set(body) == {"dhcp_host"})):
            return 400, {}
        objects[kind].update(body)
        result = 200, {"result": dict(objects[kind], id=kind)}
    elif method == "DELETE":
        if "version" in query and str(query["version"]) != str(objects[kind].get("version")):
            return 409, {}
        del objects[kind]
        for oid, record in list(objects.items()):
            if record.get("zone") == kind:
                del objects[oid]
        result = 204, {}
    else:
        return 405, {}
    return saved(*result)


def resolver(ip):
    """One UDP question on loopback. Only records on this simulated secondary can answer."""
    host = next((h["id"] for h in inventory("dns/host") if h["address"] == ip), None)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(4)

    def answer():
        with sock:
            try:
                q, peer = sock.recvfrom(512)
            except OSError:
                return
            for r in inventory("dns/record"):
                zone = objects[r["zone"]]
                if zone.get("disabled") or r["type"] != "A" or {"host": host} not in zone.get("internal_secondaries", []):
                    continue
                name = r["name_in_zone"] + "." + zone["fqdn"]
                wire = b"".join(bytes([len(p)]) + p.encode() for p in name.split("."))
                if q[12:] == wire + b"\0\0\1\0\1":
                    sock.sendto(q[:2] + b"\x84\0\0\1\0\1\0\0\0\0" + q[12:] +
                                b"\xc0\x0c\0\1\0\1\0\0\0\x3c\0\4" + socket.inet_aton(r["rdata"]["address"]), peer)
                    return
            sock.sendto(q[:2] + b"\x84\3" + q[4:], peer)

    threading.Thread(target=answer, daemon=True).start()
    return sock.getsockname()
