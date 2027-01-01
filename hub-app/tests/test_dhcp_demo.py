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
        self.cli("end", "--run=" + self.demo)
        self.assertEqual(json.loads(self.store.read_text()), {k: v for k, v in self.original.items()
                         if not (v.get("tags") or {}).get("niosx_demo") and v.get("source") != ["SYSTEM"]})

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

    def test_undo_while_away(self):
        self.prepare()
        self.change("forward")
        self.undo()


if __name__ == "__main__":
    unittest.main()
