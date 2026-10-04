#!/usr/bin/python3
"""Unprivileged bridge for the App Updates bar panel. Never handles passwords."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

PLUGIN = Path(__file__).resolve().parent
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))) / "omarchy/app-updates"
STATE_FILE = STATE_DIR / "job.json"
LOG_FILE = STATE_DIR / "update.log"
LOCK_FILE = STATE_DIR / "job.lock"
UNIT = "omarchy-app-updates.service"
APP_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{1,254}$")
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
        value = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def output(data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def call(argv, timeout):
    # Fixed executables and argv throughout; never interpolate package names into shell.
    try:
        p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=timeout, text=True,
                           errors="replace", check=False)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "Timed out"
    except OSError as exc:
        return 127, "", str(exc)


def scan():
    rows, errors = [], []
    rc, text, err = call(["/usr/bin/checkupdates", "--nocolor"], 75)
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
    for installation in ("user", "system"):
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


def status():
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


def job_args(kind, installation, appid):
    if kind == "system" and not installation and not appid:
        # Omarchy's own -y upgrade manages pacman, AUR, migrations, snapshots.
        return ["/usr/share/omarchy/bin/omarchy-update", "-y"]
    if kind == "flatpak" and installation in ("user", "system") and APP_ID.fullmatch(appid or ""):
        return ["/usr/bin/flatpak", "update", "--noninteractive", "-y", "--" + installation, appid]
    raise ValueError("Invalid update selection")


def start(kind, installation, appid):
    job_args(kind, installation, appid)
    if kind == "flatpak":
        rc, _, _ = call(["/usr/bin/flatpak", "info", "--" + installation, appid], 5)
        if rc:
            raise ValueError("Flatpak app is not installed in the selected installation")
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


def run(kind, installation, appid):
    if installation == "-":
        installation = ""
    if appid == "-":
        appid = ""
    command = job_args(kind, installation, appid)
    private_dir()
    with LOCK_FILE.open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 1
        label = "Omarchy system + AUR" if kind == "system" else "Flatpak " + installation + ": " + appid
        state = {"phase": "running", "label": label, "started": int(time.time()), "message": "Updating in background…"}
        save_state(state)
        env = os.environ.copy()
        if kind == "system":
            # Keep Omarchy's `script` wrapper: its log is consumed by the native
            # post-update analyzer. A scoped sudo shim forces graphical askpass
            # inside that PTY and runs the already-permitted sleep inhibitor as
            # this user, so the native stop hook can terminate its own process.
            env.pop("OMARCHY_UPDATE_LOGGED", None)
            env["SUDO_ASKPASS"] = str(PLUGIN / "askpass.sh")
            env["PATH"] = str(PLUGIN / "bin") + os.pathsep + env.get("PATH", "/usr/bin")
        # The GUI agent receives the password from Zenity only through sudo's
        # askpass pipe. Neither Python nor the journal sees the password.
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(LOG_FILE, flags, 0o600)
        try:
            with os.fdopen(fd, "wb") as log:
                try:
                    result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                            env=env, check=False)
                    rc = result.returncode
                except OSError as exc:
                    log.write(("Could not run update: " + str(exc) + "\n").encode())
                    rc = 127
        finally:
            state["finished"] = int(time.time())
            state["phase"] = "complete" if rc == 0 else "failed"
            state["message"] = "Update completed. Refresh the list to verify." if rc == 0 else "Update failed (exit " + str(rc) + "). Review the log."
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
