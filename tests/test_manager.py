"""Exercise a disposable Unix-socket Supervisor with harmless sleep processes."""
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("manager", Path(__file__).resolve().parents[1] / "bin/manager.py")
manager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manager)
socket.setdefaulttimeout(4)


class Instance:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp", prefix="lerd-sv-")
        self.root = Path(self.tmp.name)
        self.configs = self.root / "etc/supervisor.d"
        self.configs.mkdir(parents=True)
        self.main = self.root / "etc/supervisord.conf"
        self.main.write_text(f"""[unix_http_server]
file={self.root}/sv.sock
[supervisord]
logfile={self.root}/sv.log
pidfile={self.root}/sv.pid
childlogdir={self.root}
[rpcinterface:supervisor]
supervisor.rpcinterface_factory=supervisor.rpcinterface:make_main_rpcinterface
[supervisorctl]
serverurl=unix://{self.root}/sv.sock
[include]
files={self.configs}/*.ini
""")
        for name, auto in [("api", "false"), ("db", "true"), ("mail", "false"), ("web", "true")]:
            (self.configs / (name + ".ini")).write_text(f"""[program:{name}-tunnel]
command=/bin/sleep 600
startsecs=0
autostart={auto}
autorestart=unexpected
environment=TEST_SECRET="private"
""")
        (self.configs / "old.ini.disabled").write_text("[program:ignored]")
        self.daemon = subprocess.Popen([str(Path(sys.executable).with_name("supervisord")), "-n", "-c", str(self.main)],
                                       cwd=self.root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.manager = manager.Manager(self.root, self.root / "data")
        try:
            self.wait("db", "RUNNING")
            self.wait("web", "RUNNING")
        except BaseException:
            self.close()
            raise

    def close(self):
        self.manager.transport.close()
        self.daemon.terminate()
        self.daemon.wait(timeout=10)
        self.tmp.cleanup()

    def row(self, name="api"):
        return next(r for r in self.manager.status()["rows"] if r["file"] == name + ".ini")

    def wait(self, name, state):
        for _ in range(100):
            if self.daemon.poll() is not None:
                raise RuntimeError("Test supervisord exited early")
            if self.row(name)["state"] == state:
                return
            time.sleep(0.05)
        raise AssertionError(f"{name} did not reach {state}")

    def post(self, action, name="api", **kw):
        row = self.row(name)
        body = {key: row.get(key) for key in ("file", "revision", "pid", "state")}
        body.update(action=action, token=self.manager.token())
        body.update(kw)
        return self.manager.request("POST", body)


class TestManager(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sv = Instance()

    @classmethod
    def tearDownClass(cls):
        cls.sv.close()

    def test_01_status_and_controls(self):
        status = self.sv.manager.request("GET")
        self.assertEqual(len(status["rows"]), 4)
        self.assertEqual(status["service"]["pid"], self.sv.daemon.pid)
        self.assertNotIn("private", json.dumps(status))
        self.assertNotIn("sleep", json.dumps(status))
        self.assertEqual(status["serviceActions"], [])
        self.sv.post("start")
        self.sv.wait("api", "RUNNING")
        first = self.sv.row()["pid"]
        self.sv.post("restart")
        self.sv.wait("api", "RUNNING")
        self.assertNotEqual(first, self.sv.row()["pid"])
        with self.assertRaises(manager.Problem):
            self.sv.post("stop", pid=first)
        self.sv.post("stop")
        self.sv.wait("api", "STOPPED")

    def test_02_config_and_targeted_apply(self):
        other = self.sv.row("web")["pid"]
        db = self.sv.row("db")["pid"]
        old = self.sv.post("read")["content"]
        original = self.sv.row()["revision"]
        edited = old.replace("autostart=false", "autostart=true")
        self.sv.post("save", content=edited)
        self.assertEqual(self.sv.post("previous")["content"], old)
        self.assertEqual(self.sv.post("read")["content"], edited)
        self.assertEqual(self.sv.manager.backup("api.ini").stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.sv.row()["pending"])
        self.assertEqual(self.sv.row()["state"], "STOPPED")
        with self.assertRaises(manager.Problem):
            self.sv.post("save", content=old, revision=original)
        # Simulate an unrelated config changed by an external editor.
        path = self.sv.configs / "web.ini"
        web_original = path.read_text()
        path.write_text(web_original.replace("600", "650"))
        self.sv.post("reread")
        self.assertTrue(self.sv.row("web")["pending"])
        with self.assertRaises(manager.Problem):
            self.sv.post("apply", "web", pid=-1)
        self.assertEqual(self.sv.row("web")["pid"], other)
        self.sv.post("apply")
        self.sv.wait("api", "RUNNING")
        self.assertFalse(self.sv.row()["pending"])
        self.assertEqual(self.sv.row("web")["pid"], other)
        self.assertEqual(self.sv.row("db")["pid"], db)
        self.sv.post("save", content=old)
        self.sv.post("apply")
        self.sv.wait("api", "STOPPED")
        self.assertEqual(self.sv.post("read")["content"], old)
        path.write_text(web_original)
        self.sv.post("reread")
        self.assertFalse(self.sv.row("web")["pending"])

    def test_03_reject_invalid_and_unsafe_requests(self):
        contents = self.sv.post("read")["content"]
        for change in ["", "[program:api-tunnel]", contents + "autostart=true\n",
                       contents.replace("false", "not-a-boolean"), contents.replace("api-tunnel", "different"),
                       contents + "[supervisord]\n", contents + "numprocs=999999\n",
                       contents.replace("/bin/sleep 600", '"bad'), contents + "x" * manager.MAX_FILE]:
            with self.assertRaises(manager.Problem):
                self.sv.post("save", content=change)
        self.assertEqual(self.sv.post("read")["content"], contents)
        for filename in ["../etc/supervisord.conf", "/etc/passwd", "old.ini.disabled", "a.ini.bak", None]:
            with self.assertRaises(manager.Problem):
                self.sv.post("read", file=filename)
        with self.assertRaises(manager.Problem):
            self.sv.post("read", token="wrong")
        with self.assertRaises(manager.Problem):
            self.sv.post("exec")
        link = self.sv.configs / "link.ini"
        link.symlink_to(self.sv.configs / "api.ini")
        with self.assertRaises(OSError):
            self.sv.post("read", file="link.ini")
        self.assertIn("link.ini", self.sv.manager.status()["skipped"])
        link.unlink()

    def test_04_service_guards(self):
        # A mock launchd job points only at the test tree. No real launchd commands.
        sv = self.sv
        m = sv.manager
        home = sv.root / "home"
        plist = home / "Library/LaunchAgents" / (manager.LABEL + ".plist")
        plist.parent.mkdir(parents=True)
        plist.write_bytes(plistlib.dumps({"Label": manager.LABEL, "RunAtLoad": True,
            "ProgramArguments": [str(sv.root / "opt/supervisor/bin/supervisord"), "-c", str(sv.main), "--nodaemon"]}))
        with patch.object(Path, "home", return_value=home), patch.object(m, "launchctl") as ctl:
            ctl.return_value = subprocess.CompletedProcess([], 0, f"\tpid = {sv.daemon.pid}\n")
            status = m.status()
            self.assertEqual(status["serviceActions"], ["service-stop", "service-restart"])
            with self.assertRaises(manager.Problem):
                sv.post("service-stop", serviceRevision="stale")
            sv.post("service-stop", serviceRevision=status["serviceRevision"])
            ctl.assert_called_with("bootout", f"gui/{os.getuid()}/{manager.LABEL}")
            ctl.return_value = subprocess.CompletedProcess([], 0, "pid = 1\n")
            self.assertEqual(m.status()["serviceActions"], [])
            ctl.return_value = subprocess.CompletedProcess([], 113, "")
            self.assertEqual(m.service_actions(None)["service-start"],
                             ("bootstrap", f"gui/{os.getuid()}", str(plist)))
            self.assertEqual(m.status()["serviceActions"], [])
            with patch.object(m.rpc, "getSupervisorVersion", side_effect=ConnectionRefusedError):
                offline = m.status()
                ctl.side_effect = [ctl.return_value, ctl.return_value, subprocess.CompletedProcess([], 0)]
                m.request("POST", {"action": "service-start", "token": offline["token"],
                                   "serviceRevision": offline["serviceRevision"]})
                ctl.assert_called_with("bootstrap", f"gui/{os.getuid()}", str(plist))

    def test_05_offline_edit(self):
        offline = self.sv.root / "offline"
        conf = offline / "etc/supervisor.d"
        conf.mkdir(parents=True)
        (offline / "etc/supervisord.conf").write_text(self.sv.main.read_text().replace(str(self.sv.root), str(offline)))
        path = conf / "api.ini"
        path.write_text(self.sv.post("read")["content"])
        m = manager.Manager(offline, offline / "data")
        status = m.status()
        row = status["rows"][0]
        self.assertEqual(row["state"], "OFFLINE")
        m.request("POST", {**row, "action": "save", "token": status["token"], "content": path.read_text() + "; saved\n"})
        self.assertTrue(path.read_text().endswith("; saved\n"))

    def test_06_restart_test_daemon(self):
        m = self.sv.manager
        old_pid = self.sv.row("db")["pid"]
        with patch.object(m, "service_actions", return_value={"service-restart": ()}):
            self.sv.post("service-restart", serviceRevision=m.status()["serviceRevision"])
        # Supervisor restarts asynchronously. Only the temporary daemon is reachable.
        for _ in range(150):
            info = self.sv.row("db")
            if info["state"] == "RUNNING" and info["pid"] != old_pid:
                return
            time.sleep(0.05)
        self.fail("Test service never restarted its autostart program.")


    def test_07_create_apply_and_tunnel_logs(self):
        sv = self.sv
        script = sv.root / "test.sh"
        script.write_text("echo 'Connected <b>local</b>'\necho 'Stderr test' >&2\nexec /bin/sleep 600\n")
        body = {"action": "draft", "name": "demo", "token": sv.manager.token(), "content": "",
                "changes": {"command": f"/bin/sh {script}", "autostart": "false", "startsecs": "0"}}
        creation = sv.manager.request("POST", body)
        saved = sv.post("create", content=creation["content"])
        self.assertEqual(saved["file"], "demo.ini")
        self.assertEqual((sv.configs / "demo.ini").stat().st_mode & 0o777, 0o600)
        self.assertEqual(sv.row("demo")["state"], "UNLOADED")
        self.assertTrue(sv.row("demo")["pending"])
        with self.assertRaises(manager.Problem):
            sv.post("create", content=creation["content"])
        with self.assertRaises(manager.Problem):
            sv.post("create", content=creation["content"].replace("program:demo", "program:web-tunnel"))
        with self.assertRaises(manager.Problem):
            sv.post("create", content="[program:../unsafe]\ncommand=/bin/true")
        with self.assertRaises(manager.Problem):
            sv.post("logs", "demo", channel="stdout")
        sv.post("apply", "demo")
        self.assertEqual(sv.row("demo")["state"], "STOPPED")
        sv.post("start", "demo")
        sv.wait("demo", "RUNNING")
        for _ in range(40):
            out = sv.post("logs", "demo", channel="stdout", path=str(sv.main))
            err = sv.post("logs", "demo", channel="stderr")
            if out["text"] and err["text"]:
                break
            time.sleep(0.05)
        self.assertIn("Connected <b>local</b>", out["text"])
        self.assertNotIn("Stderr test", out["text"])
        self.assertIn("Stderr test", err["text"])
        self.assertNotIn("unix_http_server", out["text"])
        with self.assertRaises(manager.Problem):
            sv.post("logs", "demo", channel="/etc/passwd")
        sv.post("stop", "demo")
        self.assertIn("Connected", sv.post("logs", "demo", channel="stdout")["text"])

    def test_08_form_and_ngrok_roundtrip(self):
        text = ("; header\r\n[program:sample-tunnel]\r\n"
                "command = /opt/homebrew/bin/ngrok http --url=https://demo.example "
                "--authtoken=example --host-header=rewrite 8080 ; keep this\r\n"
                ";autostart=true\r\nautostart = false  ; start flag\r\n"
                "extra_field=untouched\r\n")
        parsed = self.sv.post("draft", content=text)
        self.assertEqual(parsed["content"], text)
        self.assertEqual(parsed["ngrok"]["url"], "https://demo.example")
        toggled = self.sv.post("draft", content=text, changes={"autostart":"true"})
        self.assertEqual(toggled["content"], text.replace("false  ;", "true  ;"))
        fields = {**parsed["ngrok"], "target":"9090", "log":"stdout",
                  "traffic-policy-file":"/tmp/example policy.json"}
        changed = self.sv.post("draft", content=text, ngrok=fields, changes={"startretries":"4"})
        self.assertEqual(changed["ngrok"], fields)
        self.assertIn(" ; keep this\r\n", changed["content"])
        self.assertIn("extra_field=untouched\r\n", changed["content"])
        self.assertTrue(changed["content"].endswith("startretries=4\r\n"))
        for changes in ({"priority":"one"}, {"startsecs":"-1"}, {"startsecs":"0\nuser=root"},
                        {"stopasgroup":"true", "killasgroup":"false"}):
            with self.assertRaises(manager.Problem):
                self.sv.post("draft", content=text, changes=changes)
        with self.assertRaises(manager.Problem):
            self.sv.post("draft", content=text, ngrok={**fields, "target":"65536"})
        self.assertIsNone(self.sv.post("draft", content=text.replace("--url", "--other"))["ngrok"])

    def test_09_log_limits_and_missing_streams(self):
        path = self.sv.root / "tail.log"
        self.assertIn("message", manager.log_tail(str(path)))
        self.assertIn("message", manager.log_tail(""))
        path.write_bytes(b"x" * 100000 + b"\n\x1b[32mOK\x1b[0m\n")
        result = manager.log_tail(str(path))
        self.assertTrue(result["truncated"])
        self.assertEqual(result["text"], "OK\n")
        link = self.sv.root / "untrusted.log"
        link.symlink_to(path)
        with self.assertRaises(manager.Problem):
            manager.log_tail(str(link))


if __name__ == "__main__":
    unittest.main(verbosity=2)
