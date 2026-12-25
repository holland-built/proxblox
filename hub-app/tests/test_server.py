"""Exercise the real HTTP handler and CLI, only the Portal is a stub."""
import http.client, json, os, sys, tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP.parent / "tests")]
import server
from harness import STUBS

DEMO = dict(name="sample", region="Europe", server="")
SAME = {"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"}


class Server(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        env = patch.dict(os.environ, STUB_PORTAL="1", HUB_DEMO="0", STUB_LOG=str(folder / "stub.log"),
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
        self.assertEqual(self.request("/api/state")["account"], "acct-1")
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

    def test_lines(self):
        long = "long-name" * 8
        line = json.dumps(dict(text="Authorization: abc, token xyz", server=long, ip="fictional", dns=True))
        got = server.plain(line, ("fictional",))
        self.assertEqual(got["server"], long)
        for word in ("abc", "xyz", "fictional"):
            self.assertNotIn(word, str(got))
        for bad in (dict(dns=1), dict(ready="yes"), dict(demo={"names": [42]}),
                    dict(unconfirmed=[{"mark": "x", "text": []}])):
            self.assertIsNone(server.plain(json.dumps(bad)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
