"""Only whole Portal lists can show that nothing uses a host."""
import json, sys
from harness import report
from portal_helpers import calls, niosx, same, seed, test

HOST = dict(id="h1", display_name="tester-253", legacy_id="53", disconnected_at="2026-09-14T00:00:00Z")
DNS, DHCP = "dns/host/53", "dhcp/host/53"
USES = {"ipam/subnet/1": dict(dhcp_host=DHCP, address="192.0.2.0", cidr=24), "ipam/range/1": dict(dhcp_host=DHCP, start="192.0.2.100")}
USES.update({"dhcp/ha_group/1": dict(name="pair-1", hosts=[dict(host=DHCP)]),
             "dns/auth_zone/1": dict(fqdn="a.example.com.", internal_secondaries=[dict(host=DNS)]),
             "dns/auth_nsg/1": dict(name="ns-1", internal_secondaries=[dict(host=DNS)]),
             "dns/forward_zone/1": dict(fqdn="b.example.com.", hosts=[DNS]), "dns/forward_nsg/1": dict(name="ns-2", hosts=[DNS])})


def old(ws, *hosts, **env):
    return niosx(ws, "old", "--json", STUB_HOSTS=json.dumps(hosts), **env)


@test("every kind of use, including a second page, only this owner")
def references(ws):
    seed(ws, dict(USES, **{"dns/auth_zone/0": dict(fqdn="c.example.com."), "ipam/subnet/2": dict(dhcp_host="dhcp/host/12", address="192.0.2.0", cidr=25)}))
    rc, out = old(ws, HOST, dict(HOST, id="h2", display_name="tester-west-253"), STUB_PAGE_CAP="1")
    same(rc, 0, out)
    row, = json.loads(out)
    same(row.pop("uses"), ["network 192.0.2.0/24", "DHCP range 192.0.2.100", "DHCP pair pair-1", "DNS zone a.example.com", "DNS zone b.example.com",
                           "name server group ns-1", "name server group ns-2"], "what uses it")
    same(row, dict(name="tester-253", disconnected_at=HOST["disconnected_at"]), "host")
    assert all(line.startswith("GET ") for line in calls(ws))


@test("no legacy id is unknown, never unused")
def missing(ws):
    rc, out = old(ws, dict(id="h1", display_name="tester-253"))
    same(rc, 0, out)
    same(json.loads(out)[0]["uses"], None, "unknown")


@test("a later page failed")
def partial(ws):
    seed(ws, USES)
    rc, out = old(ws, HOST, STUB_PAGE_FAIL="1")
    assert rc and HOST["display_name"] not in out, out


@test("two hosts with one name")
def duplicate(ws):
    rc, out = old(ws, HOST, dict(HOST, id="h2", legacy_id="54"))
    assert rc and "More than one" in out, out


sys.exit(report())
