"""Read all references before returning anything. A missing legacy id means unknown use."""
import json, re, sys
from portal import DDI, Stop, every, owner


def old():
    mine = re.compile(re.escape(owner()) + "-[A-Za-z0-9]+")
    hosts, by_id = {}, {}
    for row in every("Portal hosts", "/api/infra/v1/detail_hosts", _fields="id,display_name,legacy_id,disconnected_at"):
        name = row["display_name"]
        if not row["id"] or not isinstance(name, str):
            raise ValueError
        if not mine.fullmatch(name):
            continue
        if name in hosts:
            raise Stop("More than one host is named %s. Check the names in the Portal." % name)
        legacy = row.get("legacy_id")
        uses = [] if legacy else None
        hosts[name] = dict(name=name, disconnected_at=row.get("disconnected_at"), uses=uses)
        if legacy:
            if not re.fullmatch("[A-Za-z0-9_-]+", str(legacy)) or str(legacy) in by_id:
                raise ValueError
            by_id[str(legacy)] = uses

    # Networks and ranges are far too many to read them all, so only those of these hosts are asked for.
    for legacy, uses in by_id.items():
        for kind, what in (("ipam/subnet", "network"), ("ipam/range", "DHCP range")):
            for row in every("host use", DDI + kind, _filter='dhcp_host=="dhcp/host/%s"' % legacy):
                uses.append("%s %s" % (what, "%s/%s" % (row["address"], row["cidr"]) if what == "network" else row["start"]))
    # The Portal refuses such a question about these, so they are all read.
    for kind, field, name, what in (("dhcp/ha_group", "hosts", "name", "DHCP pair"), ("dns/auth_zone", "internal_secondaries", "fqdn", "DNS zone"),
                                    ("dns/forward_zone", "hosts", "fqdn", "DNS zone"), ("dns/auth_nsg", "internal_secondaries", "name", "name server group"),
                                    ("dns/forward_nsg", "hosts", "name", "name server group")):
        prefix = "dns/host/" if kind.startswith("dns/") else "dhcp/host/"
        for row in every("host use", DDI + kind, _fields="id,%s,%s" % (name, field)):
            if not row["id"] or not isinstance(row.get(field), (list, type(None))):
                raise ValueError
            for ref in row.get(field) or []:
                ref = ref["host"] if isinstance(ref, dict) else ref
                if not ref.startswith(prefix):
                    raise ValueError
                if ref[len(prefix):] in by_id:
                    by_id[ref[len(prefix):]].append("%s %s" % (what, row[name].rstrip(".")))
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
