"""No update commands or password dialogs are launched by these tests."""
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
                                    LOCK_FILE=directory / "job.lock", LOG_FILE=directory / "update.log")
        self.paths.start()
        self.addCleanup(self.paths.stop)

    def test_system_command_native_unattended(self):
        self.assertEqual(up.job_commands("system", "", ""), [["/usr/share/omarchy/bin/omarchy-update", "-y"]])

    def test_flatpak_command_argv_not_shell(self):
        self.assertEqual(up.job_commands("flatpak", "user", "org.example.App"),
                         [["/usr/bin/flatpak", "update", "--noninteractive", "-y", "--user", "org.example.App"]])

    def test_aur_single_package_noninteractive(self):
        argv = up.job_commands("aur", "", "brave-bin")[0]
        self.assertEqual(argv[:3], ["/usr/bin/yay", "-S", "--needed"])
        self.assertIn("--noconfirm", argv)
        self.assertEqual(argv[-1], "brave-bin")

    def test_all_runs_system_then_both_flatpak_installations(self):
        cmds = up.job_commands("all", "", "")
        self.assertEqual(cmds[0], ["/usr/share/omarchy/bin/omarchy-update", "-y"])
        self.assertEqual([c[-1] for c in cmds[1:]], ["--user", "--system"])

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
        with patch.object(up, "NATIVE_LOG", Path(self.temp.name) / "n.log"), \
                patch.object(up, "job_commands", return_value=cmds):
            self.assertEqual(up.run("all", "", ""), 3)
        self.assertFalse(marker.exists())
        self.assertEqual(up.get_state()["phase"], "failed")
        self.assertIn("Everything", up.get_state()["label"])

    def test_aur_job_gets_askpass_but_no_native_log(self):
        native = Path(self.temp.name) / "n.log"
        probe = [["/bin/sh", "-c", "echo \"$SUDO_ASKPASS\""]]
        with patch.object(up, "NATIVE_LOG", native), patch.object(up, "job_commands", return_value=probe):
            self.assertEqual(up.run("aur", "", "brave-bin"), 0)
        self.assertEqual(up.LOG_FILE.read_text().strip(), str(up.PLUGIN / "askpass.sh"))
        self.assertFalse(native.exists())

    def test_empty_scans_not_errors(self):
        with patch.object(up, "call", side_effect=[(2, "", ""), (1, "", ""), (0, "[]", ""), (0, "[]", "")]):
            self.assertEqual(up.scan(), {"rows": [], "errors": [], "truncated": False})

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
        with patch.object(up, "unit_active", return_value=True), patch.object(up, "call") as mock:
            self.assertIn("already running", up.start("system", "", "")["error"])
            mock.assert_not_called()

    def test_start_launches_user_service_without_terminal(self):
        with patch.object(up, "unit_active", return_value=False), patch.object(up, "call", return_value=(0, "ok", "")) as mock:
            self.assertTrue(up.start("system", "", "")["started"])
        argv = mock.call_args.args[0]
        self.assertEqual(argv[0], "/usr/bin/systemd-run")
        self.assertIn("--user", argv)
        self.assertNotIn("--pty", argv)
        self.assertEqual(up.get_state()["phase"], "starting")

    def test_failed_launch_is_not_reported_as_running(self):
        with patch.object(up, "unit_active", return_value=False), patch.object(up, "call", return_value=(1, "", "no bus")):
            self.assertIn("no bus", up.start("system", "", "")["error"])
        self.assertEqual(up.get_state()["phase"], "failed")

    def test_system_job_has_no_tty_and_writes_both_logs(self):
        native = Path(self.temp.name) / "omarchy-update.log"
        probe = ["/bin/sh", "-c", "[ -t 0 ] && echo TTY || echo NO-TTY; echo \"$OMARCHY_UPDATE_LOGGED $SUDO_ASKPASS\""]
        with patch.object(up, "NATIVE_LOG", native), patch.object(up, "job_commands", return_value=[probe]):
            self.assertEqual(up.run("system", "", ""), 0)
        expected = "NO-TTY\n1 " + str(up.PLUGIN / "askpass.sh") + "\n"
        self.assertEqual(up.LOG_FILE.read_text(), expected)
        self.assertEqual(native.read_text(), expected)
        self.assertEqual(native.stat().st_mode & 0o777, 0o600)
        self.assertEqual(up.get_state()["phase"], "complete")
        self.assertEqual(up.STATE_DIR.stat().st_mode & 0o777, 0o700)
        self.assertEqual(up.STATE_FILE.stat().st_mode & 0o777, 0o600)
        self.assertEqual(up.LOG_FILE.stat().st_mode & 0o777, 0o600)

    def test_native_log_symlink_is_refused(self):
        target = Path(self.temp.name) / "victim"
        target.write_text("keep")
        link = Path(self.temp.name) / "omarchy-update.log"
        link.symlink_to(target)
        probe = ["/bin/sh", "-c", "echo hi"]
        with patch.object(up, "NATIVE_LOG", link), patch.object(up, "job_commands", return_value=[probe]):
            self.assertEqual(up.run("system", "", ""), 0)
        self.assertEqual(target.read_text(), "keep")
        self.assertIn("log analysis is skipped", up.LOG_FILE.read_text())

    def test_flatpak_job_skips_native_log_and_system_env(self):
        native = Path(self.temp.name) / "omarchy-update.log"
        probe = ["/bin/sh", "-c", "echo \"[$OMARCHY_UPDATE_LOGGED]\""]
        with patch.object(up, "NATIVE_LOG", native), patch.object(up, "job_commands", return_value=[probe]), \
                patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OMARCHY_UPDATE_LOGGED", None)
            self.assertEqual(up.run("flatpak", "user", "org.example.App"), 0)
        self.assertEqual(up.LOG_FILE.read_text(), "[]\n")
        self.assertFalse(native.exists())

    def test_failed_job_is_not_reported_success(self):
        with patch.object(up, "job_commands", return_value=[["/bin/sh", "-c", "exit 42"]]):
            self.assertEqual(up.run("flatpak", "user", "org.example.App"), 42)
        self.assertEqual(up.get_state()["phase"], "failed")

    def test_reboot_reason_kernel_flag_and_clean(self):
        modules = Path(self.temp.name) / "modules"
        flag = Path(self.temp.name) / "reboot-required"
        no_hyprland = (1, "", "")
        with patch.object(up, "MODULES", modules), patch.object(up, "REBOOT_FLAG", flag), \
                patch.object(up, "call", return_value=no_hyprland):
            self.assertIn("kernel", up.reboot_reason())
            running = modules / os.uname().release
            running.mkdir(parents=True)
            (running / "vmlinuz").write_text("")
            self.assertEqual(up.reboot_reason(), "")
            flag.write_text("")
            self.assertIn("require a reboot", up.reboot_reason())

    def test_status_reports_reboot_only_after_completion(self):
        with patch.object(up, "reboot_reason", return_value="Linux kernel was updated"):
            up.save_state({"phase": "complete"})
            self.assertIn("reboot to finish", up.status()["reboot"])
            up.save_state({"phase": "failed"})
            with patch.object(up, "unit_active", return_value=False):
                self.assertNotIn("reboot", up.status())

    def test_interrupted_job_detected(self):
        up.save_state({"phase": "running", "started": 1})
        with patch.object(up, "unit_active", return_value=False):
            self.assertEqual(up.status()["phase"], "interrupted")

    def test_running_job_waiting_on_password_says_so(self):
        up.save_state({"phase": "running", "started": 1, "message": "Updating in background…"})
        with patch.object(up, "unit_active", return_value=True), \
                patch.object(up, "waiting_for_password", return_value=True):
            state = up.status()
        self.assertEqual(state["phase"], "running")
        self.assertEqual(state["waiting"], "password")
        self.assertIn("password", state["message"])

    def test_prompt_detection_reads_the_unit_cgroup(self):
        cgroup = Path(self.temp.name) / "cg"
        (cgroup / "sub").mkdir(parents=True)
        (cgroup / "cgroup.procs").write_text(str(os.getpid()) + "\n")
        (cgroup / "sub" / "cgroup.procs").write_text("")
        self.assertFalse(up.waiting_for_password(cgroup))
        sleeper = subprocess.Popen(["/usr/bin/sleep", "30"])
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)
        (cgroup / "sub" / "cgroup.procs").write_text(str(sleeper.pid) + "\n")
        with patch.object(up, "PROMPT_COMMS", ("sleep",)):
            self.assertTrue(up.waiting_for_password(cgroup))
        self.assertFalse(up.waiting_for_password(Path(self.temp.name) / "missing"))

    def test_cancelled_password_gets_a_plain_failure_message(self):
        script = "echo 'sudo: no password was provided'; exit 1"
        with patch.object(up, "job_commands", return_value=[["/bin/sh", "-c", script]]):
            self.assertEqual(up.run("flatpak", "user", "org.example.App"), 1)
        self.assertIn("cancelled or timed out", up.get_state()["message"])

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

    def test_askpass_dialog_times_out(self):
        text = (Path(__file__).with_name("askpass.sh")).read_text()
        self.assertRegex(text, r"zenity --password --timeout=\d+")

    def test_stale_start_detected(self):
        up.save_state({"phase": "starting", "started": 1})
        with patch.object(up, "unit_active", return_value=False):
            self.assertEqual(up.status()["phase"], "interrupted")

    def test_privilege_shims_are_executable_shell(self):
        # Both runners Omarchy's update chain can pick need a PATH shim: with no
        # TTY, stay-awake start chooses pkexec, and a root-owned sleep inhibitor
        # cannot be released by the user-side stop hook (the 2026-10-08 failure).
        shim_dir = Path(__file__).with_name("bin")
        for name in ("sudo", "pkexec"):
            shim = shim_dir / name
            self.assertTrue(shim.is_file(), name)
            self.assertTrue(os.access(shim, os.X_OK), name)
            self.assertEqual(subprocess.run(["/bin/sh", "-n", str(shim)], check=False).returncode, 0, name)

    def test_pkexec_shim_keeps_the_inhibitor_user_owned(self):
        # The exact stay-awake argv runs systemd-inhibit directly as this user;
        # every other pkexec call passes through to the real binary unchanged.
        text = (Path(__file__).with_name("bin") / "pkexec").read_text(encoding="utf-8")
        self.assertIn("'--who=omarchy-update'", text)
        self.assertIn('exec /usr/bin/systemd-inhibit "$@"', text)
        self.assertIn('exec /usr/bin/pkexec "$@"', text)


if __name__ == "__main__":
    unittest.main()
