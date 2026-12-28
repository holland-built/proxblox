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

    for kind, field in (("ipam/subnet", "dhcp_host"), ("ipam/range", "dhcp_host"),
                        ("ipam/address_block", "dhcp_host"), ("dhcp/fixed_address", "dhcp_host"),
                        ("dhcp/ha_group", "hosts"), ("dns/auth_zone", "internal_secondaries"),
                        ("dns/forward_zone", "hosts"), ("dns/auth_nsg", "internal_secondaries"), ("dns/forward_nsg", "hosts")):
        prefix = "dns/host/" if kind.startswith("dns/") else "dhcp/host/"
        for row in every("host use", DDI + kind, _fields="id," + field):
            if not row["id"]:
                raise ValueError
            value = row.get(field)
            if value is None or value == "":
                continue
            refs = [value] if field == "dhcp_host" else value
            if not isinstance(refs, list):
                raise ValueError
            for ref in refs:
                if field == "internal_secondaries" or kind == "dhcp/ha_group":
                    ref = ref["host"]
                if isinstance(ref, dict) and kind == "dns/forward_nsg":
                    ref = ref["host"]
                if field == "dhcp_host" and ref.startswith("dhcp/ha_group/"):
                    continue
                if not ref.startswith(prefix) or not ref[len(prefix):] or "/" in ref[len(prefix):]:
                    raise ValueError
                if ref[len(prefix):] in by_id:
                    by_id[ref[len(prefix):]].append(row["id"])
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
