"""When each of your hosts was last connected, and what uses it. A missing legacy id means unknown use."""
import json, re, sys
from portal import DDI, Stop, every, owner, rows


def whole(kind):
    """A whole list in one answer. In pages, one that changes meanwhile can hide a row. The account has about 1,500 zones."""
    found = rows("host use", DDI + kind, _order_by="id", _limit=5000, _offset=0)
    if found and rows("host use", DDI + kind, _order_by="id", _limit=1, _offset=len(found)):
        raise Stop("The Portal has more than it can show at once, so it is not known what uses your hosts.")
    return found


def old():
    mine = re.compile(re.escape(owner()) + "-[A-Za-z0-9]+")
    hosts, refs = {}, []
    for row in every("Portal hosts", "/api/infra/v1/detail_hosts"):
        name = row["display_name"]
        if not row["id"] or not isinstance(name, str):
            raise ValueError
        if not mine.fullmatch(name):
            continue
        if name in hosts:
            raise Stop("More than one host is named %s. Check the names in the Portal." % name)
        legacy = str(row.get("legacy_id") or "")
        uses = [] if legacy else None
        hosts[name] = dict(name=name, disconnected_at=row.get("disconnected_at"), uses=uses)
        if legacy:
            if not re.fullmatch("[A-Za-z0-9_-]+", legacy):
                raise ValueError
            # Every way the Portal is known to point at a host: by service, by its own id, by its serial.
            refs.append((legacy, re.compile('"(?:(?:dns|dhcp|infra)/host/)?(?:%s)"' % "|".join(
                re.escape(str(i)) for i in (legacy, row["id"], row.get("ophid")) if i)), uses))
    # Networks and ranges are far too many to read them all, so only those of these hosts are asked for.
    for legacy, _, uses in refs:
        for kind, what in (("ipam/subnet", "network"), ("ipam/range", "DHCP range")):
            for row in every("host use", DDI + kind, _filter='dhcp_host=="dhcp/host/%s"' % legacy):
                uses.append("%s %s" % (what, "%s/%s" % (row["address"], row["cidr"]) if what == "network" else row["start"]))
    # A zone can point at a host in several fields, and in more ways than this knows. So the whole row is searched.
    for kind, name, what in (("dhcp/ha_group", "name", "DHCP pair"), ("dns/auth_zone", "fqdn", "DNS zone"), ("dns/forward_zone", "fqdn", "DNS zone"),
                             ("dns/auth_nsg", "name", "name server group"), ("dns/forward_nsg", "name", "name server group")):
        for row in whole(kind) if refs else ():
            text = json.dumps(row)
            for _, pattern, uses in refs:
                if pattern.search(text):
                    uses.append("%s %s" % (what, row[name].rstrip(".")))
    return list(hosts.values())


if __name__ == "__main__":
    if sys.argv[1:] != ["--json"]:
        sys.exit("Use ./niosx old --json")
    try:
        print(json.dumps(old()))
    except Stop as error:
        sys.exit(str(error))
    except (ValueError, KeyError, TypeError, AttributeError):
        sys.exit("The Portal gave an incomplete answer. Check the hosts in the Portal and try again.")
