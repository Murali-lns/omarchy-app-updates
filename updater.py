#!/usr/bin/python3
"""Unprivileged bridge for the App Updates bar panel. Never handles passwords."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import subprocess
import sys
import time

PLUGIN = Path(__file__).resolve().parent
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))) / "omarchy/app-updates"
STATE_FILE = STATE_DIR / "job.json"
LOG_FILE = STATE_DIR / "update.log"
LOCK_FILE = STATE_DIR / "job.lock"
REBOOT_FLAG = Path.home() / ".local/state/omarchy/reboot-required"
MODULES = Path("/usr/lib/modules")
UNIT = "omarchy-app-updates.service"
RETRY_DELAY = 3
APP_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{1,254}$")
AUR_NAME = re.compile(r"^[a-z0-9@_+][a-z0-9@._+-]{0,127}$")
FLATPAK = Path("/usr/bin/flatpak")
TRUSTED_PATH = "/usr/bin:/usr/sbin"
# What checkupdates, yay, flatpak and systemctl --user need to find the user's
# session and caches. The update job itself runs under systemd and does not use this.
CHILD_ENV_KEYS = ("HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "XDG_STATE_HOME", "XDG_CACHE_HOME", "LANG")
CALL_OUTPUT_LIMIT = 1024 * 1024
STATE_LIMIT = 64 * 1024
# The panel's StdioCollector buffers the whole reply, so the cap lives here.
OUTPUT_LIMIT = 1024 * 1024
OMARCHY_BIN = Path("/usr/share/omarchy/bin")
OMARCHY_UPDATE = [str(OMARCHY_BIN / "omarchy-update")]
NOTIFY = OMARCHY_BIN / "omarchy-notification-send"
# These need the administrator password, so they only ever run in Omarchy's own
# update terminal, where sudo asks. No code in this folder is on that path.
TERMINAL_KINDS = ("system", "aur", "all")
# omarchy-update holds a lock on this file while it runs, whoever started it.
OMARCHY_LOCK = Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent")) / "omarchy-update.lock"
KERNEL_LOCKS = Path("/proc/locks")
# Each of these gets a new timestamp when packages change; a check leaves them alone.
PACKAGE_MARKS = (Path("/var/lib/pacman/local"), Path("/var/lib/flatpak/.changed"),
                 Path.home() / ".local/share/flatpak/.changed")
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")


def private_dir():
    STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    STATE_DIR.chmod(0o700)


def save_state(state):
    private_dir()
    temporary = STATE_DIR / f"job.{os.getpid()}.tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(state, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, STATE_FILE)
    finally:
        if temporary.exists():
            temporary.unlink()


def get_state():
    try:
        with STATE_FILE.open("rb") as file:
            raw = file.read(STATE_LIMIT + 1)
        if len(raw) > STATE_LIMIT:
            return {}
        value = json.loads(raw.decode("utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def child_env(extra=None):
    """The shell starts this helper with a cleared environment; tools get a fixed PATH."""
    env = {key: os.environ[key] for key in CHILD_ENV_KEYS if os.environ.get(key)}
    env["PATH"] = TRUSTED_PATH
    env.update(extra or {})
    return env


def output(data):
    text = json.dumps(data, ensure_ascii=False)
    if len(text.encode("utf-8")) > OUTPUT_LIMIT:
        text = json.dumps({"error": "Updater reply too large"})
    print(text, flush=True)


def call(argv, timeout, env=None, limit=CALL_OUTPUT_LIMIT):
    """Run a fixed argv; read both streams in chunks, killing the tool past limit or deadline.

    Never interpolate package names into a shell. Nothing beyond limit + 1 bytes
    per stream is ever held, unlike subprocess.run's capture."""
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=child_env(env))
    except OSError as exc:
        return 127, "", str(exc)
    out_fd, err_fd = proc.stdout.fileno(), proc.stderr.fileno()
    buffers = {out_fd: bytearray(), err_fd: bytearray()}
    deadline = time.monotonic() + timeout
    failure = None
    with selectors.DefaultSelector() as selector:
        for stream in (proc.stdout, proc.stderr):
            selector.register(stream, selectors.EVENT_READ)
        while selector.get_map() and failure is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                failure = (124, "Timed out")
                break
            for key, _ in selector.select(remaining):
                buffer = buffers[key.fd]
                chunk = os.read(key.fd, min(65536, limit + 1 - len(buffer)))
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                buffer.extend(chunk)
                if len(buffer) > limit:
                    failure = (125, "Output too large")
                    break
    if failure:
        proc.kill()
    for stream in (proc.stdout, proc.stderr):
        stream.close()
    try:
        rc = proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        rc = proc.wait()
    if failure:
        return failure[0], "", failure[1]
    return rc, buffers[out_fd].decode("utf-8", "replace"), buffers[err_fd].decode("utf-8", "replace")


def scan():
    rows, errors, failed = [], [], []
    # A private sync database: the shared /tmp/checkup-db-$UID collides with any
    # other checkupdates run (its exit trap even deletes the other run's lock).
    private_dir()
    env = {"CHECKUPDATES_DB": str(STATE_DIR / "checkup-db")}
    for attempt in range(2):
        rc, text, err = call(["/usr/bin/checkupdates", "--nocolor"], 75, env)
        if rc in (0, 2) or attempt:
            break
        time.sleep(RETRY_DELAY)  # transient: network not up yet, mirror hiccup
    if rc not in (0, 2):
        failed.append("System")
        errors.append("System packages: " + (err.strip() or f"exit {rc}")[:180])
    else:
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[2] == "->":
                rows.append({"source": "System", "name": parts[0], "version": parts[1] + " → " + parts[3], "id": parts[0]})
    rc, text, err = call(["/usr/bin/yay", "-Qua"], 45)
    if rc not in (0, 1) or (rc == 1 and (text.strip() or err.strip())):
        failed.append("AUR")
        errors.append("AUR: " + (err.strip() or text.strip() or f"exit {rc}")[:180])
    else:
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[2] == "->":
                rows.append({"source": "AUR", "name": parts[0], "version": parts[1] + " → " + parts[3], "id": parts[0]})
    # Flatpak is optional on Omarchy; without it there is simply nothing to list.
    for installation in ("user", "system") if FLATPAK.exists() else ():
        rc, raw, err = call(["/usr/bin/flatpak", "remote-ls", "--updates", "--app", "-j", "--" + installation], 35)
        if rc != 0:
            failed.append("Flatpak " + installation)
            errors.append("Flatpak (" + installation + "): " + (err.strip() or f"exit {rc}")[:180])
            continue
        try:
            data = json.loads(raw or "[]")
            if not isinstance(data, list):
                raise ValueError("invalid Flatpak response")
            for entry in data:
                appid = entry.get("application_id", "")
                if isinstance(appid, str) and APP_ID.fullmatch(appid):
                    rows.append({"source": "Flatpak " + installation, "name": str(entry.get("name") or appid),
                                 "version": str(entry.get("version") or entry.get("branch") or ""), "id": appid})
        except (ValueError, TypeError, AttributeError) as exc:
            failed.append("Flatpak " + installation)
            errors.append("Flatpak (" + installation + "): " + str(exc)[:180])
    # `failed` names rows' own sources, so the panel can keep what it last knew about them.
    return {"rows": rows[:500], "errors": errors, "failed": failed, "truncated": len(rows) > 500}


def unit_active():
    rc, text, _ = call(["/usr/bin/systemctl", "--user", "is-active", UNIT], 4)
    return rc == 0 and text.strip() in ("active", "activating")


def omarchy_update_started():
    """When the running Omarchy update began, or 0. Reads the kernel's lock list:
    trying the lock instead could make an update that is just starting fail."""
    try:
        info = OMARCHY_LOCK.lstat()
        with KERNEL_LOCKS.open("rb") as file:
            held = file.read(1024 * 1024).decode("ascii", "replace").split()
    except OSError:
        return 0
    name = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
    return int(info.st_mtime) if name in held else 0


def packages_changed():
    """When packages last changed by any route, so the panel knows to check again."""
    times = [0]
    for mark in PACKAGE_MARKS:
        try:
            times.append(int(mark.stat().st_mtime))
        except OSError:
            continue
    return max(times)


def reboot_reason():
    """Mirror omarchy-update-restart's checks without prompting."""
    # Omarchy keeps the running kernel's module folder after an upgrade, so
    # only a package still owning it proves this kernel is the installed one.
    builtin = MODULES / os.uname().release / "modules.builtin"
    if not builtin.is_file() or call(["/usr/bin/pacman", "-Qo", "--", str(builtin)], 10)[0] != 0:
        return "Linux kernel was updated"
    if REBOOT_FLAG.exists():
        return "Updates require a reboot"
    rc, text, _ = call(["/usr/bin/pgrep", "-x", "Hyprland"], 3)
    for pid in text.split() if rc == 0 else []:
        try:
            if os.readlink(f"/proc/{int(pid)}/exe").endswith("(deleted)"):
                return "Hyprland was updated"
        except (OSError, ValueError):
            continue
    return ""


def run_logged(command, env, fd):
    """Run one step with stdin closed; copy its output to the log."""
    proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=env)
    assert proc.stdout is not None
    source = proc.stdout.fileno()
    for chunk in iter(lambda: os.read(source, 65536), b""):
        os.write(fd, chunk)
    proc.stdout.close()
    return proc.wait()


def status():
    changed = packages_changed()
    started = omarchy_update_started()
    if started:
        return {"phase": "running", "terminal": True, "label": "Omarchy update", "started": started, "changed": changed}
    state = get_state()
    # A crashed or killed transient unit is not a successful update.
    if state.get("phase") == "running" and not unit_active():
        state = dict(state)
        state["phase"] = "interrupted"
        state["message"] = "Update service stopped; check the update log before retrying."
    if state.get("phase") == "starting" and not unit_active() and time.time() - state.get("started", 0) > 20:
        state = dict(state)
        state["phase"] = "interrupted"
        state["message"] = "Update service never started; try again after reviewing the log."
    # Updates in the terminal write no state here. Once packages change after a
    # finished job, its result is old news: drop it, failures included.
    if state.get("phase") in ("complete", "failed", "interrupted") \
            and changed > (state.get("finished") or state.get("started", 0)):
        state = {}
    if state.get("phase") not in ("running", "starting"):
        reason = reboot_reason()
        if reason:
            state["reboot"] = reason + ": reboot to finish."
    state["changed"] = changed
    if state.get("phase") in ("running", "failed", "interrupted"):
        try:
            with LOG_FILE.open("rb") as file:
                file.seek(max(0, LOG_FILE.stat().st_size - 4096))
                text = file.read(4096).decode("utf-8", "replace")
            lines = [line.strip()[:150] for line in ANSI.sub("", text).splitlines() if line.strip()]
            state["detail"] = lines[-1] if lines else ""
        except OSError:
            pass
    return state


def flatpak_update(installation, appid=None):
    argv = ["/usr/bin/flatpak", "update", "--noninteractive", "-y", "--" + installation]
    return argv + [appid] if appid else argv


def job_commands(kind, installation, appid):
    """Every job is a fixed list of argv lists; names are validated, never shell-interpolated."""
    if installation or appid:
        if kind == "flatpak" and installation in ("user", "system") and APP_ID.fullmatch(appid or ""):
            return [flatpak_update(installation, appid)]
        if kind == "aur" and not installation and AUR_NAME.fullmatch(appid or ""):
            # One AUR package; yay builds it against the current system. Repo
            # packages are never upgraded one at a time (Arch partial upgrade).
            return [["/usr/bin/yay", "-S", "--needed", "--noconfirm", "--answerdiff", "None",
                     "--answerclean", "None", "--answeredit", "None", "--removemake", appid]]
        raise ValueError("Invalid update selection")
    if kind == "system":
        # Omarchy's own upgrade manages pacman, AUR, migrations, snapshots.
        return [OMARCHY_UPDATE]
    if kind == "all":
        # Flatpak first: answering "no" to Omarchy's start question then stops
        # everything still to come, and its reboot question comes last.
        flatpaks = [flatpak_update("user"), flatpak_update("system")] if FLATPAK.exists() else []
        return flatpaks + [OMARCHY_UPDATE]
    raise ValueError("Invalid update selection")


def terminal_command(kind, installation, appid):
    """The command line Omarchy's update terminal runs; each step is shell-quoted."""
    return " && ".join(shlex.join(argv) for argv in job_commands(kind, installation, appid))


ERROR_HINTS = ("breaks dependency", "are in conflict", "conflicting files", "could not satisfy")


def failure_summary(text):
    """The one log line that best says why an update stopped."""
    lines = [line.strip() for line in ANSI.sub("", text).replace("\r", "\n").splitlines() if line.strip()]
    for hint in ERROR_HINTS:
        for line in reversed(lines):
            if hint in line:
                return line[:220]
    for line in reversed(lines):
        if line.lower().startswith("error:"):
            return line[:220]
    return lines[-1][:220] if lines else ""


def log_tail(limit=16384):
    try:
        with LOG_FILE.open("rb") as file:
            file.seek(max(0, LOG_FILE.stat().st_size - limit))
            return file.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


def notify(headline, body):
    if not NOTIFY.exists():
        return
    call([str(NOTIFY), "-u", "normal", headline, body], 15, {"PATH": str(OMARCHY_BIN) + ":" + TRUSTED_PATH})


def start(kind, installation, appid):
    job_commands(kind, installation, appid)
    if kind == "flatpak":
        rc, _, _ = call(["/usr/bin/flatpak", "info", "--" + installation, appid], 5)
        if rc:
            raise ValueError("Flatpak app is not installed in the selected installation")
    if kind == "aur":
        rc, _, _ = call(["/usr/bin/pacman", "-Qmq", appid], 5)
        if rc:
            raise ValueError("Not an installed AUR package")
    if omarchy_update_started() or unit_active():
        return {"error": "An update is already running"}
    if kind in TERMINAL_KINDS:
        return {"terminal": terminal_command(kind, installation, appid)}
    save_state({"phase": "starting", "started": int(time.time()), "message": "Starting background update…"})
    argv = ["/usr/bin/systemd-run", "--user", "--collect", "--unit=" + UNIT,
            "/usr/bin/python3", str(PLUGIN / "updater.py"), "run", kind, installation or "-", appid or "-"]
    rc, out, err = call(argv, 10)
    if rc:
        message = "Could not start update: " + (err.strip() or out.strip() or f"exit {rc}")[:250]
        save_state({"phase": "failed", "message": message})
        return {"error": message}
    return {"started": True, "message": "Starting background update…"}


def failure_message(rc):
    summary = failure_summary(log_tail())
    return "Update failed: " + summary if summary else "Update failed (exit " + str(rc) + "). Review the log."


def finish(state, rc):
    state["finished"] = int(time.time())
    state["phase"] = "complete" if rc == 0 else "failed"
    state["message"] = "Update completed." if rc == 0 else failure_message(rc)
    state["exitCode"] = rc
    save_state(state)
    if rc == 0:
        notify("Updates installed", reboot_reason() or state["label"])
    else:
        notify("Update failed", failure_summary(log_tail()) or state["message"])


def run(kind, installation, appid):
    if kind in TERMINAL_KINDS:
        raise ValueError("This update needs a password, so it runs in Omarchy's update terminal")
    if installation == "-":
        installation = ""
    if appid == "-":
        appid = ""
    commands = job_commands(kind, installation, appid)
    private_dir()
    with LOCK_FILE.open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 1
        label = "Flatpak " + installation + ": " + appid
        state = {"phase": "running", "label": label, "started": int(time.time()), "message": "Updating in background…"}
        save_state(state)
        env = os.environ.copy()
        fd = os.open(LOG_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600)
        rc = 127
        try:
            try:
                for command in commands:
                    rc = run_logged(command, env, fd)
                    if rc:
                        break
            except OSError as exc:
                os.write(fd, ("Could not run update: " + str(exc) + "\n").encode())
                rc = 127
        finally:
            os.close(fd)
            finish(state, rc)
        return rc


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("scan", "status", "start", "run"))
    parser.add_argument("kind", nargs="?", default="")
    parser.add_argument("installation", nargs="?", default="")
    parser.add_argument("appid", nargs="?", default="")
    args = parser.parse_args()
    try:
        if args.action == "scan":
            output(scan())
        elif args.action == "status":
            output(status())
        elif args.action == "start":
            output(start(args.kind, args.installation, args.appid))
        else:
            return run(args.kind, args.installation, args.appid)
    except (ValueError, OSError) as exc:
        if args.action != "run":
            output({"error": str(exc)[:250]})
        else:
            print("Update job failed: " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
