#!/usr/bin/env python3
"""The screen-share walk works without credentials or a network."""
import json, os, sys
from harness import case, report


def built(ws):
    os.unlink(ws.config)
    json.dump({"tester-250": {"pool_id": "infra/pool/1", "services": ["dns", "ntp"]},
               "tester-251": {"pool_id": "infra/pool/2", "services": ["dhcp"]}},
              open(ws.hosts_json, "w"))


def show(title, args=(), setup=built, rc=0, has=(), omit=()):
    case(title, "../niosx", ("show",) + args, setup=setup, rc=rc,
         has=list(has) + ["run ./niosx ready first."],
         hasnt=list(omit) + ["stub-proxmox", "root@", "10.0.0.9", "FAKE-", "infra/pool"],
         log_hasnt=["SSH", "CURL", "TOFU", "RSYNC"])


show("offline walk", has=["1. Open Proxmox", "running", "2.", "Infrastructure > Hosts",
     "online", "3.", "tester-250-dns", "tester-250-ntp", "tester-251-dhcp", "Say:"])
show("one VM", ("250",), has=["tester-250"], omit=["tester-251", "dhcp"])
show("unknown VM", ("999",), rc=1, has=["No saved host"], omit=["tester-250"])
show("host with no services", setup=lambda w: json.dump({"tester-250": {"pool_id": "x", "services": []}},
     open(w.hosts_json, "w")), has=["reports its status"], omit=["3."])
show("empty walk", setup=None, has=["nothing built yet"], omit=["Proxmox"])


def left_off(value):
    def setup(ws):
        text = open(ws.config).read()
        built(ws)
        open(ws.config, "w").write(text + 'LEFT_OFF="%s"\n' % value)
    return setup


show("walk skips servers left off", setup=left_off("251"), has=["Search for tester-250", "Skipped tester-251"],
     omit=["tester-251-dhcp"])
show("walk with every server left off", setup=left_off("250 251"),
     has=["Skipped tester-250", "Skipped tester-251"], omit=["Open Proxmox"])
show("walk for a named left-off server", ("251",), setup=left_off("251"), has=["tester-251-dhcp"])
show("a broken config does not stop a named walk", ("250",), setup=lambda w: (left_off("")(w),
     open(w.config, "a").write("exit 9\n")), has=["tester-250-dns"])
sys.exit(report())
