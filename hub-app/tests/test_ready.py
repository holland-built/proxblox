import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import site_check


class Ready(unittest.TestCase):
    def setUp(self):
        self.host = dict(id="1", display_name="sample-251", composite_status="online",
                         pool=dict(pool_id="p"), ip_address="192.0.2.1")
        self.service = dict(id="s", service_type="dns", composite_state="started", hosts=[dict(id="1")])

    def check(self, services):
        with patch.object(site_check, "owner", return_value="sample"), patch.object(
                site_check, "every", side_effect=[[self.host], services]):
            return site_check.host("sample-251", ["dns"])[0]

    def test_requires_exact_running_service(self):
        self.assertEqual(self.check([self.service]), "passed")
        for rows in ([], [self.service]*2, [dict(self.service, hosts=[dict(id="2")])],
                     [dict(self.service, composite_state="stopped")]):
            self.assertNotEqual(self.check(rows), "passed")

    def test_starting_and_offline(self):
        self.assertEqual(self.check([dict(self.service, composite_state="starting")]), "starting")
        self.host["composite_status"] = "offline"
        self.assertEqual(self.check([self.service]), "offline")


class Meeting(unittest.TestCase):
    def check(self, answer="answered", age=150, complete=True, **fields):
        run = dict({"status": "built", "created": site_check.time.time() - age}, **fields)
        info = dict(server="sample-251", names=[["www", "192.0.2.10"]], ip="192.0.2.1", zone="example.com")
        with patch.object(site_check, "host", return_value=("passed", dict(ip_address=info["ip"]))):
            return site_check.meeting(run, info, complete, lambda _: answer)

    def test_proof(self):
        self.assertTrue(self.check()["ready"])
        for answer, age, proof in (("no answer", 10, "starting"), ("no answer", 150, "unreachable"),
                                    ("wrong answer", 150, "wrong"), (None, 150, "unchecked")):
            result = self.check(answer, age)
            self.assertFalse(result["ready"])
            self.assertEqual(result["proof"], proof)
        self.assertFalse(self.check(complete=False)["ready"])
        self.assertFalse(self.check(status="partial")["ready"])


if __name__ == "__main__":
    unittest.main()
