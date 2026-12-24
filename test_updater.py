"""No update commands or terminals are launched by these tests."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("app_updates", Path(__file__).with_name("updater.py"))
up = importlib.util.module_from_spec(spec)
spec.loader.exec_module(up)


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(self.temp.cleanup)
        directory = Path(self.temp.name) / "state"
        self.paths = patch.multiple(up, STATE_DIR=directory, STATE_FILE=directory / "job.json",
                                    LOCK_FILE=directory / "job.lock", LOG_FILE=directory / "update.log",
                                    OMARCHY_LOCK=directory / "omarchy.lock", PACKAGE_MARKS=())
        self.paths.start()
        self.addCleanup(self.paths.stop)
        # finish() would otherwise post real desktop notifications.
        notifier = patch.object(up, "notify")
        self.notify = notifier.start()
        self.addCleanup(notifier.stop)

    def test_system_command_is_omarchys_own_update(self):
        self.assertEqual(up.job_commands("system", "", ""), [["/usr/share/omarchy/bin/omarchy-update"]])

    def test_flatpak_command_argv_not_shell(self):
        self.assertEqual(up.job_commands("flatpak", "user", "org.example.App"),
                         [["/usr/bin/flatpak", "update", "--noninteractive", "-y", "--user", "org.example.App"]])

    def test_aur_single_package_noninteractive(self):
        argv = up.job_commands("aur", "", "brave-bin")[0]
        self.assertEqual(argv[:3], ["/usr/bin/yay", "-S", "--needed"])
        self.assertIn("--noconfirm", argv)
        self.assertEqual(argv[-1], "brave-bin")

    def test_all_runs_flatpak_first_so_declining_omarchy_stops_the_rest(self):
        with patch.object(up, "FLATPAK", Path("/bin/sh")):
            cmds = up.job_commands("all", "", "")
        self.assertEqual([c[-1] for c in cmds[:2]], ["--user", "--system"])
        self.assertEqual(cmds[2:], [["/usr/share/omarchy/bin/omarchy-update"]])

    def test_reject_bad_actions_and_ids(self):
        for params in [("system", "user", ""), ("system", "", "vim"), ("flatpak", "root", "x.y"),
                       ("flatpak", "user", "x;touch /tmp/no"), ("flatpak", "user", "-weird"),
                       ("aur", "", "-Syu"), ("aur", "", "a b"), ("aur", "user", "brave-bin"),
                       ("aur", "", ""), ("all", "", "x"), ("pacman", "", "")]:
            with self.subTest(params=params), self.assertRaises(ValueError):
                up.job_commands(*params)

    def test_start_rejects_non_aur_package_without_launch(self):
        with patch.object(up, "call", return_value=(1, "", "")) as mock:
            with self.assertRaisesRegex(ValueError, "AUR"):
                up.start("aur", "", "vim")
            self.assertEqual(mock.call_args.args[0], ["/usr/bin/pacman", "-Qmq", "vim"])

    def test_multi_step_job_stops_at_first_failure(self):
        marker = Path(self.temp.name) / "second-ran"
        cmds = [["/bin/sh", "-c", "exit 3"], ["/bin/sh", "-c", "touch " + str(marker)]]
        with patch.object(up, "job_commands", return_value=cmds):
            self.assertEqual(up.run("flatpak", "user", "org.example.App"), 3)
        self.assertFalse(marker.exists())
        self.assertEqual(up.get_state()["phase"], "failed")

    def test_empty_scans_not_errors(self):
        with patch.object(up, "call", side_effect=[(2, "", ""), (1, "", ""), (0, "[]", ""), (0, "[]", "")]):
            self.assertEqual(up.scan(), {"rows": [], "errors": [], "failed": [], "truncated": False})

    def test_system_scan_retries_once_with_private_db(self):
        with patch.object(up, "RETRY_DELAY", 0), \
                patch.object(up, "call", side_effect=[(1, "", "Cannot fetch updates"), (0, "vim 1 -> 2\n", ""),
                                                      (1, "", ""), (0, "[]", ""), (0, "[]", "")]) as mock:
            result = up.scan()
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["rows"][0]["name"], "vim")
        env = mock.call_args_list[0].args[2]
        self.assertEqual(env["CHECKUPDATES_DB"], str(up.STATE_DIR / "checkup-db"))

    def test_partial_scan_reports_failures(self):
        with patch.object(up, "RETRY_DELAY", 0), \
                patch.object(up, "call", side_effect=[(124, "", "Timed out"), (124, "", "Timed out"), (1, "", "AUR offline"),
                                                  (0, "{", ""), (0, "[]", "")]):
            result = up.scan()
        self.assertEqual(len(result["errors"]), 3)
        self.assertEqual(result["failed"], ["System", "AUR", "Flatpak user"])
        self.assertEqual(result["rows"], [])

    def test_mixed_scan_parses_safely(self):
        with patch.object(up, "call", side_effect=[(0, "vim 1 -> 2\nmalformed\n", ""),
                                                  (0, "brave-bin 1 -> 2 [10h]\n", ""),
                                                  (0, json.dumps([{"application_id": "org.example.App", "name": "Sample"},
                                                                  {"application_id": "bad;command"}]), ""),
                                                  (0, "[]", "")]):
            result = up.scan()
        self.assertEqual([r["source"] for r in result["rows"]], ["System", "AUR", "Flatpak user"])
        self.assertEqual(result["errors"], [])

    def test_start_rejects_unknown_flatpak_without_launch(self):
        with patch.object(up, "call", return_value=(1, "", "not installed")) as mock:
            with self.assertRaisesRegex(ValueError, "not installed"):
                up.start("flatpak", "user", "org.example.App")
            mock.assert_called_once()

    def test_start_does_not_launch_if_active(self):
        with patch.object(up, "unit_active", return_value=True), \
                patch.object(up, "call", return_value=(0, "", "")) as mock:
            self.assertIn("already running", up.start("flatpak", "user", "org.example.App")["error"])
            self.assertEqual(mock.call_count, 1)

    def test_flatpak_start_launches_user_service_without_terminal(self):
        with patch.object(up, "unit_active", return_value=False), patch.object(up, "call", return_value=(0, "ok", "")) as mock:
            self.assertTrue(up.start("flatpak", "user", "org.example.App")["started"])
        argv = mock.call_args.args[0]
        self.assertEqual(argv[0], "/usr/bin/systemd-run")
        self.assertIn("--user", argv)
        self.assertNotIn("--pty", argv)
        self.assertEqual(up.get_state()["phase"], "starting")

    def test_failed_launch_is_not_reported_as_running(self):
        with patch.object(up, "unit_active", return_value=False), \
                patch.object(up, "call", side_effect=[(0, "", ""), (1, "", "no bus")]):
            self.assertIn("no bus", up.start("flatpak", "user", "org.example.App")["error"])
        self.assertEqual(up.get_state()["phase"], "failed")

    def test_password_jobs_go_to_omarchys_terminal_not_a_background_unit(self):
        with patch.object(up, "unit_active", return_value=False), patch.object(up, "call") as mock:
            self.assertEqual(up.start("system", "", ""), {"terminal": "/usr/share/omarchy/bin/omarchy-update"})
            mock.assert_not_called()
            mock.return_value = (0, "brave-bin\n", "")
            aur = up.start("aur", "", "brave-bin")["terminal"]
            with patch.object(up, "FLATPAK", Path("/bin/sh")):
                everything = up.start("all", "", "")["terminal"]
        self.assertEqual(up.get_state(), {})
        self.assertTrue(aur.startswith("/usr/bin/yay -S --needed "))
        self.assertTrue(aur.endswith(" brave-bin"))
        self.assertTrue(everything.endswith(" && /usr/share/omarchy/bin/omarchy-update"))
        for kind in ("system", "aur", "all"):
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "terminal"):
                up.run(kind, "-", "brave-bin" if kind == "aur" else "-")

    def test_a_running_omarchy_update_is_seen_without_taking_its_lock(self):
        # tmpfs, like the runtime folder: btrfs files carry another device number in /proc/locks.
        with tempfile.NamedTemporaryFile(dir="/dev/shm") as lock, patch.object(up, "OMARCHY_LOCK", Path(lock.name)):
            self.assertEqual(up.omarchy_update_started(), 0)
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = up.status()
            self.assertEqual((state["phase"], state["terminal"]), ("running", True))
            for job in (("system", "", ""), ("all", "", "")):
                self.assertIn("already running", up.start(*job)["error"])
            fcntl.flock(lock, fcntl.LOCK_UN)
            self.assertEqual(up.omarchy_update_started(), 0)

    def test_an_old_result_is_dropped_once_packages_change_after_it(self):
        mark = Path(self.temp.name) / "mark"
        mark.write_text("")
        with patch.object(up, "PACKAGE_MARKS", (mark, Path(self.temp.name) / "missing")), \
                patch.object(up, "reboot_reason", return_value=""):
            for phase in ("failed", "complete"):
                up.save_state({"phase": phase, "finished": 1000, "message": "old"})
                os.utime(mark, (900, 900))
                self.assertEqual(up.status()["phase"], phase)
                os.utime(mark, (2000, 2000))
                self.assertEqual(up.status(), {"changed": 2000})

    def test_failed_flatpak_update_names_the_error(self):
        broken = ["/bin/sh", "-c", "echo 'error: No remote refs found'; echo bye; exit 1"]
        with patch.object(up, "job_commands", return_value=[broken]):
            self.assertEqual(up.run("flatpak", "user", "org.example.App"), 1)
        self.assertEqual(up.get_state()["message"], "Update failed: error: No remote refs found")
        self.assertEqual(self.notify.call_args.args, ("Update failed", "error: No remote refs found"))

    def test_terminal_command_quotes_every_argument(self):
        with patch.object(up, "job_commands", return_value=[["/usr/bin/yay", "-S", "a b;touch x"]]):
            self.assertEqual(up.terminal_command("aur", "", "ignored"), "/usr/bin/yay -S 'a b;touch x'")

    def test_plugin_ships_no_password_helper_or_privilege_wrapper(self):
        here = Path(__file__).parent
        for name in ("askpass.sh", "bin"):
            self.assertFalse((here / name).exists(), name)
        for name in ("updater.py", "Panel.qml"):
            source = (here / name).read_text()
            for needle in ("SUDO_ASKPASS", "askpass", "zenity", "/sudo", "pkexec", 'PLUGIN / "bin"'):
                self.assertNotIn(needle, source, name)
        self.assertIn('"/usr/share/omarchy/bin/omarchy-launch-floating-terminal-with-presentation"',
                      (here / "Panel.qml").read_text())

    def test_flatpak_job_has_no_tty_and_private_log(self):
        probe = ["/bin/sh", "-c", "[ -t 0 ] && echo TTY || echo NO-TTY"]
        with patch.object(up, "job_commands", return_value=[probe]):
            self.assertEqual(up.run("flatpak", "user", "org.example.App"), 0)
        self.assertEqual(up.LOG_FILE.read_text(), "NO-TTY\n")
        self.assertEqual(up.get_state()["phase"], "complete")
        self.assertEqual(up.STATE_DIR.stat().st_mode & 0o777, 0o700)
        self.assertEqual(up.STATE_FILE.stat().st_mode & 0o777, 0o600)
        self.assertEqual(up.LOG_FILE.stat().st_mode & 0o777, 0o600)

    def test_failed_job_is_not_reported_success(self):
        with patch.object(up, "job_commands", return_value=[["/bin/sh", "-c", "exit 42"]]):
            self.assertEqual(up.run("flatpak", "user", "org.example.App"), 42)
        self.assertEqual(up.get_state()["phase"], "failed")

    def test_reboot_reason_kernel_flag_and_clean(self):
        modules = Path(self.temp.name) / "modules"
        flag = Path(self.temp.name) / "reboot-required"
        owned = {"rc": 0}

        def fake_call(argv, timeout, env=None):
            if argv[0] == "/usr/bin/pacman":
                return owned["rc"], "", ""
            return 1, "", ""  # pgrep: no Hyprland

        with patch.object(up, "MODULES", modules), patch.object(up, "REBOOT_FLAG", flag), \
                patch.object(up, "call", side_effect=fake_call):
            self.assertIn("kernel", up.reboot_reason())
            running = modules / os.uname().release
            running.mkdir(parents=True)
            (running / "modules.builtin").write_text("")
            self.assertEqual(up.reboot_reason(), "")
            # The folder Omarchy keeps for the old running kernel: present, but no package owns it.
            owned["rc"] = 1
            (running / "vmlinuz").write_text("")
            self.assertIn("kernel", up.reboot_reason())
            owned["rc"] = 0
            flag.write_text("")
            self.assertIn("require a reboot", up.reboot_reason())

    def test_status_reports_a_reboot_unless_an_update_is_running(self):
        with patch.object(up, "reboot_reason", return_value="Linux kernel was updated"):
            for state in ({}, {"phase": "complete"}, {"phase": "failed"}):
                up.save_state(state)
                self.assertIn("reboot to finish", up.status()["reboot"])
            up.save_state({"phase": "running"})
            with patch.object(up, "unit_active", return_value=True):
                self.assertNotIn("reboot", up.status())

    def test_interrupted_job_detected(self):
        up.save_state({"phase": "running", "started": 1})
        with patch.object(up, "unit_active", return_value=False):
            self.assertEqual(up.status()["phase"], "interrupted")

    def test_missing_flatpak_is_not_a_scan_error(self):
        replies = [(0, "", ""), (1, "", "")]
        with patch.object(up, "FLATPAK", Path(self.temp.name) / "no-flatpak"), \
                patch.object(up, "call", side_effect=replies) as call:
            result = up.scan()
        self.assertEqual(result["errors"], [])
        self.assertEqual(call.call_count, 2)

    def test_call_kills_a_tool_past_the_output_cap(self):
        rc, out, err = up.call(["/usr/bin/yes"], 10, limit=4096)
        self.assertEqual((rc, out, err), (125, "", "Output too large"))

    def test_call_kills_a_tool_past_the_deadline(self):
        started = time.monotonic()
        rc, _, err = up.call(["/usr/bin/sleep", "30"], 0.5)
        self.assertEqual((rc, err), (124, "Timed out"))
        self.assertLess(time.monotonic() - started, 5)

    def test_call_returns_both_streams(self):
        rc, out, err = up.call(["/bin/sh", "-c", "echo out; echo err >&2; exit 3"], 5)
        self.assertEqual((rc, out, err), (3, "out\n", "err\n"))

    def test_tools_get_a_fixed_path_and_no_other_environment(self):
        with patch.dict(os.environ, {"LD_PRELOAD": "/tmp/x.so", "PATH": "/tmp/evil", "HOME": "/home/u"}, clear=True):
            env = up.child_env({"CHECKUPDATES_DB": "/db"})
        self.assertEqual(env, {"HOME": "/home/u", "PATH": "/usr/bin:/usr/sbin", "CHECKUPDATES_DB": "/db"})

    def test_oversized_reply_and_state_are_refused(self):
        with patch("builtins.print") as printed:
            up.output({"rows": ["x" * (up.OUTPUT_LIMIT + 1)]})
        self.assertIn("too large", printed.call_args[0][0])
        up.private_dir()
        up.STATE_FILE.write_bytes(b" " * (up.STATE_LIMIT + 1))
        self.assertEqual(up.get_state(), {})

    def test_panel_helpers_are_isolated_and_deadlined(self):
        text = Path(__file__).with_name("Panel.qml").read_text()
        processes = text.count("  Process {")
        self.assertEqual(processes, 3)
        self.assertEqual(text.count("clearEnvironment: true"), processes)
        self.assertEqual(text.count("environment: root.childEnv"), processes)
        self.assertEqual(text.count('["/usr/bin/python3", "-I", "-S", helper'), processes)
        self.assertEqual(text.count("onTriggered: scanProc.running = false"), 1)
        self.assertEqual(text.count("Text {"), text.count("textFormat: Text.PlainText"))
        source = Path(__file__).with_name("updater.py").read_text()
        self.assertNotIn("subprocess.run(", source)
        self.assertNotIn("capture_output", source)

    def test_stale_start_detected(self):
        up.save_state({"phase": "starting", "started": 1})
        with patch.object(up, "unit_active", return_value=False):
            self.assertEqual(up.status()["phase"], "interrupted")



if __name__ == "__main__":
    unittest.main()
