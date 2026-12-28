"""Round-trip one Supervisor program, leaving unrelated INI text intact."""
import configparser
from pathlib import Path
import re
import shlex

from supervisor.options import UnhosedConfigParser

PROGRAM = re.compile(r"program:([A-Za-z0-9][A-Za-z0-9_.-]{0,180})")
NGROK_FLAGS = ("url", "authtoken", "host-header", "inspect", "traffic-policy-file",
               "log", "log-format", "log-level", "config", "region", "metadata")
OPTIONS = set("""
command process_name numprocs numprocs_start directory umask priority autostart
autorestart startsecs startretries exitcodes stopsignal stopwaitsecs stopasgroup
killasgroup user redirect_stderr environment serverurl
""".split())
for channel in ("stdout", "stderr"):
    OPTIONS.update(f"{channel}_{suffix}" for suffix in (
        "logfile", "logfile_maxbytes", "logfile_backups", "capture_maxbytes", "events_enabled", "syslog"))


class Problem(Exception):
    """A user-facing error that contains no command lines or credentials."""


def check(ok, message):
    if not ok:
        raise Problem(message)


def ngrok_fields(command):
    """Use the command editor for unfamiliar or repeated flags instead of guessing."""
    if "\n" in command:
        return None
    try:
        args = shlex.split(command)
    except ValueError:
        return None
    if len(args) < 3 or Path(args[0]).name != "ngrok" or args[1] not in ("http", "tls", "tcp"):
        return None
    fields = {"binary": args[0], "type": args[1]}
    it = iter(args[2:])
    for arg in it:
        if arg.startswith("--"):
            flag, sep, value = arg[2:].partition("=")
            if flag not in NGROK_FLAGS or flag in fields:
                return None
            if not sep:
                value = "true" if flag == "inspect" else next(it, "")
            if not value or value.startswith("--"):
                return None
            fields[flag] = value
        elif "target" in fields or arg.startswith("-"):
            return None
        else:
            fields["target"] = arg
    return fields if fields.get("target") else None


def ngrok_command(fields):
    check(isinstance(fields, dict) and all(isinstance(v, str) for v in fields.values()),
          "Check the ngrok fields.")
    kind = fields.get("type")
    target = fields.get("target", "").strip()
    binary = fields.get("binary", "").strip()
    check(kind in ("http", "tcp", "tls") and Path(binary).name == "ngrok", "Enter the path to ngrok.")
    check(target and not target.startswith("-") and not re.search(r"\s", target),
          "Enter a local port, host or URL without spaces.")
    if target.isdecimal():
        check(len(target) <= 5 and 1 <= int(target) <= 65535, "Use a local port from 1 to 65535.")
    args = [binary, kind]
    for flag in NGROK_FLAGS:
        value = fields.get(flag, "").strip()
        if value and (kind == "http" or flag not in ("host-header", "inspect")):
            args.append(f"--{flag}={value}")
    args.append(target)
    return shlex.join(args)


def describe(content):
    parser = UnhosedConfigParser(strict=True)
    try:
        parser.read_string(content)
    except configparser.Error as exc:
        raise Problem("Check the syntax in Raw INI.") from exc
    sections = parser.sections()
    check(len(sections) == 1 and not parser.defaults(), "Expected one [program:name] section.")
    match = PROGRAM.fullmatch(sections[0])
    check(match and match[1] != "all", "Use a valid program name.")
    values = dict(parser.items(sections[0]))
    return {"content": content, "name": match[1], "values": values,
            "ngrok": ngrok_fields(values.get("command", ""))}


def render(body):
    """Only touch changed keys. Never serialize the whole file with configparser."""
    content = body.get("content", "")
    name = body.get("name")
    changes = body.get("changes", {})
    check(isinstance(content, str) and isinstance(changes, dict) and changes.keys() <= OPTIONS,
          "Invalid config fields.")
    if name is not None:
        check(isinstance(name, str) and PROGRAM.fullmatch("program:" + name) and name != "all",
              "Enter a name starting with a letter or digit. Use letters, digits, dots, dashes or underscores.")
    if not content:
        check(name, "Enter a program name.")
        content = f"[program:{name}]\n"
    before = describe(content)
    if name and before["name"] != name:
        content = re.sub(r"(?m)^(\s*)\[program:[^\]]+\]", rf"\g<1>[program:{name}]", content, count=1)
    if "ngrok" in body:
        changes = {**changes, "command": ngrok_command(body["ngrok"])}
    newline = "\r\n" if "\r\n" in content else "\n"
    for key, value in changes.items():
        check(isinstance(value, str) and not re.search(r"[\r\n\x00]|\s[;#]", value),
              f"Use a single line without inline comments for {key}.")
        value = value.strip()
        old = before["values"].get(key)
        if value == old:
            continue
        check("\n" not in (old or ""), f"Edit multi-line {key} in Raw INI.")
        if old is None:
            if value:
                if not content.endswith("\n"):
                    content += newline
                content += f"{key}={value}{newline}"
            continue
        # Keep original spelling, delimiter, whitespace, inline notes and line endings.
        line = re.search(rf"(?im)^([ \t]*{key}[ \t]*[:=][ \t]*)([^\r\n]*)(\r?\n|$)", content)
        check(line and line[2].startswith(old), f"Edit {key} in Raw INI.")
        suffix = line[2][len(old):]
        replacement = line[1] + value + suffix + line[3] if value else (
            suffix.lstrip() + line[3] if suffix.strip() else "")
        content = content[:line.start()] + replacement + content[line.end():]
    draft = describe(content)
    for key, value in changes.items():
        check(draft["values"].get(key, "") == value.strip(), f"Check {key} in Raw INI.")
    check(not name or name == draft["name"], "Check the program name in Raw INI.")
    return draft
