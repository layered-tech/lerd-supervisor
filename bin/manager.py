"""Local Lerd bridge to the installed Homebrew Supervisor."""
import configparser
from collections import Counter
import fcntl
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import plistlib
import re
import secrets
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
from xmlrpc.client import Fault, ProtocolError, ServerProxy

from supervisor.options import ServerOptions, UnhosedConfigParser
from supervisor.xmlrpc import SupervisorTransport

# The Homebrew interpreter runs with -I, so import helpers only from this plugin.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from config_form import PROGRAM, Problem, check, describe, render

MAX_FILE = 256 * 1024
MAX_LOG = 64 * 1024
FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,180}\.ini")
STOPPED = {"STOPPED", "FATAL", "EXITED"}
ACTIVE = {"STARTING", "RUNNING", "BACKOFF"}
LABEL = "homebrew.mxcl.supervisor"


def atomic_write(path, data, mode=0o600, *, create=False):
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".lerd-supervisor-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(fd, mode)
            os.fsync(fd)
        if create:
            # Publish a complete file only if the name is still unused.
            os.link(temp, path)
        else:
            os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def read_regular(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Expected a regular file without links.")
        raw = stream.read(MAX_FILE + 1)
        check(len(raw) <= MAX_FILE, "Config exceeds 256 KiB.")
        return raw, info


def log_tail(path):
    """Only read a regular log reported by the running daemon. Bound work even after rotation."""
    if not path or path == os.devnull:
        return {"text": "", "message": "No separate log is configured for this stream."}
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            check(stat.S_ISREG(info.st_mode), "Only regular log files can be viewed.")
            stream.seek(max(0, info.st_size - MAX_LOG))
            data = stream.read(MAX_LOG)
    except FileNotFoundError:
        return {"text": "", "message": "Supervisor has not created this log yet."}
    except OSError as exc:
        raise Problem("Could not open the process log. Check file permissions and links.") from exc
    if info.st_size > MAX_LOG and b"\n" in data[:-1]:
        data = data.partition(b"\n")[2]
    text = data.decode("utf-8", errors="replace")
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", text)
    return {"text": text, "truncated": info.st_size > MAX_LOG}


def parse(path, raw):
    """Validate with the same program parser supervisord uses, without launching it."""
    parser = UnhosedConfigParser(strict=True)
    opts = ServerOptions()
    opts.configfile = str(path)
    opts.here = str(path.parent)
    parser.expansions = opts.environ_expansions
    try:
        parser.read_string(raw.decode("utf-8"))
        sections = parser.sections()
        check(len(sections) == 1 and not parser.defaults(), "Expected one [program:name] section.")
        section = sections[0]
        match = PROGRAM.fullmatch(section)
        check(match and match[1] != "all", "Use a single named [program:name] section.")
        name = match[1]
        check(parser.get(section, "numprocs", fallback="1") == "1", "Only single-process programs are supported.")
        check(parser.get(section, "command", fallback="").strip(), "A command is required.")
        for key in ("startsecs", "startretries", "stopwaitsecs", "numprocs_start",
                    "stdout_logfile_backups", "stderr_logfile_backups"):
            val = parser.get(section, key, fallback="0")
            if re.fullmatch(r"-\d+", val):
                raise Problem(f"{key} must be zero or greater.")
        parser.expand_here(str(path.parent))
        process = opts.process_groups_from_parser(parser)[0].process_configs[0]
        check(process.name == name, "The process name must match the program name.")
        check(shlex.split(process.command), "Enter a command.")
    except configparser.Error as exc:
        line = getattr(exc, "lineno", None)
        raise Problem(f"Invalid INI near line {line}." if line else "Invalid INI syntax.") from exc
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
        raise Problem("Supervisor rejected the program. Check quoting, options, paths and % expansions.") from exc
    return {"file": path.name, "name": name, "autostart": process.autostart,
            "autorestart": parser.get(section, "autorestart", fallback="unexpected"),
            "revision": hashlib.sha256(raw).hexdigest()}


class Manager:
    def __init__(self, prefix, data):
        self.prefix = prefix
        self.directory = prefix / "etc/supervisor.d"
        self.data = data
        self.data.mkdir(mode=0o700, parents=True, exist_ok=True)
        check(self.directory.is_dir() and not self.directory.is_symlink(), "Missing Homebrew supervisor.d directory.")
        conf = UnhosedConfigParser()
        conf.read(str(prefix / "etc/supervisord.conf"))
        pattern = conf.get("include", "files", fallback="").replace("%(here)s", str(prefix / "etc"))
        check(prefix / "etc" / pattern == self.directory / "*.ini", "Expected [include] files = supervisor.d/*.ini.")
        url = conf.get("supervisorctl", "serverurl", fallback="")
        check(url.startswith("unix:///"), "Configure supervisorctl to use a local Unix socket.")
        auth = [conf.get("supervisorctl", key, fallback=None) for key in ("username", "password")]
        self.transport = SupervisorTransport(*auth, url)
        self.rpc = ServerProxy("http://localhost", transport=self.transport).supervisor

    def launchctl(self, *args):
        return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, timeout=35)

    def service_actions(self, service):
        # Only operate the user's pre-existing Homebrew job, never Lerd's own supervisor.
        plist = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
        domain = f"gui/{os.getuid()}"
        target = f"{domain}/{LABEL}"
        try:
            raw, info = read_regular(plist)
            job = plistlib.loads(raw)
            args = job.get("ProgramArguments", [])
            expected = [str(self.prefix / "opt/supervisor/bin/supervisord"), "-c",
                        str(self.prefix / "etc/supervisord.conf"), "--nodaemon"]
            if (info.st_uid != os.getuid() or job.get("Label") != LABEL
                    or args != expected or not job.get("RunAtLoad")):
                return {}
            result = self.launchctl("print", target)
            if not service and result.returncode == 113:
                return {"service-start": ("bootstrap", domain, str(plist))}
            if service and service["state"] == "RUNNING" and result.returncode == 0:
                pid = re.search(r"^\s*pid = (\d+)$", result.stdout, re.M)
                if pid and int(pid[1]) == service["pid"]:
                    return {"service-stop": ("bootout", target), "service-restart": ()}
        except (Problem, OSError, ValueError, plistlib.InvalidFileException, subprocess.TimeoutExpired):
            pass
        return {}

    def service_action(self, body):
        snapshot = self.status()
        action = body["action"]
        choices = self.service_actions(snapshot["service"])
        check(action in choices and body.get("serviceRevision") == snapshot["serviceRevision"],
              "The service or its programs changed. Refresh and review them before continuing.")
        if action == "service-restart":
            self.changes()  # Fail before stopping anything if the on-disk configuration is invalid.
            self.rpc.restart()
        else:
            result = self.launchctl(*choices[action])
            check(result.returncode == 0, "launchctl could not change the Homebrew job. Refresh to check its state.")
        return {"message": "Service request sent. Check the refreshed process states."}

    def token(self):
        key = self.data / "request-key"
        if not key.exists():
            try:
                with key.open("x") as out:
                    out.write(secrets.token_hex(32))
            except FileExistsError:
                pass
        token = key.read_text()
        check(len(token) == 64, "Could not read the local request key. Refresh the page.")
        return token

    def config(self, filename):
        check(isinstance(filename, str) and FILENAME.fullmatch(filename), "Choose an existing .ini file.")
        path = self.directory / filename
        raw, info = read_regular(path)
        return parse(path, raw), raw, info

    def catalog(self):
        rows, skipped = [], []
        for path in sorted(self.directory.glob("*.ini")):
            try:
                rows.append(self.config(path.name)[0])
            except (Problem, OSError, ValueError):
                skipped.append(path.name)
        names = Counter(row["name"] for row in rows)
        unique = []
        for row in rows:
            if names[row["name"]] > 1:
                skipped.append(row["file"])
            else:
                unique.append(row)
        return unique, skipped

    def pending(self, filename):
        return self.data / (filename + ".pending")

    def backup(self, filename):
        return self.data / (filename + ".previous")

    def status(self):
        rows, skipped = self.catalog()
        result = {"token": self.token(), "rows": rows, "skipped": skipped,
                  "directory": str(self.directory), "prefix": str(self.prefix)}
        processes = {}
        try:
            service = {"version": self.rpc.getSupervisorVersion(), "pid": self.rpc.getPID(),
                       "state": self.rpc.getState()["statename"]}
            for proc in self.rpc.getAllProcessInfo():
                processes.setdefault(proc["group"], []).append(proc)
            result["service"] = service
        except (OSError, Fault, ProtocolError, HTTPException):
            self.transport.close()
            result["service"] = None
        for row in rows:
            group = processes.get(row["name"], [])
            row["pending"] = self.pending(row["file"]).exists()
            row["state"] = "OFFLINE" if not result["service"] else "UNLOADED"
            if group:
                if len(group) != 1 or group[0]["name"] != row["name"]:
                    row["state"] = "GROUPED"
                    continue
                proc = group[0]
                row.update(state=proc["statename"], pid=proc["pid"], description=proc["description"])
        result["serviceActions"] = list(self.service_actions(result["service"]))
        fingerprint = [result["service"], skipped, [(r["revision"], r["state"], r.get("pid")) for r in rows]]
        result["serviceRevision"] = hashlib.sha256(json.dumps(fingerprint).encode()).hexdigest()
        return result

    def create(self, text):
        check(isinstance(text, str) and "\x00" not in text, "Supply a new program config.")
        raw = text.encode("utf-8")
        check(len(raw) <= MAX_FILE, "Config exceeds 256 KiB.")
        name = describe(text)["name"]
        filename = name + ".ini"
        path = self.directory / filename
        row = parse(path, raw)
        duplicate = "That program or filename is already in use. Choose another name."
        for other in self.directory.glob("*.ini"):
            check(other.name.casefold() != filename.casefold(), duplicate)
            # Grouped programs and multi-program files can also reserve a name.
            if other.is_symlink():
                continue
            try:
                existing = read_regular(other)[0].decode("utf-8", errors="replace")
            except (OSError, Problem) as exc:
                raise Problem("Could not check every program file for name conflicts.") from exc
            check(not re.search(rf"(?im)^[ \t]*\[(?:program|group|fcgi-program|eventlistener):{re.escape(name)}\]", existing), duplicate)
        try:
            processes = self.rpc.getAllProcessInfo()
        except (OSError, HTTPException, ProtocolError) as exc:
            raise Problem("Connect to Supervisor to check for existing programs before creating a tunnel.") from exc
        check(not any(name.casefold() in (p["group"].casefold(), p["name"].casefold()) for p in processes), duplicate)
        try:
            atomic_write(path, raw, create=True)
        except FileExistsError as exc:
            raise Problem(duplicate) from exc
        atomic_write(self.pending(filename), row["revision"].encode())
        return {"file": filename, "message": f"Created {filename}. Apply the config to load this tunnel."}

    def logs(self, row, channel):
        check(channel in ("stdout", "stderr"), "Choose standard output or standard error.")
        try:
            proc = self.rpc.getProcessInfo(row["name"])
        except (OSError, HTTPException, ProtocolError, Fault) as exc:
            raise Problem("Logs are available when Supervisor is online and the program is loaded.") from exc
        check(proc["group"] == row["name"] == proc["name"], "Choose a single program.")
        # Never accept a filename from the browser or resolve it from a pending draft.
        path = proc[channel + "_logfile"]
        result = log_tail(path)
        if channel == "stderr" and not path:
            result["message"] = "No separate error log. Check Output for redirected errors."
        return {**result, "path": path, "state": proc["statename"]}

    def save(self, row, raw, info, text):
        check(isinstance(text, str) and "\x00" not in text, "Supply the edited INI text.")
        edited = text.encode("utf-8")
        check(len(edited) <= MAX_FILE, "Config exceeds 256 KiB.")
        filename = row["file"]
        path = self.directory / filename
        candidate = parse(path, edited)
        check(row["name"] == candidate["name"], "Keep the original program name.")
        check(info.st_uid == os.geteuid(), "The config must belong to your user.")
        check(edited != raw, "There are no changes to save.")
        atomic_write(self.backup(filename), raw)
        latest, current = read_regular(path)
        check(raw == latest and info.st_ino == current.st_ino, "File changed. Reopen the editor.")
        atomic_write(self.pending(filename), candidate["revision"].encode())
        atomic_write(path, edited, info.st_mode & 0o777)
        return {"message": f"Saved {filename}. Running processes were left alone."}

    def changes(self):
        try:
            added, changed, _ = self.rpc.reloadConfig()[0]
        except Fault as exc:
            raise Problem("Supervisor could not reread its configs. Check the INI files and the daemon log.") from exc
        return set(added), set(changed)

    def reread(self):
        added, changed = self.changes()
        count = 0
        for row in self.catalog()[0]:
            marker = self.pending(row["file"])
            if row["name"] in added | changed:
                atomic_write(marker, row["revision"].encode())
                count += 1
            else:
                marker.unlink(missing_ok=True)
        summary = "1 program needs an update" if count == 1 else f"{count} programs need updates"
        return {"message": f"{summary}. No processes restarted."}

    @staticmethod
    def check_state(proc, body):
        check(proc["pid"] == body.get("pid") and proc["statename"] == body.get("state"),
              "The process changed. Refresh and try again.")

    def apply(self, row, body):
        # Mirror 'supervisorctl update <group>', never an unqualified update.
        name = row["name"]
        added, changed = self.changes()
        check(self.config(row["file"])[0] == row, "Config changed while rereading. Reopen the editor.")
        if name in changed:
            group = [p for p in self.rpc.getAllProcessInfo() if p["group"] == name]
            check(len(group) == 1 and group[0]["name"] == name, "Cannot update a shared group.")
            self.check_state(group[0], body)
            check(group[0]["statename"] in ACTIVE | STOPPED, "Wait for the process to settle.")
            if group[0]["statename"] in ACTIVE:
                self.rpc.stopProcess(name)
            self.rpc.removeProcessGroup(name)
        if name in added | changed:
            self.rpc.addProcessGroup(name)
            message = f"Applied {name}. Supervisor will follow its autostart setting."
        else:
            message = f"{name} has no changes to apply."
        self.pending(row["file"]).unlink(missing_ok=True)
        return {"message": message}

    def manage(self, body):
        check(isinstance(body, dict) and isinstance(body.get("token"), str)
              and secrets.compare_digest(body["token"].encode(), self.token().encode()),
              "Refresh Supervisor before continuing.")
        action = body.get("action")
        if action == "draft":
            draft = render(body)
            raw = draft["content"].encode("utf-8")
            check(len(raw) <= MAX_FILE and b"\x00" not in raw, "Use a UTF-8 INI file up to 256 KiB.")
            parse(self.directory / (draft["name"] + ".ini"), raw)
            return draft
        if action == "create":
            return self.create(body.get("content"))
        if action == "reread":
            return self.reread()
        if action in ("service-start", "service-stop", "service-restart"):
            return self.service_action(body)
        filename = body.get("file")
        row, raw, info = self.config(filename)
        check(row["revision"] == body.get("revision"), "This config changed on disk. Reopen it before continuing.")
        check(row in self.catalog()[0], "Choose a unique program.")
        if action in ("read", "previous"):
            if action == "previous":
                raw, _ = read_regular(self.backup(filename))
            return {**describe(raw.decode("utf-8")), "backup": self.backup(filename).is_file()}
        if action == "logs":
            return self.logs(row, body.get("channel"))
        if action == "save":
            return self.save(row, raw, info, body.get("content"))
        if action == "apply":
            return self.apply(row, body)
        check(action in ("start", "stop", "restart"), "Unknown action.")
        name = row["name"]
        proc = self.rpc.getProcessInfo(name)
        check(proc["group"] == name and proc["name"] == name, "Choose a single program.")
        self.check_state(proc, body)
        if action in ("stop", "restart"):
            check(proc["statename"] in ACTIVE, "This program is not running.")
            self.rpc.stopProcess(name)
        if action in ("start", "restart"):
            check(action == "restart" or proc["statename"] in STOPPED, "This program is already active.")
            self.rpc.startProcess(name)
        verb = {"start": "Started", "restart": "Restarted", "stop": "Stopped"}[action]
        return {"message": f"{verb} {name}."}

    def request(self, method, body=None):
        if method == "GET":
            return self.status()
        check(method == "POST", "Use the Supervisor dashboard.")
        with (self.data / "action.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Problem("Another Supervisor action is in progress.") from exc
            return self.manage(body)


def main():
    os.umask(0o077)
    method = os.environ.get("LERD_METHOD")
    socket.setdefaulttimeout(4 if method == "GET" else 35)
    try:
        manager = Manager(Path(sys.argv[1]), Path(os.environ["LERD_PLUGIN_DATA"]))
        body = json.loads(sys.stdin.buffer.read(2 * 1024 * 1024)) if method == "POST" else None
        return manager.request(method, body)
    except Problem as exc:
        return {"error": str(exc)}
    except Fault as exc:
        return {"error": f"Supervisor error {exc.faultCode}. Check the process state and daemon log before retrying."}
    except (OSError, ProtocolError, HTTPException, subprocess.TimeoutExpired) as exc:
        return {"error": f"Could not complete the action ({type(exc).__name__}). Check the socket, file permissions and current state."}
    except (configparser.Error, ValueError):
        return {"error": "Invalid request or Homebrew Supervisor configuration."}


if __name__ == "__main__":
    print(json.dumps(main()))
