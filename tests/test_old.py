"""Only whole Portal lists can show that nothing uses a host."""
import json, sys
from harness import report
from portal_helpers import calls, niosx, same, seed, test

HOST = dict(id="h1", display_name="tester-253", legacy_id="53", disconnected_at="2026-09-14T00:00:00Z")
DNS, DHCP = "dns/host/53", "dhcp/host/53"
USES = {kind + "/1": dict(dhcp_host=DHCP) for kind in ("ipam/subnet", "ipam/range", "ipam/address_block", "dhcp/fixed_address")}
USES.update({"dhcp/ha_group/1": dict(hosts=[dict(host=DHCP)]),
             "dns/auth_zone/1": dict(internal_secondaries=[dict(host=DNS)]),
             "dns/auth_nsg/1": dict(internal_secondaries=[dict(host=DNS)]),
             "dns/forward_zone/1": dict(hosts=[DNS]), "dns/forward_nsg/1": dict(hosts=[DNS])})


def old(ws, *hosts, **env):
    return niosx(ws, "old", "--json", STUB_HOSTS=json.dumps(hosts), **env)


@test("every kind of use, including a second page, only this owner")
def references(ws):
    seed(ws, dict(USES, **{"dns/auth_zone/0": {}, "ipam/subnet/2": dict(dhcp_host="dhcp/host/12")}))
    rc, out = old(ws, HOST, dict(HOST, id="h2", display_name="tester-west-253"), STUB_PAGE_CAP="1")
    same(rc, 0, out)
    row, = json.loads(out)
    same(sorted(row.pop("uses")), sorted(USES), "what uses it")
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
