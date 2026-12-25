#!/usr/bin/env python3
"""Meeting checks, including the root command and both failure paths."""
import json, os, sys
from harness import case, report

GOOD = dict(STUB_DISPLAY_MATCH="1", STUB_HOST_REGISTERED="1", STUB_QM_STATUS="running")


def built(ws, services=("dns",), second=False):
    hosts = {"tester-250": {"pool_id": "infra/pool/p1", "services": services}}
    if second:
        hosts["tester-251"] = {"pool_id": "infra/pool/p2", "services": ["ntp"]}
    json.dump(hosts, open(ws.hosts_json, "w"))


def ready(title, env=None, setup=built, args=(), rc=1, has=(), **kw):
    case(title, "../niosx", ("ready",) + args, env=dict(GOOD, **(env or {})),
         setup=setup, rc=rc, has=list(has) + (["NOT READY:"] if rc == 1 else []),
         log_hasnt=["KEY-IN-ARGS", "WRITE", "QM-START", "ALLOCATE", "RSYNC",
                    "REMOTE-SCRIPT", "TOFU", "MKDIR", "SSH:"], **kw)


ready("ready reads only, filters both endpoints and keeps the key private", rc=0,
      has=["READY", "tester-250-dns present", "cannot confirm write access"],
      hasnt=["NOT READY", "FAKE-API-KEY", "FIX", "LOOK"],
      log_has=["QM-LIST", 'display_name=="tester-250"', 'name~"tester-250-"'])
for code, message in [("401", "rejected"), ("403", "forbidden"), ("503", "HTTP 503")]:
    ready("key check " + code, dict(STUB_HTTP=code),
          has=[message, "Portal checks skipped", "VM 250 running"], hasnt=["not registered", "FAKE-API-KEY"])
ready("Portal unreachable", dict(STUB_APPS_FAIL="1"), has=["Portal unreachable"])
ready("missing key", setup=lambda w: (built(w), os.unlink(w.secrets)), has=["API key missing"])
ready("swapped key", setup=lambda w: (built(w), open(w.secrets, "w").write(
      'infoblox_api_key = "dummy.ibjt"')), has=["is a join token"])
ready("stopped VM", dict(STUB_QM_STATUS="stopped"), has=["qm start 250", "tester-250-dns present"])
ready("non-root checks and start instructions use sudo", dict(STUB_QM_STATUS="stopped"),
      setup=lambda w: (built(w), open(w.config, "a").write("PVE=jsmith@stub.invalid\n")),
      has=["ssh jsmith@stub.invalid sudo -n qm start 250"], log_has=["SSH-SUDO"])
ready("required LOOK blocks readiness", dict(STUB_SERVICES="invalid"),
      has=["LOOK  tester-250 Portal service lookup failed", "NOT READY: 0 to fix, 1 could not be checked"])
ready("missing VM", dict(STUB_QM_LIST=""), has=["VM missing", "Portal host online"])
ready("bare empty object", dict(STUB_DISPLAY_MATCH="0"), has=["not registered"])
ready("offline host", dict(STUB_STATUS="offline"), has=["Portal host: offline", "dns present"])
ready("wrong service host", dict(STUB_SERVICES='{"results":[{"name":"tester-250-dns",'
      '"configs":[{"host_id":"infra/host/other"}]}]}'), has=["tester-250-dns missing"])
ready("missing service", setup=lambda w: built(w, ["ntp"]), has=["tester-250-ntp missing"])
ready("Proxmox unreachable", dict(STUB_SSH_FAIL="1"), has=["Proxmox checks skipped", "dns present"])
ready("image only needed to build", setup=lambda w: (built(w), os.unlink(w.img)),
      rc=0, has=["Image missing (build only)", "READY"], hasnt=["NOT READY"])
ready("token only needed to build", setup=lambda w: (built(w), os.unlink(w.token)),
      rc=0, has=["Join token missing", "READY"])
ready("invalid owner still checks both sides", owner="lab", has=["FIX   Invalid config.env",
      "VM 250 running", "dns present"])

TWO = dict(STUB_QM_LIST="250 tester-250 running\n251 tester-251 running", STUB_SERVICES=json.dumps(
    {"results": [{"name": n, "configs": [{"host_id": "infra/host/jbeuiwrsmjsteobvhe3geolegjqtoobtmrsdqntemvsdqmzumu2tmytbgq3wizjweaqcaiba"}]}
                 for n in ("tester-250-dns", "tester-251-ntp")]}))
ready("two healthy hosts", TWO, setup=lambda w: built(w, second=True), rc=0,
      has=["tester-250-dns present", "tester-251-ntp present", "READY"], hasnt=["NOT READY"])
ready("second host down", dict(TWO, STUB_QM_LIST="250 tester-250 running\n251 tester-251 stopped"),
      setup=lambda w: built(w, second=True), has=["qm start 251", "NOT READY: 1 to fix"])
def left_off(value, second=True):
    return lambda w: (built(w, second=second), open(w.config, "a").write('LEFT_OFF="%s"\n' % value))


ONE_OFF = dict(TWO, STUB_QM_LIST="250 tester-250 running\n251 tester-251 stopped")
ready("server left off on purpose is not a fault", ONE_OFF, setup=left_off("251"), rc=0,
      has=["OFF   tester-251 VM 251", "tester-250-dns present", "READY"],
      hasnt=["NOT READY", "qm start", "tester-251-ntp", "Portal only"])
ready("every server left off", dict(STUB_QM_STATUS="stopped"), setup=left_off("9 250", False), rc=0,
      has=["OFF   tester-250 VM 250", "READY (Portal only"], hasnt=["NOT READY", "qm start"])
ready("rejected key still blocks when every server is off", dict(STUB_QM_STATUS="stopped", STUB_HTTP="401"),
      setup=left_off("250", False), has=["Portal rejected", "NOT READY: 1 to fix"])
ready("asking for a left-off server still checks it", ONE_OFF, setup=left_off("251"), args=("251",),
      has=["qm start 251", "tester-251-ntp present"], hasnt=["OFF "])
ready("left off but running is checked", TWO, setup=left_off("251"), rc=0,
      has=["tester-251 VM 251 running", "tester-251-ntp present"], hasnt=["OFF "])
ready("left off never matches part of an ID", ONE_OFF, setup=left_off("25 2510"),
      has=["qm start 251"], hasnt=["OFF "])
ready("left-off server with Proxmox unreachable", dict(TWO, STUB_SSH_FAIL="1"), setup=left_off("251"),
      has=["Proxmox checks skipped", "tester-251-ntp present"], hasnt=["OFF "])
ready("left-off list that is not VM IDs", ONE_OFF, setup=left_off("tester-251"),
      has=["Invalid config.env LEFT_OFF", "qm start 251"])
ready("two VMs share a name", dict(STUB_QM_LIST="300 tester-250 running\n250 tester-250 stopped"),
      has=["more than one VM"], hasnt=["running"])
ready("VM has another name", dict(STUB_QM_LIST="250 other-vm running"),
      has=["VM 250 is called other-vm"], hasnt=["VM missing"])


def custom(ws):
    json.dump({"edge1": {"pool_id": "infra/pool/p1", "services": []}}, open(ws.hosts_json, "w"))


ready("ID finds a custom name", dict(STUB_QM_LIST="250 edge1 running"), setup=custom,
      args=("250",), rc=0, has=["edge1 VM 250 running", "edge1 Portal host online"])
ready("asked for one VM, name is on another",
      dict(STUB_QM_LIST="250 other-vm stopped\n300 tester-250 running"), args=("250",),
      has=["tester-250 is VM 300"], hasnt=["VM 300 running"])
ready("stalled Proxmox does not hang", dict(STUB_SSH_SLEEP="20", NIOSX_SSH_TIMEOUT="1"),
      has=["Proxmox unreachable", "dns present"], hasnt=["[[TIMEOUT]]"])
ready("status not reported", dict(STUB_STATUS=""), has=["Portal status unknown"])
ready("build settings missing", setup=lambda w: (built(w), open(w.config, "a").write(
      "POOL=\nBRIDGE=\nIMG=\n")), rc=0, has=["POOL or BRIDGE", "Image missing", "READY"], hasnt=["NOT READY"])
ready("Windows line endings", setup=lambda w: (built(w), open(w.config, "a").write(
      'OWNER="tester\r"\n')), has=["line endings"])
ready("bad PVE counts once", setup=lambda w: (built(w), open(w.config, "a").write("PVE=CHANGEME\n")),
      has=["Invalid config.env PVE", "NOT READY: 1 to fix"], hasnt=["could not be checked"])
ready("too many arguments", args=("250", "251"), rc=2)
ready("one host", setup=lambda w: built(w, second=True), args=("250",), rc=0,
      has=["tester-250"], hasnt=["tester-251"])
ready("unknown ID", args=("999",), has=["No saved host for VM 999"])
ready("bad ID", args=("oops",), rc=2)
ready("missing config", setup=lambda w: os.unlink(w.config), rc=2)
ready("fresh clone", setup=None, has=["nothing built yet: ./niosx deploy"])
case("list explains rejection", "list-niosx.sh", env=dict(STUB_HTTP="401"), rc=0,
     has=["rejected", "your name > API Keys", "Terraform"], log_hasnt=["KEY-IN-ARGS"])
case("list distinguishes network failure", "list-niosx.sh", env=dict(STUB_APPS_FAIL="1"),
     rc=0, has=["Portal unreachable"], hasnt=["rejected"])
sys.exit(report())
