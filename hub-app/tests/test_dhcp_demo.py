"""Every command reopens the practice Portal and the saved runs, as after a restart."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class DemoMove(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.env = dict(os.environ, HUB_DEMO="1", NIOSX_CONFIG=str(self.data / "config.env"),
                        NIOSX_RUNS_DIR=str(self.data / "runs"), PYTHONPATH=str(ROOT / "hub-app"))
        (self.data / "config.env").write_text("OWNER=qzx\n")
        self.store = self.data / "portal.json"
        subprocess.run(["python3", "-c", """import practice_host as p
s = p.load()
s['machines'].extend(p.machine(n, 'qzx-' + str(n), ['dhcp']) for n in (255, 256))
p.save(s)"""], env=self.env, check=True)
        self.demo = self.cli("demo", "build", "--name=sample", "--region=Americas", "--no-prove")["run"]
        self.original = json.loads(self.store.read_text())

    def cli(self, *args, error=""):
        result = subprocess.run([ROOT / "niosx", *args, "--json"], env=self.env, text=True, capture_output=True)
        self.output = result.stdout
        self.assertEqual(result.returncode == 0, not error, result.stdout + result.stderr)
        self.assertIn(error, result.stdout)
        return json.loads(result.stdout.splitlines()[-1])

    def change(self, action, *hosts, error=""):
        args = ["--demo=" + self.demo, "--direction=" + action]
        if hosts:
            args += ["--first=" + hosts[0], "--second=" + hosts[1]]
        plan = self.cli("network", "lesson-plan", *args, error=error)
        if not error:
            return self.cli("network", "lesson-apply", *args, "--check=" + plan["check"])

    def prepare(self):
        self.job = self.change("prepare", "qzx-255", "qzx-256")["run"]
        self.path = self.data / "runs" / (self.job + ".json")
        self.ids = [o["id"] for o in json.loads(self.path.read_text())["made"]]

    def undo(self):
        check = self.cli("end", "--run=" + self.demo, "--dry-run")["check"]
        self.cli("end", "--run=" + self.demo, "--check=" + check)
        self.assertEqual(json.loads(self.store.read_text()), {k: v for k, v in self.original.items()
                         if not (v.get("tags") or {}).get("niosx_demo") and v.get("source") != ["SYSTEM"]})

    def fault(self, mode):
        # The simulated Portal logs every write independently of its reply.
        self.env["PYTHONPATH"] = str(self.data) + os.pathsep + str(ROOT / "hub-app")
        self.env["FAULT"] = mode
        (self.data / "sitecustomize.py").write_text("""import os, practice
original = practice.request
def request(method, path, body, query):
    mode = os.environ["FAULT"]
    if method != 'GET':
        with practice.STORE.with_name('writes').open('a') as f:
            print(method, path, file=f)
    if method == 'PATCH' and mode == 'refuse':
        return 503, {}
    reply = original(method, path, body, query)
    if method == 'PATCH' and mode == 'stop':
        raise KeyboardInterrupt
    if method == 'PATCH' and mode == 'lost' or method == 'POST' and mode == 'create':
        return 503, {}
    return reply
practice.request = request
""")

    def test_partial_restart(self):
        self.prepare()
        self.fault("stop")
        args = ["--demo=" + self.demo, "--direction=forward"]
        plan = self.cli("network", "lesson-plan", *args)
        self.cli("network", "lesson-apply", *args, "--check=" + plan["check"], error="fail")
        self.assertNotIn('"after"', self.output)
        self.env["FAULT"] = "lost"
        self.change("forward")
        self.assertIn('"after"', self.output)
        self.assertEqual((self.data / "writes").read_text().splitlines(), ["PATCH /api/ddi/v1/" + i for i in self.ids])
        self.undo()

    def test_unconfirmed_never_resends(self):
        self.prepare()
        self.fault("refuse")
        args = ["--demo=" + self.demo, "--direction=forward"]
        plan = self.cli("network", "lesson-plan", *args)
        self.cli("network", "lesson-apply", *args, "--check=" + plan["check"], error="not confirmed")
        self.assertNotIn('"after"', self.output)
        self.change("forward", error="Nothing was resent")
        self.assertEqual(len((self.data / "writes").read_text().splitlines()), 1)
        self.undo()

    def test_lost_create_is_undone_by_tag(self):
        self.fault("create")
        args = ["--demo=" + self.demo, "--direction=prepare", "--first=qzx-255", "--second=qzx-256"]
        plan = self.cli("network", "lesson-plan", *args)
        self.cli("network", "lesson-apply", *args, "--check=" + plan["check"], error="no clear answer")
        self.cli("network", "lesson-plan", *args, error="Undo")
        self.assertEqual(len((self.data / "writes").read_text().splitlines()), 1)
        self.undo()

    def test_another_engineers_host_is_refused(self):
        subprocess.run(["python3", "-c", """import practice_host as p
s = p.load()
s['machines'].append(p.machine(257, 'abc-257', ['dhcp']))
p.save(s)"""], env=self.env, check=True)
        before = self.store.read_text()
        self.change("prepare", "qzx-255", "abc-257", error="your own hosts")
        self.change("prepare", "abc-257", "qzx-255", error="your own hosts")
        self.assertEqual(self.store.read_text(), before)

    def test_office_and_other_demo(self):
        office = dict(job="office", run="office-example", server="qzx-256", account="Practice", status="built", made=[])
        path = self.data / "runs" / "office-example.json"
        path.write_text(json.dumps(office))
        self.change("prepare", "qzx-255", "qzx-256", error="office")
        path.write_text(json.dumps(dict(office, status="cleared")))
        self.prepare()
        self.demo = self.cli("demo", "build", "--name=another", "--region=Europe", "--no-prove")["run"]
        self.change("forward", error="Prepare")

    def test_round_trip(self):
        self.prepare()
        before = json.loads(self.store.read_text())
        self.change("forward")
        after = json.loads(self.store.read_text())
        for oid in self.ids:
            self.assertEqual(after[oid]["dhcp_host"], "dhcp/host/6")
            after[oid]["dhcp_host"] = "dhcp/host/5"
        self.assertEqual(before, after)
        self.change("back")
        self.assertEqual(before, json.loads(self.store.read_text()))
        self.undo()

    def test_host_refusals(self):
        for target, why in (("qzx-255", "different"), ("qzx-251", "DHCP"), ("qzx-253", "Turn on"),
                            ("qzx-254", "IP space")):
            self.change("prepare", "qzx-255", target, error=why)
        self.assertEqual(self.original, json.loads(self.store.read_text()))

    def test_foreign_or_incomplete(self):
        self.change("forward", error="Prepare")
        self.prepare()
        data = json.loads(self.store.read_text())
        for key in ("tags", "dhcp_host", "space", "end"):
            row = data[self.ids[1]]
            value = row.pop(key)
            self.store.write_text(json.dumps(data))
            self.change("forward", error="fail")
            self.assertEqual(data, json.loads(self.store.read_text()))
            row[key] = value

    def test_preview_does_not_authorize_changed_objects_or_hosts(self):
        self.prepare()
        args = ["--demo=" + self.demo, "--direction=forward"]
        check = self.cli("network", "lesson-plan", *args)["check"]
        data = json.loads(self.store.read_text())
        original = self.store.read_text()
        # A range added by someone else after review must not come along.
        foreign = dict(data[self.ids[1]], tags={}, start="192.0.2.225", end="192.0.2.230")
        data["ipam/range/foreign"] = foreign
        self.store.write_text(json.dumps(data))
        self.cli("network", "lesson-apply", *args, "--check=" + check, error="Cannot confirm")
        self.assertEqual(data, json.loads(self.store.read_text()))
        self.store.write_text(original)
        machines = self.data / "machines.json"
        state = json.loads(machines.read_text())
        state["machines"][-1]["status"] = "stopped"
        machines.write_text(json.dumps(state))
        self.cli("network", "lesson-apply", *args, "--check=" + check, error="Turn on")
        self.assertEqual(original, self.store.read_text())
        self.undo()

    def test_split_reading_without_a_recorded_move(self):
        self.prepare()
        data = json.loads(self.store.read_text())
        data[self.ids[0]]["dhcp_host"] = "dhcp/host/6"
        self.store.write_text(json.dumps(data))
        self.cli("network", "lesson-read", "--demo=" + self.demo, error="disagree")
        self.change("forward", error="disagree")
        self.assertEqual(data, json.loads(self.store.read_text()))
        self.undo()

    def test_undo_while_away(self):
        self.prepare()
        self.change("forward")
        self.undo()


if __name__ == "__main__":
    unittest.main()
