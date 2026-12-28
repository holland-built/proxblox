#!/usr/bin/env python3
"""Which machine is which, and what happens to the join token and the key. Run: python3 tests/test_ownership.py

The remote scripts really run, against the pretend Proxmox and Portal in tests/lab.py.
"""
import json, os, stat, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lab

REPO = Path(__file__).resolve().parents[1]
TOKEN = "made-up_token.1.ibjt"


class Ownership(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.lab = lab.make(self.root / "lab")
        self.tf = self.root / "tf"
        self.tf.mkdir()
        self.temporary = self.root / "temporary"
        self.temporary.mkdir()
        (self.root / "config.env").write_text("OWNER=tester\nPVE=me@lab.invalid\nIMG=proxmox:auto\nPOOL=local-zfs\nBRIDGE=vmbr0\n")
        (self.root / "secrets").write_text('infoblox_api_key = "FAKE-KEY"\n')
        (self.root / "token").write_text(TOKEN + "\n")
        self.env = dict(os.environ, PATH=str(self.lab / "bin") + os.pathsep + os.environ["PATH"], NIOSX_CONFIG=str(self.root / "config.env"),
                        NIOSX_SECRETS=str(self.root / "secrets"), NIOSX_TOKEN_FILE=str(self.root / "token"), NIOSX_TF_DIR=str(self.tf),
                        NIOSX_HOSTS_JSON=str(self.root / "hosts.json"), NIOSX_PENDING_DIR=str(self.root / "pending"),
                        NIOSX_STATE_DIR=str(self.root / "teardown"), NIOSX_BUILDS_DIR=str(self.root / "builds"), NIOSX_POLL="0",
                        TMPDIR=str(self.temporary), NIOSX_BUILD_REQUIRED="1")

    def run_it(self, *args, code=0, **env):
        done = subprocess.run([str(REPO / "niosx"), *args], env=dict(self.env, **env), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, timeout=60, start_new_session=True)
        if code is not None:
            self.assertEqual(done.returncode, code, done.stdout)
        return done.stdout

    def build(self, services="dns", ready=True):
        self.run_it("deploy", "--no-wait", "--services", services)
        if ready:
            self.run_it("check", "201", "--finish")
            self.assertIn("READY 201", self.run_it("check", "201", "--finish"))
            self.assertFalse((self.root / "pending/201.json").exists())

    def world(self):
        return json.loads((self.lab / "world.json").read_text())

    def change(self, what):
        with lab.World(self.lab) as world:
            what(world)

    def before(self, step, code):
        (self.lab / "before" / step).write_text("with World(folder) as world:\n    " + code)

    def log(self):
        return (self.lab / "log").read_text()

    def plan(self, code=0):
        out = self.run_it("teardown", "201", "--dry-run", code=code)
        return out.split("Code      ")[1].split()[0] if not code else out

    def remove(self, plan, code=0, name="tester-201", **env):
        return self.run_it("teardown", "201", "--confirm", name, "--plan", plan, code=code, **env)

    # ---- 1 and 2: the right machine, or none ----
    def test_a_build_id_is_written_and_kept(self):
        self.build()
        vm, record = self.world()["vms"]["201"], json.loads((self.root / "builds/201.json").read_text())
        self.assertRegex(record["build"], "^[0-9a-f]{32}$")
        self.assertEqual(vm["description"], "Proxblox build " + record["build"])
        self.assertEqual((record["vmid"], record["name"], record["mac"], record["host"]), ("201", "tester-201", "02:00:5e:00:53:c9", "a" * 32))
        self.assertEqual(stat.S_IMODE((self.root / "builds/201.json").stat().st_mode), 0o600)
        self.assertNotRegex((self.lab / "scripts").read_text(), "(?i)smbios|serial=")

    def test_only_a_machine_that_is_off(self):
        """Clear old hosts removes what is off. Turned on before or during it: the machine and its host in the Portal stay."""
        self.build()
        world = self.world()
        self.run_it("teardown", "201", "--confirm=tester-201", code=3, NIOSX_ONLY_OFF="1")
        self.assertEqual(self.world(), world)
        self.change(lambda w: w["vms"]["201"].update(status="stopped"))
        world = self.world()
        self.before("tofu-show", 'world["vms"]["201"]["status"] = "running"')
        self.run_it("teardown", "201", "--confirm=tester-201", code=3, NIOSX_ONLY_OFF="1")
        world["vms"]["201"]["status"] = "running"
        self.assertEqual(self.world(), world)           # its services too
        self.change(lambda w: w["vms"]["201"].update(status="stopped"))
        self.before("tofu-apply", 'world["vms"]["201"]["status"] = "running"')
        self.assertIn("no longer stopped after its services went", self.run_it("teardown", "201", "--confirm=tester-201", code=3, NIOSX_ONLY_OFF="1"))
        self.assertEqual((self.world()["vms"]["201"]["status"], len(self.world()["hosts"])), ("running", 1))
        self.change(lambda w: w["vms"]["201"].update(status="stopped"))
        self.run_it("teardown", "201", "--confirm=tester-201", NIOSX_ONLY_OFF="1")
        self.assertEqual((self.world()["vms"], self.world()["hosts"]), ({}, {}))

    def test_a_machine_that_took_the_number_is_left_alone(self):
        """Same VMID, same name, even the same MAC: only the build ID tells them apart."""
        for change in (lambda vm: vm.update(description="the password vault"), lambda vm: vm.pop("description"),
                       lambda vm: vm.update(net0="virtio=02:00:5E:00:53:01,bridge=vmbr0")):
            with self.subTest():
                self.setUp()
                self.build(ready=False)
                self.change(lambda w: (change(w["vms"]["201"]), w["vms"]["201"].update(status="stopped"), w["vms"]["201"].pop("ide2")))
                before = self.world()
                for args in (("deploy", "--resume=201", "--no-wait", "--services=none", "--confirm=tester-201"),
                             ("teardown", "201", "--dry-run"), ("teardown", "201", "--confirm=tester-201"), ("check", "201", "--finish")):
                    self.assertIn("not the machine this tool built", self.run_it(*args, code=None), args)
                self.assertEqual(self.world(), before)

    def test_another_proxmox_is_noticed(self):
        """The number is free there, which does not mean the machine is gone."""
        self.build()
        (self.lab / "machine-id").write_text("b" * 32)
        self.change(lambda w: w["vms"].clear())
        before = self.world()
        for args in (("teardown", "201", "--dry-run"), ("teardown", "201", "--confirm=tester-201"),
                     ("deploy", "--no-wait", "--vmid=201", "--services=none")):
            self.assertIn("another Proxmox", self.run_it(*args, code=None), args)
        self.assertEqual(self.world(), before)

    def test_without_a_build_id(self):
        """The app leaves it alone. The typed command goes on as before."""
        self.build()
        (self.root / "builds/201.json").unlink()
        self.change(lambda w: w["vms"]["201"].pop("description"))
        self.assertIn("no build ID", self.run_it("teardown", "201", "--dry-run", code=2))
        self.assertIn("no build ID", self.run_it("deploy", "--resume=201", "--no-wait", code=1))
        self.assertIn("tester-201 is gone", self.run_it("teardown", "201", "--confirm=tester-201", NIOSX_BUILD_REQUIRED=""))
        self.assertEqual(self.world(), dict(vms={}, hosts={}, services={}, state={}))

    def test_a_swap_between_two_steps(self):
        self.build()
        plan = self.plan()
        self.before("curl--q", "world['vms']['201'].update(description='someone else', status='stopped') if not world['services'] else None")
        self.before("qm-stop", "world['vms']['201'].update(description='someone else')")
        self.assertIn("not the machine this tool built", self.remove(plan, code=3))
        self.assertIn("201", self.world()["vms"])
        self.assertNotIn("qm destroy", self.log())

    def test_the_preview_binds_the_portal_host(self):
        self.build()
        plan = self.plan()
        self.change(lambda w: w["hosts"].update(other=dict(w["hosts"].pop("host201"))))
        before = self.world()
        self.assertIn("not what the preview showed", self.remove(plan, code=2))
        self.assertEqual(self.world(), before)
        self.remove(self.plan())

    def test_the_portal_host_changes_right_before_it_goes(self):
        self.build()
        plan = self.plan()
        self.before("qm-stop", "world['hosts']['other'] = world['hosts'].pop('host201')")
        self.assertIn("left alone", self.remove(plan, code=3))
        self.assertEqual(list(self.world()["hosts"]), ["other"])
        self.assertIn("201", self.world()["vms"])

    # ---- 3: the join token ----
    def test_the_token_is_data(self):
        for bad in ("$(touch x).ibjt", "a`id`.ibjt", 'a"b.ibjt', "a\\b.ibjt", "a b.ibjt"):
            (self.root / "token").write_text(bad)
            self.assertIn("does not look like a join token", self.run_it("deploy", "--no-wait", code=1))
        self.assertEqual(self.world()["vms"], {})
        (self.root / "token").write_text(TOKEN)
        self.run_it("deploy", "--no-wait", "--services=none")
        seed = self.lab / "vz/template/iso/seed-niosx-201.iso"
        self.assertIn('jointoken: "%s"' % TOKEN, seed.read_text())
        self.assertIn("iso 600 0", self.log())              # the image and its folder, from the first byte
        self.assertNotIn(TOKEN, self.log())                 # not in any command line
        self.assertEqual(list((self.lab / "tmp").iterdir()), [])

    def test_an_interrupted_seed_leaves_nothing(self):
        self.before("genisoimage--quiet", "sys.exit(1)")
        self.run_it("deploy", "--no-wait", "--services=none", code=1)
        self.assertEqual(list((self.lab / "tmp").iterdir()) + list((self.lab / "vz/template/iso").iterdir()), [])
        (self.lab / "before/genisoimage--quiet").write_text("import signal; os.kill(os.getppid(), signal.SIGTERM); time.sleep(.5)")
        self.run_it("deploy", "--no-wait", "--services=none", "--resume=201", code=None)
        self.assertEqual(list((self.lab / "tmp").iterdir()) + list((self.lab / "vz/template/iso").iterdir()), [])

    def test_the_token_goes_once_the_host_has_joined(self):
        self.build(ready=False)
        seed = self.lab / "vz/template/iso/seed-niosx-201.iso"
        first = [line for line in seed.read_text().splitlines() if "instance-id" in line]
        self.run_it("check", "201", "--finish")
        self.assertNotIn(TOKEN, seed.read_text())
        self.assertIn(first[0], seed.read_text())           # the same instance, so no new first boot
        self.change(lambda w: w["vms"]["201"].update(status="stopped"))
        self.run_it("deploy", "--resume=201", "--no-wait", "--services=none", "--confirm=tester-201")
        self.assertEqual(self.world()["vms"]["201"]["status"], "running")
        self.assertNotIn(TOKEN, seed.read_text())

    # ---- 5: the seed disk on a retry ----
    def test_a_retry_finishes_the_seed_disk(self):
        self.build()
        plan, seed = self.plan(), self.lab / "vz/template/iso/seed-niosx-201.iso"
        self.before("qm-destroy", "pass\n(folder / 'vz/template/iso/seed-niosx-201.iso').unlink()"
                                  "\n(folder / 'vz/template/iso/seed-niosx-201.iso').mkdir()")
        self.assertIn("could not remove the seed", self.remove(plan, code=3))
        self.assertEqual((self.world()["vms"], self.world()["hosts"]), ({}, {}))
        seed.rmdir()
        seed.write_text(TOKEN)
        self.assertIn("DONE.", self.remove(plan))
        self.assertFalse(seed.exists())
        self.assertFalse((self.root / "builds/201.json").exists())
        self.assertIn("Nothing to tear down", self.run_it("teardown", "201", "--dry-run"))

    def test_a_host_that_may_be_someone_elses_is_a_refusal(self):
        self.change(lambda w: w["hosts"].update(x=dict(mac="02:00:5e:00:53:99", name="tester-201", pool="p", status="online")))
        self.assertIn("nothing local ties", self.run_it("teardown", "201", "--dry-run", code=2, NIOSX_BUILD_REQUIRED=""))

    # ---- 6: what runs on it ----
    def test_a_service_from_somewhere_else_stops_it(self):
        self.build()
        plan = self.plan()
        self.change(lambda w: w["services"].update(theirs=dict(name="made by hand", type="ntp", pool="pool201", state="started")))
        before = self.world()
        self.assertIn("made by hand", self.plan(code=2))
        self.assertIn("not started from here", self.remove(plan, code=2))
        self.assertEqual(self.world(), before)

    def test_a_failed_look_at_the_services_stops_it(self):
        self.build()
        plan, before = self.plan(), self.world()
        self.assertIn("lookup failed", self.run_it("teardown", "201", "--dry-run", code=2, LAB_PORTAL_FAILS="detail_services"))
        self.remove(plan, code=2, LAB_PORTAL_FAILS="detail_services")
        self.assertEqual(self.world(), before)

    def test_a_portal_that_is_slow_to_drop_them(self):
        self.build()
        plan = self.plan()
        for _ in range(2):          # the second try does not call them somebody else's
            self.assertIn("services are still on this host", self.remove(plan, code=3, LAB_SLOW_PORTAL="1"))
        self.assertEqual(self.world()["vms"]["201"]["status"], "running")
        self.change(lambda w: w["services"].clear())
        self.remove(plan)

    # ---- 7 and 9: the saved plan and the key ----
    def test_the_plan_is_private_and_the_key_is_in_no_command_line(self):
        self.build()
        self.run_it("list")
        self.before("tofu-show", "(folder / 'mode').write_text(oct(Path(args[-1]).parent.stat().st_mode & 0o777))")
        self.remove(self.plan())
        self.assertNotIn("KEY-IN-ARGS", self.log())
        where = next(line for line in self.log().splitlines() if line.startswith("plan "))
        self.assertIn(str(self.temporary), where)
        self.assertEqual((self.lab / "mode").read_text(), "0o700")
        self.assertEqual(list(self.temporary.iterdir()), [])
        self.assertEqual(list(self.tf.iterdir()), [])
        self.assertEqual(self.world(), dict(vms={}, hosts={}, services={}, state={}))

    # ---- the second outside check ----
    def test_the_mac_is_read_with_the_build_id(self):
        """The machine is swapped between the check of the build ID and the next look at it."""
        self.build()
        self.change(lambda w: w["hosts"].update(other=dict(mac="02:00:5e:00:53:01", name="somebody-1", pool="other", status="online")))
        self.before("qm-config", "pass\n(folder / 'before/qm-config').write_text('with World(folder) as world: "
                                 "world[\"vms\"][\"201\"].update(net0=\"virtio=02:00:5E:00:53:01,bridge=vmbr0\")')")
        self.run_it("add", "201", "tester-201", "ntp", code=None)
        self.assertEqual(self.world()["hosts"]["other"]["name"], "somebody-1")
        self.assertEqual({s["pool"] for s in self.world()["services"].values()}, {"pool201"})

    def journal(self):
        return json.loads((self.root / "teardown/201.json").read_text())

    def test_a_retry_checks_which_machine_the_removal_was_about(self):
        self.build()
        plan, record = self.plan(), json.loads((self.root / "builds/201.json").read_text())
        self.assertIn("still on this host", self.remove(plan, code=3, LAB_SLOW_PORTAL="1"))
        self.assertEqual((self.journal()["build"], self.journal()["host"]), (record["build"], record["host"]))
        # Everything looks the same, down to the MAC address, but it is another build.
        new = "f" * 32
        (self.root / "builds/201.json").write_text(json.dumps(dict(record, build=new)))
        self.change(lambda w: (w["services"].clear(), w["vms"]["201"].update(description="Proxblox build " + new)))
        before = self.world()
        self.assertIn("not what the preview showed", self.remove(plan, code=2))
        self.assertEqual(self.world(), before)

    def test_a_retry_without_the_record(self):
        self.build()
        plan = self.plan()
        self.remove(plan, code=3, LAB_SLOW_PORTAL="1")
        (self.root / "builds/201.json").unlink()
        self.change(lambda w: w["services"].clear())
        (self.lab / "machine-id").write_text("b" * 32)
        self.assertIn("another Proxmox", self.remove(plan, code=2))
        (self.lab / "machine-id").write_text("a" * 32)
        self.remove(plan)
        self.assertEqual(self.world(), dict(vms={}, hosts={}, services={}, state={}))

    def test_an_answer_without_a_list_is_a_failed_look(self):
        self.build(ready=False)
        self.run_it("check", "201", "--finish")
        for part in ("detail_services", "detail_hosts"):
            self.assertIn("could not ask the Portal", self.run_it("check", "201", "--finish", LAB_PORTAL_ODD=part))
        self.assertIn("READY 201", self.run_it("check", "201", "--finish"))
        plan, before = self.plan(), self.world()
        for part in ("detail_services", "detail_hosts"):
            self.assertIn("lookup failed", self.run_it("teardown", "201", "--dry-run", code=2, LAB_PORTAL_ODD=part))
            self.remove(plan, code=2, LAB_PORTAL_ODD=part)
        self.assertEqual(self.world(), before)

    def test_only_services_of_this_host_count(self):
        self.build(ready=False)
        self.run_it("check", "201", "--finish")
        self.change(lambda w: w["services"]["s-tester-201-dns"].update(hosts=["another"]))
        self.assertIn("still waiting for dns", self.run_it("check", "201", "--finish"))
        self.change(lambda w: w["services"]["s-tester-201-dns"].pop("hosts"))
        self.assertIn("READY 201", self.run_it("check", "201", "--finish"))

    def test_the_seed_of_a_newer_machine_stays(self):
        self.build()
        plan, seed = self.plan(), self.lab / "vz/template/iso/seed-niosx-201.iso"
        later = ("with World(folder) as world: world['vms']['201'] = dict(name='new', description='', status='stopped', net0='')\n"
                 "(folder / 'vz/template/iso/seed-niosx-201.iso').write_text('the new one')")
        self.before("qm-destroy", "pass\n(folder / 'before/ssh-me@lab.invalid').write_text(%r)" % later)
        out = self.remove(plan)
        self.assertTrue(seed.exists(), "the newer machine lost its start disk")
        self.assertEqual(seed.read_text(), "the new one")
        self.assertIn("seed is left alone", out)
        self.assertIn("201", self.world()["vms"])

    def test_a_token_that_stays_on_the_seed(self):
        self.build(ready=False)
        seed, bad = self.lab / "vz/template/iso/seed-niosx-201.iso", self.lab / "bin/genisoimage"
        good = bad.read_text()
        bad.write_text("#!/bin/sh\nexit 1\n")
        for _ in range(2):
            self.assertNotIn("READY", self.run_it("check", "201", "--finish"))
        self.assertIn("TOKEN LEFT 201", self.run_it("check", "201", "--finish"))
        self.assertIn(TOKEN, seed.read_text())
        self.assertTrue((self.root / "pending/201.json").exists())
        bad.write_text(good)
        self.assertIn("READY 201", self.run_it("check", "201", "--finish"))
        self.assertNotIn(TOKEN, seed.read_text())

    def test_a_build_that_waits_does_not_call_that_done(self):
        bad = self.lab / "bin/genisoimage"
        good = bad.read_text()
        self.before("qm-start", "pass\n(folder / 'bin/genisoimage').write_text('#!/bin/sh\\nexit 1\\n')")
        out = self.run_it("deploy", "--services", "dns", code=4)
        self.assertNotIn("DONE", out)
        self.assertIn("./niosx add 201 tester-201 dns", out)
        bad.write_text(good)
        self.run_it("add", "201", "tester-201", "dns")
        self.assertNotIn(TOKEN, (self.lab / "vz/template/iso/seed-niosx-201.iso").read_text())

    def test_turn_on_without_a_token(self):
        self.build()
        self.change(lambda w: w["vms"]["201"].update(status="stopped"))
        (self.root / "token").unlink()
        self.run_it("deploy", "--resume=201", "--no-wait", "--services=none", "--confirm=tester-201")
        self.assertEqual(self.world()["vms"]["201"]["status"], "running")

    # ---- the last outside check ----
    def newcomer(self, **state):
        """The machine and its Portal host are gone, and a new host has the old name."""
        new = dict(name="tester-201-dns", type="dns", pool="pool202", state="started")
        self.change(lambda w: (w["vms"].clear(), w["hosts"].clear(), w["services"].update(new=new),
                               w["hosts"].update(host202=dict(mac="02:00:5e:00:53:ca", name="tester-201", pool="pool202", status="online")),
                               w["state"].update({"tester-201-dns": dict(id="new", host="tester-201")}, **state)))
        (self.root / "hosts.json").write_text(json.dumps({"tester-201": dict(pool_id="infra/pool/pool202", services=["dns"])}))

    def test_a_retry_leaves_a_new_host_with_the_old_name(self):
        for again in ("the same plan", "a new look"):
            with self.subTest(again):
                self.setUp()
                self.build()
                plan, seed = self.plan(), self.lab / "vz/template/iso/seed-niosx-201.iso"
                self.before("qm-destroy", "pass\nseed = folder / 'vz/template/iso/seed-niosx-201.iso'; seed.unlink(); seed.mkdir()")
                self.assertIn("could not remove the seed", self.remove(plan, code=3))
                seed.rmdir()
                self.newcomer()
                before, kept = self.world(), (self.root / "hosts.json").read_text()
                out = self.run_it("teardown", "201", "--dry-run")
                self.assertNotIn("svc[", out)
                self.assertIn("newer host with this name: tester-201-dns", out)
                self.assertIn("DONE.", self.remove(plan if again == "the same plan" else self.plan()))
                self.assertEqual((self.world(), json.loads((self.root / "hosts.json").read_text())), (before, json.loads(kept)))

    def test_a_retry_takes_the_rest_of_its_own_services(self):
        self.build("dns,ntp")
        plan = self.plan()
        self.before("tofu-apply", "pass\nsys.exit(1)")
        self.assertIn("failed part-way", self.remove(plan, code=3))
        self.change(lambda w: (w["services"].pop("s-tester-201-dns"), w["state"].pop("tester-201-dns")))
        self.newcomer()
        self.remove(plan)
        self.assertEqual((list(self.world()["services"]), list(self.world()["state"])), (["new"], ["tester-201-dns"]))
        self.assertEqual(json.loads((self.root / "hosts.json").read_text())["tester-201"]["services"], ["dns"])

    def test_a_name_is_free_only_when_the_portal_says_so(self):
        out = self.run_it("deploy", "--no-wait", "--services=none", LAB_PORTAL_ODD="detail_hosts")
        self.assertNotIn("is free", out)
        self.assertIn("name check: skipped", out)

    def test_no_list_is_not_an_empty_list(self):
        self.build()
        self.assertIn("Portal query failed", self.run_it("list", LAB_PORTAL_ODD="detail_hosts"))
        self.assertIn("Portal host lookup failed", self.run_it("ready", code=1, LAB_PORTAL_ODD="detail_hosts"))

    ODD = "print('ipcc_send_rec failed: Connection refused', file=sys.stderr); sys.exit(255)"

    def test_a_failed_look_does_not_mean_gone(self):
        self.build()
        plan, seed = self.plan(), self.lab / "vz/template/iso/seed-niosx-201.iso"
        self.before("qm-destroy", "pass\n(folder / 'before/qm-status').write_text(%r)" % self.ODD)
        out = self.remove(plan, code=3)
        self.assertIn("could not remove the seed", out)
        self.assertTrue(seed.exists())
        self.assertEqual(self.journal()["label"], "tester-201")
        self.assertIn("DONE.", self.remove(plan))
        self.assertFalse(seed.exists())

    def test_a_failed_look_does_not_mean_free(self):
        for args in ((), ("--vmid=201",)):          # while a number is picked, and right before the machine is made
            with self.subTest(args):
                (self.lab / "before/qm-status").write_text(self.ODD)
                self.assertIn("could not ask Proxmox", self.run_it("deploy", "--no-wait", "--services=none", *args, code=None))
                self.assertEqual(self.world()["vms"], {})
        self.run_it("deploy", "--no-wait", "--services=none", "--vmid=201")

    # ---- 8: ready means ready ----
    def test_not_ready_before_it_runs(self):
        self.run_it("deploy", "--no-wait", "--services", "dns,ntp")
        self.assertNotIn("READY", self.run_it("check", "201", "--finish", LAB_SERVICE="starting"))
        self.assertIn("still waiting for dns ntp", self.run_it("check", "201", "--finish"))
        def go(world, **state):
            world["services"]["s-tester-201-dns"]["state"] = "started"
            world["services"]["s-tester-201-ntp"]["state"] = state.get("ntp", "started")
            world["hosts"]["host201"]["status"] = state.get("host", "online")
        for state, words in ((dict(ntp="stopped"), "waiting for ntp"), (dict(host="pending"), "waiting for the host (pending)")):
            self.change(lambda w: go(w, **state))
            self.assertIn(words, self.run_it("check", "201", "--finish"))
            self.assertTrue((self.root / "pending/201.json").exists())
        self.change(go)
        self.assertIn("could not ask the Portal", self.run_it("check", "201", "--finish", LAB_PORTAL_FAILS="detail_services"))
        self.assertIn("READY 201", self.run_it("check", "201", "--finish"))
        self.assertFalse((self.root / "pending/201.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
