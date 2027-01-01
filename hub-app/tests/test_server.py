"""Exercise the real HTTP handler and CLI, only the Portal is a stub."""
import http.client, json, os, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP.parent / "tests")]
import server
import lab
from harness import STUBS

DEMO = dict(name="sample", region="Europe", server="")
ONE = dict(job="one", kind="record", where="example.com", name="web", type="A", value="192.0.2.8", ticket="T-123")
SAME = {"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"}


class Server(unittest.TestCase):
    practice = False

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        env = patch.dict(os.environ, STUB_PORTAL="1", HUB_DEMO="1" if self.practice else "0", STUB_LOG=str(folder / "stub.log"),
                         PATH=STUBS + os.pathsep + os.environ["PATH"])
        env.start()
        self.addCleanup(env.stop)
        self.root = folder / "data"
        self.key = folder / "mounted"
        self.key.write_text("fictional")
        self.http = server.serve(("127.0.0.1", 0), self.root, self.key)
        threading.Thread(target=self.http.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

    def request(self, path, body=None, status=200, headers=SAME):
        client = http.client.HTTPConnection(*self.http.server_address, timeout=30)
        if body is None:
            client.request("GET", path)
        else:
            client.request("POST", "/api/" + path, json.dumps(body), headers)
        response = client.getresponse()
        data = response.read()
        client.close()
        self.assertEqual(response.status, status, data)
        self.assertIn("default-src 'none'", response.getheader("Content-Security-Policy"))
        lines = [json.loads(line) for line in data.splitlines()]
        self.lines = lines
        if status >= 400:
            self.assertTrue(lines[-1]["error"])
        return lines[-1]

    def test_origin_and_owner(self):
        for headers in ({}, {"Sec-Fetch-Site": "cross-site"}, {"Origin": "https://elsewhere.invalid"},
                        dict(SAME, Origin="null"), dict(SAME, Origin="https://elsewhere.invalid")):
            self.request("owner", {"owner": "alex"}, 403, headers)
        self.request("owner", {}, 415, {"Sec-Fetch-Site": "same-origin"})
        for name in ("Se", "tests", "-bad", "admin", "x", "a" * 21, "x\nrm", "a;b", {}):
            self.request("owner", {"owner": name}, 400)
        origin = "http://%s:%d" % self.http.server_address
        self.request("owner", {"owner": "alex"}, headers={"Origin": origin, "Content-Type": "application/json"})
        self.assertEqual(self.request("/api/state")["owner"], "alex")
        self.request("/../server.py", status=404)

    def test_state(self):
        self.assertEqual(self.request("/api/state")["account"], "Token Labs")
        with patch.dict(os.environ, STUB_ACCOUNT="acct-9"):    # a long id is never shown in place of a name
            state = self.request("/api/state")
            self.assertEqual((state["key"], state["account"]), ("ok", ""))
        for code, want in (("401", "rejected"), ("500", "unreachable")):
            with patch.dict(os.environ, STUB_HTTP=code):
                self.assertEqual(self.request("/api/state")["key"], want)
        self.key.write_text("")
        self.assertTrue(self.request("/healthz")["ok"])
        state = self.request("/api/state")
        self.assertEqual(state["key"], "missing")
        self.assertIn("Portal", state["key_help"])

    def test_files(self):
        for name in ("../x.csv", ".env", "bad.sh", "/a.csv"):
            self.request("files", dict(name=name, text="a"), 400)
        self.request("files", dict(name="x.csv", text="a" * 524289), 413)
        self.request("files", dict(name="x.csv", text="a" * 524288))
        (self.root / "changes" / "link.csv").symlink_to(self.key)
        self.assertEqual(self.request("files", {}), {"files": ["x.csv"]})
        self.request("plan", dict(job="bulk", file="link.csv"), 400)

    def test_one_fields(self):
        for bad in (dict(kind="zone"), dict(where="--json"), dict(name="bad/name"),
                    dict(type="NS"), dict(value="bad\ntext"), dict(ticket=[]), dict(kind="reserve"),
                    dict(kind="block", type="", where='bad"space'), dict(kind="reserve", type="", value="--json")):
            with self.subTest(bad=bad):
                self.request("plan", dict(ONE, **bad), 400)
        self.request("clear", dict(job="one", run="../bad"), 400)

    def test_token(self):
        self.request("owner", dict(owner="alex"))
        def planned():
            return dict(DEMO, confirm=self.request("plan", DEMO)["confirm"])
        start = planned()
        self.request("start", dict(start, region="Americas"), 409)
        self.request("start", start, 409)
        start = planned()
        self.key.write_text("different")
        self.request("start", start, 409)
        start = planned()
        self.request("owner", dict(owner="bob"))
        self.request("start", start, 409)
        with self.http.busy:
            self.request("plan", DEMO, 409)
        start = planned()
        run = self.request("start", start)["run"]
        self.request("start", start, 409)
        self.assertTrue(self.request("check", dict(run=run))["ready"])
        clear = dict(run=run, dry_run=False, confirm=self.request("clear", dict(run=run))["confirm"])
        self.request("clear", dict(clear, forget=run + "-2"), 409)
        clear.update(confirm=self.request("clear", dict(run=run))["confirm"])
        self.assertTrue(self.request("clear", clear)["ok"])

    def test_stop_during_create(self):
        self.request("owner", dict(owner="alex"))
        start = dict(DEMO, confirm=self.request("plan", DEMO)["confirm"])
        self.http.env["STUB_SLOW_POST"] = "1"
        thread = threading.Thread(target=self.request, args=("start", start))
        thread.start()
        try:
            for _ in range(300):
                records = list((self.root / "runs").glob("*.json"))
                if records and json.loads(records[0].read_text())["made"]:
                    break
                time.sleep(.01)
            else:
                self.fail("First create did not start")
            self.http.process.terminate()
        finally:
            thread.join(10)
        run = json.loads(records[0].read_text())
        self.assertEqual(len(run["made"]), 1)
        self.assertTrue(run["made"][0]["id"])
        self.assertTrue(self.request("clear", dict(run=run["run"]))["ok"])

    def test_lines(self):
        long = "long-name" * 8
        line = json.dumps(dict(text="Authorization: abc, token xyz", server=long, ip="fictional", dns=True))
        got = server.plain(line, ("fictional",))
        self.assertEqual(got["server"], long)
        self.assertNotIn("fictional.ibjt", str(server.plain(json.dumps(dict(text="fictional.ibjt")))))
        for word in ("abc", "xyz", "fictional"):
            self.assertNotIn(word, str(got))
        for bad in (dict(dns=1), dict(ready="yes"), dict(demo={"names": [42]}),
                    dict(unconfirmed=[{"mark": "x", "text": []}])):
            self.assertIsNone(server.plain(json.dumps(bad)))


SETTINGS = dict(proxmox="pve.example.com", user="root", pool="local-zfs", bridge="vmbr0")
VM = "name: alex-205\nnet0: virtio=02:00:5E:00:53:CD,bridge=vmbr0\nscsi0: local-zfs:vm-205-disk-0,size=64G\n" \
     "ide2: local:iso/seed-niosx-205.iso,media=cdrom\n"


class Hosts(unittest.TestCase):
    """The host jobs with the real scripts. Only Proxmox, the Portal and tofu are stubs, and the keys are made up."""
    practice = False
    request = Server.request

    def setUp(self):
        Server.setUp(self)
        self.key.write_text("made-up-portal-key")
        self.key.with_name("proxmox-key").write_text("made-up-ssh-key")
        self.key.with_name("join-token").write_text("made-up-token.ibjt")
        self.http.hosts.pause = .1
        self.request("owner", dict(owner="alex"))

    def wait(self, *states):
        for _ in range(600):
            job = self.request("/api/hosts")["jobs"][-1]
            if job["state"] in states:
                return job
            time.sleep(.05)
        self.fail("Still " + str(job))

    def ready(self, **env):
        self.http.env.update({k: v for k, v in env.items()})
        first = self.request("host-settings", SETTINGS)
        return self.request("host-settings", dict(SETTINGS, fingerprint=first["confirm"])) if "confirm" in first else first

    def test_settings(self):
        self.assertFalse(self.request("/api/hosts")["setup"]["ready"])
        self.assertEqual(self.request("/api/host-list")["hosts"], [])
        self.assertEqual(self.request("/api/hosts")["usual"], [4, 39, 209, 1, 470], "the first real build")
        self.assertIn("settings first", self.request("host-build", dict(services=["dns"]), 400)["error"])
        for change, name in ((dict(proxmox="a b"), "proxmox"), (dict(proxmox="-oProxyCommand=x"), "proxmox"), (dict(user="root;id"), "user"),
                             (dict(pool="$(id)"), "pool"), (dict(bridge="vmbr0\nIMG=x"), "bridge"), (dict(bridge=None), "bridge")):
            self.assertEqual(self.request("host-settings", dict(SETTINGS, **change), 400)["field"], name)
        self.ready()
        self.assertEqual(self.http.settings(), dict(OWNER="alex", PVE="root@pve.example.com", POOL="local-zfs", BRIDGE="vmbr0", IMG="proxmox:auto"))
        self.assertTrue(self.request("/api/hosts")["setup"]["ready"])
        self.http.hosts.token.unlink()
        setup = self.request("/api/hosts")["setup"]
        self.assertFalse(setup["ready"])
        self.assertEqual(setup["missing"], [server.hosts.NO_TOKEN])
        self.assertIn("join token", self.request("host-build", dict(services=["dns"]), 400)["error"])
        self.request("host-settings", SETTINGS, 403, {"Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"})

    def test_unreachable(self):
        self.assertIn("Cannot reach Proxmox", self.ready(STUB_SSH_FAIL="1")["problem"])
        listed = self.request("/api/host-list")
        self.assertEqual(listed["hosts"], [])
        self.assertIn("Cannot reach Proxmox", listed["problem"])

    def test_what_is_refused(self):
        self.ready()
        for change, name in ((dict(services=[]), "services"), (dict(services=["bad"]), "services"), (dict(services="dns"), "services"),
                             (dict(services=["dns", "discovery"]), "services"), (dict(name="bob-1"), "name"), (dict(name="alex-"), "name"),
                             (dict(name="alex-a b"), "name"), (dict(cores="2"), "cores"), (dict(memory="1"), "memory"), (dict(disk="63"), "disk"),
                             (dict(disk="64;id"), "disk")):
            with self.subTest(change=change):
                self.assertEqual(self.request("host-build", dict(dict(services=["dns"]), **change), 400)["field"], name)
        for services, word in ((["orpheus"], "runs only on NIOS appliances"), (["dns", "orpheus"], "runs only on NIOS appliances"),
                               (["dns", "dgw"], "Discovery Gateway needs a host of its own"), (["dgw", "discovery"], "needs a host of its own"),
                               (["discovery", "ntp"], "Network Discovery needs a host of its own")):
            refused = self.request("host-build", dict(services=services), 400)
            self.assertEqual((refused["field"], word in refused["error"]), ("services", True), refused)
        self.assertNotIn("orpheus", dict(self.request("/api/hosts")["services"]), "the account offers it, a host cannot run it")
        self.assertEqual(self.request("/api/hosts")["jobs"], [])
        for vmid in ("205;id", "1", None, "999"):
            self.request("host-remove", dict(vmid=vmid), 400)
            self.request("host-start", dict(vmid=vmid), 400)
        self.request("host-remove", dict(vmid="205", confirm="guess"), 400)
        self.request("host-again", dict(id="nope"), 400)

    def test_a_build_and_its_secrets(self):
        capture = self.root / "capture"
        self.ready(STUB_QM_CONFIG_AFTER_CREATE=VM, STUB_CAPTURE=str(capture))
        Path(os.environ["STUB_LOG"]).unlink()       # the stub calls the machine made once a script has run
        self.request("host-build", dict(services=["dns", "dhcp"], name="alex-dc1", cores="4", memory="8", disk="100"))
        for _ in range(400):
            job = self.request("/api/hosts")["jobs"][-1]
            if job["vmid"] and (self.root / "pending" / "205.json").exists():
                break
            time.sleep(.05)
        self.assertEqual((job["vmid"], job["name"]), ("205", "alex-dc1"), job)
        script = capture.read_text()
        for text in ('--name "alex-dc1"', "--cores 4", "--memory 8192", "100G", "NIOS-X_test.qcow2"):
            self.assertIn(text, script)
        self.assertNotRegex(script, r"(?i)smbios|serial=|--uuid", "a serial number was set")
        self.request("owner", dict(owner="bob"), 400)
        log = Path(os.environ["STUB_LOG"]).read_text()
        self.assertNotIn("RSYNC", log)
        self.assertEqual(self.http.hosts.private.stat().st_mode & 0o777, 0o700)
        for name in ("proxmox-key", "secrets.tfvars"):
            self.assertEqual((self.http.hosts.private / name).stat().st_mode & 0o777, 0o600)
        answers = json.dumps([self.request("/api/hosts"), self.request("/api/host-list"), self.request("/api/state")])
        kept = "".join(p.read_text(errors="replace") for p in self.root.rglob("*") if p.is_file() and p != capture)
        for secret in ("made-up-portal-key", "made-up-ssh-key", "made-up-token"):
            self.assertNotIn(secret, answers)
            self.assertNotIn(secret, kept)
            self.assertNotIn(secret, log)

    def test_a_build_that_stops(self):
        self.ready(STUB_IMAGE="")
        self.request("host-build", dict(services=["dns"]))
        job = self.wait("failed")
        self.assertIn("server image is not on Proxmox", job["text"])
        self.assertEqual(job["vmid"], "", "a number was used up")
        self.http.env.pop("STUB_IMAGE")
        self.request("host-again", dict(id=job["id"]))
        self.assertNotIn("image", self.wait("failed", "running")["text"])
        self.http.hosts.closed = True

    def test_plain_words(self):
        for output, want in (("@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @\nHost key verification failed.", "new fingerprint"),
                             ("root@pve: Permission denied (publickey).", "refused the key"), ("sudo: a password is required", "sudo without"),
                             ("ssh: connect to host pve port 22: Operation timed out", "Cannot reach Proxmox"),
                             ("!! 'x' already exists in this shared tenant", "already taken"),
                             ("!! NIOS Grid Connector (orpheus) runs only on NIOS appliances, not on a NIOS-X server.", "only on NIOS appliances"),
                             ("something else", "unexpectedly")):
            self.assertIn(want, server.hosts.explain(output))


class Lab(unittest.TestCase):
    """The host jobs from page to machine: the scripts really run, against tests/lab.py."""
    practice = False
    request, wait, ready = Server.request, Hosts.wait, Hosts.ready

    def setUp(self):
        Hosts.setUp(self)
        self.lab = lab.make(self.root.parent / "lab")
        self.http.env.update(PATH=str(self.lab / "bin") + os.pathsep + os.environ["PATH"], NIOSX_POLL="0")

    def world(self, change=None):
        with lab.World(self.lab) as world:
            if change:
                change(world)
            return json.loads(json.dumps(world))

    def built(self, **more):
        self.ready()
        self.request("host-build", dict(dict(services=["dns"]), **more))
        self.assertEqual(self.wait("done", "failed")["state"], "done", self.lines)
        return next(h for h in self.request("/api/host-list")["hosts"] if h["vmid"] == "201")

    def test_build_and_remove(self):
        row = self.built()
        self.assertEqual((row["name"], row["built"], row["on"], row["services"]), ("alex-201", True, True, ["dns"]))
        plan = self.request("host-remove", dict(vmid="201"))
        self.assertEqual((plan["machine"], plan["portal"], plan["services"]), (True, "alex-201", ["DNS"]))
        self.request("host-remove", dict(vmid="201", confirm=plan["confirm"]))
        self.assertEqual(self.wait("done", "failed")["state"], "done", self.lines)
        self.assertEqual(self.world(), dict(vms={}, hosts={}, services={}, state={}))
        self.assertEqual(self.request("/api/host-list")["hosts"], [])

    def test_a_machine_with_an_old_number(self):
        """A build failed, its machine was replaced by hand, and the newcomer has the same number and name."""
        self.ready(LAB_PORTAL_FAILS="")
        (self.lab / "before" / "qm-importdisk").write_text("sys.exit(1)")
        self.request("host-build", dict(services=["dns"]))
        job = self.wait("failed")
        self.world(lambda w: w["vms"]["201"].update(description="the password vault", status="running"))
        before = self.world()
        row = self.request("/api/host-list")["hosts"][0]
        self.assertEqual((row["vmid"], row["built"]), ("201", False))
        for path in ("host-remove", "host-start"):
            self.assertIn("did not build", self.request(path, dict(vmid="201"), 400)["error"])
        self.request("host-again", dict(id=job["id"]))
        self.assertIn("did not build", self.wait("failed")["text"])
        self.assertEqual(self.world(), before)

    def test_changes_after_the_preview(self):
        self.built()
        plan = self.request("host-remove", dict(vmid="201"))
        self.world(lambda w: w["hosts"].update(other=w["hosts"].pop("host201")))
        before = self.world()
        self.request("host-remove", dict(vmid="201", confirm=plan["confirm"]))
        self.assertIn("changed since you looked", self.wait("failed")["text"])
        self.assertEqual(self.world(), before)

    def test_fingerprints(self):
        known = self.http.hosts.known
        known.write_text("other.example.com ssh-ed25519 " + lab.KEY + "\n")
        first = self.request("host-settings", SETTINGS)
        self.assertRegex(first["confirm"], "^SHA256:.{43}$")
        self.assertFalse(first["ready"])
        self.assertNotIn("pve.example.com", known.read_text(), "accepted before anybody looked")
        self.assertIn("settings first", self.request("host-build", dict(services=["dns"]), 400)["error"])
        self.assertTrue(self.request("host-settings", dict(SETTINGS, fingerprint=first["confirm"]))["ready"])
        self.assertIn("StrictHostKeyChecking yes", (self.http.hosts.private / "ssh_config").read_text())
        (self.lab / "host-key").write_text(lab.KEY[:-4] + "1111")           # another machine answers now
        kept = known.read_text()
        for wrong in (first["confirm"], "SHA256:" + "A" * 43):
            self.assertEqual(self.request("host-settings", dict(SETTINGS, fingerprint=wrong), 400)["field"], "fingerprint")
        for wrong in ("yes", True, "SHA256:"):
            self.request("host-settings", dict(SETTINGS, fingerprint=wrong), 400)
        self.request("host-settings", dict(SETTINGS, trust=True))
        self.assertEqual(known.read_text(), kept)
        new = next(iter(self.http.hosts.scan("pve.example.com")))
        self.assertEqual(self.request("host-settings", dict(SETTINGS, fingerprint=new))["fingerprint"], new)
        self.assertEqual(known.read_text().splitlines()[0], kept.splitlines()[0], "another address lost its key")
        self.assertEqual(len(known.read_text().splitlines()), 2)
        self.assertIn("confirm", self.request("host-settings", dict(SETTINGS, proxmox="new.example.com")), "a new address is a first time")

    def test_a_removal_that_left_the_seed(self):
        self.built()
        seed = self.lab / "vz/template/iso/seed-niosx-201.iso"
        (self.lab / "before" / "qm-destroy").write_text("p = folder / 'vz/template/iso/seed-niosx-201.iso'; p.unlink(); p.mkdir()")
        plan = self.request("host-remove", dict(vmid="201"))
        self.request("host-remove", dict(vmid="201", confirm=plan["confirm"]))
        job = self.wait("failed")
        self.assertIn("start disk", job["text"])
        seed.rmdir()
        seed.write_text("token")
        row = self.request("/api/host-list")["hosts"][0]                    # still there to finish, even without the job
        self.assertEqual((row["name"], row["built"], row["gone"]), ("alex-201", True, True))
        self.assertNotIn("gone", self.request("host-remove", dict(vmid="201")))
        self.request("host-again", dict(id=job["id"]))
        self.assertEqual(self.wait("done", "failed")["state"], "done", self.lines)
        self.assertFalse(seed.exists())
        self.assertEqual(self.request("/api/host-list")["hosts"], [])

    def test_a_service_from_somewhere_else(self):
        self.built()
        self.world(lambda w: w["services"].update(x=dict(name="made by hand", type="ntp", pool="pool201", state="started")))
        self.assertIn("outside Proxblox", self.request("host-remove", dict(vmid="201"), 400)["error"])
        self.http.env["LAB_PORTAL_FAILS"] = "detail_services"
        self.assertIn("Portal did not answer", self.request("host-remove", dict(vmid="201"), 400)["error"])

    def test_a_look_at_the_list_during_a_removal(self):
        self.built()
        plan = self.request("host-remove", dict(vmid="201"))
        (self.lab / "before" / "tofu-show").write_text("time.sleep(1.5)")
        (self.http.hosts.terraform / "td.plan").write_text("the plan of a removal somewhere else")
        self.request("host-remove", dict(vmid="201", confirm=plan["confirm"]))
        while self.request("/api/hosts")["jobs"][-1]["state"] in ("queued", "running"):
            self.request("/api/host-list")
        self.assertEqual(self.request("/api/hosts")["jobs"][-1]["state"], "done", self.lines)
        self.assertTrue((self.http.hosts.terraform / "td.plan").exists(), "a list threw away a plan")

    def test_ready_is_ready(self):
        self.ready(LAB_SERVICE="starting")
        self.request("host-build", dict(services=["dns"]))
        for _ in range(600):
            if self.world()["services"]:
                break
            time.sleep(.05)
        time.sleep(1.5)
        self.assertEqual(self.request("/api/hosts")["jobs"][-1]["state"], "running", "ready too early")
        self.world(lambda w: w["services"]["s-alex-201-dns"].update(state="started"))
        self.assertEqual(self.wait("done", "failed")["state"], "done")

    def test_a_restart_right_after_the_last_step(self):
        """The app dies at the moment the scripts call it ready."""
        self.ready()
        hosts, real = self.http.hosts, self.http.hosts.script
        kept = {}
        def script(job, args, **env):
            answer = real(job, args, **env)
            if "READY" in answer[1]:
                kept.update(record=(hosts.pending / "201.json").exists(), jobs=hosts.path.read_text())
            return answer
        with patch.object(hosts, "script", script):
            self.request("host-build", dict(services=["dns"]))
            self.assertEqual(self.wait("done", "failed")["state"], "done", self.lines)
        self.assertTrue(kept["record"] or json.loads(kept["jobs"])[-1]["state"] == "done", "nothing says any more that it was built")
        self.assertFalse((hosts.pending / "201.json").exists())
        self.assertEqual(json.loads(hosts.path.read_text())[-1]["state"], "done")

    def test_one_step_left(self):
        self.ready()
        bad = self.lab / "bin/genisoimage"
        good = bad.read_text()
        (self.lab / "before" / "qm-start").write_text("(folder / 'bin/genisoimage').write_text('#!/bin/sh\\nexit 1\\n')")
        self.request("host-build", dict(services=["dns"]))
        job = self.wait("done", "failed")
        self.assertEqual((job["state"], job.get("built")), ("failed", True), job)
        self.assertIn("One step is left", job["text"])
        self.assertTrue(all(end for _, end in job["times"]))
        self.assertTrue(self.request("/api/host-list")["hosts"][0]["on"])
        bad.write_text(good)
        self.request("host-again", dict(id=job["id"]))
        self.assertEqual(self.wait("done", "failed")["state"], "done")
        self.assertNotIn("token", (self.lab / "vz/template/iso/seed-niosx-201.iso").read_text())

    def test_turn_on_with_a_token_that_went_away(self):
        self.built()
        self.world(lambda w: w["vms"]["201"].update(status="stopped"))
        with patch.object(self.http.hosts, "need_setup", lambda: self.http.hosts.token.unlink()):      # gone after the check
            self.request("host-start", dict(vmid="201"))
        self.assertEqual(self.wait("done", "failed")["state"], "done")
        self.assertEqual(self.world()["vms"]["201"]["status"], "running")

    def test_a_name_that_is_there_already(self):
        self.built(shown="alex-201")
        for body in (dict(name="alex-201"), dict(shown="alex-201")):
            self.assertIn("a host named alex-201 already", self.request("host-build", dict(dict(services=["dns"]), **body), 400)["error"])
        self.world(lambda w: (w["vms"].clear(), w["hosts"].clear(), w["services"].clear()))
        self.http.hosts.check_free("alex-201")          # gone from Proxmox: the name is free again

    def test_try_again_when_another_host_took_the_name(self):
        self.ready()
        image = self.lab / "vz/template/qcow/NIOS-X_lab.qcow2"
        image.rename(self.lab / "image")
        body = dict(services=["dns"], name="alex-dc1")
        self.request("host-build", body)
        first = self.wait("failed")
        (self.lab / "image").rename(image)
        self.request("host-build", body)
        self.assertEqual(self.wait("done", "failed")["state"], "done", self.lines)
        self.assertIn("another host named alex-dc1", self.request("host-again", dict(id=first["id"]), 400)["error"])
        self.assertEqual(self.http.hosts.jobs[0]["state"], "failed")
        self.assertEqual(list(self.world()["vms"]), ["201"])

    def test_a_new_host_with_the_name_of_one_that_is_gone(self):
        self.built(name="alex-dc1")
        self.world(lambda w: [w[part].clear() for part in w])
        Path(self.http.env["NIOSX_HOSTS_JSON"]).unlink()
        self.request("host-build", dict(services=["dns"], name="alex-dc1"))
        self.assertEqual(self.wait("done", "failed")["state"], "done", self.lines)
        self.assertEqual({(h["vmid"], bool(h.get("gone"))) for h in self.request("/api/host-list")["hosts"]}, {("201", True), ("202", False)})
        self.assertIn("already", self.request("host-build", dict(services=["dns"], name="alex-dc1"), 400)["error"])


class Queue(unittest.TestCase):
    """The list of jobs, without doing any."""
    practice = False
    request, ready = Server.request, Hosts.ready

    def setUp(self):
        with patch.object(server.hosts.Hosts, "work", lambda self: None):
            Hosts.setUp(self)
        self.ready()

    def jobs(self, *states):
        self.http.hosts.jobs = [dict(id=str(n), kind="build", state=state, vmid="", name="", text="", times=[], asked=0, ended=0)
                                for n, state in enumerate(states)]

    def test_what_is_not_finished_is_kept(self):
        self.jobs("failed", "running", *["done"] * 25)
        self.request("host-build", dict(services=["dns"]))
        jobs = self.http.hosts.jobs
        self.assertEqual([j["state"] for j in jobs[:2]], ["failed", "running"])
        self.assertEqual((len([j for j in jobs if j["state"] == "done"]), jobs[-1]["state"]), (20, "queued"))

    def test_trying_again_waits_its_turn(self):
        self.jobs("failed", *["queued"] * 5)
        self.assertIn("Five are waiting", self.request("host-again", dict(id="0"), 400)["error"])
        self.assertEqual(self.http.hosts.jobs[0]["state"], "failed")

    def test_trying_again_while_another_has_the_name(self):
        self.jobs("failed", "queued")
        for job in self.http.hosts.jobs:
            job["name"] = "alex-dc1"
        self.assertIn("another host named alex-dc1", self.request("host-again", dict(id="0"), 400)["error"])
        self.assertEqual(self.http.hosts.jobs[0]["state"], "failed")

    def test_the_same_press_twice(self):
        body = dict(services=["dns"], name="alex-one", request="ab" * 12)
        first = self.request("host-build", body)
        self.assertEqual(self.request("host-build", body), first)
        self.assertEqual(len(self.http.hosts.jobs), 1)
        self.request("host-build", dict(body, request="no"), 400)

    def test_a_second_tab(self):
        body = dict(services=["dns"], shown="alex-205")
        self.request("host-build", dict(body, request="ab" * 12))
        for again in (dict(body, request="cd" * 12), dict(services=["dns"], name="alex-205")):
            refused = self.request("host-build", again, 400)
            self.assertEqual((refused["field"], refused["error"][:32]), ("name", "alex-205 is being built already."))
        self.assertEqual(len(self.http.hosts.jobs), 1)
        with patch.object(self.http.hosts, "read", lambda: dict(hosts=[], next="205", problem="")):
            self.assertEqual(self.http.hosts.list()["next"], "206", "the page offers the next one")
        self.request("host-build", dict(body, shown="alex-206"))


class PracticeHosts(unittest.TestCase):
    practice = True
    request = Server.request
    wait = Hosts.wait

    def setUp(self):
        pause = patch.dict(os.environ, PROXBLOX_PRACTICE_PAUSE=".3")
        pause.start()
        self.addCleanup(pause.stop)
        Server.setUp(self)
        self.request("owner", dict(owner="alex"))

    def names(self):
        return {h["name"]: h for h in self.request("/api/host-list")["hosts"]}

    def old_plan(self, vmid):
        plan = self.request("host-remove", dict(vmid=vmid, name="alex-" + vmid, old=True))
        return dict(vmid=vmid, confirm=plan["confirm"])

    def test_old_hosts(self):
        def rows():
            return self.request("host-old", {})["hosts"]
        self.assertEqual([(r["vmid"], r["days"], r["built"]) for r in rows()],
                         [("253", 105, True), ("249", 61, True), ("207", 105, False)])
        self.assertEqual(self.request("host-old", {})["used"], [dict(name="alex-208", uses=["network 203.0.113.0/26"])])
        self.request("host-keep", dict(vmid="207", name="alex-207", keep=True))
        self.assertTrue(rows()[-1]["kept"])
        self.request("host-keep", dict(vmid="207", name="alex-207", keep=False))
        self.request("host-keep", dict(vmid="207", name="alex-other", keep=True))
        self.assertFalse(rows()[-1]["kept"])
        runs = self.http.hosts.root / "runs"
        runs.mkdir(exist_ok=True)
        path = runs / "open.json"
        path.write_text(json.dumps(dict(status="built", server="alex-253")))
        self.assertEqual([r["vmid"] for r in rows()], ["249", "207"])
        path.write_text("{")
        self.request("host-old", {}, 400)

    def test_old_limits(self):
        hosts = self.http.hosts
        rows = self.names()
        now = time.time()
        def seen(days):
            return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - days * 86400))
        uses = {name: dict(uses=[], disconnected_at=seen(7)) for name in rows}
        rows["alex-253"]["state"] = "online"      # Proxmox still says off
        rows["alex-253"].pop("disk")
        rows["alex-208"]["gone"] = True
        uses["alex-249"]["disconnected_at"] = seen(6)
        uses["alex-207"]["disconnected_at"] = None
        listing = dict(hosts=list(rows.values()), next="255", problem="")
        with patch.object(hosts, "usage", return_value=uses), patch.object(hosts, "list", return_value=listing):
            row, = hosts.old()["hosts"]
            self.assertEqual((row["vmid"], row["days"], row["disk"]), ("253", 7, None))
            with patch.object(hosts, "active", return_value=[dict(vmid="253", name=row["name"])]):
                self.assertEqual(hosts.old()["hosts"], [])
            listing["problem"] = "Check Proxmox."
            self.request("host-old", {}, 400)
        for items in ([], [{}] * 6):
            self.request("host-clear", dict(hosts=items), 400)
        self.assertFalse(hosts.jobs)

    def test_old_changed_before_press(self):
        first, second = self.old_plan("253"), self.old_plan("249")
        self.request("host-keep", dict(vmid="249", name="alex-249", keep=True))
        self.request("host-clear", dict(hosts=[first, second]), 400)
        self.assertFalse(self.http.hosts.jobs)

    def test_old_batch(self):
        first, second = self.old_plan("253"), self.old_plan("249")
        self.http.hosts.held[second["confirm"]]["until"] = time.monotonic() - 1
        self.request("host-clear", dict(hosts=[first, second]), 400)
        self.assertFalse(self.http.hosts.jobs)
        self.request("host-remove", self.old_plan("253"), 400)
        batch = dict(hosts=[self.old_plan("253"), self.old_plan("249")])
        self.assertEqual(len(self.request("host-clear", batch)["ids"]), 2)
        self.request("host-clear", batch, 400)
        self.assertEqual(self.wait("done", "failed")["state"], "done", self.http.hosts.jobs)
        self.assertEqual([j["state"] for j in self.http.hosts.jobs], ["done", "done"])
        self.assertEqual([j["services"] for j in self.http.hosts.jobs], [["dns", "dhcp"], ["dns"]])
        self.assertEqual(set(self.names()), {"alex-254", "alex-251", "alex-207", "alex-208"})

    def test_old_with_many_zones(self):
        """More zones than fit on one practice page: still known, and a zone on the host counts."""
        self.names()
        for name in ("one", "two", "three"):
            fields = dict(name=name, region="Europe", server="alex-251")
            self.request("start", dict(fields, confirm=self.request("plan", fields)["confirm"]))
        self.assertTrue(self.request("host-old", {})["hosts"])

    def test_old_goes_on_where_it_stopped(self):
        """Once the first thing is gone, the rest can go too. But never a host that is on, kept or in use again."""
        hosts = self.http.hosts
        self.names()
        folder = hosts.root / "teardown"
        folder.mkdir(exist_ok=True)
        (folder / "253.json").write_text("{}")
        job = dict(old=True, vmid="253", name="alex-253")
        gone = dict(hosts=[], next="255", problem="")
        off = dict(gone, hosts=[dict(vmid="253", name="alex-253", on=False)])
        on = dict(gone, hosts=[dict(vmid="253", name="alex-253", on=True)])
        with patch.object(hosts, "teardown") as teardown:
            for listing, uses, goes in ((gone, {}, True), (off, {"alex-253": dict(uses=[])}, True), (on, {}, False),
                                        (off, {"alex-253": dict(uses=["DNS zone a"])}, False), (off, {"alex-253": dict(uses=None)}, False),
                                        (dict(gone, problem="Look again."), {}, False)):
                teardown.reset_mock()
                with patch.object(hosts, "list", return_value=listing), patch.object(hosts, "usage", return_value=uses):
                    if goes:
                        hosts.do_remove(job)
                        teardown.assert_called_once_with(job, NIOSX_ONLY_OFF="1")
                    else:
                        self.assertRaises(server.hosts.Failed, hosts.do_remove, job)
                        teardown.assert_not_called()
            teardown.reset_mock()
            (folder / "253.json").write_text(json.dumps(dict(csp_id="h1")))
            for answer, goes in (("", False), ('{"error": []}', False), ('{"results": [{"display_name": "alex-new"}]}', False), ("{}", True),
                                 ('{"results": [{"display_name": "alex-253"}]}', True)):
                teardown.reset_mock()
                with patch.object(hosts, "list", return_value=off), patch.object(hosts, "usage", return_value={}), \
                        patch.object(hosts.hub, "ask", return_value=answer), \
                        patch.object(hosts.hub, "practice", False):
                    if goes:
                        hosts.do_remove(job)
                    else:
                        self.assertRaises(server.hosts.Failed, hosts.do_remove, job)
                self.assertEqual(teardown.called, goes, answer)
            teardown.reset_mock()
            self.request("host-keep", dict(vmid="253", name="alex-253", keep=True))
            with patch.object(hosts, "list", return_value=off), patch.object(hosts, "usage", return_value={}):
                self.assertRaises(server.hosts.Failed, hosts.do_remove, job)
            teardown.assert_not_called()

    def test_old_changed_while_waiting(self):
        hosts = self.http.hosts
        start, resume = threading.Event(), threading.Event()
        remove = hosts.do_remove
        def hold(job):
            start.set()
            resume.wait(10)
            remove(job)
        with patch.object(hosts, "do_remove", hold):
            self.request("host-clear", dict(hosts=[self.old_plan("253"), self.old_plan("249")]))
            self.assertTrue(start.wait(5))
            path = hosts.root / "machines.json"
            data = json.loads(path.read_text())
            next(m for m in data["machines"] if m["id"] == 253)["status"] = "running"
            path.write_text(json.dumps(data))
            (hosts.root / "portal.json").write_text(json.dumps({"ipam/subnet/new": dict(dhcp_host="dhcp/host/1249", address="203.0.113.64", cidr=26)}))
            resume.set()
            self.assertEqual(self.wait("failed", "done")["state"], "failed")
        self.assertIn("is on again", hosts.jobs[0]["text"])
        self.assertIn("left alone", hosts.jobs[1]["text"])
        self.assertEqual(len(self.names()), 6)

    def test_whole_life(self):
        self.assertEqual(list(self.names()), ["alex-254", "alex-253", "alex-251", "alex-249", "alex-208", "alex-207"])
        self.assertEqual(len(self.request("/api/hosts")["services"]), 9)
        self.request("host-build", dict(services=["discovery"]))
        self.request("host-build", dict(services=["ntp", "dns"], name="alex-branch"))
        self.assertEqual([j["state"] for j in self.request("/api/hosts")["jobs"]][1], "queued")
        self.request("host-build", dict(services=["dns"], name="alex-branch"), 400)
        self.request("owner", dict(owner="bob"), 400)
        self.request("host-settings", SETTINGS, 400)
        self.wait("done", "failed")
        jobs = self.request("/api/hosts")["jobs"]
        self.assertEqual([(j["state"], j["name"], j["vmid"]) for j in jobs], [("done", "alex-255", "255"), ("done", "alex-branch", "256")])
        for job in jobs:
            self.assertEqual(len(job["times"]), 5)
            self.assertTrue(all(end >= start for start, end in job["times"]))
        now = self.names()
        self.assertEqual((now["alex-255"]["services"], now["alex-branch"]["services"]), (["discovery"], ["dns", "ntp"]))
        self.assertEqual(now["alex-251"]["services"], ["dns"], "another host's services changed")

        plan = self.request("host-remove", dict(vmid="254"))
        self.assertEqual((plan["name"], plan["machine"], plan["services"], plan["dhcp"]), ("alex-254", True, ["DHCP"], True))
        self.assertIn("alex-254", self.names())
        self.request("host-remove", dict(vmid="253", confirm=plan["confirm"]), 400)
        self.request("host-remove", dict(vmid="254", confirm=plan["confirm"]), 400)       # one use, even a wrong one
        plan = self.request("host-remove", dict(vmid="254"))
        self.request("host-remove", dict(vmid="254", confirm=plan["confirm"]))
        self.assertEqual(self.wait("done", "failed")["state"], "done")
        self.assertEqual(set(self.names()), set(now) - {"alex-254"})
        self.assertFalse(Path(os.environ["STUB_LOG"]).exists(), "Practice used a real tool")

    def test_a_host_from_the_typed_command(self):
        """Nothing here says which machine it is, so it is only shown."""
        self.assertFalse(self.names()["alex-251"]["built"])
        for path in ("host-remove", "host-start"):
            self.assertIn("did not build", self.request(path, dict(vmid="251"), 400)["error"])
        self.assertIn("alex-251", self.names())

    demo_build = dict(demo=dict(name="acme", region="Europe"), services=["dns", "dhcp"], request="ab" * 12)

    def test_separate_office_undo(self):
        self.request("host-office", self.office)
        office, = self.http.hosts.office_records(self.wait("done", "failed"))
        saved = self.root / "practice" / "runs" / (office["run"] + ".json")
        fields = dict(DEMO, job="demo", server=office["server"])
        for first in ("end", "office"):
            demo = self.request("start", Practice.planned(self, fields))["run"]
            other = saved.with_name(demo + ".json")
            # Same label and host, even an explicit link from an older CLI build.
            saved.write_text(json.dumps(dict(office, name=fields["name"], demo=demo)))
            untouched = saved if first == "end" else other
            before = untouched.read_bytes()
            Practice.undo(self, dict(job=first, run=demo if first == "end" else office["run"]))
            self.assertEqual(untouched.read_bytes(), before)
            self.assertTrue(self.request("check", dict(run=untouched.stem, meeting=True))["ready"])
        Practice.undo(self, dict(job="end", run=demo))

    def test_office_check(self):
        self.request("host-office", self.office)
        done = self.wait("done", "failed")
        record, = self.http.hosts.office_records(done)
        body = dict(run=record["run"], meeting=True, attempt="a" * 32)
        before = Practice.objects(self)
        result = self.request("check", body)
        self.assertTrue(result["ready"], self.lines)
        self.assertEqual(result["attempt"], body["attempt"])
        self.assertEqual(before, Practice.objects(self))
        self.assertEqual(record, self.http.hosts.office_records(done)[0])
        saved = self.root / "practice" / "runs" / (record["run"] + ".json")
        for broken in ("{", json.dumps(dict(record, made=record["made"][:-1])), json.dumps(dict(record, status="partial"))):
            saved.write_text(broken)
            self.assertFalse(self.request("check", body).get("ready"))
        saved.write_text(json.dumps(record))
        Practice.undo(self, dict(job="office", run=record["run"]))
        self.assertFalse(self.request("check", body).get("ready"))

    def test_interrupted_check(self):
        fields = dict(DEMO, job="demo", server="alex-251")
        run = self.request("start", Practice.planned(self, fields))["run"]
        body = dict(run=run, meeting=True)
        self.assertTrue(self.request("check", body)["ready"])
        # Interrupt the read-only child as the app does at shutdown.
        original = server.subprocess.Popen
        def interrupt(args, **kwargs):
            process = original(args, **kwargs)
            if args[:3] == ["./niosx", "demo", "check"]:
                process.terminate()
            return process
        with patch.object(server.subprocess, "Popen", interrupt):
            stopped = self.request("check", body)
        self.assertFalse(stopped["ok"])
        self.assertFalse(stopped.get("ready"))
        self.http.shutdown()
        self.http.server_close()
        self.http = server.serve(("127.0.0.1", 0), self.root, self.key)
        threading.Thread(target=self.http.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.assertTrue(self.request("check", body)["ready"])
        Practice.undo(self, dict(job="demo", run=run))

    def test_demo_build(self):
        body = dict(self.demo_build, demo=dict(name="office-visit", region="Europe"))
        first = self.request("host-build", body)
        self.assertEqual(first, self.request("host-build", body))
        self.request("host-build", dict(body, request="cd" * 12), 400)
        done = self.wait("done", "failed")
        self.assertEqual(done["state"], "done", done)
        self.assertTrue(self.request("check", dict(run=done["run"], meeting=True))["ready"], self.lines)
        self.assertEqual(len(done["times"]), 6)
        self.assertEqual(len(self.http.hosts.jobs), 1)
        self.assertEqual(self.request("office-options", {})["network"], "198.51.100.0/24")
        self.request("host-build", dict(body, request="ef" * 12))
        failed = self.wait("failed", "done")
        self.assertIn("already in this account", failed["text"])
        self.assertFalse(failed["vmid"])
        self.assertEqual(self.request("/api/host-list")["next"], "256")
        Practice.undo(self, dict(job="demo", run=done["run"]))
        self.assertIn(done["name"], self.names())

    def test_demo_restart(self):
        hosts = self.http.hosts
        script, ready = hosts.script, threading.Event()
        def lost(job, args, **env):
            answer = script(job, args, **env)
            if args[:2] == ["demo", "build"]:
                ready.set()
                while not hosts.closed:
                    time.sleep(.02)
                raise server.hosts.Failed("")
            return answer
        with patch.object(hosts, "script", lost):
            self.request("host-build", self.demo_build)
            self.assertTrue(ready.wait(30))
            self.http.shutdown()
            self.http.server_close()
        self.http = server.serve(("127.0.0.1", 0), self.root, self.key)
        threading.Thread(target=self.http.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        done = self.wait("done", "failed")
        self.assertEqual(done["state"], "done", done)
        path, = (hosts.root / "runs").glob("*.json")
        self.assertEqual(json.loads(path.read_text())["run"], done["run"])
        self.assertEqual(self.request("/api/host-list")["next"], "256")

    def test_demo_retry(self):
        hosts = self.http.hosts
        script = hosts.script
        delays = ["Expected one server named alex-255", "alex-255 is not online.",
                  "alex-255 is not running DNS in the Portal", "Another demo build or clear is running."]
        def partial(job, args, **env):
            if args[:2] != ["demo", "build"]:
                return script(job, args, **env)
            if delays:
                return 1, json.dumps(dict(state="fail", text=delays.pop(0)))
            script(job, args, **env)
            path, = (hosts.root / "runs").glob("*.json")
            path.write_text(json.dumps(dict(json.loads(path.read_text()), status="partial")))
            raise server.hosts.Failed("Stopped part way.")
        with patch.object(hosts, "script", partial):
            job = self.request("host-build", self.demo_build)
            failed = self.wait("failed", "done")
        self.assertTrue(failed.get("recorded"), failed)
        self.assertIn("host is ready", failed["text"])
        self.assertIn("Undo it, then try again.", failed["text"])
        with patch.object(hosts, "script", side_effect=AssertionError("second demo")):
            with self.assertRaisesRegex(server.hosts.Failed, "Undo it, then try again"):
                hosts.do_build(failed)
        path, = (hosts.root / "runs").glob("*.json")
        Practice.undo(self, dict(job="demo", run=path.stem))
        self.assertFalse(self.request("/api/hosts")["jobs"][-1]["recorded"])
        def lost(job, args, **env):
            script(job, args, **env)
            return 1, ""
        with patch.object(hosts, "script", lost):
            self.request("host-again", job)
            done = self.wait("done", "failed")
        self.assertEqual(done["state"], "done", done)
        self.assertNotEqual(done["run"], path.stem)
        self.assertEqual(self.request("/api/host-list")["next"], "256")

    def test_demo_fields(self):
        for bad in (dict(demo=None), dict(demo={}), dict(demo=dict(name="Bad", region="Europe")),
                    dict(demo=dict(name="acme", region="Moon")), dict(services=["dhcp"]),
                    dict(name="alex-west2"), dict(name="bob-123"), dict(services=["dns", "msad"])):
            self.request("host-build", dict(self.demo_build, **bad), 400)
        self.request("host-build", dict(services=["msad"]), 400)
        self.assertEqual(self.request("/api/hosts")["names"]["msad"], "MS AD Sync")
        self.assertFalse(self.http.hosts.jobs)

    def test_starting_sizes(self):
        for service, typed, expected in (("discovery", {}, (8, 16, 100)), ("dgw", {}, (4, 4, 64)),
                                         ("discovery", dict(cores="3", memory="4", disk="64"), (3, 4, 64))):
            self.request("host-build", dict(services=[service], **typed))
            job = self.http.hosts.jobs[-1]
            self.assertEqual((job["cores"], job["memory"], job["disk"]), expected)

    office = dict(name="Dallas", shown="alex-255", network="198.51.100.0/24", zone="dallas.example.com", request="ab" * 12)

    def test_office_restart(self):
        ready = threading.Event()
        real = self.http.hosts.do_office

        def wait(job):
            self.http.busy.acquire()
            ready.set()
            real(job)

        with patch.object(self.http.hosts, "do_office", wait):
            first = self.request("host-office", self.office)
            self.assertEqual(first, self.request("host-office", self.office))
            self.assertTrue(ready.wait(30))
            self.assertTrue(self.request("/api/hosts")["jobs"][-1]["host_ready"])
        self.http.shutdown()
        self.http.server_close()
        self.http = server.serve(("127.0.0.1", 0), self.root, self.key)
        threading.Thread(target=self.http.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        done = self.wait("done", "failed")
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(len(done["times"]), 6)
        self.assertEqual(self.request("/api/host-list")["next"], "256")
        self.assertEqual(self.request("office-options", {})["network"], "203.0.113.0/24")
        with patch.object(self.http.hosts, "script", side_effect=AssertionError("second apply")):
            self.http.hosts.do_build(done)
        runs = list(self.http.hosts.office_runs())
        self.assertEqual(len(runs), 1)
        # A stop after the first write must never result in a second apply, even on Try again.
        partial = dict(runs[0], status="building", made=runs[0]["made"][:1])
        path = self.root / "practice" / "runs" / (partial["run"] + ".json")
        path.write_text(json.dumps(partial))
        with patch.object(self.http.hosts, "script", side_effect=AssertionError("second apply")):
            with self.assertRaisesRegex(server.hosts.Failed, "IP space.*Undo"):
                self.http.hosts.do_build(done)
        path.write_text(json.dumps(runs[0]))
        Practice.undo(self, dict(job="office", run=runs[0]["run"]))

    def test_office_waits_for_a_new_host(self):
        hosts, Failed = self.http.hosts, server.hosts.Failed
        def turn(kind, *answers):
            answers = iter(answers)
            def what(job):
                answer = next(answers)
                if isinstance(answer, str):
                    raise Failed(answer)
                return "made"
            return hosts.office_turn(dict(kind=kind, id="x"), what)
        busy = "Another build, copy or clear is running. Try again when it finishes."
        self.assertEqual(turn("build", "alex-255 is not online. Pick another host.", 1), "made")
        self.assertEqual(turn("office", busy, 1), "made")
        self.assertRaises(Failed, turn, "office", "alex-255 is not online.", 1)
        self.assertRaises(Failed, turn, "build", "That DNS zone is taken.", 1)
        self.assertFalse(self.http.busy.locked())

    def test_office_undone_then_tried_again(self):
        """What was undone does not stop the job, and a corrected office takes its place."""
        hosts = self.http.hosts
        real = hosts.office_command
        def half(job, action, *extra):
            result = real(job, action, *extra)
            if action == "apply":
                raise server.hosts.Failed("The answer was lost.")
            return result
        with patch.object(hosts, "office_command", half):
            job = self.request("host-office", self.office)
            self.assertIn("Undo it, then try again", self.wait("failed", "done")["text"])
        look = lambda: self.request("/api/hosts")["jobs"][-1]
        self.assertTrue(look()["recorded"])
        run, = hosts.office_records(look())
        Practice.undo(self, dict(job="office", run=run["run"]))
        self.assertFalse(look()["recorded"])
        new = dict(self.office, request="cd" * 12, server=look()["name"], name="East", zone="east.example.com", replaces=job["id"])
        self.request("host-office", dict(new, server="alex-251"), 400)      # refused: the first one can still be corrected
        self.request("host-office", new)
        self.request("host-office", dict(new, request="ef" * 12, zone="west.example.com", network="203.0.113.0/24"), 400)
        self.assertEqual(self.wait("done", "failed")["state"], "done")
        self.assertEqual([j["office"]["name"] for j in self.request("/api/hosts")["jobs"]], ["East"])
        self.assertEqual(self.request("/api/host-list")["next"], "256")

    def test_office_try_again(self):
        self.request("host-office", dict(self.office, zone="example.com"))
        failed = self.wait("failed", "done")
        self.assertIn("taken", failed["text"])
        self.assertFalse(failed["vmid"])
        real = self.http.hosts.office_command

        def fail(job, action, *extra):
            if not extra:
                raise server.hosts.Failed("Try again in a minute.")
            return real(job, action, *extra)

        with patch.object(self.http.hosts, "office_command", fail):
            job = self.request("host-office", dict(self.office, request="cd" * 12))
            failed = self.wait("failed", "done")
            self.assertIn("host is ready", failed["text"], failed)
        self.request("host-again", job)
        done = self.wait("done", "failed")
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(self.request("/api/host-list")["next"], "256")
        self.request("host-office", dict(self.office, request="ef" * 12, server=done["name"], name="East",
                                         network="203.0.113.0/24", zone="east.example.com"))
        second = self.wait("done", "failed")
        self.assertEqual(second["state"], "done", second)
        self.assertEqual(len(second["times"]), 1)
        self.assertEqual(sorted(len(r["made"]) for r in self.http.hosts.office_runs()), [6, 7])

    def test_restart_in_the_middle(self):
        """The app stops while a host is being built. The next start finishes that same machine."""
        for stop_at in (1, 3):
            self.request("host-build", dict(services=["dns"]))
            for _ in range(600):
                job = self.request("/api/hosts")["jobs"][-1]
                if len(job["times"]) >= stop_at and job["vmid"]:
                    break
                time.sleep(.02)
            self.http.shutdown()
            self.http.server_close()
            self.assertIn(json.loads((self.root / "practice" / "jobs.json").read_text())[-1]["state"], ("running",))
            self.http = server.serve(("127.0.0.1", 0), self.root, self.key)
            threading.Thread(target=self.http.serve_forever, args=(.02,), daemon=True).start()
            self.addCleanup(self.http.server_close)
            self.addCleanup(self.http.shutdown)
            done = self.wait("done", "failed")
            self.assertEqual((done["state"], done["vmid"]), ("done", job["vmid"]), done)
            self.assertEqual(len(done["times"]), 5)
        self.assertEqual([n for n in self.names() if n > "alex-254"], ["alex-256", "alex-255"])


class Practice(unittest.TestCase):
    practice = True
    setUp = Server.setUp
    request = Server.request

    def planned(self, fields):
        plan = self.request("plan", fields)
        self.assertTrue(plan["ok"], self.lines)
        self.assertNotIn("check", plan)
        return dict(fields, confirm=plan["confirm"])

    def apply(self, fields, **extra):
        start = dict(self.planned(fields), **extra)
        result = self.request("start", start)
        self.assertTrue(result["ok"], self.lines)
        self.request("start", start, 400 if fields["job"] == "bulk" else 409)      # its upload is gone by now
        return dict(job=fields["job"], run=result["run"])

    def undo(self, fields):
        preview = self.request("clear", fields)
        self.assertTrue(preview["ok"], self.lines)
        undo = dict(fields, dry_run=False, confirm=preview["confirm"])
        self.assertTrue(self.request("clear", undo)["ok"], self.lines)

    def objects(self):
        return json.loads((self.root / "practice" / "portal.json").read_text())

    def test_end_of_a_call(self):
        """One button undoes the demo and what was added during the call. Every job says which demo it was for."""
        self.request("owner", dict(owner="alex"))
        demo = self.apply(dict(DEMO, job="demo"))["run"]
        self.assertEqual(self.request("owner", dict(owner="bob"), 400)["error"].split(".")[0], "Undo what you made first")
        self.request("files", dict(name="a.csv", text="old"))
        self.request("files", dict(name="names.csv", text="kind,where,name,type,value\nrecord,example.com,desk,A,192.0.2.12\n"))
        self.assertEqual(self.request("files", {})["files"], ["names.csv"])
        self.apply(dict(job="bulk", file="names.csv", call=demo))
        self.assertEqual(self.request("files", {})["files"], [], "an upload stayed behind")
        copy = self.apply(dict(job="zone", zone="sample.lab.example.com", to_zone="copy.example.com", call=demo))
        self.apply(dict(job="retire", run=copy["run"], action="disable", call=demo), word="disable")
        self.request("history", {})
        self.assertEqual([r["call"] for r in self.lines[:-1]], [demo] * 3 + [""])
        self.assertTrue(all(r["at"] > 1e9 and r["state"] == "built" for r in self.lines[:-1]))
        comparison = self.request("compare", dict(space="alex-sample"))
        self.assertTrue(comparison["ok"], self.lines)
        end = dict(job="end", run=demo)
        for wrong in (dict(forget="mark"), dict(run="../bad"), dict(dry_run="no")):
            self.request("clear", dict(end, **wrong), 400)
        self.request("plan", end, 400)
        self.request("clear", dict(end, dry_run=False), 409)
        before = self.objects()
        confirm = self.request("clear", end)["confirm"]
        self.assertEqual(self.objects(), before, "a preview changed something")
        self.assertTrue(self.request("clear", dict(end, dry_run=False, confirm=confirm))["ok"], self.lines)
        self.assertIn("Undid", self.lines[-2]["text"])
        self.assertFalse([o for o in self.objects().values() if "copy.example.com" in str(o) or "alex-sample" in str(o)])
        self.request("history", {})
        self.assertEqual(len(self.lines), 1)
        self.request("owner", dict(owner="bob"))

    def test_move(self):
        self.request("owner", dict(owner="alex"))
        names = [line for line in self.names_of() if "name" in line]
        self.assertEqual({n["name"]: n["target"] for n in names}, {"old-pair": True, "alex-207": True, "alex-208": True, "alex-253": True, "alex-254": True, "branch-dhcp": True,
                                                                   "grid-member": False, "old-dhcp-1": False, "old-dhcp-2": False})
        ids = {n["name"]: n["id"] for n in names}
        fields = dict(job="move", **{"from": ids["old-pair"], "to": ids["alex-254"]})
        for change, name in ((dict(to=""), "to"), (dict(to=ids["old-pair"]), "to"), (dict(to="--apply"), "to"), (dict([("from", None)]), "from"),
                             (dict(subnet="192.0.2.0"), "subnet"), (dict(subnet="192.0.2.1/24"), "subnet"), (dict(subnet="$(id)"), "subnet"),
                             (dict(subnet="192.0.2.0/24\n--apply"), "subnet")):
            with self.subTest(change=change):
                self.assertEqual(self.request("plan", dict(fields, **change), 400)["field"], name)
        self.assertFalse(self.request("plan", dict(fields, **{"from": ids["branch-dhcp"]}))["ok"], "a range whose network is elsewhere")
        nothing = self.request("plan", dict(fields, **{"from": ids["alex-253"]}))
        self.assertEqual((nothing["ok"], "confirm" in nothing), (True, False), "nothing to move, nothing to agree to")
        self.assertFalse(self.request("plan", dict(fields, subnet="198.51.100.128/26"))["ok"], "all of it has to stay")

        # One network has to stay. The rest moves, and undo puts back exactly that.
        self.undo(self.apply(dict(fields, to=ids["branch-dhcp"])))
        before = self.objects()
        self.assertEqual(before["ipam/subnet/boston"]["dhcp_host"], ids["old-pair"])
        start = self.planned(fields)
        self.assertIn(("blocked", "fail"), [(line.get("step"), line.get("state")) for line in self.lines])
        self.request("start", dict(start, subnet="198.51.100.0/26"), 409)
        result = self.request("start", self.planned(fields))
        self.assertFalse(result["ok"], "part of it was held back")
        row = self.request("history", {}) and self.lines[0]
        self.assertEqual((row["job"], row["state"], row["made"], row["run"]), ("move", "partial", 4, result["run"]))
        self.undo(dict(job="move", run=result["run"]))
        self.assertEqual(self.objects(), before)
        self.assertEqual(self.request("clear", dict(job="move", run="move-20260101-000000-ffff"))["ok"], False, "no such move")
        self.assertNotIn("confirm", self.lines[-1])

        # Moved during a call: undone with the demo.
        demo = self.apply(dict(DEMO, job="demo"))["run"]
        self.apply(dict(fields, to=ids["branch-dhcp"], call=demo))
        self.undo(dict(job="end", run=demo))
        self.assertEqual(self.objects(), before)

    def names_of(self):
        self.request("names", {})
        return self.lines

    def test_an_undo_that_has_to_wait(self):
        """The answer to one change was lost. The rest can still be undone from the page, and that one later."""
        self.request("owner", dict(owner="alex"))
        fields = dict(job="move", **{"from": "dhcp/ha_group/old", "to": "dhcp/host/903"})
        run = self.apply(fields)
        path = self.root / "practice" / "runs" / (run["run"] + ".json")
        def edit(change):
            record = json.loads(path.read_text())
            change(record["made"])
            path.write_text(json.dumps(record))
        edit(lambda made: made[-1].update(state="sending"))
        preview = self.request("clear", run)
        self.assertTrue(preview["ok"] and preview["confirm"], self.lines)
        self.assertIn("fail", [line.get("state") for line in self.lines])
        done = self.request("clear", dict(run, dry_run=False, confirm=preview["confirm"]))
        self.assertEqual((done["ok"], len(json.loads(path.read_text())["made"])), (False, 1))
        store = self.root / "practice" / "portal.json"
        objects = json.loads(store.read_text())
        objects[json.loads(path.read_text())["made"][0]["id"]]["dhcp_host"] = "dhcp/ha_group/old"
        store.write_text(json.dumps(objects))
        preview = self.request("clear", run)
        self.assertFalse(self.request("clear", dict(run, dry_run=False, confirm=preview["confirm"]))["ok"], "looked at once, not yet sure")
        edit(lambda made: made[0].update(seen=made[0]["seen"] - 61))
        self.undo(run)
        self.assertEqual(json.loads(path.read_text())["status"], "cleared")

    def test_the_wrong_field_is_named(self):
        for change, name in ((dict(name="bad name"), "name"), (dict(where="bad zone"), "where"), (dict(value=""), "value")):
            self.assertEqual(self.request("plan", dict(ONE, **change), 400)["field"], name)

    def test_retire(self):
        self.request("owner", dict(owner="alex"))
        copy = self.apply(dict(job="zone", zone="practice.lab.example.com", to_zone="copy.example.com"))
        fields = dict(job="retire", run=copy["run"], action="disable", ticket="T-123")
        for wrong in ({}, dict(word="Disable"), dict(word="delete"), dict(word="disable ")):
            start = dict(self.planned(fields), **wrong)
            with patch.object(server.subprocess, "Popen") as spawn:
                self.request("start", start, 400)
                spawn.assert_not_called()
        for change in (dict(action="delete", word="delete"), dict(ticket="T-456", word="disable")):
            self.request("start", dict(self.planned(fields), **change), 409)
        disabled = self.apply(fields, word="disable")
        self.assertTrue(self.objects()["dns/auth_zone/practice"]["disabled"])
        self.assertTrue(self.request("runs", disabled)["ok"], self.lines)
        self.assertEqual([r["run"] for r in self.lines[:-1]], [disabled["run"]])
        self.undo(disabled)
        self.assertFalse(self.objects()["dns/auth_zone/practice"]["disabled"])
        self.apply(dict(fields, action="delete"), word="delete")
        objects = self.objects()
        self.assertNotIn("dns/auth_zone/practice", objects)
        self.assertNotIn("dns/record/practice", objects)
        self.assertIn("dns/record/web", objects)
        self.assertTrue(any(r.get("fqdn") == "copy.example.com" for r in objects.values()))

    def test_retag(self):
        self.request("owner", dict(owner="alex"))
        fields = dict(job="retag", space="practice", tag="Team", value="west", under="192.0.2.0/24")
        for bad in (dict(under=""), dict(under="bad"), dict(where_tag="Team"), dict(where_value="east"),
                    dict(tag="niosx_change"), dict(tag="change_ref")):
            self.request("plan", dict(fields, **bad), 400)
        self.request("start", dict(self.planned(fields), value="east"), 409)
        first = self.apply(fields)
        second = self.apply(dict(fields, where_tag="Team", where_value="west", value="east"))
        self.assertNotIn("tags", self.objects()["ipam/subnet/example"])
        block = "ipam/address_block/practice"
        self.assertEqual(self.objects()[block]["tags"]["Team"], "east")
        self.undo(second)
        self.assertEqual(self.objects()[block]["tags"]["Team"], "west")
        self.undo(first)
        self.assertNotIn("Team", self.objects()[block].get("tags", {}))

    def test_network_undo_respects_later_additions(self):
        self.request("owner", dict(owner="alex"))
        def add(fields):
            confirm = self.request("plan", fields)["confirm"]
            return dict(job=fields["job"], run=self.request("start", dict(fields, confirm=confirm))["run"])
        block = add(dict(job="network", kind="block", space="practice", address="203.0.113.0/24", name="east"))
        subnet = add(dict(job="network", kind="subnet", space="practice", address="203.0.113.0/25", name="office"))
        reserve = add(dict(job="one", kind="reserve", where="practice", value="203.0.113.5"))
        for parent in (block, subnet):
            self.assertFalse(self.request("clear", parent)["ok"], self.lines)
            self.assertNotIn("confirm", self.lines[-1])
        for fields in (reserve, subnet, block):
            confirm = self.request("clear", fields)["confirm"]
            self.assertTrue(self.request("clear", dict(fields, dry_run=False, confirm=confirm))["ok"])

    def test_network_lists_and_compare(self):
        self.request("owner", dict(owner="alex"))
        network = dict(job="network", kind="subnet", space="practice", address="198.51.100.0/24",
                       name="branch", range="198.51.100.10-198.51.100.40", ticket="T-123")
        sites = dict(job="lists", action="allow", name="web", domains="www.example.com")
        for bad in (dict(network, kind="invalid"), dict(network, address="--help"),
                    dict(sites, action="remove"), dict(sites, name="../bad")):
            self.request("plan", bad, 400)
        self.request("plan", dict(job="compare", space="practice"), 400)
        self.request("compare", dict(space="practice", template="--help"), 400)
        runs = []
        for fields, change in [(network, dict(range="")), (sites, dict(action="block")),
                               (dict(sites, domains="www.example.com\nmail.example.com"), dict(name="other"))]:
            plan = self.request("plan", fields)
            self.assertTrue(plan["ok"], self.lines)
            self.assertNotIn("check", plan)
            self.request("start", dict(fields, confirm=plan["confirm"], **change), 409)
            start = dict(fields, confirm=self.request("plan", fields)["confirm"])
            result = self.request("start", start)
            self.assertTrue(result["ok"], self.lines)
            self.request("start", start, 409)
            runs.append(dict(job=fields["job"], run=result["run"]))
        self.request("history", {})
        self.assertEqual({(r["job"], r["run"]) for r in self.lines[:-1]}, {(r["job"], r["run"]) for r in runs})
        store = self.root / "practice" / "portal.json"
        def made():     # what is in the space of this test, by address
            return [o for o in json.loads(store.read_text()).values() if o.get("space") == "ipam/ip_space/practice"
                    and str(o.get("address") or o.get("start")).startswith("198.51.100.")]
        self.assertEqual(len(made()), 2, "the subnet and its range")
        before = store.read_bytes()
        for template in ("", "Asia Pacific"):
            comparison = self.request("compare", dict(space="practice", template=template))
            self.assertTrue(comparison["ok"], self.lines)
            self.assertNotIn("confirm", comparison)
            self.assertIn("198.51.100.0/24", str(self.lines))
        self.assertEqual(store.read_bytes(), before)
        for fields in reversed(runs):
            self.request("clear", dict(fields, dry_run=False), 409)
            preview = self.request("clear", fields)
            self.assertTrue(preview["ok"], self.lines)
            undo = dict(fields, dry_run=False, confirm=preview["confirm"])
            self.assertTrue(self.request("clear", undo)["ok"], self.lines)
            self.request("clear", undo, 409)
            if fields == runs[-1]:
                self.assertIn("www.example.com", store.read_text())
                self.assertNotIn("mail.example.com", store.read_text())
        self.assertNotIn("www.example.com", store.read_text())
        self.assertEqual(made(), [])
        self.assertNotIn("T-123", store.read_text())
        self.assertFalse(Path(os.environ["STUB_LOG"]).exists(), "Practice used curl")

    def test_one_token(self):
        self.request("owner", dict(owner="alex"))
        for change in (dict(where="other.example.com"), dict(name="other"), dict(type="AAAA"),
                       dict(value="192.0.2.9"), dict(ticket="T-456"), dict(ticket="")):
            confirm = self.request("plan", ONE)["confirm"]
            self.request("start", dict(ONE, confirm=confirm, **change), 409)
        reserve = dict(job="one", kind="reserve", where="practice", value="192.0.2.9")
        confirm = self.request("plan", reserve)["confirm"]
        self.request("start", dict(reserve, kind="block", confirm=confirm), 409)
        start = dict(ONE, confirm=self.request("plan", ONE)["confirm"])
        run = self.request("start", start)["run"]
        self.request("start", start, 409)
        clear = dict(job="one", run=run)
        for change in (dict(job="bulk"), dict(run="wrong")):
            confirm = self.request("clear", clear)["confirm"]
            self.request("clear", dict(clear, dry_run=False, confirm=confirm, **change), 409)
        undo = dict(clear, dry_run=False, confirm=self.request("clear", clear)["confirm"])
        self.assertTrue(self.request("clear", undo)["ok"])
        self.request("clear", undo, 409)

    def test_practice(self):
        state = self.request("/api/state")
        self.assertEqual((state["practice"], state["key"]), (True, "ok"))
        self.assertFalse((self.root / "config.env").exists())
        self.request("owner", dict(owner="alex"))
        self.assertTrue(self.request("servers", {})["ok"])
        servers = self.lines[:-1]
        self.assertEqual(len(servers), 6)
        self.assertTrue(all(h["server"].startswith("alex-") for h in servers))
        self.assertTrue(any(h["state"] == "offline" for h in servers))
        self.assertTrue(any(not h["dns"] for h in servers))
        live = next(h for h in servers if h["dns"] and h["state"] == "online")
        def start(fields):
            plan = self.request("plan", fields)
            self.assertTrue(plan["ok"], self.lines)
            self.assertNotIn("check", plan)
            last = self.request("start", dict(fields, confirm=plan["confirm"]))
            self.assertTrue(last["ok"], self.lines)
            return last["run"]
        demo = start(dict(DEMO, server=live["server"]))
        self.assertTrue(self.request("check", dict(run=demo, ask=True))["ready"], self.lines)
        self.assertIn("answered", self.lines[-2]["text"])
        self.assertFalse(self.request("plan", DEMO)["ok"])
        zone = start(dict(job="zone", zone="sample.lab.example.com", to_zone="copy.example.com"))
        self.request("files", dict(name="items.csv", text="kind,where,name,type,value\n"
                                   "record,copy.example.com,extra,A,192.0.2.8\n"
                                   "block,practice,west,,198.51.100.0/24\n"
                                   "reserve,practice,desk,,192.0.2.6\n"))
        bulk = start(dict(job="bulk", file="items.csv"))
        one = start(ONE)
        self.assertTrue(self.request("history", {})["ok"])
        runs = {r["job"]: r for r in self.lines[:-1]}
        self.assertEqual(set(runs), {"demo", "zone", "bulk", "one"})
        self.assertEqual(runs["one"]["run"], one)
        self.assertTrue(runs["one"]["when"])
        self.assertEqual(runs["one"]["what"], "A record web.example.com")
        self.assertEqual(runs["one"]["made"], 1)
        self.assertFalse(self.request("clear", dict(job="zone", run=zone))["ok"])
        for job, run in (("one", one), ("bulk", bulk), ("zone", zone), ("demo", demo)):
            what = dict(job=job, run=run)
            preview = self.request("clear", what)
            self.assertTrue(preview["ok"], self.lines)
            self.assertTrue(self.request("clear", dict(what, dry_run=False, confirm=preview["confirm"]))["ok"])
            self.request("runs", dict(job=job))
            self.assertEqual(len(self.lines), 1)
        self.assertTrue(self.request("history", {})["ok"])
        self.assertEqual(len(self.lines), 1)
        self.assertFalse(Path(os.environ["STUB_LOG"]).exists(), "Practice used curl")
        self.assertEqual(list(self.root.iterdir()), [self.root / "practice"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
