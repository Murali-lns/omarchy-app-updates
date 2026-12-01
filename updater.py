#!/usr/bin/python3
"""Unprivileged bridge for the App Updates bar panel. Never handles passwords."""
import argparse
import fcntl
import itertools
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import sys
import time

PLUGIN = Path(__file__).resolve().parent
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))) / "omarchy/app-updates"
STATE_FILE = STATE_DIR / "job.json"
LOG_FILE = STATE_DIR / "update.log"
LOCK_FILE = STATE_DIR / "job.lock"
# Omarchy's post-update analyzer reads this path; its `script` wrapper normally writes it.
NATIVE_LOG = Path("/tmp/omarchy-update.log")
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
OMARCHY_UPDATE = ["/usr/share/omarchy/bin/omarchy-update", "-y"]
# The shim, askpass and native log are needed whenever pacman/sudo may run.
NEEDS_SUDO = ("system", "aur", "all")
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
    rows, errors = [], []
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
        errors.append("System packages: " + (err.strip() or f"exit {rc}")[:180])
    else:
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[2] == "->":
                rows.append({"source": "System", "name": parts[0], "version": parts[1] + " → " + parts[3], "id": parts[0]})
    rc, text, err = call(["/usr/bin/yay", "-Qua"], 45)
    if rc not in (0, 1) or (rc == 1 and (text.strip() or err.strip())):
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
            errors.append("Flatpak (" + installation + "): " + str(exc)[:180])
    return {"rows": rows[:500], "errors": errors, "truncated": len(rows) > 500}


def unit_active():
    rc, text, _ = call(["/usr/bin/systemctl", "--user", "is-active", UNIT], 4)
    return rc == 0 and text.strip() in ("active", "activating")


# Processes that sit in the update's cgroup only while a password is wanted:
# sudo's askpass dialog, and pkexec before polkit has authorised it (it then
# execs its target and its name changes).
PROMPT_COMMS = ("zenity", "pkexec")
CGROUP_ROOT = Path("/sys/fs/cgroup")


def unit_cgroup():
    rc, text, _ = call(["/usr/bin/systemctl", "--user", "show", "-p", "ControlGroup", "--value", UNIT], 4)
    path = text.strip() if rc == 0 else ""
    return CGROUP_ROOT / path.lstrip("/") if path.startswith("/") else None


def waiting_for_password(cgroup=None):
    cgroup = cgroup or unit_cgroup()
    if cgroup is None or not cgroup.is_dir():
        return False
    nested = itertools.islice(cgroup.rglob("*/cgroup.procs"), 64)
    for procs in itertools.chain([cgroup / "cgroup.procs"], nested):
        try:
            with procs.open("rb") as file:
                pids = file.read(64 * 1024).split()
        except OSError:
            continue
        for pid in pids[:4096]:
            try:
                with open(f"/proc/{int(pid)}/comm", "rb") as file:
                    comm = file.read(64).decode("utf-8", "replace").strip()
            except (OSError, ValueError):
                continue
            if comm in PROMPT_COMMS:
                return True
    return False


def reboot_reason():
    """Mirror omarchy-update-restart's checks without prompting."""
    running = os.uname().release
    if not (MODULES / running / "vmlinuz").is_file():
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


def open_native_log():
    """Open Omarchy's analyzer log without following links or reusing another user's file."""
    try:
        fd = os.open(NATIVE_LOG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError:
        return None
    if os.fstat(fd).st_uid != os.getuid():
        os.close(fd)
        return None
    return fd


def run_logged(command, env, fds):
    """Run without a PTY so Omarchy's prompts skip instead of waiting; copy output to every log."""
    proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=env)
    assert proc.stdout is not None
    source = proc.stdout.fileno()
    for chunk in iter(lambda: os.read(source, 65536), b""):
        for fd in fds:
            os.write(fd, chunk)
    proc.stdout.close()
    return proc.wait()


def status():
    state = get_state()
    if state.get("phase") == "complete":
        reason = reboot_reason()
        if reason:
            state["reboot"] = reason + ": reboot to finish."
    # A crashed or killed transient unit is not a successful update.
    if state.get("phase") == "running" and not unit_active():
        state = dict(state)
        state["phase"] = "interrupted"
        state["message"] = "Update service stopped; check the update log before retrying."
    elif state.get("phase") == "running" and waiting_for_password():
        state = dict(state)
        state["waiting"] = "password"
        state["message"] = "Waiting for your password: look for the authentication dialog."
    if state.get("phase") == "starting" and not unit_active() and time.time() - state.get("started", 0) > 20:
        state = dict(state)
        state["phase"] = "interrupted"
        state["message"] = "Update service never started; try again after reviewing the log."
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
        # Omarchy's own -y upgrade manages pacman, AUR, migrations, snapshots.
        return [OMARCHY_UPDATE]
    if kind == "all":
        return [OMARCHY_UPDATE, flatpak_update("user"), flatpak_update("system")]
    raise ValueError("Invalid update selection")


LABELS = {"system": "System packages (full Omarchy update)", "all": "Everything (system, AUR, Flatpak)"}


def job_label(kind, installation, appid):
    if kind in LABELS:
        return LABELS[kind]
    return ("AUR: " if kind == "aur" else "Flatpak " + installation + ": ") + appid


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
    if unit_active():
        return {"error": "An update is already running"}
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
    try:
        with LOG_FILE.open("rb") as file:
            file.seek(max(0, LOG_FILE.stat().st_size - 8192))
            tail = file.read().decode("utf-8", "replace")
    except OSError:
        tail = ""
    if "no password was provided" in tail:
        return "Update stopped: the password prompt was cancelled or timed out. Nothing was changed after that point."
    return "Update failed (exit " + str(rc) + "). Review the log."


def run(kind, installation, appid):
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
        label = job_label(kind, installation, appid)
        state = {"phase": "running", "label": label, "started": int(time.time()), "message": "Updating in background…"}
        save_state(state)
        env = os.environ.copy()
        fds = []
        if kind in NEEDS_SUDO:
            # Skip Omarchy's `script` wrapper: its hidden PTY made interactive
            # prompts (orphan removal, reboot) wait forever with the sleep
            # blocker held. Without a TTY those steps report and move on. The
            # analyzer's log is written here instead. A scoped sudo shim forces
            # graphical askpass and runs the sleep inhibitor as this user.
            env["OMARCHY_UPDATE_LOGGED"] = "1"
            env["SUDO_ASKPASS"] = str(PLUGIN / "askpass.sh")
            env["PATH"] = str(PLUGIN / "bin") + os.pathsep + env.get("PATH", "/usr/bin")
        # The GUI agent receives the password from Zenity only through sudo's
        # askpass pipe. Neither Python nor the journal sees the password.
        fd = os.open(LOG_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600)
        fds.append(fd)
        if kind in ("system", "all"):
            native = open_native_log()
            if native is None:
                os.write(fd, b"Note: could not write /tmp/omarchy-update.log; Omarchy's log analysis is skipped.\n")
            else:
                fds.append(native)
        rc = 127
        try:
            try:
                for command in commands:
                    rc = run_logged(command, env, fds)
                    if rc:
                        break
            except OSError as exc:
                os.write(fd, ("Could not run update: " + str(exc) + "\n").encode())
                rc = 127
        finally:
            for each in fds:
                os.close(each)
            state["finished"] = int(time.time())
            state["phase"] = "complete" if rc == 0 else "failed"
            state["message"] = "Update completed." if rc == 0 else failure_message(rc)
            state["exitCode"] = rc
            save_state(state)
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
